"""Tradelytics native tools. Explicit DEMO mode uses synthetic SQLite data.
Replace DemoRepository with an Athena/Iceberg repository for production.
All public tools return JSON strings for consistent tool output.
"""
from __future__ import annotations
import ast
import json
import os
import re
import sqlite3
from pathlib import Path
from contextlib import closing
from typing import Any
from uuid import uuid4
from pydantic import BaseModel
from schemas import *
from athena_client import run_insert, run_query
from math import isfinite
import logging
from metric_catalog import (CURRENCY, CURRENCY_PER_SHARE, FUNDAMENTAL_CATALOG, METRIC_CATALOG, METRICS_TABLE,
                            PERFORMANCE_TABLE, QUAL_SCORES_TABLE, QUALITATIVE_CATALOG, QUALITATIVE_COLUMNS,
                            TECHNICAL_CATALOG)

log = logging.getLogger(__name__)


def data(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode='json', round_trip=True)
    if isinstance(value, list):
        return [data(v) for v in value]
    return value

def encode(value):
    return json.dumps(data(value), allow_nan=False)


# --- Athena tables used for reference data ---
APPROVED_PRODUCTS_TABLE = 'ninja_trader_approved_products_list'
RANKING_TABLE = 'ninja_trader_instrument_ranking'
RANKING_LABEL_VIEW = 'ninja_trader_instrument_ranking_final'

# Star columns (1-5) in ninja_trader_instrument_ranking for each ranking type.
# Fundamental and Technical have one column per portfolio type.
# Qualitative (news) is the same for every portfolio type.
RANKING_STAR_COLUMNS = {
    RankingType.FUNDAMENTAL: {
        PortfolioType.BALANCED: 'fundbalancedstars', PortfolioType.GROWTH: 'fundgrowthstars',
        PortfolioType.VALUE: 'fundvaluestars', PortfolioType.QUALITY: 'fundqualitystars'},
    RankingType.TECHNICAL: {
        PortfolioType.BALANCED: 'techbalancedstars', PortfolioType.GROWTH: 'techgrowthstars',
        PortfolioType.VALUE: 'techvaluestars', PortfolioType.QUALITY: 'techqualitystars'},
    RankingType.QUALITATIVE: {t: 'newsstars' for t in PortfolioType},
}
RANKING_ORDER = (RankingType.FUNDAMENTAL, RankingType.TECHNICAL, RankingType.QUALITATIVE)
DEFAULT_PORTFOLIO_TYPE = PortfolioType.BALANCED
PORTFOLIO_DESCRIPTIONS = {
    PortfolioType.BALANCED: 'Balanced fundamental and technical ratings. Used when no portfolio type is given.',
    PortfolioType.GROWTH: 'Fundamental and technical ratings for a growth portfolio.',
    PortfolioType.VALUE: 'Fundamental and technical ratings for a value portfolio.',
    PortfolioType.QUALITY: 'Fundamental and technical ratings for a quality portfolio.',
}
OUTLOOK_DESCRIPTION = 'Label derived from the star rating: 5 = Exceptional, 4 = Very Good, 3 = Good, below 3 = Poor.'

# Odd sector names in the data, mapped to a standard sector.
# The mapping is based on each stock's industry.
SECTOR_NORMALIZATION = {
    'Technology': 'Information Technology',
    'Consumer Electronics': 'Information Technology',
    'Education': 'Consumer Discretionary',
    'Educational Services': 'Consumer Discretionary',
    'Logistics & Transportation': 'Industrials',
    'Transportation': 'Industrials',
    'Telecommunications': 'Communication Services',
}
EXCLUDED_SECTORS = {'Market'}  # ETFs and stocks with no real sector
SECTOR_ALIASES = {
    'Information Technology': ['Technology', 'Tech', 'IT'],
    'Health Care': ['Healthcare'],
    'Financials': ['Financial', 'Finance', 'Financial Services'],
    'Consumer Discretionary': ['Consumer Cyclical'],
    'Consumer Staples': ['Consumer Defensive'],
    'Communication Services': ['Communications', 'Telecom'],
    'Industrials': ['Industrial'],
    'Materials': ['Basic Materials'],
    'Utilities': ['Utility'],
}


COMPONENTS_TABLE = 'ninja_trader_fcf_components'
RAW_FACTS_TABLE = 'sec_companyfacts_iceberg'
DICTIONARY_TABLE = 'ninja_trader_fcf_component_dictionary'

# How period_class values map to XBRL period types.
# Blank values are ignored.
PERIOD_CLASS_TYPES = {
    'point_in_time': 'Instant',
    'forduration': 'Duration',
    'cumulative': 'Duration',
}


def split_tag(qualified: str) -> tuple[str | None, str]:
    """Split 'us-gaap:NetIncomeLoss' into ('us-gaap', 'netincomeloss').
    Tag names are stored in lower case."""
    taxonomy, _, tag = qualified.strip().rpartition(':')
    if not tag:
        raise ValueError(f'Invalid tag name: {qualified!r}')
    return (taxonomy.casefold() or None), tag.casefold()


def most_common(counts: dict) -> list:
    """Return the keys, most frequent first."""
    return [k for k, _ in sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0])))]


def finite_or_none(value):
    """Numbers that are not finite become None; text (an outlook colour) is kept as it is."""
    return value if value is None or isinstance(value, str) or isfinite(value) else None


# Search: metric values older than this are not used (keeps annual filers, drops stale data).
METRIC_MAX_AGE_MONTHS = 15
# Amount metrics are compared only for companies that report in USD (there is no exchange-rate table).
AMOUNT_UNITS = {CURRENCY, CURRENCY_PER_SHARE}
# Technical metric columns, read from the performance table (alias t), one row per instrument.
TECHNICAL_COLUMN_SQL = {
    'Beta': 'CAST(t.beta AS double)',
    'RSI': 'CAST(t.rsi AS double)',
    'PctReturn': 'CAST(t.pctreturn AS double)',
    'MaxFall': 'CAST(t.maxfall AS double)',
    'JensensAlpha': 'CAST(t.alpha_benchmark AS double)',
    'DurationAvgReturn': 'CAST(t.durationavgreturn AS double)',
    'SharpeRatio': 'CAST(t.sharp AS double)',
    'TrackingError': 'CAST(t.trackingerror_benchmark AS double)',
    # Alpha is in percent and tracking error is a fraction (it is built from alpha / 100).
    'InformationRatio': ('CASE WHEN t.trackingerror_benchmark <> 0 THEN round('
                         '(CAST(t.alpha_benchmark AS double) / 100) / CAST(t.trackingerror_benchmark AS double), 4) END'),
    'MarginalVaR': 'CAST(t.marginalvar AS double)',
    'AvgVolume': 'CAST(t.avgvolume AS double)',
    'Slope': 'CAST(t.slope AS double)',
}


def sql_literal(text: str) -> str:
    """Quote text as an SQL string literal (single quotes are doubled).
    Used only where Athena does not accept parameters (VALUES lists, fixed names)."""
    if '\x00' in text:
        raise ValueError('Text contains a NUL character')
    return "'" + text.replace("'", "''") + "'"


# New metrics are saved in the dictionary (as the supervisor decided), one row per tag:
# - metric_group_code is '<METRICCODE>__<COMPONENT>', so existing groups (CFO, REVENUE, ...) are never touched
# - is_active is 'N', so the metric views (which use is_active = 'Y') ignore the rows until reviewed
# - notes hold the tag logic and, at the end, the metric definition as JSON after PENDING_MARKER
PENDING_MARKER = 'Pending metric definition: '


def metric_code(name: str) -> str:
    code = re.sub(r'[^A-Z0-9]+', '', name.upper())
    if not code:
        raise ValueError(f'Metric name has no letters or digits: {name!r}')
    return code


def dictionary_rows(finding) -> list[tuple]:
    """Dictionary rows for one metric definition: (componentname, metric_group_code, priority, role, is_active, notes)."""
    code = metric_code(finding.MetricName)
    definition = json.dumps({'MetricName': finding.MetricName, 'Description': finding.MetricDescription,
                             'Formula': finding.CalculationLogic.Formula, 'Unit': finding.CalculationLogic.OutputUnit,
                             'Aliases': finding.MetricAliases, 'FindingId': finding.XBRLFindingId}, ensure_ascii=False)
    rows = []
    for c in finding.CalculationComponents:
        best = min(t.HeuristicPriority for t in c.AlternativeTags)
        group = f'{code}__{c.VariableName.upper()}'
        for t in c.AlternativeTags:
            tag = t.TagName.strip().casefold()
            if not re.fullmatch(r'[a-z0-9_]+', tag):
                raise ValueError(f'Invalid tag name: {t.TagName!r}')
            text = (f'{t.TagDescription.strip()} Selection: {t.SelectionLogic.strip()} '
                    f'Component: {c.ComponentName.strip()} ({c.TimePeriodRequirement.Period.value}).')
            notes = text.replace(PENDING_MARKER, '') + ' ' + PENDING_MARKER + definition
            rows.append((tag, group, int(t.HeuristicPriority), 'primary' if t.HeuristicPriority == best else 'secondary', 'N', notes))
    return rows


def pending_metric(notes: str):
    """Read the metric definition saved at the end of a dictionary row's notes."""
    _, marker, data = (notes or '').partition(PENDING_MARKER)
    if not marker:
        return None
    return json.loads(data)


def portfolio_type_definitions() -> list:
    return [PortfolioTypeDefinition(PortfolioType=t, Description=PORTFOLIO_DESCRIPTIONS[t],
                                    IsDefault=t == DEFAULT_PORTFOLIO_TYPE) for t in PortfolioType]


def outlook_sql(star: str) -> str:
    """Label for a star column: the same labels as ninja_trader_instrument_ranking_final."""
    return (f"CASE WHEN {star} = 5 THEN 'Exceptional' WHEN {star} = 4 THEN 'Very Good' "
            f"WHEN {star} = 3 THEN 'Good' WHEN {star} < 3 THEN 'Poor' END")


def instrument_source_sql(portfolio: PortfolioType, metrics: list) -> str:
    """SQL for one row per ranked instrument: the table the compiled search query reads.
    Columns: Instrument, InstrumentName (filled later), InstrumentType, Sector, a rank and an outlook
    for each ranking type (stars chosen by the portfolio type), and one column per requested metric."""
    portfolio = PortfolioType(portfolio)
    sector = ('CASE p.sector ' + ' '.join(f'WHEN {sql_literal(k)} THEN {sql_literal(v)}'
                                          for k, v in SECTOR_NORMALIZATION.items()) + ' ELSE p.sector END')
    columns = ['p.symbol AS "Instrument"', 'CAST(NULL AS varchar) AS "InstrumentName"',
               'p.producttype AS "InstrumentType"', f'{sector} AS "Sector"']
    for ranking in RANKING_ORDER:
        star = f'r.{RANKING_STAR_COLUMNS[ranking][portfolio]}'
        columns += [f'{star} AS "{ranking.value}Rank"', f'{outlook_sql(star)} AS "{ranking.value}Outlook"']
    joins = ''
    for m in metrics:
        quote_identifier(m.ColumnName)  # checks the name is a plain identifier
    technical = [m for m in metrics if m.Category == MetricCategory.TECHNICAL]
    qualitative = [m for m in metrics if m.Category == MetricCategory.QUALITATIVE]
    metrics = [m for m in metrics if m.Category == MetricCategory.FUNDAMENTAL]
    if technical:
        columns += [f'{TECHNICAL_COLUMN_SQL[m.ColumnName]} AS "{m.ColumnName}"' for m in technical]
        joins += (f' LEFT JOIN {PERFORMANCE_TABLE} t ON t.levelname = p.symbol'
                  ' AND CAST(t.investorid AS varchar) = CAST(p.investorid AS varchar)')
    if qualitative:
        # One row per instrument: the latest asof_date, then the latest run (created_at) if a date was scored twice.
        # Scores are rounded to 4 decimals like the other metric values; colours are compared in lower case.
        scores = ', '.join((f'lower(trim({QUALITATIVE_COLUMNS[m.ColumnName]}))' if m.SupportedColours else
                            f'round(CAST({QUALITATIVE_COLUMNS[m.ColumnName]} AS double), 4)') + f' AS "{m.ColumnName}"'
                           for m in qualitative)
        sources = ', '.join(dict.fromkeys(QUALITATIVE_COLUMNS[m.ColumnName] for m in qualitative))
        latest = (f'SELECT symbol, {scores} FROM (SELECT symbol, {sources}, ROW_NUMBER() OVER '
                  f'(PARTITION BY symbol ORDER BY asof_date DESC, created_at DESC) AS rn FROM {QUAL_SCORES_TABLE}) WHERE rn = 1')
        columns += [f'qv."{m.ColumnName}" AS "{m.ColumnName}"' for m in qualitative]
        joins += f' LEFT JOIN ({latest}) qv ON qv.symbol = p.symbol'
    if metrics:
        names = ', '.join(sql_literal(m.ColumnName) for m in metrics)
        # Latest value of each metric per instrument, within the age limit.
        # The table stores values as REAL (about 7 digits: 0.2 is 0.20000000298...), so each value is
        # converted to double and rounded to 4 decimals; otherwise "> 0.2" would match a stored 0.2.
        latest = ('SELECT symbol, metric, round(CAST(value AS double), 4) AS value FROM (SELECT symbol, metric, value, ROW_NUMBER() OVER '
                  '(PARTITION BY symbol, metric ORDER BY endperiod DESC) AS rn '
                  f'FROM {METRICS_TABLE} WHERE metric IN ({names}) '
                  f"AND endperiod >= date_add('month', -{METRIC_MAX_AGE_MONTHS}, current_date)) WHERE rn = 1")
        amounts = any(m.Unit in AMOUNT_UNITS for m in metrics)
        pivots = []
        for m in metrics:
            value = "CASE WHEN rc.reporting_currency = 'usd' THEN l.value END" if m.Unit in AMOUNT_UNITS else 'l.value'
            pivots.append(f'MAX(CASE WHEN l.metric = {sql_literal(m.ColumnName)} THEN {value} END) AS "{m.ColumnName}"')
        currency_join = ''
        if amounts:
            # Reporting currency per instrument: its most common non-blank currency.
            currency = ("SELECT symbol, max_by(currency, n) AS reporting_currency FROM ("
                        "SELECT symbol, lower(trim(currency)) AS currency, COUNT(*) AS n "
                        f"FROM {METRICS_TABLE} WHERE NULLIF(trim(currency), '') IS NOT NULL "
                        "GROUP BY symbol, lower(trim(currency))) GROUP BY symbol")
            currency_join = f' LEFT JOIN ({currency}) rc ON rc.symbol = l.symbol'
        values = f'SELECT l.symbol, {", ".join(pivots)} FROM ({latest}) l{currency_join} GROUP BY l.symbol'
        columns += [f'mv."{m.ColumnName}" AS "{m.ColumnName}"' for m in metrics]
        joins += f' LEFT JOIN ({values}) mv ON mv.symbol = p.symbol'
    return (f'SELECT {", ".join(columns)} FROM {APPROVED_PRODUCTS_TABLE} p '
            f'JOIN {RANKING_TABLE} r ON r.symbol = p.symbol{joins}')


def instrument_names(symbols: list) -> dict:
    """Company names for the given symbols, from the raw SEC facts (one name per symbol)."""
    symbols = list(dict.fromkeys(symbols))
    if not symbols:
        return {}
    rows = run_query(f"SELECT symbol, arbitrary(entityname) AS name FROM {RAW_FACTS_TABLE}"
                     f" WHERE symbol IN ({', '.join('?' for _ in symbols)}) GROUP BY symbol", symbols)
    return {r['symbol']: r['name'] for r in rows}


def sector_id(name: str) -> str:
    return re.sub(r'[^A-Z0-9]+', '_', name.upper()).strip('_')


class AthenaRepository:
    """Production integration seam. Implement using read-only Athena queries and a
    separately authorized Iceberg registry writer. Never interpolate untrusted SQL.
    Use Glue catalog metadata, Athena execution parameters and bounded polling.
    """
    def sectors(self):
        rows = run_query(f'SELECT DISTINCT sector FROM {APPROVED_PRODUCTS_TABLE} WHERE producttype = ?', ['Stock'])
        raw = {(r['sector'] or '').strip() for r in rows} - {''}
        missing = sorted({t for t in SECTOR_NORMALIZATION.values() if t not in raw})
        if missing:
            raise ValueError(f'Sector normalization targets not found in {APPROVED_PRODUCTS_TABLE}: {missing}')
        names = sorted({SECTOR_NORMALIZATION.get(s, s) for s in raw} - EXCLUDED_SECTORS)
        result = []
        for name in names:
            strays = sorted(s for s in raw if SECTOR_NORMALIZATION.get(s) == name)
            aliases = [a for a in dict.fromkeys(SECTOR_ALIASES.get(name, []) + strays) if a != name]
            result.append(SectorDefinition(SectorId=sector_id(name), SectorName=name, Aliases=aliases))
        return result
    def metrics(self):
        in_table = {r['metric'] for r in run_query(f'SELECT DISTINCT metric FROM {METRICS_TABLE} WHERE metric IS NOT NULL')}
        result = []
        for definition in FUNDAMENTAL_CATALOG:
            if definition.ColumnName in in_table:
                result.append(definition)
            else:  # no data for this metric
                result.append(definition.model_copy(update={'Availability': MetricAvailability.DISABLED}))
        result += TECHNICAL_CATALOG  # fixed columns of the performance table, one row per instrument
        # Qualitative: a score is searchable only once the scores table has values for it.
        counts = run_query('SELECT ' + ', '.join(f'COUNT({source}) AS "{column}"' for column, source in QUALITATIVE_COLUMNS.items())
                           + f' FROM {QUAL_SCORES_TABLE}')[0]
        for definition in QUALITATIVE_CATALOG:
            if counts.get(definition.ColumnName.lower(), counts.get(definition.ColumnName)):
                result.append(definition)
            else:  # no scores yet
                result.append(definition.model_copy(update={'Availability': MetricAvailability.DISABLED}))
        unknown = sorted(in_table - {d.ColumnName for d in FUNDAMENTAL_CATALOG})
        if unknown:
            log.warning('Metrics in %s but not in metric_catalog.py (left out): %s', METRICS_TABLE, unknown)
        # New metrics saved by the chatbot (inactive dictionary rows) are listed as Pending.
        known = {n.casefold() for d in METRIC_CATALOG for n in [d.MetricName, *d.Aliases]}
        pending = {}
        for r in run_query(f"SELECT metric_group_code, notes FROM {DICTIONARY_TABLE} WHERE is_active = 'N' AND strpos(notes, ?) > 0",
                           [PENDING_MARKER]):
            code = r['metric_group_code'].split('__')[0]
            if code in pending:
                continue
            try:
                d = pending_metric(r['notes'])
                definition = MetricDefinition(MetricId=code, MetricName=d['MetricName'], Description=d.get('Description') or d['Formula'],
                                              ColumnName='PENDING', Unit=d['Unit'], Aliases=d.get('Aliases') or [],
                                              Availability=MetricAvailability.PENDING)
            except Exception:
                log.warning('Could not read the pending metric definition for %s', code)
                continue
            if definition.MetricName.casefold() not in known:
                pending[code] = definition
        return result + [pending[k] for k in sorted(pending)]
    def rankings(self):
        # Three rankings. Stars come from the ranking table; labels from the final ranking view.
        columns = sorted({c for per_type in RANKING_STAR_COLUMNS.values() for c in per_type.values()})
        scale = run_query('SELECT ' + ', '.join(f'MIN({c}) AS min_{c}, MAX({c}) AS max_{c}' for c in columns)
                          + f' FROM {RANKING_TABLE}')[0]
        labels = {r['label'] for r in run_query(
            f'SELECT DISTINCT label FROM (SELECT fundamentalrank AS label FROM {RANKING_LABEL_VIEW}'
            f' UNION ALL SELECT technicalrank FROM {RANKING_LABEL_VIEW}'
            f' UNION ALL SELECT qualitativerank FROM {RANKING_LABEL_VIEW}) WHERE label IS NOT NULL')}
        unknown = sorted(labels - {o.value for o in RankingOutlook})
        if unknown:
            raise ValueError(f'Unexpected ranking labels in {RANKING_LABEL_VIEW}: {unknown}')
        outlooks = [o for o in RankingOutlook if o.value in labels]
        result = []
        for ranking in RANKING_ORDER:
            cols = sorted(set(RANKING_STAR_COLUMNS[ranking].values()))
            lows = [scale[f'min_{c}'] for c in cols if scale[f'min_{c}'] is not None]
            highs = [scale[f'max_{c}'] for c in cols if scale[f'max_{c}'] is not None]
            if not lows:
                raise ValueError(f'No {ranking.value} star ratings in {RANKING_TABLE}')
            low, high = min(lows), max(highs)
            scope = ('Same for every portfolio type.' if len(cols) == 1
                     else 'Depends on the portfolio type (Balanced if none is given).')
            result.append(RankingDefinition(Ranking=ranking, ColumnName=f'{ranking.value}Rank', MinimumRank=float(low),
                                            MaximumRank=float(high), HigherRankIsBetter=True,
                                            Description=f'{ranking.value} star rating from {low} to {high}; higher is better. {scope}'))
            result.append(RankingDefinition(Ranking=ranking, ColumnName=f'{ranking.value}Outlook',
                                            SupportedOutlooks=outlooks, Description=OUTLOOK_DESCRIPTION))
        return result

    def portfolio_types(self):
        return portfolio_type_definitions()
    def tags(self):
        # Period type and unit counts per tag, from the cleaned components.
        stats = run_query(
            f'SELECT componentname, period_class, currency, COUNT(*) AS n FROM {COMPONENTS_TABLE}'
            f' WHERE componentname IS NOT NULL GROUP BY componentname, period_class, currency',
            max_rows=500_000)
        periods, units = {}, {}
        for r in stats:
            tag = r['componentname'].casefold()
            ptype = PERIOD_CLASS_TYPES.get((r['period_class'] or '').strip())
            if ptype:
                periods.setdefault(tag, {}).setdefault(ptype, 0)
                periods[tag][ptype] += r['n']
            unit = (r['currency'] or '').strip().casefold()
            if unit:
                units.setdefault(tag, {}).setdefault(unit, 0)
                units[tag][unit] += r['n']
        # Taxonomy (namespace) for each component tag, from the raw facts.
        namespaces = run_query(
            f'SELECT DISTINCT namespace, tag FROM {RAW_FACTS_TABLE}'
            f' WHERE tag IN (SELECT DISTINCT componentname FROM {COMPONENTS_TABLE})',
            max_rows=500_000)
        # Descriptions from the dictionary notes. One tag can have several notes.
        notes = {}
        for r in run_query(f"SELECT componentname, notes FROM {DICTIONARY_TABLE}"
                           f" WHERE componentname IS NOT NULL AND notes IS NOT NULL AND TRIM(notes) <> ''"):
            notes.setdefault(r['componentname'].casefold(), []).append(r['notes'].strip())
        result = []
        for r in sorted(namespaces, key=lambda r: (r['namespace'], r['tag'])):
            tag = r['tag'].casefold()
            allowed_periods = most_common(periods.get(tag, {}))
            allowed_units = most_common(units.get(tag, {}))
            result.append(dict(
                Taxonomy=r['namespace'].casefold(), TagName=tag,
                TagDescription='; '.join(dict.fromkeys(notes.get(tag, []))),
                FinancialStatement=None,  # not stored in the data
                PeriodType=allowed_periods[0] if allowed_periods else None,
                ExpectedUnit=allowed_units[0] if allowed_units else None,
                AllowedPeriodTypes=allowed_periods, AllowedUnits=allowed_units))
        return result
    def coverage(self, request):
        # Counts use approved stocks and the latest N calendar quarters, by period end date.
        # The current quarter counts as one of the N.
        # Rows whose period ends after the filing date are skipped (forecasts and typos).
        # The components table has no taxonomy column, so only the tag name is matched.
        wanted = {}
        for name in request.QualifiedTagNames:
            wanted.setdefault(split_tag(name)[1], []).append(name)
        quarters = int(request.NumberOfQuarters)  # validated int, safe to place in SQL
        tag_marks = ', '.join('?' for _ in wanted)
        months_back = 3 * (quarters - 1)
        rows = run_query(
            f'WITH s AS (SELECT DISTINCT symbol FROM {APPROVED_PRODUCTS_TABLE} WHERE producttype = ?)'
            f' SELECT c.componentname, COUNT(DISTINCT c.symbol) AS instruments,'
            f" COUNT(DISTINCT date_trunc('quarter', TRY_CAST(c.endperiod AS date))) AS quarters"
            f' FROM {COMPONENTS_TABLE} c JOIN s ON s.symbol = c.symbol'
            f' WHERE c.componentname IN ({tag_marks})'
            f" AND TRY_CAST(c.endperiod AS date) >= date_trunc('quarter', date_add('month', -{months_back}, current_date))"
            f' AND TRY_CAST(c.endperiod AS date) <= TRY_CAST(c.filedate AS date)'
            f' GROUP BY c.componentname',
            ['Stock', *wanted])
        total = run_query(f'SELECT COUNT(DISTINCT symbol) AS n FROM {APPROVED_PRODUCTS_TABLE} WHERE producttype = ?',
                          ['Stock'])[0]['n']
        found = {r['componentname'].casefold(): r for r in rows}
        result = []
        for name in request.QualifiedTagNames:
            r = found.get(split_tag(name)[1], {})
            result.append(XBRLTagCoverageResult(QualifiedTagName=name, InstrumentsWithTag=r.get('instruments', 0),
                                                TotalEligibleInstruments=total, QuartersAvailable=r.get('quarters', 0)))
        return result
    def facts(self, tags, instruments, quarters):
        # One row per symbol, tag, period end date and period class: the latest filing.
        # Only the latest N period end dates per symbol and tag are returned.
        # Rows with a missing end date, or a period ending after the filing date, are skipped.
        # These are forecasts or typos in the filing.
        tag_names = list(dict.fromkeys(split_tag(t)[1] for t in tags))
        symbols = list(dict.fromkeys(s.strip().upper() for s in instruments if s.strip()))
        if not tag_names or not symbols:
            return {'Facts': [], 'Notice': 'No tags or instruments given.'}
        quarters = int(quarters)  # validated by the tool (1-40), safe to place in SQL
        rows = run_query(
            'SELECT symbol, componentname, fiscal_year, fiscal_quarter, periodtype, period_class, startperiod,'
            ' endperiod, componentvalue, quarterlyvalue, currency, filedate, accn FROM ('
            ' SELECT *, DENSE_RANK() OVER (PARTITION BY symbol, componentname'
            ' ORDER BY end_date DESC) AS quarter_rank FROM ('
            ' SELECT symbol, componentname, fiscal_year, fiscal_quarter, periodtype, period_class, startperiod,'
            ' endperiod, componentvalue, quarterlyvalue, currency, filedate, accn,'
            ' TRY_CAST(endperiod AS date) AS end_date,'
            ' ROW_NUMBER() OVER (PARTITION BY symbol, componentname, endperiod, period_class'
            ' ORDER BY filedate DESC, accn DESC) AS filing_rank'
            f' FROM {COMPONENTS_TABLE}'
            f" WHERE componentname IN ({', '.join('?' for _ in tag_names)})"
            f" AND UPPER(symbol) IN ({', '.join('?' for _ in symbols)})"
            ' AND TRY_CAST(endperiod AS date) <= TRY_CAST(filedate AS date)'
            ' ) WHERE filing_rank = 1'
            f' ) WHERE quarter_rank <= {quarters}'
            ' ORDER BY symbol, componentname, endperiod DESC, period_class',
            [*tag_names, *symbols])
        for r in rows:
            r['componentvalue'] = finite_or_none(r['componentvalue'])
            r['quarterlyvalue'] = finite_or_none(r['quarterlyvalue'])
        return {'Facts': rows, 'Source': COMPONENTS_TABLE, 'QuartersPerTag': quarters,
                'Notice': 'Latest filing per symbol, tag, fiscal quarter and period class.'}
    def search(self, query, request):
        # The compiled query reads one row per instrument from "InstrumentRankingAndAnalysis".
        # That table does not exist in Athena: it is built here, inside the same query (WITH clause).
        match = re.fullmatch(r'(SELECT .+) LIMIT (\d+) OFFSET (\d+)', query.SQLQuery, flags=re.S)
        if not match or ' FROM "InstrumentRankingAndAnalysis" WHERE ' not in match.group(1):
            raise ValueError('Unexpected compiled query')
        body, limit, offset = match.group(1), int(match.group(2)), int(match.group(3))
        available = {m.ColumnName: m for m in self.metrics() if m.Availability == MetricAvailability.AVAILABLE}
        wanted = [available[c] for c in query.ExpectedColumns if c in available]
        source = instrument_source_sql(request.PortfolioType, wanted)
        # Athena puts OFFSET before LIMIT.
        sql = f'WITH "InstrumentRankingAndAnalysis" AS ({source}) {body} OFFSET {offset} LIMIT {limit}'
        rows = run_query(sql, [p.ParameterValue for p in query.Parameters], max_rows=limit)
        canonical = {c.lower(): c for c in query.ExpectedColumns}  # Athena returns lower-case column names
        rows = [{canonical[k.lower()]: v for k, v in row.items()} for row in rows]
        names = instrument_names([r['Instrument'] for r in rows])
        results = []
        for values in rows:
            values['InstrumentName'] = names.get(values['Instrument'])
            metric_values = {m.MetricName: finite_or_none(values.pop(m.ColumnName)) for m in wanted}
            results.append(InstrumentSearchResult(**values, MetricValues=metric_values))
        return results
    def save(self, finding):
        # Saved as inactive dictionary rows (see dictionary_rows). Writes are off unless ATHENA_ALLOW_WRITES=1.
        code = metric_code(finding.MetricName)
        existing = run_query(f'SELECT notes FROM {DICTIONARY_TABLE} WHERE strpos(metric_group_code, ?) = 1', [code + '__'])
        if existing:
            if any(finding.XBRLFindingId in (r['notes'] or '') for r in existing):  # same definition saved before
                return MetricSaveResult(XBRLFindingId=finding.XBRLFindingId, MetricName=finding.MetricName,
                                        SavedSuccessfully=True, StoredMetricId=code)
            return MetricSaveResult(XBRLFindingId=finding.XBRLFindingId, MetricName=finding.MetricName, SavedSuccessfully=False,
                                    ErrorMessage='Definition already exists; review existing dictionary entries.')
        values = ', '.join('(' + ', '.join([sql_literal(tag), sql_literal(group), str(priority), sql_literal(role),
                                            sql_literal(active), sql_literal(notes)]) + ')'
                           for tag, group, priority, role, active, notes in dictionary_rows(finding))
        run_insert(f'INSERT INTO {DICTIONARY_TABLE} (componentname, metric_group_code, priority, role, is_active, notes) '
                   f'VALUES {values}', DICTIONARY_TABLE)
        return MetricSaveResult(XBRLFindingId=finding.XBRLFindingId, MetricName=finding.MetricName,
                                SavedSuccessfully=True, StoredMetricId=code)


DEMO_TAGS = [
    dict(Taxonomy='us-gaap', TagName='NetCashProvidedByUsedInOperatingActivities', TagDescription='Net operating cash flow', FinancialStatement='CashFlowStatement', PeriodType='Duration', ExpectedUnit='USD'),
    dict(Taxonomy='us-gaap', TagName='PaymentsToAcquirePropertyPlantAndEquipment', TagDescription='Capital expenditure on property plant and equipment', FinancialStatement='CashFlowStatement', PeriodType='Duration', ExpectedUnit='USD'),
    dict(Taxonomy='us-gaap', TagName='RevenueFromContractWithCustomerExcludingAssessedTax', TagDescription='Revenue from contracts with customers', FinancialStatement='IncomeStatement', PeriodType='Duration', ExpectedUnit='USD'),
    dict(Taxonomy='us-gaap', TagName='NetIncomeLoss', TagDescription='Net income or loss', FinancialStatement='IncomeStatement', PeriodType='Duration', ExpectedUnit='USD'),
    dict(Taxonomy='us-gaap', TagName='StockholdersEquity', TagDescription='Stockholders equity', FinancialStatement='BalanceSheet', PeriodType='Instant', ExpectedUnit='USD'),
]

class DemoRepository:
    """Synthetic fixture only: no actual securities, financial facts or prices."""
    @property
    def path(self):
        return Path(os.getenv('DEMO_REGISTRY_PATH', 'demo_metric_registry.sqlite3'))
    def sectors(self):
        return [SectorDefinition(SectorId='S01', SectorName='Semiconductors', Aliases=['Semiconductor']), SectorDefinition(SectorId='S02', SectorName='Financials')]
    def metrics(self):
        items = [MetricDefinition(MetricId='M01', MetricName='Return on Equity', Description='Synthetic ROE TTM, 0–100 percentage scale', ColumnName='ReturnOnEquityTTM', Unit='Percentage', Aliases=['ROE'], DefaultTimePeriod=TimePeriod.TTM)]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS registry (id TEXT PRIMARY KEY, name TEXT, definition TEXT)')
            for mid, name, raw in db.execute('SELECT id,name,definition FROM registry'):
                f = XBRLFinding.model_validate_json(raw)
                items.append(MetricDefinition(MetricId=mid, MetricName=name, Description=f.MetricDescription, ColumnName='PENDING', Unit=f.CalculationLogic.OutputUnit, Aliases=f.MetricAliases, Availability=MetricAvailability.PENDING))
        return items
    def rankings(self):
        result = []
        for r in RankingType:
            result.extend([RankingDefinition(Ranking=r, ColumnName=r.value+'Rank', MinimumRank=1, MaximumRank=10, HigherRankIsBetter=True), RankingDefinition(Ranking=r, ColumnName=r.value+'Outlook', SupportedOutlooks=list(RankingOutlook))])
        return result
    def tags(self):
        return DEMO_TAGS
    def coverage(self, request):
        # No fabricated empirical coverage: fixture provides taxonomy only.
        return [XBRLTagCoverageResult(QualifiedTagName=t, InstrumentsWithTag=0, TotalEligibleInstruments=0, QuartersAvailable=0) for t in request.QualifiedTagNames]
    def facts(self, tags, instruments, quarters):
        return {'Demo': True, 'Facts': [], 'Notice': 'No real XBRL fact samples configured.'}
    def save(self, finding):
        # Idempotent for identical normalized metric name; do not overwrite an existing definition.
        import hashlib
        mid = 'DEMO-' + hashlib.sha256(finding.MetricName.casefold().encode()).hexdigest()[:20]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS registry (id TEXT PRIMARY KEY, name TEXT, definition TEXT)')
            prior = db.execute('SELECT definition FROM registry WHERE id=?', (mid,)).fetchone()
            if prior:
                old = XBRLFinding.model_validate_json(prior[0])
                if old.XBRLFindingId != finding.XBRLFindingId:
                    return MetricSaveResult(XBRLFindingId=finding.XBRLFindingId, MetricName=finding.MetricName, SavedSuccessfully=False, ErrorMessage='Definition already exists; review existing registry entry.')
            else:
                db.execute('INSERT INTO registry VALUES (?,?,?)', (mid, finding.MetricName, encode(finding)))
        return MetricSaveResult(XBRLFindingId=finding.XBRLFindingId, MetricName=finding.MetricName, SavedSuccessfully=True, StoredMetricId=mid)
    def portfolio_types(self):
        return portfolio_type_definitions()
    def search(self, query, request):
        with closing(sqlite3.connect(':memory:')) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('''CREATE TABLE InstrumentRankingAndAnalysis (Instrument TEXT, InstrumentName TEXT, InstrumentType TEXT, Sector TEXT, TechnicalRank REAL, QualitativeRank REAL, FundamentalRank REAL, TechnicalOutlook TEXT, QualitativeOutlook TEXT, FundamentalOutlook TEXT, ReturnOnEquityTTM REAL)''')
            db.executemany('INSERT INTO InstrumentRankingAndAnalysis VALUES (?,?,?,?,?,?,?,?,?,?,?)', [
                ('DEMO1','Synthetic Instrument One','Stock','Semiconductors',9,8,9,'Exceptional','Very Good','Exceptional',25),
                ('DEMO2','Synthetic Instrument Two','Stock','Semiconductors',6,7,7,'Good','Good','Good',12),
                ('DEMO3','Synthetic Instrument Three','Stock','Financials',8,8,9,'Very Good','Very Good','Exceptional',22),
            ])
            rows = db.execute(query.SQLQuery, [p.ParameterValue for p in query.Parameters]).fetchall()
        results = []
        for row in rows:
            values = dict(row)
            metrics = {m.MetricName: values.pop(m.ColumnName) for m in self.metrics() if m.ColumnName in values}
            results.append(InstrumentSearchResult(**values, MetricValues=metrics))
        return results


def repository():
    return DemoRepository() if os.getenv('TRADELYTICS_DEMO') == '1' else AthenaRepository()

def GetAvailableSectors() -> str:
    """Return canonical sector names, IDs and aliases."""
    return encode(repository().sectors())

def GetAvailableMetrics() -> str:
    """Return metric catalog including pending metrics, columns, units and aliases."""
    return encode(repository().metrics())

def GetRankingDefinitions() -> str:
    """Return ranking types, allowed thresholds, scales and columns."""
    return encode(repository().rankings())

def GetPortfolioTypes() -> str:
    """Return portfolio types (rebalancing objectives) for the Fundamental ranking. Balanced is the default."""
    return encode(repository().portfolio_types())

def GetInstrumentRankingSchema() -> str:
    """Return allowed columns for InstrumentRankingAndAnalysis."""
    repo = repository()
    return encode({'TableName':'InstrumentRankingAndAnalysis', 'Columns': list(dict.fromkeys(['Instrument','InstrumentName','InstrumentType','Sector'] + [r.ColumnName for r in repo.rankings()] + [m.ColumnName for m in repo.metrics() if m.Availability == MetricAvailability.AVAILABLE]))})

def SearchXBRLTags(request: XBRLTagSearchInput) -> str:
    """Find candidate taxonomy concepts; demo uses simple token matching."""
    words = list(dict.fromkeys(w for w in re.findall(r'[a-z]+', request.FinancialConcept.lower()) if w not in SEARCH_STOPWORDS))
    phrase = ''.join(words)
    taxonomy = request.Taxonomy.casefold()
    # Real tags have no statement type, so they are kept when a statement type is asked for.
    rows = [t for t in repository().tags() if t['Taxonomy'].casefold() == taxonomy and (request.StatementType is None or t['FinancialStatement'] in (None, request.StatementType.value))]
    def score(t):
        name = t['TagName'].lower()
        description = set(re.findall(r'[a-z]+', (t['TagDescription'] or '').lower()))
        found = sum(1 for w in words if w in name or w in description)  # words found anywhere
        has_phrase = len(words) > 1 and phrase in name                    # e.g. 'netincome' in 'netincomeloss'
        in_description = sum(1 for w in words if w in description)
        return found, has_phrase, in_description
    scored = [(score(t), t) for t in rows]
    ranked = sorted((st for st in scored if st[0][0] > 0),
                    key=lambda st: (-st[0][0], -st[0][1], -st[0][2], len(st[1]['TagName'])))
    return encode([t for _, t in ranked][:request.Limit])

def GetXBRLTagDefinition(Taxonomy: str, TagName: str) -> str:
    """Return exact taxonomy metadata, or null if absent."""
    return encode(next((t for t in repository().tags() if t['Taxonomy'].casefold()==Taxonomy.casefold() and t['TagName'].casefold()==TagName.casefold()), None))

def GetXBRLTagCoverage(request: XBRLTagCoverageInput) -> str:
    """Return instrument and quarter coverage statistics."""
    return encode(repository().coverage(request))

def GetXBRLFactsSample(QualifiedTagNames: list[str], Instruments: list[str], NumberOfQuarters: int = 4) -> str:
    """Return bounded financial fact samples. Demo contains no actual facts."""
    if not 1 <= NumberOfQuarters <= 40 or len(QualifiedTagNames)>30 or len(Instruments)>10:
        raise ValueError('Fact sample exceeds limits')
    return encode(repository().facts(QualifiedTagNames, Instruments, NumberOfQuarters))


# Short words that would match almost every tag name.
SEARCH_STOPWORDS = {'a', 'an', 'and', 'or', 'the', 'of', 'to', 'in', 'for', 'from', 'by', 'on', 'at', 'with', 'per'}


def allowed_period_types(known: dict) -> list:
    return known.get('AllowedPeriodTypes') or [known['PeriodType']]


def allowed_units(known: dict) -> list:
    return [u.casefold() for u in (known.get('AllowedUnits') or [known['ExpectedUnit']]) if u]


def validate_metric(finding: XBRLFinding) -> MetricDefinitionValidationResult:
    """Structural and taxonomy validation only; no claim of accounting correctness."""
    errors = []
    names = {c.VariableName for c in finding.CalculationComponents}
    tags = {(t['Taxonomy'].casefold(), t['TagName'].casefold()):t for t in repository().tags()}
    try:
        tree = ast.parse(finding.CalculationLogic.Formula, mode='eval')
        allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.UAdd, ast.USub, ast.Name, ast.Load, ast.Constant)
        nodes = list(ast.walk(tree))
        if len(nodes)>100:
            raise ValueError('Formula too complex')
        for n in nodes:
            if not isinstance(n,allowed) or (isinstance(n,ast.Name) and n.id not in names) or (isinstance(n,ast.Constant) and type(n.value) not in (int,float)):
                raise ValueError('Formula uses unsupported syntax or undeclared variables')
    except (SyntaxError,ValueError) as e:
        errors.append(str(e))
    for c in finding.CalculationComponents:
        for t in c.AlternativeTags:
            known = tags.get((t.Taxonomy.casefold(),t.TagName.casefold()))
            if not known:
                errors.append(f'Unknown tag {t.QualifiedTagName}')
            elif t.PeriodType.value not in allowed_period_types(known) or t.PeriodType != c.TimePeriodRequirement.PeriodType or t.ExpectedUnit.casefold() not in allowed_units(known):
                errors.append(f'Period type or unit mismatch: {t.QualifiedTagName}')
        if not c.TimePeriodRequirement.AsOfFilingDateOnly:
            errors.append('As-of filing-date enforcement is required')
    return MetricDefinitionValidationResult(MetricName=finding.MetricName, IsValid=not errors, Errors=errors, Warnings=['Structural validation only; empirical financial validation and publication remain pending.'], SampleInstrumentsTested=0)

def ValidateMetricDefinition(finding: XBRLFinding) -> str:
    """Validate formula syntax, declared variables, known taxonomy and period types."""
    return encode(validate_metric(finding))

def SaveXBRLFindings(request: SaveXBRLFindingsInput) -> str:
    """Persist structurally valid metric definitions as Pending, never auto-publish."""
    results = []
    for f in request.XBRLFindings:
        try:
            v = validate_metric(f)
            if not v.IsValid:
                raise ValueError('; '.join(v.Errors))
            f.Status = MetricResolutionStatus.PENDING_VALIDATION
            results.append(repository().save(f))
        except Exception as exc:
            results.append(MetricSaveResult(XBRLFindingId=f.XBRLFindingId, MetricName=f.MetricName, SavedSuccessfully=False, ErrorMessage=str(exc)))
    return encode(SaveXBRLFindingsOutput(SaveResults=results))


def quote_identifier(name: str) -> str:
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',name):
        raise ValueError('Invalid database identifier')
    return '"'+name+'"'


def compile_query(request: InstrumentSearchAgentInput) -> InstrumentSearchQuery:
    """Compile only authorized columns and typed predicates; no raw model SQL.
    SQL uses positional placeholders, SQLite LIMIT/OFFSET for demo. Athena adapter
    must implement its dialect and execution parameter handling separately.
    """
    repo=repository()
    ranks=repo.rankings()
    metrics={m.MetricId:m for m in repo.metrics() if m.Availability==MetricAvailability.AVAILABLE}
    sectors={s.SectorName:s for s in repo.sectors()}
    rank_parts, other_parts, rank_values, other_values = [],[],[],[]
    columns=list(dict.fromkeys(['Instrument','InstrumentName','InstrumentType','Sector']+[r.ColumnName for r in ranks]))
    def numeric(col, criteria, threshold, upper):
        if criteria==ComparisonCriteria.BETWEEN:
            if upper is None or upper<threshold: raise ValueError('Invalid range')
            return f'{col} BETWEEN ? AND ?', [threshold,upper]
        return f'{col} {criteria.value} ?', [threshold]
    def in_list(col, vals):
        if not vals or len(vals)>5000: raise ValueError('Invalid IN list')
        return f'{col} IN ('+', '.join('?' for _ in vals)+')',list(vals)
    for f in request.SearchFindings:
        if isinstance(f,RankingSearchFinding):
            r=next((r for r in ranks if r.Ranking==f.Ranking and r.ColumnName==f.ColumnName),None)
            if r is None: raise ValueError('Unrecognized ranking column')
            col=quote_identifier(r.ColumnName)
            if isinstance(f.Threshold,RankingOutlook):
                if f.Threshold not in r.SupportedOutlooks: raise ValueError('Unsupported outlook')
                p,v=numeric(col,f.Criteria,f.Threshold.value,None)
            else:
                if r.SupportedOutlooks: raise ValueError('Numeric threshold on outlook column')
                vals=[f.Threshold]+([f.UpperThreshold] if f.UpperThreshold is not None else [])
                if any((r.MinimumRank is not None and v<r.MinimumRank) or (r.MaximumRank is not None and v>r.MaximumRank) for v in vals): raise ValueError('Rank outside scale')
                p,v=numeric(col,f.Criteria,f.Threshold,f.UpperThreshold)
            rank_parts.append(p); rank_values.extend(v)
        elif isinstance(f,SectorSearchFinding):
            if any(s not in sectors for s in f.SectorNames): raise ValueError('Invalid sector')
            p,v=in_list('"Sector"',f.SectorNames); other_parts.append(p); other_values.extend(v)
        elif isinstance(f,MetricSearchFinding):
            m=metrics.get(f.MetricId)
            if m is None or (m.MetricName,m.ColumnName,m.Unit)!=(f.MetricName,f.ColumnName,f.Unit) or (f.Period is not None and f.Period!=m.DefaultTimePeriod): raise ValueError('Invalid metric')
            if m.ColumnName not in columns: columns.append(m.ColumnName)
            if m.SupportedColours:  # a colour metric: only = or != one of its colours
                if not isinstance(f.Threshold,OutlookColour) or f.Threshold not in m.SupportedColours: raise ValueError('Invalid colour')
                p,v=numeric(quote_identifier(m.ColumnName),f.Criteria,f.Threshold.value,None)
            else:
                if isinstance(f.Threshold,OutlookColour): raise ValueError('Colour on a numeric metric')
                p,v=numeric(quote_identifier(m.ColumnName),f.Criteria,f.Threshold,f.UpperThreshold)
            # An ETF without a value for a fundamental metric is matched on rank (and sector) only.
            # ETFs that have the value (and all technical metrics) are filtered like stocks.
            if m.Category == MetricCategory.FUNDAMENTAL:
                p = f"((\"InstrumentType\" = 'ETF' AND {quote_identifier(m.ColumnName)} IS NULL) OR {p})"
            other_parts.append(p); other_values.extend(v)
        elif isinstance(f,InstrumentSearchFinding):
            if any(not s or len(s)>64 for s in f.Instruments): raise ValueError('Invalid symbol')
            p,v=in_list('"Instrument"',f.Instruments); other_parts.append(p); other_values.extend(v)
    if not rank_parts: raise ValueError('Mandatory ranking missing')
    order='"Instrument"'
    if request.SortColumn:
        allowed={r.ColumnName for r in ranks}|{c for c,m in metrics.items() if not m.SupportedColours}  # colours don't sort
        if request.SortColumn not in allowed: raise ValueError('Unrecognized sort column')
        if request.SortColumn not in columns: columns.append(request.SortColumn)
        direction='DESC' if request.SortDescending else 'ASC'
        order=quote_identifier(request.SortColumn)+' '+direction+' NULLS LAST, "Instrument"'
    where=' AND '.join(['('+(' '+request.LogicalOperator.value+' ').join(rank_parts)+')',*other_parts])
    sql='SELECT '+', '.join(map(quote_identifier,columns))+' FROM "InstrumentRankingAndAnalysis" WHERE '+where+' ORDER BY '+order+' LIMIT '+str(request.Limit)+' OFFSET '+str(request.Offset)
    params=[QueryParameter(ParameterName=f'p{i+1}',ParameterValue=v) for i,v in enumerate(rank_values+other_values)]
    return InstrumentSearchQuery(SQLQuery=sql,Parameters=params,QueryDescription='Validated ranking and optional sector/metric/instrument filters',ExpectedColumns=columns,MaxResults=request.Limit)

def BuildInstrumentSearchQuery(request: InstrumentSearchAgentInput) -> str:
    """Build a parameterized query from typed validated findings."""
    return encode(compile_query(request))

def SearchInstruments(request: InstrumentSearchAgentInput) -> str:
    """Search using only typed findings; server compiles SQL independently."""
    query=compile_query(request)
    rows=repository().search(query,request)
    prefix='DEMO (synthetic records): ' if os.getenv('TRADELYTICS_DEMO')=='1' else ''
    return encode(InstrumentSearchAgentOutput(InquiryId=request.InquiryId,SearchQuery=query,Instruments=rows,ResponseMessage=prefix+f'{len(rows)} matching instruments returned.' if rows else prefix+'No matching instruments.',HasMoreResults=len(rows)==request.Limit))


TOOL_FUNCTIONS = {fn.__name__: fn for fn in (
    GetAvailableSectors,
    GetAvailableMetrics,
    GetRankingDefinitions,
    GetPortfolioTypes,
    GetInstrumentRankingSchema,
    SearchXBRLTags,
    GetXBRLTagDefinition,
    GetXBRLTagCoverage,
    GetXBRLFactsSample,
    ValidateMetricDefinition,
    SaveXBRLFindings,
    BuildInstrumentSearchQuery,
    SearchInstruments,
)}
