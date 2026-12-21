"""Tests for metric_catalog.py and metrics(). Uses a fake run_query, so no AWS calls are made."""
import json
import logging
import re

import tools
from metric_catalog import FRACTION, FUNDAMENTAL_CATALOG, METRIC_CATALOG, TECHNICAL_CATALOG
from schemas import MetricAvailability, TimePeriod

# The 49 metric names exactly as they appear in ninja_trader_fundamental_metrics (14 Dec 2026).
TABLE_METRICS = {
    'AccountsReceivable', 'AccountsReceivable_YoY_Growth', 'Assets', 'BVPS_YoY_Growth', 'BookValue',
    'BookValuePerShare', 'BookValue_YoY_Growth', 'CapitalExpenditure', 'CapitalExpenditure_YoY_Growth',
    'CashLike', 'CashLike_YoY_Growth', 'CurrentCash', 'CurrentCash_YoY_Growth', 'Debt', 'Debt_YoY_Growth',
    'Depreciation', 'Depreciation_YoY_Growth', 'EarningsPerShare', 'Eps_YoY_Growth', 'Eps_YoY_Growth_Trend_12Q',
    'FCFE', 'FCFE_YoY_Growth', 'FreeCashFlow', 'Freecashflow_YoY_Growth', 'Freecashflow_YoY_Growth_Trend_12Q',
    'Inventory', 'Inventory_YoY_Growth', 'Liabilities', 'NetBorrowing', 'NetBorrowing_YoY_Growth', 'NetDebt',
    'NetDebt_UnrestrictedCash', 'NetDebt_UnrestrictedCash_YoY_Growth', 'NetDebt_YoY_Growth', 'NetIncome',
    'Netincome_YoY_Growth', 'Netincome_YoY_Growth_Trend_12Q', 'RestrictedCash', 'RestrictedCash_YoY_Growth',
    'Revenue', 'Revenue_YoY_Growth', 'Revenue_YoY_Growth_Trend_12Q', 'SharesOutstanding', 'ShortTermInvestments',
    'ShortTermInvestments_YoY_Growth', 'UnrestrictedCashLike', 'UnrestrictedCashLike_YoY_Growth',
    'WorkingCapital', 'WorkingCapital_YoY_Growth',
}


def test_catalog_matches_table_exactly():
    columns = [d.ColumnName for d in FUNDAMENTAL_CATALOG]
    assert len(columns) == 49 and set(columns) == TABLE_METRICS


def test_catalog_entries_are_consistent():
    assert len({d.MetricId for d in METRIC_CATALOG}) == len(METRIC_CATALOG) == 61
    assert len({d.MetricName.casefold() for d in METRIC_CATALOG}) == 61
    for d in FUNDAMENTAL_CATALOG:
        assert d.MetricId == d.ColumnName
        assert re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', d.ColumnName)  # same rule as quote_identifier
        assert d.Description and d.Unit and d.DefaultTimePeriod is not None
        assert d.MetricName.casefold() not in {a.casefold() for a in d.Aliases}


def test_units_and_periods():
    by = {d.ColumnName: d for d in METRIC_CATALOG}
    assert (by['Revenue'].Unit, by['Revenue'].DefaultTimePeriod) == ('Currency', TimePeriod.TTM)
    assert (by['Assets'].Unit, by['Assets'].DefaultTimePeriod) == ('Currency', TimePeriod.POINT_IN_TIME)
    assert by['EarningsPerShare'].Unit == 'CurrencyPerShare' and by['SharesOutstanding'].Unit == 'Shares'
    assert by['Revenue_YoY_Growth'].Unit == FRACTION and '0.10 means 10%' in by['Revenue_YoY_Growth'].Description
    assert by['Revenue_YoY_Growth'].DefaultTimePeriod == TimePeriod.TTM
    assert by['Debt_YoY_Growth'].DefaultTimePeriod == TimePeriod.POINT_IN_TIME
    assert by['Revenue_YoY_Growth_Trend_12Q'].DefaultTimePeriod == TimePeriod.MULTI_QUARTER
    assert 'EPS Growth' in by['Eps_YoY_Growth'].Aliases


def test_only_working_capital_is_disabled():
    disabled = {d.ColumnName for d in METRIC_CATALOG if d.Availability == MetricAvailability.DISABLED}
    assert disabled == {'WorkingCapital', 'WorkingCapital_YoY_Growth'}


def fake_athena(in_table, pending_rows=()):
    def run(sql, params=(), **k):
        if 'DISTINCT metric' in sql:
            return [{'metric': m} for m in in_table]
        if tools.DICTIONARY_TABLE in sql:
            return list(pending_rows)
        raise AssertionError(f'unexpected SQL: {sql}')
    return run


def test_metrics_follows_the_table(monkeypatch, caplog):
    in_table = (TABLE_METRICS - {'Inventory'}) | {'BrandNewMetric'}
    monkeypatch.setattr(tools, 'run_query', fake_athena(in_table))
    with caplog.at_level(logging.WARNING):
        result = tools.AthenaRepository().metrics()
    by = {d.ColumnName: d for d in result}
    assert len(result) == 61 and 'BrandNewMetric' not in by
    assert by['Inventory'].Availability == MetricAvailability.DISABLED  # no data
    assert by['Revenue'].Availability == MetricAvailability.AVAILABLE
    assert 'BrandNewMetric' in caplog.text
    # The shared catalog itself is not changed.
    assert next(d for d in METRIC_CATALOG if d.ColumnName == 'Inventory').Availability == MetricAvailability.AVAILABLE


def test_get_available_metrics_tool(monkeypatch):
    monkeypatch.setattr(tools, 'run_query', fake_athena(TABLE_METRICS))
    monkeypatch.setattr(tools, 'repository', lambda: tools.AthenaRepository())
    out = json.loads(tools.GetAvailableMetrics())
    assert len(out) == 61 and {'MetricId', 'MetricName', 'Description', 'ColumnName', 'Unit'} <= set(out[0])


def test_metrics_lists_pending_definitions(monkeypatch, caplog):
    good = json.dumps({'MetricName': 'Interest Coverage', 'Description': 'EBIT over interest', 'Formula': 'ebit / interest',
                       'Unit': 'Ratio', 'Aliases': ['ICR'], 'FindingId': 'f1'})
    rows = [{'metric_group_code': 'INTERESTCOVERAGE__EBIT', 'notes': 'x ' + tools.PENDING_MARKER + good},
            {'metric_group_code': 'INTERESTCOVERAGE__INTEREST', 'notes': 'y ' + tools.PENDING_MARKER + good},
            {'metric_group_code': 'BROKEN__X', 'notes': tools.PENDING_MARKER + '{not json'},
            {'metric_group_code': 'REVENUEAGAIN__X', 'notes': tools.PENDING_MARKER + json.dumps(
                {'MetricName': 'Revenue', 'Formula': 'r', 'Unit': 'Currency'})}]   # same name as a catalog metric
    monkeypatch.setattr(tools, 'run_query', fake_athena(TABLE_METRICS, rows))
    with caplog.at_level(logging.WARNING):
        result = tools.AthenaRepository().metrics()
    pending = [d for d in result if d.Availability == MetricAvailability.PENDING]
    assert [(d.MetricId, d.MetricName, d.Unit, d.ColumnName, d.Aliases) for d in pending] == [
        ('INTERESTCOVERAGE', 'Interest Coverage', 'Ratio', 'PENDING', ['ICR'])]
    assert 'BROKEN' in caplog.text


def test_technical_metrics():
    by = {d.ColumnName: d for d in TECHNICAL_CATALOG}
    assert len(by) == 12 and {d.Category.value for d in TECHNICAL_CATALOG} == {'Technical'}
    assert (by['SharpeRatio'].MetricName, by['JensensAlpha'].MetricName, by['TrackingError'].MetricName,
            by['InformationRatio'].MetricName) == ('Sharpe Ratio', "Jensen's Alpha", 'Tracking Error', 'Information Ratio')
    assert by['PctReturn'].Unit == 'Percent' and '-8.1 means -8.1%' in by['PctReturn'].Description
    assert by['TrackingError'].Unit == FRACTION and by['MarginalVaR'].Unit == FRACTION
    assert all(d.Availability == MetricAvailability.AVAILABLE and d.DefaultTimePeriod is None for d in TECHNICAL_CATALOG)
    # No technical name or alias is also used by a fundamental metric.
    fundamental = {n.casefold() for d in FUNDAMENTAL_CATALOG for n in [d.MetricName, *d.Aliases]}
    assert not fundamental & {n.casefold() for d in TECHNICAL_CATALOG for n in [d.MetricName, *d.Aliases]}
