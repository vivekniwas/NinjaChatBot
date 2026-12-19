"""Read-only Athena query helper for AthenaRepository.

Configuration (environment variables only; never hard-code these in the repo):
    AWS_REGION         AWS region of the Athena workgroup (falls back to AWS_DEFAULT_REGION)
    ATHENA_DATABASE    Glue database, default 'traderninja'
    ATHENA_WORKGROUP   Athena workgroup, default 'primary'
    ATHENA_OUTPUT      S3 URI for query results, e.g. s3://bucket/prefix/
                       (optional if the workgroup already defines a result location)
    ATHENA_ALLOW_WRITES  set to 1 to allow run_insert(); writes are off otherwise

Safety:
    - Only SELECT / WITH statements are accepted.
    - Values are passed as Athena ExecutionParameters (positional '?' placeholders),
      never formatted into the SQL text.
    - Polling is bounded by a timeout; a timed-out query is cancelled.
    - Results larger than max_rows raise instead of being silently truncated.
    - run_insert() is the only write: one INSERT INTO a named table, and only when
      ATHENA_ALLOW_WRITES=1 is set.
"""
from __future__ import annotations

import logging
import math
import os
import re
import time
from functools import lru_cache
from typing import Any, Sequence

log = logging.getLogger(__name__)

ParamValue = str | int | float | bool

_INT_TYPES = {'tinyint', 'smallint', 'integer', 'int', 'bigint'}
_FLOAT_TYPES = {'double', 'float', 'real', 'decimal'}
_sleep = time.sleep  # replaced in unit tests


class AthenaQueryError(RuntimeError):
    """Athena reported FAILED or CANCELLED for a query."""


def _config() -> dict[str, str | None]:
    return {
        'region': os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION'),
        'database': os.getenv('ATHENA_DATABASE', 'traderninja'),
        'workgroup': os.getenv('ATHENA_WORKGROUP', 'primary'),
        'output': os.getenv('ATHENA_OUTPUT') or None,
    }


@lru_cache(maxsize=1)
def _client():
    import boto3  # imported lazily so DEMO mode works without boto3
    return boto3.client('athena', region_name=_config()['region'])


def to_literal(value: ParamValue) -> str:
    """Render a Python value as the SQL literal Athena expects in ExecutionParameters."""
    if isinstance(value, bool):  # check before int: bool is a subclass of int
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError('Query parameter must be a finite number')
        return repr(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    raise TypeError(f'Unsupported query parameter type: {type(value).__name__}')


def _convert(raw: str | None, athena_type: str) -> Any:
    if raw is None:
        return None
    base = athena_type.split('(')[0].strip().lower()
    if base in _INT_TYPES:
        return int(raw)
    if base in _FLOAT_TYPES:
        return float(raw)
    if base == 'boolean':
        return raw.lower() == 'true'
    return raw


def run_query(
    sql: str,
    params: Sequence[ParamValue] = (),
    *,
    timeout_seconds: float = 120.0,
    max_rows: int = 50_000,
) -> list[dict[str, Any]]:
    """Run one read-only query and return its rows as dicts keyed by column name."""
    if sql.lstrip().split(None, 1)[0].upper() not in ('SELECT', 'WITH'):
        raise ValueError('Only SELECT/WITH queries are allowed')
    if sql.count('?') != len(params):
        raise ValueError(f"Query has {sql.count('?')} placeholders but {len(params)} parameters")

    cfg = _config()
    client = _client()
    request: dict[str, Any] = {
        'QueryString': sql,
        'QueryExecutionContext': {'Database': cfg['database']},
        'WorkGroup': cfg['workgroup'],
    }
    if params:  # Athena rejects an empty ExecutionParameters list
        request['ExecutionParameters'] = [to_literal(p) for p in params]
    if cfg['output']:
        request['ResultConfiguration'] = {'OutputLocation': cfg['output']}

    started = time.monotonic()
    query_id = client.start_query_execution(**request)['QueryExecutionId']
    _wait(client, query_id, started, timeout_seconds)
    rows = _fetch(client, query_id, max_rows)
    log.info('Athena query %s returned %d rows in %.1fs', query_id, len(rows), time.monotonic() - started)
    return rows


def run_insert(sql: str, table: str, *, timeout_seconds: float = 120.0) -> None:
    """Run one INSERT INTO <table> statement. Off unless ATHENA_ALLOW_WRITES=1."""
    if os.getenv('ATHENA_ALLOW_WRITES') != '1':
        raise PermissionError('Writing to Athena is switched off (set ATHENA_ALLOW_WRITES=1 to allow it).')
    if not re.fullmatch(r'[a-z_][a-z0-9_]*', table) or not sql.startswith(f'INSERT INTO {table} ('):
        raise ValueError(f'Only INSERT INTO {table} is allowed')
    cfg = _config()
    client = _client()
    request: dict[str, Any] = {
        'QueryString': sql,
        'QueryExecutionContext': {'Database': cfg['database']},
        'WorkGroup': cfg['workgroup'],
    }
    if cfg['output']:
        request['ResultConfiguration'] = {'OutputLocation': cfg['output']}
    started = time.monotonic()
    query_id = client.start_query_execution(**request)['QueryExecutionId']
    _wait(client, query_id, started, timeout_seconds)
    log.info('Athena insert %s into %s finished in %.1fs', query_id, table, time.monotonic() - started)


def _wait(client, query_id: str, started: float, timeout_seconds: float) -> None:
    delay = 0.5
    while True:
        status = client.get_query_execution(QueryExecutionId=query_id)['QueryExecution']['Status']
        state = status['State']
        if state == 'SUCCEEDED':
            return
        if state in ('FAILED', 'CANCELLED'):
            raise AthenaQueryError(f"Athena query {query_id} {state}: {status.get('StateChangeReason', 'no reason given')}")
        if time.monotonic() - started > timeout_seconds:
            client.stop_query_execution(QueryExecutionId=query_id)
            raise TimeoutError(f'Athena query {query_id} exceeded {timeout_seconds}s and was cancelled')
        _sleep(delay)
        delay = min(delay * 2, 2.0)


def _fetch(client, query_id: str, max_rows: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    columns: list[tuple[str, str]] | None = None
    first_page = True
    for page in client.get_paginator('get_query_results').paginate(
        QueryExecutionId=query_id, PaginationConfig={'PageSize': 1000}
    ):
        if columns is None:
            info = page['ResultSet']['ResultSetMetadata']['ColumnInfo']
            columns = [(c['Name'], c['Type']) for c in info]
        data_rows = page['ResultSet']['Rows']
        if first_page:  # for SELECT, the first row of the first page is the header
            data_rows = data_rows[1:]
            first_page = False
        for row in data_rows:
            if len(rows) >= max_rows:
                raise ValueError(f'Athena query {query_id} returned more than {max_rows} rows')
            cells = row['Data']
            rows.append({name: _convert(cells[i].get('VarCharValue') if i < len(cells) else None, typ)
                         for i, (name, typ) in enumerate(columns)})
    return rows
