"""Apply inquiry wording that remains after the coordinator schema is filled.

The model extracts filters. This step reads the original inquiry and applies
context the search must honor: portfolio type, percent units, outlook labels,
and a requested top-N order.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from schemas import (
    BeeAICoordinatorOutput, ComparisonCriteria, FindingType, MetricAvailability, MetricSearchFinding,
    PortfolioType, RankingOutlook, RankingSearchFinding, RankingType, TradelyticsReferenceData,
)

FRACTION_UNITS = {'Fraction', 'FractionPerQuarter'}
MAX_TOP_N = 100

PORTFOLIO_PATTERNS = (
    (PortfolioType.BALANCED, re.compile(r'\bbalanced\s+portfolio(?:\s+type)?\b|\bportfolio(?:\s+type)?\s*(?:of\s+|:\s*)?balanced\b', re.I)),
    (PortfolioType.GROWTH, re.compile(r'\bgrowth\s+portfolio(?:\s+type)?\b|\bportfolio(?:\s+type)?\s*(?:of\s+|:\s*)?growth\b', re.I)),
    (PortfolioType.VALUE, re.compile(r'\bvalue\s+portfolio(?:\s+type)?\b|\bportfolio(?:\s+type)?\s*(?:of\s+|:\s*)?value\b', re.I)),
    (PortfolioType.QUALITY, re.compile(r'\bquality\s+portfolio(?:\s+type)?\b|\bportfolio(?:\s+type)?\s*(?:of\s+|:\s*)?quality\b', re.I)),
)
OUTLOOK_PATTERNS = (
    (RankingOutlook.VERY_GOOD, re.compile(r'\bvery\s+good\b', re.I)),
    (RankingOutlook.EXCEPTIONAL, re.compile(r'\bexceptional\b', re.I)),
    (RankingOutlook.GOOD, re.compile(r'\bgood\b', re.I)),
    (RankingOutlook.POOR, re.compile(r'\bpoor\b', re.I)),
)
STAR_PATTERN = re.compile(
    r'(?:star\s+rating|fundamental\s+rank|rank)\s*(?:of\s*)?(?:>=|>|at\s+least|or\s+higher)?\s*(\d+(?:\.\d+)?)'
    r'|(\d+(?:\.\d+)?)\s*(?:or\s+higher|stars?)',
    re.I,
)
TOP_PATTERN = re.compile(r'\b(?:top|first|highest)\s+(\d+)\b|\b(\d+)\s+(?:highest|largest|best)\b', re.I)
BY_PATTERN = re.compile(r'\bby\s+([A-Za-z][A-Za-z0-9 /&-]{1,80})', re.I)
PERCENT_PATTERN = re.compile(r'\d+(?:\.\d+)?\s*(?:%|percent\b)', re.I)
ASCENDING_PATTERN = re.compile(r'\b(?:bottom|lowest|smallest|worst)\b', re.I)
CRITERIA_ALIASES = {
    '=': '=', '==': '=', 'eq': '=', 'equal': '=', 'equals': '=', 'is': '=',
    '>': '>', 'gt': '>', 'greater': '>', 'greater than': '>', 'above': '>',
    '>=': '>=', 'gte': '>=', 'ge': '>=', 'at least': '>=',
    '<': '<', 'lt': '<', 'less': '<', 'less than': '<', 'below': '<', 'under': '<',
    '<=': '<=', 'lte': '<=', 'le': '<=', 'at most': '<=',
    '!=': '!=', '<>': '!=', 'ne': '!=', 'not equal': '!=',
    'between': 'BETWEEN',
}
PORTFOLIO_ALIASES = {item.value.casefold(): item.value for item in PortfolioType}


@dataclass(frozen=True)
class SearchPlan:
    limit: int = 100
    sort_column: str | None = None
    sort_descending: bool = True


def _compact(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '', text.casefold())


def named_portfolio(text: str) -> PortfolioType | None:
    found = [portfolio for portfolio, pattern in PORTFOLIO_PATTERNS if pattern.search(text)]
    return found[0] if len(found) == 1 else None


def named_outlook(text: str) -> RankingOutlook | None:
    found = [outlook for outlook, pattern in OUTLOOK_PATTERNS if pattern.search(text)]
    # "Very Good" also contains "Good"; keep the longer label when both match.
    if RankingOutlook.VERY_GOOD in found and RankingOutlook.GOOD in found:
        found = [outlook for outlook in found if outlook != RankingOutlook.GOOD]
    return found[0] if len(found) == 1 else None


def named_star(text: str) -> float | None:
    match = STAR_PATTERN.search(text)
    if not match:
        return None
    raw = match.group(1) or match.group(2)
    return float(raw) if raw else None


def top_count(text: str) -> int | None:
    match = TOP_PATTERN.search(text)
    if not match:
        return None
    value = int(match.group(1) or match.group(2))
    return value if value >= 1 else None


def match_metric(phrase: str, ref: TradelyticsReferenceData):
    needle = _compact(phrase)
    if not needle:
        return None
    hits = []
    for metric in ref.AvailableMetrics:
        if metric.Availability != MetricAvailability.AVAILABLE:
            continue
        names = [metric.MetricName, metric.ColumnName, *metric.Aliases]
        if any(_compact(name) == needle or needle.startswith(_compact(name)) or _compact(name).startswith(needle) for name in names if _compact(name)):
            hits.append(metric)
    if len(hits) == 1:
        return hits[0]
    exact = [metric for metric in hits if any(_compact(name) == needle for name in [metric.MetricName, metric.ColumnName, *metric.Aliases])]
    return exact[0] if len(exact) == 1 else None


def sort_metric(text: str, ref: TradelyticsReferenceData):
    match = BY_PATTERN.search(text)
    if not match:
        return None
    phrase = re.split(r'\b(?:with|and|for|in|greater|above|below|under|over)\b', match.group(1), maxsplit=1, flags=re.I)[0]
    return match_metric(phrase, ref)


def normalize_fraction_thresholds(text: str, analysis: BeeAICoordinatorOutput) -> None:
    if not PERCENT_PATTERN.search(text):
        return
    for finding in analysis.SearchFindings:
        if not isinstance(finding, MetricSearchFinding) or finding.Unit not in FRACTION_UNITS:
            continue
        if abs(finding.Threshold) > 1:
            finding.Threshold = finding.Threshold / 100
        if finding.UpperThreshold is not None and abs(finding.UpperThreshold) > 1:
            finding.UpperThreshold = finding.UpperThreshold / 100


def apply_outlook(text: str, analysis: BeeAICoordinatorOutput) -> None:
    outlook = named_outlook(text)
    if outlook is None or named_star(text) is not None:
        return
    kept = []
    replaced = False
    for finding in analysis.SearchFindings:
        if isinstance(finding, RankingSearchFinding) and finding.Ranking == RankingType.FUNDAMENTAL:
            if not replaced:
                kept.append(RankingSearchFinding(
                    Ranking=RankingType.FUNDAMENTAL,
                    ColumnName='FundamentalOutlook',
                    Criteria=ComparisonCriteria.EQUAL,
                    Threshold=outlook,
                ))
                replaced = True
            continue
        kept.append(finding)
    if not replaced:
        kept.insert(0, RankingSearchFinding(
            Ranking=RankingType.FUNDAMENTAL,
            ColumnName='FundamentalOutlook',
            Criteria=ComparisonCriteria.EQUAL,
            Threshold=outlook,
        ))
    analysis.SearchFindings = kept
    analysis.ErrorFindings = [error for error in analysis.ErrorFindings if error.Type != FindingType.RANKING]


def normalize_coordinator_json(raw: str) -> str:
    """Repair common model spellings so the coordinator schema can be populated."""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if not isinstance(payload, dict):
        return raw
    portfolio = payload.get('PortfolioType')
    if isinstance(portfolio, str) and portfolio.casefold() in PORTFOLIO_ALIASES:
        payload['PortfolioType'] = PORTFOLIO_ALIASES[portfolio.casefold()]
    for finding in payload.get('SearchFindings') or []:
        if not isinstance(finding, dict):
            continue
        criteria = finding.get('Criteria')
        if isinstance(criteria, str):
            mapped = CRITERIA_ALIASES.get(criteria.strip().casefold())
            if mapped:
                finding['Criteria'] = mapped
    return json.dumps(payload, ensure_ascii=False)


def apply_remaining_context(text: str, analysis: BeeAICoordinatorOutput, ref: TradelyticsReferenceData) -> SearchPlan:
    portfolio = named_portfolio(text)
    if portfolio is not None:
        analysis.PortfolioType = portfolio
    normalize_fraction_thresholds(text, analysis)
    apply_outlook(text, analysis)
    limit = 100
    sort_column = None
    descending = not bool(ASCENDING_PATTERN.search(text))
    count = top_count(text)
    if count is not None:
        limit = min(count, MAX_TOP_N)
        metric = sort_metric(text, ref)
        sort_column = metric.ColumnName if metric is not None else 'FundamentalRank'
    return SearchPlan(limit=limit, sort_column=sort_column, sort_descending=descending)
