"""Tests for save() (new metrics into the dictionary) and run_insert(). No AWS calls are made.

The DuckDB test saves a metric into an in-memory dictionary table and reads it back
as a Pending metric. It is skipped if duckdb or sqlglot is not installed.
"""
import json

import pytest

import athena_client
import tools
from metric_catalog import METRIC_CATALOG
from schemas import MetricAvailability, SaveXBRLFindingsInput, XBRLFinding


def finding(name="Interest Coverage", finding_id='f-1'):
    def tag(tag_name, priority, description):
        return {'Taxonomy': 'us-gaap', 'TagName': tag_name, 'TagDescription': description, 'HeuristicPriority': priority,
                'FinancialStatement': 'IncomeStatement', 'PeriodType': 'Duration', 'ExpectedUnit': 'USD',
                'SelectionLogic': 'Prefer the first available tag.'}

    def component(name, variable, tags):
        return {'ComponentName': name, 'VariableName': variable, 'Description': name, 'AlternativeTags': tags,
                'TimePeriodRequirement': {'Period': 'TTM', 'NumberOfQuarters': 4, 'PeriodType': 'Duration',
                                          'Aggregation': 'Sum', 'PeriodSelectionLogic': 'Latest four quarters.'},
                'TagSelectionLogic': 'Lowest priority number first.'}
    return XBRLFinding.model_validate({
        'XBRLFindingId': finding_id, 'SourceMetricFindingId': 's-1', 'MetricName': name,
        'MetricDescription': "How many times operating profit covers interest (company's own figures).",
        'MetricAliases': ['ICR'],
        'CalculationComponents': [
            component('Operating income', 'ebit', [tag('OperatingIncomeLoss', 1, "Operating income or loss"),
                                                   tag('IncomeLossFromContinuingOperations', 2, "Owner's income, fallback")]),
            component('Interest expense', 'interest', [tag('InterestExpense', 1, 'Interest expense')])],
        'CalculationLogic': {'Formula': 'ebit / interest', 'CalculationDescription': 'Ratio', 'CalculationSteps': ['Divide'],
                             'RequiredQuarters': 4, 'OutputUnit': 'Ratio'},
        'ResolutionConfidence': 0.8})


def test_dictionary_rows():
    rows = tools.dictionary_rows(finding())
    assert [r[:5] for r in rows] == [
        ('operatingincomeloss', 'INTERESTCOVERAGE__EBIT', 1, 'primary', 'N'),
        ('incomelossfromcontinuingoperations', 'INTERESTCOVERAGE__EBIT', 2, 'secondary', 'N'),
        ('interestexpense', 'INTERESTCOVERAGE__INTEREST', 1, 'primary', 'N')]
    definition = tools.pending_metric(rows[0][5])
    assert definition == {'MetricName': 'Interest Coverage', 'Formula': 'ebit / interest', 'Unit': 'Ratio', 'Aliases': ['ICR'],
                          'FindingId': 'f-1', 'Description': "How many times operating profit covers interest (company's own figures)."}
    assert rows[0][5].startswith('Operating income or loss Selection: Prefer the first available tag. Component: Operating income (TTM).')


def test_run_insert_is_off_by_default(monkeypatch):
    monkeypatch.delenv('ATHENA_ALLOW_WRITES', raising=False)
    with pytest.raises(PermissionError):
        athena_client.run_insert('INSERT INTO t (a) VALUES (1)', 't')


def test_run_insert_only_allows_the_named_table(monkeypatch):
    monkeypatch.setenv('ATHENA_ALLOW_WRITES', '1')
    for sql in ['DELETE FROM t', 'INSERT INTO other (a) VALUES (1)', 'SELECT 1']:
        with pytest.raises(ValueError):
            athena_client.run_insert(sql, 't')


def test_run_insert_runs_and_waits(monkeypatch):
    calls = []

    class Client:
        def start_query_execution(self, **kw):
            calls.append(kw)
            return {'QueryExecutionId': 'q'}

        def get_query_execution(self, QueryExecutionId):
            return {'QueryExecution': {'Status': {'State': 'SUCCEEDED'}}}
    monkeypatch.setenv('ATHENA_ALLOW_WRITES', '1')
    monkeypatch.setattr(athena_client, '_client', lambda: Client())
    athena_client.run_insert('INSERT INTO t (a) VALUES (1)', 't')
    assert calls[0]['QueryString'] == 'INSERT INTO t (a) VALUES (1)' and 'ExecutionParameters' not in calls[0]


def test_save_when_writes_are_off(monkeypatch):
    monkeypatch.delenv('ATHENA_ALLOW_WRITES', raising=False)
    monkeypatch.setattr(tools, 'run_query', lambda sql, params=(), **k: [])
    with pytest.raises(PermissionError):
        tools.AthenaRepository().save(finding())


def test_save_does_not_duplicate(monkeypatch):
    inserts = []
    monkeypatch.setattr(tools, 'run_insert', lambda sql, table: inserts.append(sql))
    # Same definition saved before: success, no new rows.
    monkeypatch.setattr(tools, 'run_query', lambda sql, params=(), **k: [{'notes': 'x ' + tools.PENDING_MARKER + '{"FindingId": "f-1"}'}])
    assert tools.AthenaRepository().save(finding()).SavedSuccessfully
    # A different definition with the same name: refused, no new rows.
    result = tools.AthenaRepository().save(finding(finding_id='f-2'))
    assert not result.SavedSuccessfully and 'already exists' in result.ErrorMessage
    assert inserts == []


def test_save_sql_quotes_text(monkeypatch):
    inserts, queries = [], []
    monkeypatch.setattr(tools, 'run_insert', lambda sql, table: inserts.append((sql, table)))
    monkeypatch.setattr(tools, 'run_query', lambda sql, params=(), **k: queries.append(list(params)) or [])
    result = tools.AthenaRepository().save(finding())
    assert (result.SavedSuccessfully, result.StoredMetricId) == (True, 'INTERESTCOVERAGE')
    assert queries == [['INTERESTCOVERAGE__']]
    sql, table = inserts[0]
    assert table == tools.DICTIONARY_TABLE
    assert sql.startswith(f'INSERT INTO {tools.DICTIONARY_TABLE} (componentname, metric_group_code, priority, role, is_active, notes) VALUES (')
    assert "Owner''s income" in sql and "company''s own figures" in sql   # quotes doubled


def test_save_and_read_back_on_sample_table(monkeypatch):
    duckdb = pytest.importorskip('duckdb')
    sqlglot = pytest.importorskip('sqlglot')
    con = duckdb.connect()
    con.execute('CREATE TABLE ninja_trader_fcf_component_dictionary (componentname VARCHAR, metric_group_code VARCHAR, '
                'priority INT, role VARCHAR, is_active VARCHAR, notes VARCHAR)')
    con.execute("INSERT INTO ninja_trader_fcf_component_dictionary VALUES ('netincomeloss', 'NETINCOME', 1, 'primary', 'Y', 'Primary GAAP NI')")
    con.execute('CREATE TABLE ninja_trader_fundamental_metrics (metric VARCHAR)')
    con.execute('CREATE TABLE bedrock_pillar_scores_tabular_iceberg (p1score DOUBLE, p2score DOUBLE, p3score DOUBLE, '
                'p4score DOUBLE, p5score DOUBLE, weightedscore DECIMAL(10, 4), p1outlook_6m VARCHAR, p2outlook_6m VARCHAR, '
                'p3outlook_6m VARCHAR, p4outlook_6m VARCHAR, p5outlook_6m VARCHAR, overalloutlook_6m VARCHAR)')  # empty: Disabled
    con.executemany('INSERT INTO ninja_trader_fundamental_metrics VALUES (?)', [(m.ColumnName,) for m in METRIC_CATALOG])

    def run(sql, params=(), **kwargs):
        cursor = con.execute(sqlglot.transpile(sql, read='trino', write='duckdb')[0], list(params))
        names = [d[0].lower() for d in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]

    def insert(sql, table):
        assert sql.startswith(f'INSERT INTO {table} (')
        con.execute(sqlglot.transpile(sql, read='trino', write='duckdb')[0])
    monkeypatch.setattr(tools, 'run_query', run)
    monkeypatch.setattr(tools, 'run_insert', insert)
    monkeypatch.setattr(tools, 'repository', lambda: tools.AthenaRepository())
    monkeypatch.setattr(tools, 'validate_metric', lambda f: type('V', (), {'IsValid': True, 'Errors': []})())

    out = json.loads(tools.SaveXBRLFindings(SaveXBRLFindingsInput(XBRLFindings=[finding()])))
    assert out['SaveResults'][0]['SavedSuccessfully'] and out['SaveResults'][0]['StoredMetricId'] == 'INTERESTCOVERAGE'
    rows = con.execute('SELECT componentname, metric_group_code, priority, role, is_active FROM ninja_trader_fcf_component_dictionary '
                       "WHERE metric_group_code LIKE 'INTERESTCOVERAGE%' ORDER BY 2, 3").fetchall()
    assert rows == [('operatingincomeloss', 'INTERESTCOVERAGE__EBIT', 1, 'primary', 'N'),
                    ('incomelossfromcontinuingoperations', 'INTERESTCOVERAGE__EBIT', 2, 'secondary', 'N'),
                    ('interestexpense', 'INTERESTCOVERAGE__INTEREST', 1, 'primary', 'N')]
    # Existing rows are untouched, and saving again adds nothing.
    assert con.execute("SELECT is_active FROM ninja_trader_fcf_component_dictionary WHERE metric_group_code = 'NETINCOME'").fetchall() == [('Y',)]
    tools.SaveXBRLFindings(SaveXBRLFindingsInput(XBRLFindings=[finding()]))
    assert con.execute('SELECT COUNT(*) FROM ninja_trader_fcf_component_dictionary').fetchone()[0] == 4
    # The saved metric is listed as Pending.
    pending = [d for d in tools.AthenaRepository().metrics() if d.Availability == MetricAvailability.PENDING]
    assert [(d.MetricId, d.MetricName, d.Unit) for d in pending] == [('INTERESTCOVERAGE', 'Interest Coverage', 'Ratio')]
