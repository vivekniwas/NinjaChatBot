"""Outlook colour filters (green, yellow, red) on the qualitative pillars: schema rules, reading them from the
inquiry, validation, and the search query rules."""
import pytest
from pydantic import ValidationError

import agents
import tools
from inquiry_context import apply_remaining_context, colour_filters, reconcile_inquiry_filters
from metric_catalog import METRIC_CATALOG
from schemas import (BeeAICoordinatorOutput, ErrorCode, InstrumentSearchAgentInput, MetricSearchFinding, OutlookColour,
                     RankingOutlook, RankingSearchFinding)
from test_example_questions import REF

METRICS = {m.ColumnName: m for m in METRIC_CATALOG}


def finding(column, criteria, threshold):
    m = METRICS[column]
    return MetricSearchFinding(MetricId=m.MetricId, MetricName=m.MetricName, ColumnName=m.ColumnName, Unit=m.Unit,
                               Criteria=criteria, Threshold=threshold)


def test_colour_words_and_rules():
    assert finding('GovernanceIntegrityOutlook', '=', 'Positive').Threshold == OutlookColour.GREEN
    assert finding('GovernanceIntegrityOutlook', '!=', 'neutral').Threshold == OutlookColour.YELLOW
    assert finding('GovernanceIntegrityOutlook', '=', 'NEGATIVE').Threshold == OutlookColour.RED
    with pytest.raises(ValidationError):
        finding('GovernanceIntegrityOutlook', '>', 'green')       # colours only with = or !=
    with pytest.raises(ValidationError):
        finding('GovernanceIntegrityOutlook', '=', 'blue')        # not a colour
    assert finding('SharpeRatio', '>', 1).Threshold == 1.0        # numbers unchanged


@pytest.mark.parametrize('text, expected', [
    ('IT stocks with Exceptional Fundamental outlook and Governance outlook is green', [('GovernanceIntegrityOutlook', '=', 'green')]),
    ('IT stocks with Good Fundamental outlook and a red Overall Outlook', [('OverallQualitativeOutlook', '=', 'red')]),
    ('IT stocks with Good Fundamental outlook and Regulatory and Legal Outlook not red', [('RegulatoryLegalOutlook', '!=', 'red')]),
    ('IT stocks with Good Fundamental outlook and positive Reputation Outlook', [('ReputationSentimentOutlook', '=', 'green')]),
    ('IT stocks with Good Fundamental outlook, Governance Outlook green or Governance Outlook red', []),   # two colours: left out
])
def test_colour_filters_from_the_inquiry(text, expected):
    found = colour_filters(text, REF)
    assert [(f.ColumnName, f.Criteria.value, f.Threshold.value) for f in found.values()] == expected


def test_stated_colour_replaces_the_model_and_rankings_are_unaffected():
    text = 'IT stocks with Exceptional Fundamental outlook and Reputation & Sentiment Outlook green'
    model = BeeAICoordinatorOutput(InquiryId='q', SearchFindings=[finding('ReputationSentimentOutlook', '=', 'red')])
    apply_remaining_context(text, model, REF)
    reconcile_inquiry_filters(text, model, REF)
    agents.validate_findings(model, REF)
    rankings = [(f.ColumnName, f.Threshold) for f in model.SearchFindings if isinstance(f, RankingSearchFinding)]
    colours = [(f.ColumnName, f.Threshold) for f in model.SearchFindings if isinstance(f, MetricSearchFinding)]
    # "Sentiment" inside the pillar name does not make this a Qualitative ranking.
    assert rankings == [('FundamentalOutlook', RankingOutlook.EXCEPTIONAL)]
    assert colours == [('ReputationSentimentOutlook', OutlookColour.GREEN)] and model.CanSearch


def test_colour_and_number_mismatch_is_an_error():
    model = BeeAICoordinatorOutput(InquiryId='q', SearchFindings=[
        {'Type': 'Ranking', 'Ranking': 'Fundamental', 'ColumnName': 'FundamentalOutlook', 'Criteria': '=', 'Threshold': 'Good'},
        finding('GovernanceIntegrityOutlook', '=', 3.0), finding('SharpeRatio', '=', 'green')])
    agents.validate_findings(model, REF)
    errors = [(e.Code, e.ErrorMessage) for e in model.ErrorFindings]
    assert (ErrorCode.INVALID_THRESHOLD, 'Governance & Integrity Outlook needs one of green, yellow, red.') in errors
    assert (ErrorCode.INVALID_THRESHOLD, 'Sharpe Ratio needs a number.') in errors
    assert not model.CanSearch and model.MetricFindings == []      # nothing sent to XBRL


def test_search_query_rules(monkeypatch):
    repo = tools.AthenaRepository()
    monkeypatch.setattr(tools, 'repository', lambda: repo)
    monkeypatch.setattr(tools.AthenaRepository, 'metrics', lambda self: METRIC_CATALOG)
    monkeypatch.setattr(tools.AthenaRepository, 'rankings', lambda self: REF.AvailableRankings)
    monkeypatch.setattr(tools.AthenaRepository, 'sectors', lambda self: REF.AvailableSectors)
    rank = {'Type': 'Ranking', 'Ranking': 'Fundamental', 'ColumnName': 'FundamentalRank', 'Criteria': '>=', 'Threshold': 4}

    def compile_with(metric_finding, sort=None):
        return tools.compile_query(InstrumentSearchAgentInput(InquiryId='q', SearchFindings=[rank, metric_finding], SortColumn=sort))

    query = compile_with(finding('GovernanceIntegrityOutlook', '!=', 'red'))
    assert '"GovernanceIntegrityOutlook" != ?' in query.SQLQuery and 'red' in [p.ParameterValue for p in query.Parameters]
    assert 'red' not in query.SQLQuery                                   # the colour is a parameter, not SQL text
    bad = finding('GovernanceIntegrityOutlook', '=', 'green').model_copy(update={'Threshold': 2.0})
    with pytest.raises(ValueError, match='Invalid colour'):
        compile_with(bad)
    bad = finding('SharpeRatio', '=', 1).model_copy(update={'Threshold': OutlookColour.GREEN})
    with pytest.raises(ValueError, match='Colour on a numeric metric'):
        compile_with(bad)
    with pytest.raises(ValueError, match='Unrecognized sort column'):   # colours are not sortable
        compile_with(finding('SharpeRatio', '>', 1), sort='GovernanceIntegrityOutlook')


@pytest.mark.parametrize('text', ['IT stocks with Exceptional outlook and Reputation & Sentiment Outlook green',
                                  'IT stocks with Exceptional outlook and Reputation and Sentiment Score above 3'])
def test_pillar_name_is_not_a_ranking_word(text):
    # One label with no ranking named means Fundamental, even next to the "Reputation & Sentiment" pillar.
    model = BeeAICoordinatorOutput(InquiryId='q')
    plan = apply_remaining_context(f'top 5 {text}', model, REF)
    assert [(f.ColumnName, f.Threshold) for f in model.SearchFindings if isinstance(f, RankingSearchFinding)] == [
        ('FundamentalOutlook', RankingOutlook.EXCEPTIONAL)]
    assert plan.sort_column == 'FundamentalRank'
