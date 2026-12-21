from schemas import MetricAvailability, MetricCategory, MetricDefinition, TimePeriod

METRICS_TABLE = 'ninja_trader_fundamental_metrics'

CURRENCY = 'Currency'                    # company's reporting currency (USD for most)
CURRENCY_PER_SHARE = 'CurrencyPerShare'
SHARES = 'Shares'
FRACTION = 'Fraction'                    # 0.10 = 10%
FRACTION_PER_QUARTER = 'FractionPerQuarter'

TTM, POINT = TimePeriod.TTM, TimePeriod.POINT_IN_TIME
DISABLED = MetricAvailability.DISABLED
CURRENCY_NOTE = ' In the reporting currency (USD for most companies).'

# Base metrics: column, display name, description, unit, period, aliases.
BASE_METRICS = [
    ('AccountsReceivable', 'Accounts Receivable', 'Net current trade receivables at the latest quarter end.', CURRENCY, POINT, ['AR', 'Receivables']),
    ('Assets', 'Total Assets', 'Total assets at the latest quarter end.', CURRENCY, POINT, ['Assets']),
    ('BookValue', 'Book Value', "Common stockholders' equity at the latest quarter end.", CURRENCY, POINT, ['Shareholders Equity', 'Stockholders Equity', 'Equity']),
    ('BookValuePerShare', 'Book Value per Share', 'Book value divided by shares outstanding, at the latest quarter end.', CURRENCY_PER_SHARE, POINT, ['BVPS']),
    ('CapitalExpenditure', 'Capital Expenditure', 'Cash paid for property, plant and equipment over the trailing twelve months.', CURRENCY, TTM, ['CapEx', 'Capex']),
    ('CashLike', 'Cash, Investments and Restricted Cash', 'Cash and equivalents plus short-term investments plus restricted cash, at the latest quarter end.', CURRENCY, POINT, ['Cash Like']),
    ('CurrentCash', 'Cash and Cash Equivalents', 'Cash and cash equivalents at the latest quarter end.', CURRENCY, POINT, ['Cash']),
    ('Debt', 'Total Debt', 'Total interest-bearing debt at the latest quarter end.', CURRENCY, POINT, ['Borrowings']),
    ('Depreciation', 'Depreciation', 'Depreciation expense over the trailing twelve months.', CURRENCY, TTM, ['Depreciation Expense']),
    ('EarningsPerShare', 'Earnings per Share', 'Diluted earnings per share over the trailing twelve months.', CURRENCY_PER_SHARE, TTM, ['EPS', 'Diluted EPS']),
    ('FCFE', 'Free Cash Flow to Equity', 'Operating cash flow minus capital expenditure plus net borrowing, over the trailing twelve months.', CURRENCY, TTM, ['FCFE']),
    ('FreeCashFlow', 'Free Cash Flow', 'Operating cash flow minus capital expenditure, over the trailing twelve months.', CURRENCY, TTM, ['FCF']),
    ('Inventory', 'Inventory', 'Net inventory at the latest quarter end.', CURRENCY, POINT, ['Inventories']),
    ('Liabilities', 'Total Liabilities', 'Total liabilities at the latest quarter end.', CURRENCY, POINT, ['Liabilities']),
    ('NetBorrowing', 'Net Borrowing', 'Debt issued minus debt repaid, over the trailing twelve months.', CURRENCY, TTM, ['Net Debt Issuance']),
    ('NetDebt', 'Net Debt', 'Total debt minus cash, short-term investments and restricted cash, at the latest quarter end.', CURRENCY, POINT, ['Net Debt']),
    ('NetDebt_UnrestrictedCash', 'Net Debt excluding Restricted Cash', 'Total debt minus cash and short-term investments (restricted cash not deducted), at the latest quarter end.', CURRENCY, POINT, ['Net Debt Unrestricted']),
    ('NetIncome', 'Net Income', 'Net income over the trailing twelve months.', CURRENCY, TTM, ['Earnings', 'Net Profit', 'Profit']),
    ('RestrictedCash', 'Restricted Cash', 'Cash restricted from general use, at the latest quarter end.', CURRENCY, POINT, ['Restricted Cash']),
    ('Revenue', 'Revenue', 'Revenue over the trailing twelve months.', CURRENCY, TTM, ['Sales', 'Total Revenue', 'Turnover']),
    ('SharesOutstanding', 'Shares Outstanding', 'Common shares outstanding at the latest quarter end.', SHARES, POINT, ['Share Count']),
    ('ShortTermInvestments', 'Short-Term Investments', 'Short-term marketable investments at the latest quarter end.', CURRENCY, POINT, ['Marketable Securities']),
    ('UnrestrictedCashLike', 'Cash and Short-Term Investments', 'Cash and equivalents plus short-term investments, at the latest quarter end.', CURRENCY, POINT, ['Unrestricted Cash']),
    ('WorkingCapital', 'Working Capital', 'Current assets minus current liabilities, at the latest quarter end.', CURRENCY, POINT, ['Working Capital']),
]

# Growth metric column -> base metric column. Names are copied from the table.
GROWTH_METRICS = {
    'AccountsReceivable_YoY_Growth': 'AccountsReceivable',
    'BVPS_YoY_Growth': 'BookValuePerShare',
    'BookValue_YoY_Growth': 'BookValue',
    'CapitalExpenditure_YoY_Growth': 'CapitalExpenditure',
    'CashLike_YoY_Growth': 'CashLike',
    'CurrentCash_YoY_Growth': 'CurrentCash',
    'Debt_YoY_Growth': 'Debt',
    'Depreciation_YoY_Growth': 'Depreciation',
    'Eps_YoY_Growth': 'EarningsPerShare',
    'FCFE_YoY_Growth': 'FCFE',
    'Freecashflow_YoY_Growth': 'FreeCashFlow',
    'Inventory_YoY_Growth': 'Inventory',
    'NetBorrowing_YoY_Growth': 'NetBorrowing',
    'NetDebt_UnrestrictedCash_YoY_Growth': 'NetDebt_UnrestrictedCash',
    'NetDebt_YoY_Growth': 'NetDebt',
    'Netincome_YoY_Growth': 'NetIncome',
    'RestrictedCash_YoY_Growth': 'RestrictedCash',
    'Revenue_YoY_Growth': 'Revenue',
    'ShortTermInvestments_YoY_Growth': 'ShortTermInvestments',
    'UnrestrictedCashLike_YoY_Growth': 'UnrestrictedCashLike',
    'WorkingCapital_YoY_Growth': 'WorkingCapital',
}

# Trend metric column -> growth metric column.
TREND_METRICS = {
    'Eps_YoY_Growth_Trend_12Q': 'Eps_YoY_Growth',
    'Freecashflow_YoY_Growth_Trend_12Q': 'Freecashflow_YoY_Growth',
    'Netincome_YoY_Growth_Trend_12Q': 'Netincome_YoY_Growth',
    'Revenue_YoY_Growth_Trend_12Q': 'Revenue_YoY_Growth',
}

DISABLED_METRICS = {'WorkingCapital', 'WorkingCapital_YoY_Growth'}


def build_catalog() -> list[MetricDefinition]:
    catalog = []

    def add(column, name, description, unit, period, aliases):
        catalog.append(MetricDefinition(
            MetricId=column, MetricName=name, Description=description, ColumnName=column, Unit=unit,
            Aliases=[a for a in dict.fromkeys(aliases) if a.casefold() != name.casefold()],  # no repeats of the name
            DefaultTimePeriod=period,
            Availability=DISABLED if column in DISABLED_METRICS else MetricAvailability.AVAILABLE,
            Category=MetricCategory.FUNDAMENTAL))

    base = {}
    for column, name, description, unit, period, aliases in BASE_METRICS:
        note = CURRENCY_NOTE if unit in (CURRENCY, CURRENCY_PER_SHARE) else ''
        add(column, name, description + note, unit, period, aliases)
        base[column] = (name, period, aliases)

    for column, base_column in GROWTH_METRICS.items():
        name, period, aliases = base[base_column]
        compared = 'trailing-twelve-month value' if period == TTM else 'quarter-end value'
        add(column, f'{name} YoY Growth',
            f'Change in {name} versus one year earlier ({compared}). '
            'Stored as a fraction: 0.10 means 10%, so a 10% threshold must be given as 0.10.',
            FRACTION, period, [f'{a} Growth' for a in [name, *aliases]])

    for column, growth_column in TREND_METRICS.items():
        name = base[GROWTH_METRICS[growth_column]][0]
        add(column, f'{name} Growth Trend (12 quarters)',
            f'Trend of {name} YoY growth over the latest 12 quarters: the slope of growth per quarter, '
            'as a fraction. Positive means growth is speeding up; negative means it is slowing down.',
            FRACTION_PER_QUARTER, TimePeriod.MULTI_QUARTER, [f'{name} Growth Trend'])
    return catalog


METRIC_CATALOG = build_catalog()
