"""Remaining inquiry context applied after the coordinator schema is filled."""
import tools
from inquiry_context import apply_remaining_context, normalize_coordinator_json, normalize_xbrl_json, reconcile_inquiry_filters
from schemas import MetricFinding, SectorSearchFinding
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


def test_portfolio_type_finding_is_moved_off_search_findings():
    raw = normalize_coordinator_json('{"InquiryId":"q1","SearchFindings":[{"Type":"Ranking","Ranking":"Fundamental","ColumnName":"FundamentalOutlook","Criteria":"=","Threshold":"Exceptional"},{"Type":"PortfolioType","PortfolioType":"Growth"}]}')
    parsed = BeeAICoordinatorOutput.model_validate_json(raw)
    assert parsed.PortfolioType == PortfolioType.GROWTH
    assert [finding.Type for finding in parsed.SearchFindings] == ['Ranking']


def test_xbrl_output_gets_missing_tag_selection_logic():
    raw = normalize_xbrl_json('{"InquiryId":"q1","ResponseMessage":"ok","XBRLFindings":[{"SourceMetricFindingId":"m1","MetricName":"Net Margin","MetricDescription":"margin","ResolutionConfidence":0.7,"CalculationComponents":[{"ComponentName":"Revenue","VariableName":"revenue","AlternativeTags":[{"TagName":"Revenues","HeuristicPriority":1,"FinancialStatement":"IncomeStatement","PeriodType":"Duration"}],"TimePeriodRequirement":{"Period":"TTM","NumberOfQuarters":4,"PeriodType":"Duration","Aggregation":"Sum"}}],"CalculationLogic":{"Formula":"revenue","RequiredQuarters":4,"OutputUnit":"Currency"}}]}')
    payload = __import__('json').loads(raw)
    component = payload['XBRLFindings'][0]['CalculationComponents'][0]
    assert component['TagSelectionLogic']
    assert component['AlternativeTags'][0]['SelectionLogic']
    assert component['TimePeriodRequirement']['PeriodSelectionLogic']
    assert payload['XBRLFindings'][0]['CalculationLogic']['CalculationSteps']


def test_xbrl_string_tags_become_objects():
    raw = normalize_xbrl_json('{"InquiryId":"q1","ResponseMessage":"ok","XBRLFindings":[{"SourceMetricFindingId":"m1","MetricName":"Net Margin","CalculationComponents":[{"ComponentName":"Net income","VariableName":"net_income","AlternativeTags":["us-gaap:netincomeloss"]},{"ComponentName":"Revenue","VariableName":"revenue","AlternativeTags":["us-gaap:revenue"]}],"CalculationLogic":{"Formula":"net_income / revenue","OutputUnit":"Fraction"}}]}')
    from schemas import XBRLResolverAgentOutput
    parsed = XBRLResolverAgentOutput.model_validate_json(raw)
    tags = [tag.QualifiedTagName for component in parsed.XBRLFindings[0].CalculationComponents for tag in component.AlternativeTags]
    assert tags == ['us-gaap:netincomeloss', 'us-gaap:revenue']
    assert parsed.XBRLFindings[0].CalculationLogic.Formula == 'net_income / revenue'


def test_reconcile_keeps_every_metric_and_the_sector():
    parsed = analysis(SearchFindings=[
        {'Type': 'Ranking', 'Ranking': 'Fundamental', 'ColumnName': 'FundamentalOutlook', 'Criteria': '=', 'Threshold': 'Exceptional'},
    ])
    reconcile_inquiry_filters(
        'Find Top 10, Health Care stocks with Exceptional Fundamental outlook and Net Margin greater than 15% and Free Cash Flow Growth Rate greater than 15%',
        parsed, reference())
    sector = next(f for f in parsed.SearchFindings if isinstance(f, SectorSearchFinding))
    metrics = [f for f in parsed.SearchFindings if isinstance(f, MetricSearchFinding)]
    assert sector.SectorNames == ['Health Care']
    assert [(f.MetricName, f.Threshold) for f in metrics] == [('Free Cash Flow YoY Growth', 0.15)]
    assert [f.MetricName for f in parsed.MetricFindings] == ['Net Margin']
    assert parsed.MetricFindings[0].Threshold == 0.15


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
