"""Reading Fundamental, Technical and Qualitative rankings from the inquiry text, and the prompt rules."""
import agents
from inquiry_context import apply_remaining_context, named_ranking
from metric_catalog import METRIC_CATALOG
from schemas import (BeeAICoordinatorOutput, MetricCategory, RankingOutlook, RankingSearchFinding, RankingType,
                     SectorDefinition, TradelyticsReferenceData)


def reference():
    return TradelyticsReferenceData(
        AvailableSectors=[SectorDefinition(SectorId='HEALTH_CARE', SectorName='Health Care')],
        AvailableMetrics=METRIC_CATALOG, AvailableRankings=[], AvailablePortfolioTypes=[])


def analysis(findings):
    return BeeAICoordinatorOutput(InquiryId='q1', SearchFindings=findings)


def outlook_findings(result):
    return [(f.Ranking, f.ColumnName, f.Threshold) for f in result.SearchFindings if isinstance(f, RankingSearchFinding)]


def test_named_ranking():
    assert named_ranking('stocks with Exceptional technical outlook') == RankingType.TECHNICAL
    assert named_ranking('good news sentiment') == RankingType.QUALITATIVE
    assert named_ranking('strong fundamentals') == RankingType.FUNDAMENTAL
    assert named_ranking('fundamental and technical ratings') is None
    assert named_ranking('Health Care stocks') is None


def test_outlook_goes_to_the_named_ranking():
    parsed = analysis([{'Type': 'Ranking', 'Ranking': 'Fundamental', 'ColumnName': 'FundamentalRank', 'Criteria': '>=', 'Threshold': 3}])
    apply_remaining_context('Health Care stocks with Exceptional Technical outlook', parsed, reference())
    assert outlook_findings(parsed) == [
        (RankingType.TECHNICAL, 'TechnicalOutlook', RankingOutlook.EXCEPTIONAL),
        (RankingType.FUNDAMENTAL, 'FundamentalRank', 3.0)]      # the Fundamental filter is kept


def test_outlook_without_a_ranking_stays_fundamental():
    parsed = analysis([])
    apply_remaining_context('Health Care stocks with a Very Good outlook', parsed, reference())
    assert outlook_findings(parsed) == [(RankingType.FUNDAMENTAL, 'FundamentalOutlook', RankingOutlook.VERY_GOOD)]


def test_one_label_before_two_rankings_applies_to_both():
    findings = [{'Type': 'Ranking', 'Ranking': 'Technical', 'ColumnName': 'TechnicalOutlook', 'Criteria': '=', 'Threshold': 'Good'}]
    parsed = analysis(findings)
    apply_remaining_context('Exceptional fundamental and technical outlook', parsed, reference())
    assert outlook_findings(parsed) == [(RankingType.FUNDAMENTAL, 'FundamentalOutlook', RankingOutlook.EXCEPTIONAL),
                                        (RankingType.TECHNICAL, 'TechnicalOutlook', RankingOutlook.EXCEPTIONAL)]


def test_two_labels_for_one_ranking_are_left_to_the_model():
    findings = [{'Type': 'Ranking', 'Ranking': 'Technical', 'ColumnName': 'TechnicalOutlook', 'Criteria': '=', 'Threshold': 'Good'}]
    parsed = analysis(findings)
    apply_remaining_context('Exceptional technical outlook or Good technical outlook', parsed, reference())
    assert outlook_findings(parsed) == [(RankingType.TECHNICAL, 'TechnicalOutlook', RankingOutlook.GOOD)]


def test_top_n_sorts_by_the_named_ranking():
    plan = apply_remaining_context('top 5 stocks by news sentiment rating', analysis([]), reference())
    assert (plan.limit, plan.sort_column) == (5, 'QualitativeRank')
    plan = apply_remaining_context('top 5 Health Care stocks', analysis([]), reference())
    assert plan.sort_column == 'FundamentalRank'


def test_metric_categories():
    counts = {c: sum(m.Category == c for m in METRIC_CATALOG) for c in MetricCategory}
    assert counts == {MetricCategory.FUNDAMENTAL: 49, MetricCategory.TECHNICAL: 12, MetricCategory.QUALITATIVE: 12}


def test_prompt_explains_three_rankings_and_metric_categories():
    assert 'Fundamental, Technical and Qualitative' in agents.COORDINATOR_PROMPT
    assert 'Category' in agents.COORDINATOR_PROMPT
    assert 'Technical/Qualitative/Fundamental' not in agents.COORDINATOR_PROMPT
