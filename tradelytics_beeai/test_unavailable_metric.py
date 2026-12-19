"""Screen message for a metric that is not searchable yet."""
from agents import unavailable_metric_message
from test_athena_save import finding
from schemas import MetricFinding, MetricSaveResult


def test_unavailable_metric_message_lists_tags_and_logic():
    metric = MetricFinding(MetricName='Interest Coverage', Criteria='>', Threshold=2)
    resolved = finding()
    receipt = MetricSaveResult(XBRLFindingId=resolved.XBRLFindingId, MetricName='Interest Coverage', SavedSuccessfully=True, StoredMetricId='INTERESTCOVERAGE')
    message = unavailable_metric_message([metric], [resolved], [receipt])
    assert 'Interest Coverage is not available for searching.' in message
    assert 'It will be calculated soon using these XBRL tags:' in message
    assert 'us-gaap:OperatingIncomeLoss' in message
    assert 'us-gaap:InterestExpense' in message
    assert 'Formula: ebit / interest' in message
    assert 'Logic: Ratio' in message
    assert 'saved and will stay pending' in message
