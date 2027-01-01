from schemas import MetricAvailability, MetricCategory, MetricDefinition, OutlookColour, TimePeriod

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


# Technical metrics: ninja_trader_portfolio_constituents_current_performance_table, one row per instrument.
# All cover the last 90 days (performanceduration). Units come from the calculation views
# (ninja_trader_*_current_duration_calculation and ninja_trader_historical_trend).
PERFORMANCE_TABLE = 'ninja_trader_portfolio_constituents_current_performance_table'
PERCENT = 'Percent'                      # -8.1 = -8.1%
RATIO = 'Ratio'
NUMBER = 'Number'
INDEX = 'Index'
PRICE_PER_10_DAYS = 'PricePer10Days'

# Column, display name, description, unit, aliases.
TECHNICAL_METRICS = [
    ('Beta', 'Beta', 'How strongly the price moves with the benchmark over the last 90 days (1 = moves with it).',
     NUMBER, ['Market Beta']),
    ('RSI', 'RSI', 'Relative Strength Index, 0 to 100. Above 70 is often read as overbought, below 30 as oversold.',
     INDEX, ['Relative Strength Index']),
    ('PctReturn', 'Return (90 days)', 'Price return over the last 90 days, in percent: -8.1 means -8.1%.',
     PERCENT, ['Return', 'Price Return', '90 Day Return']),
    ('MaxFall', 'Maximum Fall (90 days)', 'Largest fall over the last 90 days, in percent: -18 means -18%.',
     PERCENT, ['Max Fall', 'Maximum Drawdown', 'Max Drawdown', 'Drawdown']),
    ('JensensAlpha', "Jensen's Alpha", 'Average return above what the benchmark and beta predict (CAPM) over the last 90 days, '
     'in percent: -3.8 means -3.8%.', PERCENT, ['Jensens Alpha', 'Alpha']),
    ('DurationAvgReturn', 'Average Return (90 days)', 'Average of the daily return-to-date values over the last 90 days, '
     'as a fraction: 0.05 means 5%.', FRACTION, ['Average Return', 'Avg Return']),
    ('SharpeRatio', 'Sharpe Ratio', 'Return above the risk-free rate per unit of volatility over the last 90 days (not annualised).',
     RATIO, ['Sharpe']),
    ('TrackingError', 'Tracking Error', 'How much the return above the benchmark varies over the last 90 days, '
     'as a fraction: 0.05 means 5%.', FRACTION, ['TE']),
    ('InformationRatio', 'Information Ratio', "Jensen's Alpha divided by Tracking Error (alpha / 100 / tracking error), "
     'rounded to 4 decimals. Empty when the tracking error is 0.', RATIO, ['IR']),
    ('MarginalVaR', 'Marginal VaR (95%)', '95% value at risk of the return over the last 90 days (1.96 x standard deviation), '
     'as a fraction: 0.18 means 18%.', FRACTION, ['VaR', 'Value at Risk', 'Marginal VaR']),
    ('AvgVolume', 'Average Volume', 'Average daily trading volume over the last 90 days, in shares.',
     SHARES, ['Volume']),
    ('Slope', 'Price Trend Slope', 'Trend of the closing price over the last 90 days: price change per 10 days. '
     'Positive means rising. Not comparable between stocks with very different prices.', PRICE_PER_10_DAYS, ['Trend', 'Price Trend']),
]


def build_technical_catalog() -> list[MetricDefinition]:
    return [MetricDefinition(MetricId=column, MetricName=name, Description=description, ColumnName=column, Unit=unit,
                             Aliases=[a for a in dict.fromkeys(aliases) if a.casefold() != name.casefold()],
                             Category=MetricCategory.TECHNICAL)
            for column, name, description, unit, aliases in TECHNICAL_METRICS]


# Qualitative metrics: bedrock_pillar_scores_tabular_iceberg, one row per symbol (and asof_date), with the five
# pillar scores in p1score..p5score and the overall weighted score. The p1-p5 order was checked against the website's
# Qualitative tab (NVDA, 31 Dec 2026: A 3.32, B 2.79, C 2.40, D 2.77, E 2.73, Overall Weighted 2.88). On that tab,
# 5 is the most positive news and 1 the most negative on every pillar, and 3 is neutral.
QUAL_SCORES_TABLE = 'bedrock_pillar_scores_tabular_iceberg'
SCORE = 'Score'                          # 1 to 5
_SCALE = '1 to 5: 5 is the most positive news, 1 the most negative, and 3 is neutral (also used when there is not enough news).'

# Column name, column in the table, display name, what it covers, aliases.
QUALITATIVE_METRICS = [
    ('CompetitiveStrategy', 'p1score', 'Competitive & Strategy Score', 'competitive position and strategy',
     ['Competitive & Strategy', 'Competitive Score', 'Strategy Score']),
    ('ReputationSentiment', 'p2score', 'Reputation & Sentiment Score', 'reputation and investor sentiment',
     ['Reputation & Sentiment', 'Reputation Score']),
    ('OperationalResilience', 'p3score', 'Operational Resilience Score', 'operational resilience',
     ['Operational Resilience', 'Resilience Score', 'Operations Score']),
    ('RegulatoryLegal', 'p4score', 'Regulatory & Legal Score', 'regulatory and legal matters (a low score means more risk)',
     ['Regulatory & Legal', 'Regulatory Score', 'Legal Score']),
    ('GovernanceIntegrity', 'p5score', 'Governance & Integrity Score', 'governance and integrity of management',
     ['Governance & Integrity', 'Governance Score', 'Integrity Score']),
    ('OverallQualitativeScore', 'weightedscore', 'Overall Qualitative Score', 'all five pillars together (weighted)',
     ['Overall Weighted', 'Overall Weighted Score', 'Weighted Qualitative Score']),
]
# Outlook colours (p1outlook_6m..p5outlook_6m, overalloutlook_6m): green, yellow or red. In the data the colour follows
# the score (checked for p1 on 31 Dec 2026: red 2.0-2.67, yellow 3.0-3.5, green 3.56-5.0).
COLOUR = 'Colour'
QUALITATIVE_OUTLOOKS = [
    ('CompetitiveStrategyOutlook', 'p1outlook_6m', 'Competitive & Strategy Outlook', 'competitive position and strategy',
     ['Competitive Outlook', 'Strategy Outlook']),
    ('ReputationSentimentOutlook', 'p2outlook_6m', 'Reputation & Sentiment Outlook', 'reputation and investor sentiment',
     ['Reputation Outlook']),
    ('OperationalResilienceOutlook', 'p3outlook_6m', 'Operational Resilience Outlook', 'operational resilience',
     ['Resilience Outlook', 'Operations Outlook']),
    ('RegulatoryLegalOutlook', 'p4outlook_6m', 'Regulatory & Legal Outlook', 'regulatory and legal matters',
     ['Regulatory Outlook', 'Legal Outlook']),
    ('GovernanceIntegrityOutlook', 'p5outlook_6m', 'Governance & Integrity Outlook', 'governance and integrity of management',
     ['Governance Outlook', 'Integrity Outlook']),
    ('OverallQualitativeOutlook', 'overalloutlook_6m', 'Overall Qualitative Outlook', 'all five pillars together',
     ['Overall Outlook', 'Overall Weighted Outlook']),
]
QUALITATIVE_COLUMNS = {column: source for column, source, _, _, _ in QUALITATIVE_METRICS + QUALITATIVE_OUTLOOKS}


def build_qualitative_catalog() -> list[MetricDefinition]:
    return [MetricDefinition(MetricId=column, MetricName=name, ColumnName=column, Unit=SCORE,
                             Description=f'News-based score for {covers}, from the latest scoring date. {_SCALE}',
                             Aliases=[a for a in dict.fromkeys(aliases) if a.casefold() != name.casefold()],
                             Category=MetricCategory.QUALITATIVE)
            for column, _, name, covers, aliases in QUALITATIVE_METRICS] + [
        MetricDefinition(MetricId=column, MetricName=name, ColumnName=column, Unit=COLOUR,
                         Description=f'6-month news outlook for {covers}: green (positive), yellow (neutral) or red (negative). '
                                     'Filter with = or != and one of these colours.',
                         Aliases=[a for a in dict.fromkeys(aliases) if a.casefold() != name.casefold()],
                         Category=MetricCategory.QUALITATIVE, SupportedColours=list(OutlookColour))
        for column, _, name, covers, aliases in QUALITATIVE_OUTLOOKS]


FUNDAMENTAL_CATALOG = build_catalog()
TECHNICAL_CATALOG = build_technical_catalog()
QUALITATIVE_CATALOG = build_qualitative_catalog()
METRIC_CATALOG = FUNDAMENTAL_CATALOG + TECHNICAL_CATALOG + QUALITATIVE_CATALOG
