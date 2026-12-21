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
    assert '("InstrumentType" = \'ETF\' OR "Revenue_YoY_Growth" > ?)' in query.SQLQuery
    assert query.SQLQuery.endswith('LIMIT 100 OFFSET 0')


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
    con.execute('CREATE TABLE ninja_trader_approved_products_list (symbol VARCHAR, sector VARCHAR, industry VARCHAR, producttype VARCHAR)')
    con.execute('CREATE TABLE ninja_trader_instrument_ranking (symbol VARCHAR, fundbalancedstars INT, fundgrowthstars INT, '
                'fundvaluestars INT, fundqualitystars INT, techbalancedstars INT, techgrowthstars INT, techvaluestars INT, '
                'techqualitystars INT, newsstars INT)')
    con.execute('CREATE TABLE ninja_trader_fundamental_metrics (symbol VARCHAR, currency VARCHAR, startperiod DATE, endperiod DATE, value DOUBLE, metric VARCHAR)')
    con.execute('CREATE TABLE sec_companyfacts_iceberg (symbol VARCHAR, entityname VARCHAR)')
    products = [('AAA', 'Information Technology', 'Stock'), ('BBB', 'Technology', 'Stock'), ('CCC', 'Information Technology', 'Stock'),
                ('DDD', 'Information Technology', 'ETF'), ('EEE', 'Energy', 'ETF'), ('FFF', 'Information Technology', 'Stock'),
                ('GGG', 'Information Technology', 'Stock'), ('HHH', 'Information Technology', 'Stock'), ('III', 'Information Technology', 'Stock')]
    con.executemany('INSERT INTO ninja_trader_approved_products_list VALUES (?, ?, NULL, ?)', products)
    # columns: balanced, growth, value, quality; III is not ranked
    ranks = [('AAA', 2, 5, 3, 3), ('BBB', 3, 4, 3, 3), ('CCC', 3, 4, 3, 3), ('DDD', 3, 5, 3, 3), ('EEE', 3, 5, 3, 3),
             ('FFF', 5, 3, 5, 5), ('GGG', 5, 1, 5, 5), ('HHH', 5, 5, 5, 5)]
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
