"""Tests for search(), GetPortfolioTypes and the portfolio type flow. No AWS calls are made.

The DuckDB test runs the real search SQL on a small in-memory database
(the SQL is translated from Athena's dialect with sqlglot). It is skipped
if duckdb or sqlglot is not installed: pip install duckdb sqlglot
"""
import asyncio
import json
from datetime import date, timedelta

import pytest

import tools
from metric_catalog import METRIC_CATALOG
from schemas import (BeeAICoordinatorOutput, InstrumentSearchAgentInput, InstrumentSearchAgentOutput,
                     PortfolioType, RankingDefinition, RankingOutlook, RankingType, SectorDefinition,
                     UserInquiry)

SECTORS = [SectorDefinition(SectorId='INFORMATION_TECHNOLOGY', SectorName='Information Technology'),
           SectorDefinition(SectorId='ENERGY', SectorName='Energy')]
RANKINGS = [d for r in RankingType for d in (
    RankingDefinition(Ranking=r, ColumnName=f'{r.value}Rank', MinimumRank=1, MaximumRank=5, HigherRankIsBetter=True),
    RankingDefinition(Ranking=r, ColumnName=f'{r.value}Outlook', SupportedOutlooks=list(RankingOutlook)))]
METRICS = {m.ColumnName: m for m in METRIC_CATALOG}


@pytest.fixture
def athena(monkeypatch):
    """Real AthenaRepository with fixed reference data; run_query is replaced per test."""
    monkeypatch.setattr(tools.AthenaRepository, 'sectors', lambda self: SECTORS)
    monkeypatch.setattr(tools.AthenaRepository, 'rankings', lambda self: RANKINGS)
    monkeypatch.setattr(tools.AthenaRepository, 'metrics', lambda self: METRIC_CATALOG)
    monkeypatch.setattr(tools, 'repository', lambda: tools.AthenaRepository())


def metric_finding(column, criteria, threshold):
    m = METRICS[column]
    return {'Type': 'Metric', 'MetricId': m.MetricId, 'MetricName': m.MetricName, 'ColumnName': m.ColumnName,
            'Unit': m.Unit, 'Criteria': criteria, 'Threshold': threshold}


def search_request(portfolio='Growth', limit=100, offset=0, metrics=True):
    findings = [{'Type': 'Ranking', 'Ranking': 'Fundamental', 'ColumnName': 'FundamentalRank', 'Criteria': '>=', 'Threshold': 4},
                {'Type': 'Sector', 'SectorNames': ['Information Technology']}]
    if metrics:
        findings += [metric_finding('Revenue_YoY_Growth', '>', 0.2), metric_finding('Revenue', '>', 1e9)]
    return InstrumentSearchAgentInput(InquiryId='q1', SearchFindings=findings, PortfolioType=portfolio,
                                      Limit=limit, Offset=offset)


def test_get_portfolio_types():
    out = json.loads(tools.GetPortfolioTypes())
    assert [t['PortfolioType'] for t in out] == ['Balanced', 'Growth', 'Value', 'Quality']
    assert [t['PortfolioType'] for t in out if t['IsDefault']] == ['Balanced']


def test_compiled_query_has_instrument_type_and_etf_rule(athena):
    query = tools.compile_query(search_request())
    assert 'InstrumentType' in query.ExpectedColumns
    assert '(("InstrumentType" = \'ETF\' AND "Revenue_YoY_Growth" IS NULL) OR "Revenue_YoY_Growth" > ?)' in query.SQLQuery
    assert query.SQLQuery.endswith('LIMIT 100 OFFSET 0')


def test_etf_exception_only_for_fundamental_metrics(athena):
    request = InstrumentSearchAgentInput(InquiryId='q', SearchFindings=[
        {'Type': 'Ranking', 'Ranking': 'Technical', 'ColumnName': 'TechnicalRank', 'Criteria': '>=', 'Threshold': 4},
        metric_finding('SharpeRatio', '>', 1), metric_finding('Revenue', '>', 1e9)])
    sql = tools.compile_query(request).SQLQuery
    assert '"SharpeRatio" > ?' in sql and '"SharpeRatio" IS NULL' not in sql
    assert '(("InstrumentType" = \'ETF\' AND "Revenue" IS NULL) OR "Revenue" > ?)' in sql


def test_search_sql_shape_and_row_mapping(athena, monkeypatch):
    calls = []

    def run(sql, params=(), **kwargs):
        calls.append((sql, list(params), kwargs))
        if 'entityname' in sql:
            return [{'symbol': 'AAA', 'name': 'AAA Corp'}]
        return [{'instrument': 'AAA', 'instrumentname': None, 'instrumenttype': 'Stock', 'sector': 'Information Technology',
                 'fundamentalrank': 5, 'fundamentaloutlook': 'Exceptional', 'revenue_yoy_growth': 0.3, 'revenue': 2e9}]
    monkeypatch.setattr(tools, 'run_query', run)
    request = search_request(portfolio='Value', limit=10, offset=20)
    result = tools.AthenaRepository().search(tools.compile_query(request), request)
    sql, params, kwargs = calls[0]
    assert sql.startswith('WITH "InstrumentRankingAndAnalysis" AS (SELECT ')
    assert sql.endswith('OFFSET 20 LIMIT 10') and kwargs == {'max_rows': 10}
    assert 'r.fundvaluestars' in sql and 'fundbalancedstars' not in sql
    assert "rc.reporting_currency = 'usd'" in sql          # amount metric present
    assert params == [4, 'Information Technology', 0.2, 1e9]
    assert calls[1][1] == ['AAA']                           # names looked up for returned rows only
    r = result[0]
    assert (r.Instrument, r.InstrumentName, r.InstrumentType, r.FundamentalRank) == ('AAA', 'AAA Corp', 'Stock', 5.0)
    assert r.FundamentalOutlook == RankingOutlook.EXCEPTIONAL
    assert r.MetricValues == {'Revenue YoY Growth': 0.3, 'Revenue': 2e9}


def test_search_without_metrics_skips_metric_tables(athena, monkeypatch):
    calls = []
    monkeypatch.setattr(tools, 'run_query', lambda sql, params=(), **k: calls.append(sql) or [])
    request = search_request(metrics=False)
    assert tools.AthenaRepository().search(tools.compile_query(request), request) == []
    assert 'ninja_trader_fundamental_metrics' not in calls[0] and len(calls) == 1


def test_search_rejects_unexpected_query(athena):
    request = search_request()
    query = tools.compile_query(request).model_copy(update={'SQLQuery': 'SELECT 1'})
    with pytest.raises(ValueError, match='Unexpected compiled query'):
        tools.AthenaRepository().search(query, request)


def test_coordinator_passes_portfolio_type(monkeypatch):
    import agents
    monkeypatch.setenv('TRADELYTICS_DEMO', '1')
    seen = {}

    async def fake_reason(self, payload, output):
        seen['catalog'] = payload['ReferenceData']['AvailablePortfolioTypes']
        return BeeAICoordinatorOutput(InquiryId=payload['UserInquiry']['InquiryId'], PortfolioType='Quality',
                                      SearchFindings=[{'Type': 'Ranking', 'Ranking': 'Fundamental', 'ColumnName': 'FundamentalOutlook',
                                                       'Criteria': '=', 'Threshold': 'Exceptional'}])

    async def fake_search(self, request):
        seen['portfolio'] = request.PortfolioType
        return InstrumentSearchAgentOutput(InquiryId=request.InquiryId, ResponseMessage='ok')
    monkeypatch.setattr(agents.BeeAICoordinator, 'reason', fake_reason)
    monkeypatch.setattr(agents.InstrumentSearchAgent, 'run', fake_search)
    asyncio.run(agents.BeeAICoordinator(llm=object()).run(UserInquiry(SessionId='s', InquiryText='quality stocks')))
    assert seen['portfolio'] == PortfolioType.QUALITY
    assert [t['PortfolioType'] for t in seen['catalog']] == ['Balanced', 'Growth', 'Value', 'Quality']


def test_search_sql_runs_correctly_on_sample_data(athena, monkeypatch):
    duckdb = pytest.importorskip('duckdb')
    sqlglot = pytest.importorskip('sqlglot')
    today = date.today()
    recent, older, stale = today - timedelta(days=60), today - timedelta(days=400), today - timedelta(days=620)
    con = duckdb.connect()
    con.execute('CREATE TABLE ninja_trader_approved_products_list (symbol VARCHAR, sector VARCHAR, industry VARCHAR, producttype VARCHAR, investorid VARCHAR)')
    con.execute('CREATE TABLE ninja_trader_instrument_ranking (symbol VARCHAR, fundbalancedstars INT, fundgrowthstars INT, '
                'fundvaluestars INT, fundqualitystars INT, techbalancedstars INT, techgrowthstars INT, techvaluestars INT, '
                'techqualitystars INT, newsstars INT)')
    con.execute('CREATE TABLE ninja_trader_fundamental_metrics (symbol VARCHAR, currency VARCHAR, startperiod DATE, endperiod DATE, value REAL, metric VARCHAR)')  # REAL, as in Athena
    con.execute('CREATE TABLE sec_companyfacts_iceberg (symbol VARCHAR, entityname VARCHAR)')
    products = [('AAA', 'Information Technology', 'Stock'), ('BBB', 'Technology', 'Stock'), ('CCC', 'Information Technology', 'Stock'),
                ('DDD', 'Information Technology', 'ETF'), ('EEE', 'Energy', 'ETF'), ('FFF', 'Information Technology', 'Stock'),
                ('GGG', 'Information Technology', 'Stock'), ('HHH', 'Information Technology', 'Stock'), ('III', 'Information Technology', 'Stock'),
                ('JJJ', 'Information Technology', 'Stock')]
    con.executemany("INSERT INTO ninja_trader_approved_products_list VALUES (?, ?, NULL, ?, '57')", products)
    # columns: balanced, growth, value, quality; III is not ranked
    ranks = [('AAA', 2, 5, 3, 3), ('BBB', 3, 4, 3, 3), ('CCC', 3, 4, 3, 3), ('DDD', 3, 5, 3, 3), ('EEE', 3, 5, 3, 3),
             ('FFF', 5, 3, 5, 5), ('GGG', 5, 1, 5, 5), ('HHH', 5, 5, 5, 5), ('JJJ', 2, 4, 3, 3)]
    # Technical stars: growth column = fundamental growth stars - 1 (min 1); other technical columns 3; news 4 (AAA: 5).
    con.executemany('INSERT INTO ninja_trader_instrument_ranking VALUES (?, ?, ?, ?, ?, 3, ?, 3, 3, ?)',
                    [(*r, max(r[2] - 1, 1), 5 if r[0] == 'AAA' else 4) for r in ranks])
    facts = [
        ('AAA', 'usd', recent, 2e9, 'Revenue'), ('AAA', 'usd', older, 5e8, 'Revenue'), ('AAA', None, recent, 0.3, 'Revenue_YoY_Growth'),
        ('BBB', 'cny', recent, 5e9, 'Revenue'), ('BBB', None, recent, 0.5, 'Revenue_YoY_Growth'),       # not USD -> no amount match
        ('CCC', 'usd', recent, 3e9, 'Revenue'), ('CCC', None, recent, 0.1, 'Revenue_YoY_Growth'),
        ('CCC', None, older, 0.9, 'Revenue_YoY_Growth'),                                                  # latest growth is 0.1
        ('FFF', 'usd', recent, 3e9, 'Revenue'), ('FFF', None, recent, 0.5, 'Revenue_YoY_Growth'),       # rank too low
        ('GGG', 'usd', recent, 3e9, 'Revenue'), ('GGG', None, recent, 0.5, 'Revenue_YoY_Growth'),       # low Growth stars
        ('HHH', 'usd', stale, 3e9, 'Revenue'), ('HHH', None, stale, 0.5, 'Revenue_YoY_Growth'),         # too old
        ('III', 'usd', recent, 3e9, 'Revenue'), ('III', None, recent, 0.5, 'Revenue_YoY_Growth'),       # unranked
        ('JJJ', 'usd', recent, 3e9, 'Revenue'), ('JJJ', None, recent, 0.2, 'Revenue_YoY_Growth'),       # exactly 0.2: not > 0.2
    ]
    con.executemany('INSERT INTO ninja_trader_fundamental_metrics VALUES (?, ?, NULL, ?, ?, ?)',
                    [(s, c, d, v, m) for s, c, d, v, m in facts])
    con.executemany('INSERT INTO sec_companyfacts_iceberg VALUES (?, ?)', [('AAA', 'AAA Corp'), ('AAA', 'AAA Corp')])

    def run(sql, params=(), **kwargs):
        cursor = con.execute(sqlglot.transpile(sql, read='trino', write='duckdb')[0], list(params))
        names = [d[0].lower() for d in cursor.description]  # Athena returns lower-case names
        return [dict(zip(names, row)) for row in cursor.fetchall()]
    monkeypatch.setattr(tools, 'run_query', run)

    def search(**kw):
        request = search_request(**kw)
        return tools.AthenaRepository().search(tools.compile_query(request), request)

    result = search(portfolio='Growth')
    assert [r.Instrument for r in result] == ['AAA', 'DDD']
    aaa, ddd = result
    assert (aaa.InstrumentName, aaa.FundamentalRank, aaa.FundamentalOutlook) == ('AAA Corp', 5.0, RankingOutlook.EXCEPTIONAL)
    assert aaa.MetricValues == {'Revenue YoY Growth': 0.3, 'Revenue': 2e9}
    assert (ddd.InstrumentType, ddd.MetricValues) == ('ETF', {'Revenue YoY Growth': None, 'Revenue': None})
    # Sector normalization: BBB ('Technology') would match on rank and growth, but its revenue is in CNY.
    assert 'BBB' not in [r.Instrument for r in result]
    # Paging: Athena order OFFSET then LIMIT.
    assert [r.Instrument for r in search(portfolio='Growth', limit=1, offset=1)] == ['DDD']
    # Balanced portfolio (default): different stars.
    # FFF and GGG match; HHH's values are too old; AAA has 2 Balanced stars.
    assert [r.Instrument for r in search(portfolio='Balanced')] == ['FFF', 'GGG']
    assert [r.Instrument for r in search(portfolio='Balanced', metrics=False)] == ['FFF', 'GGG', 'HHH']
    # Sector normalization without metric filters: BBB's 'Technology' counts as Information Technology.
    assert 'BBB' in [r.Instrument for r in search(portfolio='Growth', metrics=False)]

    # Technical and Qualitative rankings, chosen by the portfolio type.
    def rank_search(column, threshold, portfolio='Growth'):
        request = InstrumentSearchAgentInput(InquiryId='q2', PortfolioType=portfolio, SearchFindings=[
            {'Type': 'Ranking', 'Ranking': column.replace('Rank', ''), 'ColumnName': column, 'Criteria': '>=', 'Threshold': threshold}])
        return tools.AthenaRepository().search(tools.compile_query(request), request)
    technical = rank_search('TechnicalRank', 4)             # growth technical stars = growth fundamental - 1
    assert [r.Instrument for r in technical] == ['AAA', 'DDD', 'EEE', 'HHH']
    assert technical[0].TechnicalRank == 4.0 and technical[0].TechnicalOutlook == RankingOutlook.VERY_GOOD
    assert rank_search('TechnicalRank', 4, portfolio='Balanced') == []   # balanced technical column is 3
    qualitative = rank_search('QualitativeRank', 5)          # news stars ignore the portfolio type
    assert [r.Instrument for r in qualitative] == ['AAA'] and qualitative[0].QualitativeOutlook == RankingOutlook.EXCEPTIONAL
    assert [r.Instrument for r in rank_search('QualitativeRank', 5, portfolio='Value')] == ['AAA']

    # Technical metrics from the performance table (one row per instrument and investor).
    con.execute('CREATE TABLE ninja_trader_portfolio_constituents_current_performance_table (levelname VARCHAR, investorid VARCHAR, '
                'beta DECIMAL(18,2), rsi DECIMAL(18,2), pctreturn DECIMAL(18,2), maxfall DECIMAL(18,2), alpha_benchmark DECIMAL(18,2), '
                'durationavgreturn DECIMAL(18,2), sharp DECIMAL(18,2), trackingerror_benchmark DECIMAL(18,2), marginalvar DECIMAL(18,2), '
                'avgvolume DECIMAL(18,2), slope DECIMAL(18,2))')
    perf = [('AAA', '57', 1.1, 60, 12.5, -5, 2.0, 0.05, 1.2, 0.04, 0.1, 1000, 0.5),
            ('AAA', '99', 1.0, 50, -40, -50, -9, -0.2, -5, 0.10, 0.3, 10, -1),    # another investor: ignored
            ('DDD', '57', 1.37, 55, -6.04, -9, -1.32, -0.03, 0.5, 0.02, 0.2, 5000, -0.1),   # QQQ-like ETF
            ('EEE', '57', 1.0, 45, -4.5, -8, 0.0, -0.02, -0.3, 0.00, 0.2, 9000, -0.2),      # tracks the benchmark
            ('FFF', '57', 0.9, 40, 3, -4, 1.0, 0.01, 0.8, 0.05, 0.1, 200, 0.1)]
    con.executemany('INSERT INTO ninja_trader_portfolio_constituents_current_performance_table VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', perf)

    def tech_search(findings, rank=1):
        request = InstrumentSearchAgentInput(InquiryId='q3', PortfolioType='Growth', SearchFindings=[
            {'Type': 'Ranking', 'Ranking': 'Fundamental', 'ColumnName': 'FundamentalRank', 'Criteria': '>=', 'Threshold': rank}, *findings])
        return tools.AthenaRepository().search(tools.compile_query(request), request)

    # Technical filters apply to ETFs too: EEE (ETF) has a negative Sharpe ratio and is left out.
    result = tech_search([metric_finding('SharpeRatio', '>', 0), metric_finding('InformationRatio', '>', -1)])
    assert [r.Instrument for r in result] == ['AAA', 'DDD', 'FFF']
    ir = {r.Instrument: r.MetricValues['Information Ratio'] for r in result}
    assert ir['AAA'] == pytest.approx(0.5) and ir['DDD'] == pytest.approx(-0.66) and ir['FFF'] == pytest.approx(0.2)
    assert result[0].MetricValues['Sharpe Ratio'] == pytest.approx(1.2)          # investor 57's row, not 99's
    # Information Ratio is empty when the tracking error is 0.
    eee = tech_search([metric_finding('Beta', '>=', 1)])
    assert {r.Instrument: r.MetricValues['Beta'] for r in eee}['EEE'] == pytest.approx(1.0)
    assert tech_search([metric_finding('InformationRatio', '<', 100)], rank=5)[-1].Instrument == 'DDD'   # EEE (TE 0) not matched
    # Fundamental and technical filters together: the ETF skips the fundamental filter only.
    mixed = tech_search([metric_finding('SharpeRatio', '>', 0), metric_finding('Revenue_YoY_Growth', '>', 0.2),
                         {'Type': 'Sector', 'SectorNames': ['Information Technology']}], rank=4)
    assert [(r.Instrument, r.InstrumentType) for r in mixed] == [('AAA', 'Stock'), ('DDD', 'ETF')]

    # An ETF that has a value for a fundamental metric is filtered like a stock.
    con.execute("INSERT INTO ninja_trader_fundamental_metrics VALUES ('DDD', NULL, NULL, ?, 0.05, 'Revenue_YoY_Growth')", [recent])
    assert [r.Instrument for r in tech_search([metric_finding('SharpeRatio', '>', 0), metric_finding('Revenue_YoY_Growth', '>', 0.2),
                                              {'Type': 'Sector', 'SectorNames': ['Information Technology']}], rank=4)] == ['AAA']
    assert ir['DDD'] == -0.66   # rounded to 4 decimals in SQL

    # Qualitative metrics: one row per instrument in bedrock_pillar_scores_tabular_iceberg (p1-p5 and the weighted
    # score). The latest asof_date is used, then the latest run (created_at) if a date was scored twice.
    con.execute('CREATE TABLE bedrock_pillar_scores_tabular_iceberg (symbol VARCHAR, asof_date DATE, p1score DOUBLE, p2score DOUBLE, '
                'p3score DOUBLE, p4score DOUBLE, p5score DOUBLE, created_at DATE, weightedscore DECIMAL(10, 4), '
                'p5outlook_6m VARCHAR, overalloutlook_6m VARCHAR)')
    d1, d2 = today - timedelta(days=20), today - timedelta(days=10)
    scores = [('AAA', d1, 2.0, 3.0, 3.0, 3.0, 4.0, d1, 3.0, 'green', 'green'),   # older date: not used
              ('AAA', d2, 4.0, 3.0, 3.0, 3.0, 2.0, d2, 3.1, 'red', 'yellow'),    # same date scored twice: the later run wins
              ('AAA', d2, 5.0, 3.0, 3.0, 3.0, 2.0, today, 3.2, 'red', 'yellow'),
              ('EEE', d2, 3.0, 3.0, 3.0, 3.0, 5.0, d2, 3.4, 'green', 'yellow'),  # an ETF with scores
              ('FFF', d2, 3.0, 3.0, 3.0, 3.0, 4.15789473684, d2, 3.5, ' Green ', 'green')]  # rounded: 4.1579; colour trimmed
    con.executemany('INSERT INTO bedrock_pillar_scores_tabular_iceberg VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', scores)
    # DDD (ETF) has no scores, so it is left out: qualitative filters apply to ETFs like technical ones.
    governance = tech_search([metric_finding('GovernanceIntegrity', '>=', 3)])
    assert [(r.Instrument, r.MetricValues['Governance & Integrity Score']) for r in governance] == [('EEE', 5.0), ('FFF', 4.1579)]
    competitive = tech_search([metric_finding('CompetitiveStrategy', '>=', 5), metric_finding('GovernanceIntegrity', '<', 3)])
    assert [(r.Instrument, r.MetricValues) for r in competitive] == [
        ('AAA', {'Competitive & Strategy Score': 5.0, 'Governance & Integrity Score': 2.0})]
    overall = tech_search([metric_finding('OverallQualitativeScore', '>', 3.3)])
    assert [(r.Instrument, r.MetricValues['Overall Qualitative Score']) for r in overall] == [('EEE', 3.4), ('FFF', 3.5)]

    # Outlook colours: = or != a colour, read from the latest row, compared in lower case.
    green = tech_search([metric_finding('GovernanceIntegrityOutlook', '=', 'green')])
    assert [(r.Instrument, r.MetricValues['Governance & Integrity Outlook']) for r in green] == [('EEE', 'green'), ('FFF', 'green')]
    not_yellow = tech_search([metric_finding('OverallQualitativeOutlook', '!=', 'yellow')])
    assert [r.Instrument for r in not_yellow] == ['FFF']            # AAA's latest is yellow; DDD has no row
    negative = tech_search([metric_finding('GovernanceIntegrityOutlook', '=', 'negative')])   # a word for red
    assert [r.Instrument for r in negative] == ['AAA']
