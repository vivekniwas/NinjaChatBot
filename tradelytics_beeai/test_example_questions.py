"""The supervisor's example questions (21 Dec 2026), through the steps that run after the model answers.

The model is replaced by an empty answer (worst case: it extracted nothing), so these tests show what the code
itself guarantees. Also: a technical metric that is not in the catalog is reported as an error and never sent
to the XBRL resolver (so nothing is saved to the dictionary).
"""
import asyncio

import pytest

import agents
import tools
from inquiry_context import apply_remaining_context, reconcile_inquiry_filters, screen_out_of_scope_metrics
from metric_catalog import METRIC_CATALOG
from schemas import (BeeAICoordinatorOutput, ErrorCode, MetricSearchFinding, RankingDefinition, RankingOutlook,
                     RankingSearchFinding, RankingType, ResponseStatus, SectorDefinition, SectorSearchFinding,
                     TradelyticsReferenceData, UserInquiry)

SECTORS = ['Energy', 'Financials', 'Health Care', 'Information Technology']
REF = TradelyticsReferenceData(
    AvailableSectors=[SectorDefinition(SectorId=tools.sector_id(s), SectorName=s) for s in SECTORS],
    AvailableMetrics=METRIC_CATALOG,
    AvailableRankings=[d for r in RankingType for d in (
        RankingDefinition(Ranking=r, ColumnName=f'{r.value}Rank', MinimumRank=1, MaximumRank=5, HigherRankIsBetter=True),
        RankingDefinition(Ranking=r, ColumnName=f'{r.value}Outlook', SupportedOutlooks=list(RankingOutlook)))],
    AvailablePortfolioTypes=[])


def run_steps(text, analysis=None):
    """The coordinator's steps after the model: context, reconcile, validate, out-of-scope check."""
    analysis = analysis or BeeAICoordinatorOutput(InquiryId='q')
    plan = apply_remaining_context(text, analysis, REF)
    reconcile_inquiry_filters(text, analysis, REF)
    agents.validate_findings(analysis, REF)
    screen_out_of_scope_metrics(analysis, REF)
    found = []
    for f in analysis.SearchFindings:
        if isinstance(f, RankingSearchFinding):
            found.append((f.ColumnName, f.Criteria.value, f.Threshold.value if isinstance(f.Threshold, RankingOutlook) else f.Threshold))
        elif isinstance(f, SectorSearchFinding):
            found.append(('Sector', tuple(f.SectorNames)))
        elif isinstance(f, MetricSearchFinding):
            found.append((f.ColumnName, f.Criteria.value, pytest.approx(f.Threshold)))
    return analysis, plan, found


def test_q1_one_label_for_two_rankings_and_percent_units():
    a, _, found = run_steps('Find Information Technology stocks with Exceptional Technical and Fundamental outlook ,  '
                            'Revenue YoY Growth above 20% and Alpha greater than 1%')
    assert found == [('FundamentalOutlook', '=', 'Exceptional'), ('TechnicalOutlook', '=', 'Exceptional'),
                     ('Sector', ('Information Technology',)), ('Revenue_YoY_Growth', '>', 0.2),
                     ('JensensAlpha', '>', 1.0)]       # Jensen's Alpha is stored in percent: 1% is 1
    assert a.CanSearch


def test_q2_a_label_per_ranking_and_growth_portfolio():
    a, _, found = run_steps('For a Growth portfolio type, find Health Care instruments with Exceptional Fundamental and Very Good  '
                            'Technical outlook , Free Cash Flow greater than 0, Free Cash Flow YoY Growth above 20% and Sharpe greater than 1')
    assert found == [('FundamentalOutlook', '=', 'Exceptional'), ('TechnicalOutlook', '=', 'Very Good'),
                     ('Sector', ('Health Care',)), ('FreeCashFlow', '>', 0.0), ('Freecashflow_YoY_Growth', '>', 0.2),
                     ('SharpeRatio', '>', 1.0)]
    assert a.PortfolioType.value == 'Growth' and a.CanSearch


def test_q3_misspelled_fundamental_and_excellent():
    a, _, found = run_steps('Find Financials stocks with Good Fundemantal outlook, Excellent Technical outlook for a Quality portfolio , '
                            'Book Value YoY Growth above 10% and Tracking Error less than 5%')
    assert found == [('FundamentalOutlook', '=', 'Good'), ('TechnicalOutlook', '=', 'Exceptional'),
                     ('Sector', ('Financials',)), ('BookValue_YoY_Growth', '>', 0.1), ('TrackingError', '<', 0.05)]
    assert a.PortfolioType.value == 'Quality' and a.CanSearch


def test_q4_top_10_by_free_cash_flow():
    a, plan, found = run_steps('Find the top 10 Information Technology stocks by Free Cash Flow with Exceptional Fundamental and Technical outlook.')
    assert found == [('FundamentalOutlook', '=', 'Exceptional'), ('TechnicalOutlook', '=', 'Exceptional'),
                     ('Sector', ('Information Technology',))]
    assert (plan.limit, plan.sort_column, plan.sort_descending) == (10, 'FreeCashFlow', True) and a.CanSearch


def test_q5_technical_star_rating():
    a, _, found = run_steps('Find Energy stocks with a Technical star rating of 4 or higher.')
    assert found == [('TechnicalRank', '>=', 4.0), ('Sector', ('Energy',))] and a.CanSearch


def test_stated_rankings_replace_the_model_and_keep_others():
    model = BeeAICoordinatorOutput(InquiryId='q', SearchFindings=[
        {'Type': 'Ranking', 'Ranking': 'Technical', 'ColumnName': 'TechnicalOutlook', 'Criteria': '=', 'Threshold': 'Good'},
        {'Type': 'Ranking', 'Ranking': 'Qualitative', 'ColumnName': 'QualitativeRank', 'Criteria': '>=', 'Threshold': 3}])
    _, _, found = run_steps('Energy stocks with Fundamental rank of 5 and Technical outlook of Very Good', model)
    assert found == [('FundamentalRank', '=', 5.0), ('TechnicalOutlook', '=', 'Very Good'),
                     ('QualitativeRank', '>=', 3.0), ('Sector', ('Energy',))]


@pytest.mark.parametrize('text, name', [
    ('Information Technology stocks with Exceptional Technical outlook and MACD above 0', 'MACD'),
    ('Energy stocks with Good outlook and 50-day moving average above 10', '50-day moving average'),
    ('Energy stocks with Good outlook and Sortino Ratio above 1', 'Sortino Ratio'),
])
def test_out_of_scope_technical_metric_is_an_error(text, name):
    a, _, _ = run_steps(text)
    assert a.MetricFindings == []                       # not sent to the XBRL resolver
    error = next(e for e in a.ErrorFindings if e.Code == ErrorCode.OUT_OF_SCOPE_METRIC)
    assert error.RequestedValue == name and 'Sharpe Ratio' in error.ErrorMessage and not a.CanSearch


def test_fundamental_unknown_metric_still_goes_to_xbrl():
    a, _, _ = run_steps('Health Care stocks with Very Good outlook and Interest Coverage above 2 and Sortino Ratio above 1')
    assert [m.MetricName for m in a.MetricFindings] == ['Interest Coverage']
    assert [e.RequestedValue for e in a.ErrorFindings if e.Code == ErrorCode.OUT_OF_SCOPE_METRIC] == ['Sortino Ratio']


def test_coordinator_shows_the_error_and_saves_nothing(monkeypatch):
    calls = []

    async def fake_catalog():
        return REF

    async def fake_reason(self, payload, output):   # the model sends MACD for XBRL resolution
        return BeeAICoordinatorOutput(InquiryId=payload['UserInquiry']['InquiryId'], MetricFindings=[
            {'MetricName': 'MACD', 'Criteria': '>', 'Threshold': 0}], SearchFindings=[
            {'Type': 'Ranking', 'Ranking': 'Technical', 'ColumnName': 'TechnicalOutlook', 'Criteria': '=', 'Threshold': 'Exceptional'}])

    async def must_not_run(self, request):
        calls.append(type(self).__name__)
        raise AssertionError('must not be called')
    monkeypatch.setattr(agents, 'catalog', fake_catalog)
    monkeypatch.setattr(agents.BeeAICoordinator, 'reason', fake_reason)
    monkeypatch.setattr(agents.XBRLResolverAgent, 'run', must_not_run)
    monkeypatch.setattr(agents.InstrumentSearchAgent, 'run', must_not_run)
    response = asyncio.run(agents.BeeAICoordinator(llm=object()).run(
        UserInquiry(SessionId='s', InquiryText='Energy stocks with Exceptional Technical outlook and MACD above 0')))
    assert calls == [] and response.Status == ResponseStatus.VALIDATION_ERROR
    assert 'MACD is a technical metric that is not available' in response.ResponseMessage
    assert response.NewlySavedMetrics == []


@pytest.mark.parametrize('text, expected', [
    ('Energy stocks with Technical rank >= 4', ('TechnicalRank', '>=', 4.0)),
    ('Energy stocks with a star rating above 3', ('FundamentalRank', '>', 3.0)),
    ('Energy stocks rated 4 stars or more', ('FundamentalRank', '>=', 4.0)),
    ('Energy stocks with 5 stars', ('FundamentalRank', '=', 5.0)),
    ('Energy stocks with 4+ Technical stars', ('TechnicalRank', '>=', 4.0)),
    ('Energy stocks with Technical rating below 3', ('TechnicalRank', '<', 3.0)),
])
def test_star_ratings(text, expected):
    a, _, found = run_steps(text)
    assert found == [expected, ('Sector', ('Energy',))] and a.CanSearch


def test_rank_words_are_not_sent_to_xbrl_as_a_metric():
    # Before: 'Fundamental rank' became an unknown metric and went to the XBRL resolver.
    a, _, found = run_steps('Energy stocks with Fundamental rank at least 4 and Revenue above 100')
    assert a.MetricFindings == [] and found[0] == ('FundamentalRank', '>=', 4.0) and ('Revenue', '>', 100.0) in found


def test_lone_label_is_fundamental_next_to_other_rankings():
    _, _, found = run_steps('Energy stocks with Good outlook and Debt below 5000000 and 3 stars technical rating')
    assert found[:2] == [('FundamentalOutlook', '=', 'Good'), ('TechnicalRank', '=', 3.0)]
