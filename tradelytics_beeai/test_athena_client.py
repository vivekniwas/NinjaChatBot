"""Unit tests for athena_client with a fake boto3 client (no AWS calls)."""
import pytest

import athena_client as ac


class FakePaginator:
    def __init__(self, pages):
        self.pages = pages
        self.kwargs = None

    def paginate(self, **kwargs):
        self.kwargs = kwargs
        return iter(self.pages)


class FakeAthena:
    def __init__(self, states, pages=None, reason=None):
        self.states = list(states)
        self.pages = pages or []
        self.reason = reason
        self.started = None
        self.stopped = False

    def start_query_execution(self, **kwargs):
        self.started = kwargs
        return {'QueryExecutionId': 'q-1'}

    def get_query_execution(self, QueryExecutionId):
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        status = {'State': state}
        if self.reason:
            status['StateChangeReason'] = self.reason
        return {'QueryExecution': {'Status': status}}

    def stop_query_execution(self, QueryExecutionId):
        self.stopped = True

    def get_paginator(self, name):
        assert name == 'get_query_results'
        return FakePaginator(self.pages)


def page(rows, header=None):
    cols = [{'Name': 'symbol', 'Type': 'varchar'}, {'Name': 'stars', 'Type': 'integer'},
            {'Name': 'value', 'Type': 'double'}]
    data = ([{'Data': [{'VarCharValue': h} for h in header]}] if header else []) + \
           [{'Data': [({'VarCharValue': v} if v is not None else {}) for v in r]} for r in rows]
    return {'ResultSet': {'ResultSetMetadata': {'ColumnInfo': cols}, 'Rows': data}}


@pytest.fixture
def use(monkeypatch):
    def install(fake):
        monkeypatch.setattr(ac, '_client', lambda: fake)
        monkeypatch.setattr(ac, '_sleep', lambda s: None)
        return fake
    monkeypatch.delenv('ATHENA_OUTPUT', raising=False)
    monkeypatch.delenv('ATHENA_WORKGROUP', raising=False)
    monkeypatch.delenv('ATHENA_DATABASE', raising=False)
    return install


def test_literals():
    assert ac.to_literal('Stock') == "'Stock'"
    assert ac.to_literal("O'Neil") == "'O''Neil'"
    assert ac.to_literal(True) == 'true'
    assert ac.to_literal(4) == '4'
    assert ac.to_literal(2.5) == '2.5'
    with pytest.raises(ValueError):
        ac.to_literal(float('nan'))
    with pytest.raises(TypeError):
        ac.to_literal(None)


def test_rows_header_skipped_and_types_converted(use):
    fake = use(FakeAthena(['QUEUED', 'RUNNING', 'SUCCEEDED'],
                          pages=[page([('NVDA', '5', '1.5')], header=('symbol', 'stars', 'value')),
                                 page([('AAPL', '3', None)])]))
    rows = ac.run_query('SELECT symbol, stars, value FROM t WHERE producttype = ?', ['Stock'])
    assert rows == [{'symbol': 'NVDA', 'stars': 5, 'value': 1.5},
                    {'symbol': 'AAPL', 'stars': 3, 'value': None}]
    assert fake.started['ExecutionParameters'] == ["'Stock'"]
    assert fake.started['WorkGroup'] == 'primary'
    assert fake.started['QueryExecutionContext'] == {'Database': 'traderninja'}
    assert 'ResultConfiguration' not in fake.started


def test_no_params_and_output_location(use, monkeypatch):
    monkeypatch.setenv('ATHENA_OUTPUT', 's3://example/prefix/')
    fake = use(FakeAthena(['SUCCEEDED'], pages=[page([], header=('symbol', 'stars', 'value'))]))
    assert ac.run_query('WITH x AS (SELECT 1) SELECT * FROM x') == []
    assert 'ExecutionParameters' not in fake.started
    assert fake.started['ResultConfiguration'] == {'OutputLocation': 's3://example/prefix/'}


def test_rejects_non_select_and_param_mismatch(use):
    use(FakeAthena(['SUCCEEDED']))
    with pytest.raises(ValueError):
        ac.run_query('DROP TABLE t')
    with pytest.raises(ValueError):
        ac.run_query('SELECT * FROM t WHERE a = ?', [])


def test_failed_query_raises(use):
    use(FakeAthena(['FAILED'], reason='TABLE_NOT_FOUND'))
    with pytest.raises(ac.AthenaQueryError, match='TABLE_NOT_FOUND'):
        ac.run_query('SELECT 1')


def test_timeout_cancels(use, monkeypatch):
    fake = use(FakeAthena(['RUNNING']))
    clock = iter([0.0, 0.0, 999.0, 999.0])
    monkeypatch.setattr(ac.time, 'monotonic', lambda: next(clock))
    with pytest.raises(TimeoutError):
        ac.run_query('SELECT 1', timeout_seconds=10)
    assert fake.stopped


def test_max_rows_raises(use):
    use(FakeAthena(['SUCCEEDED'], pages=[page([('A', '1', '1'), ('B', '2', '2')],
                                              header=('symbol', 'stars', 'value'))]))
    with pytest.raises(ValueError, match='more than 1 rows'):
        ac.run_query('SELECT 1', max_rows=1)
