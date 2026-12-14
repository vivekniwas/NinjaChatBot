import json
from types import SimpleNamespace

import pytest

import tools
from schemas import XBRLPeriodType, XBRLTagCoverageInput, XBRLTagSearchInput, FinancialStatementType


def fake_tags_query(stats, namespaces, notes):
    def run(sql, params=(), **kwargs):
        if 'GROUP BY componentname, period_class, currency' in sql:
            return stats
        if 'DISTINCT namespace, tag' in sql:
            return namespaces
        if 'notes' in sql:
            return notes
        raise AssertionError(f'unexpected SQL: {sql}')
    return run


STATS = [
    {'componentname': 'netincomeloss', 'period_class': 'forduration', 'currency': 'usd', 'n': 50},
    {'componentname': 'netincomeloss', 'period_class': 'cumulative', 'currency': 'usd', 'n': 30},
    {'componentname': 'netincomeloss', 'period_class': 'forduration', 'currency': 'eur', 'n': 5},
    {'componentname': 'cash', 'period_class': 'point_in_time', 'currency': 'usd', 'n': 40},
    {'componentname': 'cash', 'period_class': '', 'currency': 'cad', 'n': 2},
    {'componentname': 'oddtag', 'period_class': None, 'currency': None, 'n': 3},
]
NAMESPACES = [
    {'namespace': 'us-gaap', 'tag': 'netincomeloss'},
    {'namespace': 'ifrs-full', 'tag': 'cash'},
    {'namespace': 'us-gaap', 'tag': 'cash'},
    {'namespace': 'us-gaap', 'tag': 'oddtag'},
]
NOTES = [
    {'componentname': 'Cash', 'notes': 'Standalone cash only'},
    {'componentname': 'cash', 'notes': 'Standalone cash only'},
    {'componentname': 'NetIncomeLoss', 'notes': ' Net income or loss '},
]


@pytest.fixture
def real_tags(monkeypatch):
    monkeypatch.setattr(tools, 'run_query', fake_tags_query(STATS, NAMESPACES, NOTES))
    monkeypatch.setattr(tools, 'repository', lambda: tools.AthenaRepository())
    return tools.AthenaRepository().tags()


def test_split_tag():
    assert tools.split_tag('us-gaap:NetIncomeLoss') == ('us-gaap', 'netincomeloss')
    assert tools.split_tag(' NetIncomeLoss ') == (None, 'netincomeloss')
    with pytest.raises(ValueError):
        tools.split_tag('us-gaap:')


def test_tags_shape_and_choices(real_tags):
    by_key = {(t['Taxonomy'], t['TagName']): t for t in real_tags}
    assert len(real_tags) == 4  # 'cash' appears under two taxonomies
    ni = by_key[('us-gaap', 'netincomeloss')]
    assert ni['PeriodType'] == 'Duration' and ni['AllowedPeriodTypes'] == ['Duration']
    assert ni['ExpectedUnit'] == 'usd' and ni['AllowedUnits'] == ['usd', 'eur']
    assert ni['TagDescription'] == 'Net income or loss'
    assert ni['FinancialStatement'] is None
    cash = by_key[('ifrs-full', 'cash')]
    assert cash['PeriodType'] == 'Instant' and cash['AllowedUnits'] == ['usd', 'cad']
    assert cash['TagDescription'] == 'Standalone cash only'  # duplicate notes merged
    odd = by_key[('us-gaap', 'oddtag')]
    assert odd['PeriodType'] is None and odd['ExpectedUnit'] is None and odd['TagDescription'] == ''
    json.dumps(real_tags)  # must be JSON-safe


def test_search_finds_tags_by_name(real_tags):
    out = json.loads(tools.SearchXBRLTags(XBRLTagSearchInput(FinancialConcept='Net income of the company')))
    assert [t['TagName'] for t in out] == ['netincomeloss']
    # Statement type does not hide real tags, which have no statement type.
    out = json.loads(tools.SearchXBRLTags(XBRLTagSearchInput(FinancialConcept='cash', StatementType=FinancialStatementType.BALANCE_SHEET)))
    assert [t['TagName'] for t in out] == ['cash']
    out = json.loads(tools.SearchXBRLTags(XBRLTagSearchInput(FinancialConcept='cash', Taxonomy='IFRS-FULL')))
    assert [t['Taxonomy'] for t in out] == ['ifrs-full']


def test_tag_definition_ignores_case(real_tags):
    assert json.loads(tools.GetXBRLTagDefinition('US-GAAP', 'NetIncomeLoss'))['TagName'] == 'netincomeloss'
    assert json.loads(tools.GetXBRLTagDefinition('us-gaap', 'Missing')) is None


def finding(tag_name, period, unit, formula='x'):
    tag = SimpleNamespace(Taxonomy='us-gaap', TagName=tag_name, PeriodType=period, ExpectedUnit=unit,
                          QualifiedTagName=f'us-gaap:{tag_name}')
    comp = SimpleNamespace(VariableName='x', AlternativeTags=[tag],
                           TimePeriodRequirement=SimpleNamespace(PeriodType=period, AsOfFilingDateOnly=True))
    return SimpleNamespace(MetricName='Test', CalculationComponents=[comp],
                           CalculationLogic=SimpleNamespace(Formula=formula))


def test_validate_metric_with_real_tags(real_tags):
    assert tools.validate_metric(finding('NetIncomeLoss', XBRLPeriodType.DURATION, 'USD')).IsValid
    assert tools.validate_metric(finding('NetIncomeLoss', XBRLPeriodType.DURATION, 'EUR')).IsValid
    bad_unit = tools.validate_metric(finding('NetIncomeLoss', XBRLPeriodType.DURATION, 'shares'))
    assert bad_unit.Errors == ['Period type or unit mismatch: us-gaap:NetIncomeLoss']
    assert not tools.validate_metric(finding('NetIncomeLoss', XBRLPeriodType.INSTANT, 'USD')).IsValid
    assert not tools.validate_metric(finding('OddTag', XBRLPeriodType.DURATION, 'USD')).IsValid
    assert tools.validate_metric(finding('Nope', XBRLPeriodType.DURATION, 'USD')).Errors == ['Unknown tag us-gaap:Nope']


def test_validate_metric_still_works_with_demo_tags(monkeypatch):
    monkeypatch.setattr(tools, 'repository', lambda: SimpleNamespace(tags=lambda: [dict(
        Taxonomy='us-gaap', TagName='NetIncomeLoss', TagDescription='Net income or loss',
        FinancialStatement='IncomeStatement', PeriodType='Duration', ExpectedUnit='USD')]))
    assert tools.validate_metric(finding('NetIncomeLoss', XBRLPeriodType.DURATION, 'USD')).IsValid
    assert not tools.validate_metric(finding('NetIncomeLoss', XBRLPeriodType.DURATION, 'EUR')).IsValid


def test_coverage(monkeypatch):
    calls = []

    def run(sql, params=(), **kwargs):
        calls.append((sql, list(params)))
        if 'COUNT(DISTINCT symbol) AS n' in sql:
            return [{'n': 6433}]
        return [{'componentname': 'netincomeloss', 'instruments': 4000, 'quarters': 8}]
    monkeypatch.setattr(tools, 'run_query', run)
    request = XBRLTagCoverageInput(QualifiedTagNames=['us-gaap:NetIncomeLoss', 'us-gaap:Missing'], NumberOfQuarters=8)
    result = tools.AthenaRepository().coverage(request)
    assert [(r.QualifiedTagName, r.InstrumentsWithTag, r.TotalEligibleInstruments, r.QuartersAvailable) for r in result] == [
        ('us-gaap:NetIncomeLoss', 4000, 6433, 8), ('us-gaap:Missing', 0, 6433, 0)]
    sql, params = calls[0]
    assert params == ['Stock', 'netincomeloss', 'missing']
    assert sql.count('?') == 3 and "date_add('month', -21, current_date)" in sql
    assert "TRY_CAST(c.endperiod AS date) <= TRY_CAST(c.filedate AS date)" in sql


def test_facts(monkeypatch):
    calls = []

    def run(sql, params=(), **kwargs):
        calls.append((sql, list(params)))
        return [{'symbol': 'NVDA', 'componentname': 'netincomeloss', 'componentvalue': float('nan'),
                 'quarterlyvalue': 1.5, 'fiscal_year': '2026', 'fiscal_quarter': 3}]
    monkeypatch.setattr(tools, 'run_query', run)
    out = tools.AthenaRepository().facts(['us-gaap:NetIncomeLoss', 'us-gaap:netincomeloss'], [' nvda ', 'NVDA'], 4)
    assert out['Facts'][0]['componentvalue'] is None and out['Facts'][0]['quarterlyvalue'] == 1.5
    sql, params = calls[0]
    assert params == ['netincomeloss', 'NVDA']
    assert sql.count('?') == 2 and 'quarter_rank <= 4' in sql
    assert 'TRY_CAST(endperiod AS date) <= TRY_CAST(filedate AS date)' in sql and 'fiscal_year DESC' not in sql
    json.dumps(out)
    assert tools.AthenaRepository().facts([], ['NVDA'], 4)['Facts'] == []


def test_search_ranks_phrase_match_first(monkeypatch):
    rows = [dict(Taxonomy='us-gaap', TagName=n, TagDescription=d, FinancialStatement=None,
                 PeriodType='Duration', ExpectedUnit='usd') for n, d in [
        ('receivablesnetcurrent', 'Net receivables after allowance'),
        ('incometaxespaidnet', ''),
        ('netincomeloss', 'Primary GAAP NI'),
        ('revenues', 'Total revenue')]]
    monkeypatch.setattr(tools, 'repository', lambda: SimpleNamespace(tags=lambda: rows))
    out = json.loads(tools.SearchXBRLTags(XBRLTagSearchInput(FinancialConcept='net income')))
    assert [t['TagName'] for t in out] == ['netincomeloss', 'incometaxespaidnet', 'receivablesnetcurrent']
    assert json.loads(tools.SearchXBRLTags(XBRLTagSearchInput(FinancialConcept='the of and'))) == []
