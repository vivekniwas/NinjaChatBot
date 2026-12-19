"""Remaining inquiry context applied after the coordinator schema is filled."""
import tools
from inquiry_context import apply_remaining_context, normalize_coordinator_json
from schemas import (
    BeeAICoordinatorOutput, MetricSearchFinding, PortfolioType, RankingOutlook,
    RankingSearchFinding, RankingType, SectorDefinition, TradelyticsReferenceData,
)
from metric_catalog import METRIC_CATALOG


def reference():
    return TradelyticsReferenceData(
        AvailableSectors=[SectorDefinition(SectorId='HEALTH_CARE', SectorName='Health Care')],
        AvailableMetrics=METRIC_CATALOG,
        AvailableRankings=[],
        AvailablePortfolioTypes=[],
    )


def analysis(**kwargs):
    findings = kwargs.pop('SearchFindings', [
        {'Type': 'Ranking', 'Ranking': 'Fundamental', 'ColumnName': 'FundamentalRank', 'Criteria': '=', 'Threshold': 5},
        {'Type': 'Sector', 'SectorNames': ['Health Care']},
        {'Type': 'Metric', 'MetricId': 'FreeCashFlow', 'MetricName': 'Free Cash Flow', 'ColumnName': 'FreeCashFlow',
         'Unit': 'Currency', 'Criteria': '>', 'Threshold': 0},
    ])
    return BeeAICoordinatorOutput(InquiryId='q1', SearchFindings=findings, **kwargs)


def test_equals_criteria_from_the_model_is_accepted():
    raw = normalize_coordinator_json('{"InquiryId":"q1","PortfolioType":"growth","SearchFindings":[{"Type":"Ranking","Ranking":"Fundamental","ColumnName":"FundamentalOutlook","Criteria":"EQUALS","Threshold":"Exceptional"}]}')
    parsed = BeeAICoordinatorOutput.model_validate_json(raw)
    assert parsed.PortfolioType == PortfolioType.GROWTH
    assert parsed.SearchFindings[0].Criteria == '='


def test_growth_portfolio_phrase_selects_growth_rating():
    parsed = analysis(PortfolioType='Balanced')
    apply_remaining_context(
        'For a Growth portfolio type find Health Care instruments with Exceptional Fundamental rank and Free Cash Flow greater than 0.',
        parsed, reference())
    assert parsed.PortfolioType == PortfolioType.GROWTH
    outlook = next(f for f in parsed.SearchFindings if isinstance(f, RankingSearchFinding))
    assert outlook.ColumnName == 'FundamentalOutlook'
    assert outlook.Threshold == RankingOutlook.EXCEPTIONAL


def test_revenue_growth_does_not_select_growth_portfolio():
    parsed = analysis(PortfolioType='Balanced', SearchFindings=[
        {'Type': 'Ranking', 'Ranking': 'Fundamental', 'ColumnName': 'FundamentalOutlook', 'Criteria': '=', 'Threshold': 'Exceptional'},
        {'Type': 'Metric', 'MetricId': 'Revenue_YoY_Growth', 'MetricName': 'Revenue YoY Growth', 'ColumnName': 'Revenue_YoY_Growth',
         'Unit': 'Fraction', 'Criteria': '>', 'Threshold': 20},
    ])
    apply_remaining_context('Find Information Technology stocks with Exceptional Fundamental outlook and Revenue YoY Growth above 20%.', parsed, reference())
    assert parsed.PortfolioType == PortfolioType.BALANCED
    metric = next(f for f in parsed.SearchFindings if isinstance(f, MetricSearchFinding))
    assert metric.Threshold == 0.20


def test_top_n_by_free_cash_flow_sets_limit_and_sort():
    parsed = analysis()
    plan = apply_remaining_context(
        'Find the top 11 Health Care stocks by Freecashflow with Exceptional Fundamental outlook.',
        parsed, reference())
    assert plan.limit == 11
    assert plan.sort_column == 'FreeCashFlow'
    assert plan.sort_descending is True


def test_compiled_query_orders_by_requested_metric(monkeypatch):
    monkeypatch.setattr(tools.AthenaRepository, 'sectors', lambda self: reference().AvailableSectors)
    monkeypatch.setattr(tools.AthenaRepository, 'rankings', lambda self: [
        tools.RankingDefinition(Ranking=RankingType.FUNDAMENTAL, ColumnName='FundamentalRank', MinimumRank=1, MaximumRank=5, HigherRankIsBetter=True),
        tools.RankingDefinition(Ranking=RankingType.FUNDAMENTAL, ColumnName='FundamentalOutlook', SupportedOutlooks=list(RankingOutlook)),
    ])
    monkeypatch.setattr(tools.AthenaRepository, 'metrics', lambda self: METRIC_CATALOG)
    monkeypatch.setattr(tools, 'repository', lambda: tools.AthenaRepository())
    request = tools.InstrumentSearchAgentInput(
        InquiryId='q1',
        SearchFindings=analysis().SearchFindings,
        PortfolioType='Growth',
        Limit=11,
        SortColumn='FreeCashFlow',
    )
    sql = tools.compile_query(request).SQLQuery
    assert 'ORDER BY "FreeCashFlow" DESC NULLS LAST, "Instrument"' in sql
    assert sql.endswith('LIMIT 11 OFFSET 0')
