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
    BeeAICoordinatorOutput, ComparisonCriteria, ErrorCode, FindingType, MetricAvailability, MetricFinding, MetricSearchFinding,
    PortfolioType, RankingOutlook, RankingSearchFinding, RankingType, SectorSearchFinding, TradelyticsReferenceData,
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
RANKING_PATTERNS = (
    (RankingType.FUNDAMENTAL, re.compile(r'\bfundamental(?:s|ly)?\b', re.I)),
    (RankingType.TECHNICAL, re.compile(r'\btechnical(?:s|ly)?\b', re.I)),
    (RankingType.QUALITATIVE, re.compile(r'\bqualitative(?:ly)?\b|\bnews\b|\bsentiment\b', re.I)),
)
STAR_PATTERN = re.compile(
    r'(?:star\s+rating|(?:fundamental|technical|qualitative)\s+rank|rank)\s*(?:of\s*)?(?:>=|>|at\s+least|or\s+higher)?\s*(\d+(?:\.\d+)?)'
    r'|(\d+(?:\.\d+)?)\s*(?:or\s+higher|stars?)',
    re.I,
)
TOP_PATTERN = re.compile(r'\b(?:top|first|highest)\s+(\d+)\b|\b(\d+)\s+(?:highest|largest|best)\b', re.I)
BY_PATTERN = re.compile(r'\bby\s+([A-Za-z][A-Za-z0-9 /&-]{1,80})', re.I)
PERCENT_PATTERN = re.compile(r'\d+(?:\.\d+)?\s*(?:%|percent\b)', re.I)
ASCENDING_PATTERN = re.compile(r'\b(?:bottom|lowest|smallest|worst)\b', re.I)
CONDITION_PATTERN = re.compile(
    r'(?P<cmp>greater than or equal to|less than or equal to|greater than|less than|at least|at most|'
    r'above|below|over|under|>=|<=|>|<)\s*(?P<num>-?\d+(?:\.\d+)?)\s*(?P<pct>%|percent)?',
    re.I,
)
CONDITION_CRITERIA = {
    'greater than or equal to': ComparisonCriteria.GREATER_THAN_EQUAL,
    'at least': ComparisonCriteria.GREATER_THAN_EQUAL,
    '>=': ComparisonCriteria.GREATER_THAN_EQUAL,
    'less than or equal to': ComparisonCriteria.LESS_THAN_EQUAL,
    'at most': ComparisonCriteria.LESS_THAN_EQUAL,
    '<=': ComparisonCriteria.LESS_THAN_EQUAL,
    'greater than': ComparisonCriteria.GREATER_THAN,
    'above': ComparisonCriteria.GREATER_THAN,
    'over': ComparisonCriteria.GREATER_THAN,
    '>': ComparisonCriteria.GREATER_THAN,
    'less than': ComparisonCriteria.LESS_THAN,
    'below': ComparisonCriteria.LESS_THAN,
    'under': ComparisonCriteria.LESS_THAN,
    '<': ComparisonCriteria.LESS_THAN,
}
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


def named_ranking(text: str) -> RankingType | None:
    """The one ranking type the inquiry names (Fundamental, Technical or Qualitative), or None."""
    found = [ranking for ranking, pattern in RANKING_PATTERNS if pattern.search(text)]
    return found[0] if len(found) == 1 else None


def named_rankings(text: str) -> list[RankingType]:
    return [ranking for ranking, pattern in RANKING_PATTERNS if pattern.search(text)]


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
    rankings = named_rankings(text)
    if len(rankings) > 1:
        return  # one label but several rankings named: keep what the model extracted
    ranking = rankings[0] if rankings else RankingType.FUNDAMENTAL
    kept = []
    replaced = False
    for finding in analysis.SearchFindings:
        if isinstance(finding, RankingSearchFinding) and finding.Ranking == ranking:
            if not replaced:
                kept.append(RankingSearchFinding(
                    Ranking=ranking,
                    ColumnName=f'{ranking.value}Outlook',
                    Criteria=ComparisonCriteria.EQUAL,
                    Threshold=outlook,
                ))
                replaced = True
            continue
        kept.append(finding)
    if not replaced:
        kept.insert(0, RankingSearchFinding(
            Ranking=ranking,
            ColumnName=f'{ranking.value}Outlook',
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
    kept = []
    for finding in payload.get('SearchFindings') or []:
        if not isinstance(finding, dict):
            continue
        if str(finding.get('Type') or '').casefold() in {'portfoliotype', 'portfolio'}:
            named = finding.get('PortfolioType') or finding.get('Threshold') or finding.get('Value')
            if isinstance(named, str) and named.casefold() in PORTFOLIO_ALIASES:
                payload['PortfolioType'] = PORTFOLIO_ALIASES[named.casefold()]
            continue
        if finding.get('Type') not in {'Ranking', 'Sector', 'Metric', 'Instrument'}:
            continue
        criteria = finding.get('Criteria')
        if isinstance(criteria, str):
            mapped = CRITERIA_ALIASES.get(criteria.strip().casefold())
            if mapped:
                finding['Criteria'] = mapped
        kept.append(finding)
    payload['SearchFindings'] = kept
    return json.dumps(payload, ensure_ascii=False)


def resolve_metric_phrase(phrase: str, ref: TradelyticsReferenceData):
    """Match a metric phrase to one available catalog metric. Trailing 'rate' is optional."""
    candidates = [phrase, re.sub(r'\brate\b', '', phrase, flags=re.I)]
    for candidate in candidates:
        needle = _compact(candidate)
        if not needle:
            continue
        exact = []
        for metric in ref.AvailableMetrics:
            if metric.Availability != MetricAvailability.AVAILABLE:
                continue
            names = [metric.MetricName, metric.ColumnName, *metric.Aliases]
            if any(_compact(name) == needle for name in names if name):
                exact.append(metric)
        if len(exact) == 1:
            return exact[0]
    return None


def metric_phrase_before(text: str, start: int) -> str:
    prefix = text[:start]
    prefix = re.split(r'\band\b|,|;', prefix, flags=re.I)[-1]
    prefix = re.sub(r'^.*\b(?:with|and|where|having)\b', '', prefix, flags=re.I)
    prefix = re.sub(r'\b(?:stocks?|instruments?|companies)\b', '', prefix, flags=re.I)
    return prefix.strip(' :')


def mentioned_sectors(text: str, ref: TradelyticsReferenceData) -> list[str]:
    found = []
    for sector in ref.AvailableSectors:
        names = [sector.SectorName, *sector.Aliases]
        if any(re.search(r'\b' + re.escape(name) + r'\b', text, re.I) for name in names if name):
            found.append(sector.SectorName)
    return found


def reconcile_inquiry_filters(text: str, analysis: BeeAICoordinatorOutput, ref: TradelyticsReferenceData) -> None:
    """Keep every sector and metric stated in the inquiry, including more than one metric."""
    sectors = mentioned_sectors(text, ref)
    if sectors:
        existing = next((finding for finding in analysis.SearchFindings if isinstance(finding, SectorSearchFinding)), None)
        if existing is None:
            analysis.SearchFindings.append(SectorSearchFinding(SectorNames=sectors))
        else:
            existing.SectorNames = list(dict.fromkeys([*existing.SectorNames, *sectors]))

    promoted = []
    kept_metric_findings = []
    for finding in analysis.MetricFindings:
        metric = resolve_metric_phrase(finding.MetricName, ref)
        if metric is None:
            kept_metric_findings.append(finding)
            continue
        promoted.append(MetricSearchFinding(
            MetricId=metric.MetricId, MetricName=metric.MetricName, ColumnName=metric.ColumnName,
            Unit=metric.Unit, Period=metric.DefaultTimePeriod, Criteria=finding.Criteria,
            Threshold=finding.Threshold, UpperThreshold=finding.UpperThreshold,
        ))
    analysis.MetricFindings = kept_metric_findings
    analysis.SearchFindings.extend(promoted)

    present_ids = set()
    for finding in analysis.SearchFindings:
        if not isinstance(finding, MetricSearchFinding):
            continue
        resolved = resolve_metric_phrase(finding.MetricName, ref)
        present_ids.add(resolved.MetricId if resolved is not None else finding.MetricId)
    present_unknown = {finding.MetricName.casefold() for finding in analysis.MetricFindings}
    for match in CONDITION_PATTERN.finditer(text):
        phrase = metric_phrase_before(text, match.start())
        if not phrase or named_outlook(phrase) or named_star(phrase) is not None:
            continue
        criteria = CONDITION_CRITERIA[match.group('cmp').casefold()]
        threshold = float(match.group('num'))
        metric = resolve_metric_phrase(phrase, ref)
        if metric is not None:
            if metric.MetricId in present_ids:
                continue
            if metric.Unit in FRACTION_UNITS and (match.group('pct') or PERCENT_PATTERN.search(text)) and abs(threshold) > 1:
                threshold = threshold / 100
            analysis.SearchFindings.append(MetricSearchFinding(
                MetricId=metric.MetricId, MetricName=metric.MetricName, ColumnName=metric.ColumnName,
                Unit=metric.Unit, Period=metric.DefaultTimePeriod, Criteria=criteria, Threshold=threshold,
            ))
            present_ids.add(metric.MetricId)
            continue
        if phrase.casefold() in present_unknown:
            continue
        analysis.MetricFindings.append(MetricFinding(
            MetricName=phrase, Criteria=criteria, Threshold=threshold / 100 if match.group('pct') and threshold > 1 else threshold,
            OriginalUserText=phrase,
        ))
        present_unknown.add(phrase.casefold())
    normalize_fraction_thresholds(text, analysis)
    analysis.ErrorFindings = [
        error for error in analysis.ErrorFindings
        if not (error.Code == ErrorCode.UNKNOWN_METRIC and error.RequestedValue and resolve_metric_phrase(error.RequestedValue, ref))
    ]


XBRL_TAG_FIELDS = {
    'Taxonomy', 'TagName', 'TagDescription', 'HeuristicPriority', 'FinancialStatement', 'PeriodType',
    'ExpectedUnit', 'SignRule', 'SelectionLogic', 'ApplicabilityConditions', 'Evidence',
}
XBRL_PERIOD_FIELDS = {
    'Period', 'NumberOfQuarters', 'PeriodType', 'Aggregation', 'QuarterOffset', 'RequiredObservations',
    'ConvertYTDToDiscreteQuarter', 'RequireConsecutiveQuarters', 'RequireFiscalPeriodAlignment',
    'AsOfFilingDateOnly', 'PeriodSelectionLogic',
}
XBRL_COMPONENT_FIELDS = {
    'ComponentName', 'VariableName', 'Description', 'AlternativeTags', 'TimePeriodRequirement',
    'MissingPolicy', 'TagSelectionLogic',
}
XBRL_LOGIC_FIELDS = {
    'Formula', 'CalculationDescription', 'CalculationSteps', 'RequiredQuarters', 'OutputUnit',
    'OutputMultiplier', 'DecimalPrecision', 'HandleDivisionByZero', 'MissingComponentPolicy',
    'ValidationRules', 'Assumptions',
}
XBRL_FINDING_FIELDS = {
    'XBRLFindingId', 'SourceMetricFindingId', 'MetricName', 'MetricDescription', 'MetricAliases',
    'CalculationComponents', 'CalculationLogic', 'ResolutionConfidence', 'Evidence', 'ResolutionNotes',
    'Status', 'CreatedBy', 'CreatedAt', 'DefinitionVersion',
}


def _keep_fields(payload: dict, allowed: set[str]) -> dict:
    return {key: value for key, value in payload.items() if key in allowed}


def _tag_from_name(value: str, priority: int, period_type: str) -> dict:
    taxonomy, tag_name = 'us-gaap', value.strip()
    if ':' in tag_name:
        taxonomy, tag_name = tag_name.split(':', 1)
    return {
        'Taxonomy': taxonomy or 'us-gaap',
        'TagName': tag_name,
        'TagDescription': tag_name,
        'HeuristicPriority': priority,
        'FinancialStatement': 'BalanceSheet' if period_type == 'Instant' else 'IncomeStatement',
        'PeriodType': period_type,
        'SelectionLogic': 'Prefer this tag when it is reported.',
    }


def normalize_xbrl_json(raw: str) -> str:
    """Fill required XBRL wording the model omitted so the resolver schema can be populated."""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if not isinstance(payload, dict):
        return raw
    findings = []
    for finding in payload.get('XBRLFindings') or []:
        if not isinstance(finding, dict):
            continue
        finding = _keep_fields(finding, XBRL_FINDING_FIELDS)
        finding.setdefault('MetricDescription', finding.get('MetricName') or 'Requested metric')
        finding.setdefault('ResolutionConfidence', 0.6)
        logic = finding.get('CalculationLogic')
        if isinstance(logic, dict):
            logic = _keep_fields(logic, XBRL_LOGIC_FIELDS)
            logic.setdefault('CalculationDescription', logic.get('Formula') or 'Calculation identified from the XBRL tags.')
            if not logic.get('CalculationSteps'):
                logic['CalculationSteps'] = [logic.get('CalculationDescription')]
            finding['CalculationLogic'] = logic
        components = []
        for component in finding.get('CalculationComponents') or []:
            if not isinstance(component, dict):
                continue
            component = _keep_fields(component, XBRL_COMPONENT_FIELDS)
            component.setdefault('TagSelectionLogic', 'Use the lowest priority available tag.')
            component.setdefault('Description', component.get('ComponentName') or 'Calculation component')
            component.setdefault('ComponentName', component.get('VariableName') or 'Calculation component')
            period = component.get('TimePeriodRequirement')
            if not isinstance(period, dict):
                period = {}
            period = _keep_fields(period, XBRL_PERIOD_FIELDS)
            period.setdefault('Period', 'TTM')
            period.setdefault('NumberOfQuarters', 4)
            period.setdefault('PeriodType', 'Duration')
            period.setdefault('Aggregation', 'Sum')
            period.setdefault('PeriodSelectionLogic', 'Use the latest available filed period.')
            component['TimePeriodRequirement'] = period
            raw_tags = component.get('AlternativeTags') or []
            if isinstance(raw_tags, (str, dict)):
                raw_tags = [raw_tags]
            tags = []
            for index, tag in enumerate(raw_tags, start=1):
                if isinstance(tag, str) and tag.strip():
                    tags.append(_tag_from_name(tag, index, period['PeriodType']))
                    continue
                if not isinstance(tag, dict):
                    continue
                qualified = tag.get('QualifiedTagName')
                tag = _keep_fields(tag, XBRL_TAG_FIELDS)
                if not tag.get('TagName') and qualified:
                    tag.update(_tag_from_name(str(qualified), index, period['PeriodType']))
                tag.setdefault('Taxonomy', 'us-gaap')
                tag.setdefault('SelectionLogic', 'Prefer this tag when it is reported.')
                tag.setdefault('TagDescription', tag.get('TagName') or 'XBRL tag')
                tag.setdefault('HeuristicPriority', index)
                tag.setdefault('PeriodType', period['PeriodType'])
                tag.setdefault('FinancialStatement', 'BalanceSheet' if tag.get('PeriodType') == 'Instant' else 'IncomeStatement')
                tags.append(tag)
            used = set()
            for index, tag in enumerate(tags, start=1):
                priority = tag.get('HeuristicPriority')
                if not isinstance(priority, int) or priority < 1 or priority in used:
                    priority = index
                    while priority in used:
                        priority += 1
                    tag['HeuristicPriority'] = priority
                used.add(tag['HeuristicPriority'])
            component['AlternativeTags'] = tags
            components.append(component)
        finding['CalculationComponents'] = components
        if isinstance(finding.get('CalculationLogic'), dict) and not finding['CalculationLogic'].get('RequiredQuarters'):
            quarters = [component['TimePeriodRequirement'].get('NumberOfQuarters') or 4 for component in components]
            finding['CalculationLogic']['RequiredQuarters'] = max(quarters) if quarters else 4
        findings.append(finding)
    payload['XBRLFindings'] = findings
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
        ranking = named_ranking(text) or RankingType.FUNDAMENTAL
        sort_column = metric.ColumnName if metric is not None else f'{ranking.value}Rank'
    return SearchPlan(limit=limit, sort_column=sort_column, sort_descending=descending)
