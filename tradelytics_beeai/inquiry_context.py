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
    BeeAICoordinatorOutput, ComparisonCriteria, ErrorCode, ErrorFinding, FindingType, MetricAvailability, MetricCategory,
    MetricDefinition, MetricFinding, MetricSearchFinding, OUTLOOK_COLOUR_WORDS,
    PortfolioType, RankingOutlook, RankingSearchFinding, RankingType, SectorSearchFinding, TradelyticsReferenceData,
)

FRACTION_UNITS = {'Fraction', 'FractionPerQuarter'}
MAX_TOP_N = 100
RANKING_ORDER = (RankingType.FUNDAMENTAL, RankingType.TECHNICAL, RankingType.QUALITATIVE)

PORTFOLIO_PATTERNS = (
    (PortfolioType.BALANCED, re.compile(r'\bbalanced\s+portfolio(?:\s+type)?\b|\bportfolio(?:\s+type)?\s*(?:of\s+|:\s*)?balanced\b', re.I)),
    (PortfolioType.GROWTH, re.compile(r'\bgrowth\s+portfolio(?:\s+type)?\b|\bportfolio(?:\s+type)?\s*(?:of\s+|:\s*)?growth\b', re.I)),
    (PortfolioType.VALUE, re.compile(r'\bvalue\s+portfolio(?:\s+type)?\b|\bportfolio(?:\s+type)?\s*(?:of\s+|:\s*)?value\b', re.I)),
    (PortfolioType.QUALITY, re.compile(r'\bquality\s+portfolio(?:\s+type)?\b|\bportfolio(?:\s+type)?\s*(?:of\s+|:\s*)?quality\b', re.I)),
)
OUTLOOK_PATTERNS = (
    (RankingOutlook.VERY_GOOD, re.compile(r'\bvery\s+good\b', re.I)),
    (RankingOutlook.EXCEPTIONAL, re.compile(r'\bexceptional\b|\bexcellent\b', re.I)),  # 'Excellent' is read as the top label
    (RankingOutlook.GOOD, re.compile(r'\bgood\b', re.I)),
    (RankingOutlook.POOR, re.compile(r'\bpoor\b', re.I)),
)
# Ranking words; the Fundamental pattern also accepts common misspellings such as 'Fundemantal'.
FUNDAMENTAL_WORD = r'fund[ae]m[ae]nt[ae]l(?:s|ly)?'
RANKING_WORD = FUNDAMENTAL_WORD + r'|technical(?:s|ly)?|qualitative(?:ly)?|news|sentiment'
LABEL_WORD = r'very\s+good|exceptional|excellent|good|poor'
RANKING_PATTERNS = (
    (RankingType.FUNDAMENTAL, re.compile(rf'\b{FUNDAMENTAL_WORD}\b', re.I)),
    (RankingType.TECHNICAL, re.compile(r'\btechnical(?:s|ly)?\b', re.I)),
    (RankingType.QUALITATIVE, re.compile(r'\bqualitative(?:ly)?\b|\bnews\b|\bsentiment\b', re.I)),
)
STAR_PATTERN = re.compile(
    r'(?:star\s+rating|(?:fundamental|technical|qualitative)\s+rank|rank)\s*(?:of\s*)?(?:>=|>|at\s+least|or\s+higher)?\s*(\d+(?:\.\d+)?)'
    r'|(\d+(?:\.\d+)?)\s*(?:or\s+higher|stars?)',
    re.I,
)
# "<label> <ranking> [and <ranking>...]", e.g. "Exceptional Technical and Fundamental outlook" or
# "Exceptional Fundamental and Very Good Technical outlook": the label applies to the rankings that follow it.
OUTLOOK_BEFORE_PATTERN = re.compile(
    rf'\b(?P<label>{LABEL_WORD})\s+(?P<ranks>(?:{RANKING_WORD})(?:\s*(?:,|and|&|/)\s*(?:{RANKING_WORD}))*)\b'
    r'(?!\s+(?:stars?|rank|ranking)\b)', re.I)
# "<ranking> outlook [of|is|:] <label>", e.g. "Technical outlook of Very Good".
OUTLOOK_AFTER_PATTERN = re.compile(
    rf'\b(?P<ranks>{RANKING_WORD})\s+outlooks?\s*(?:of|is|:|=)?\s*(?P<label>{LABEL_WORD})\b', re.I)
# A star rating, optionally after a ranking word: "Technical star rating of 4 or higher", "Fundamental rank >= 4".
STAR_FINDING_PATTERN = re.compile(
    rf'(?:\b(?P<rank>{RANKING_WORD})\s+)?\b(?:star\s+rating|stars?|rating|rank)\s*(?:of|is|:)?\s*'
    r'(?P<cmp>>=|<=|>|<|=|at\s+least|at\s+most|greater\s+than|more\s+than|less\s+than|above|over|below|under)?\s*'
    r'(?P<num>[0-9](?:\.[0-9]+)?)\b\s*(?:stars?)?\s*'
    r'(?P<suffix>or\s+(?:higher|more|above|better)|or\s+(?:lower|less|below|worse)|\+)?', re.I)
# A number of stars: "4 stars or more", "rated 5 stars", "4+ Technical stars".
STAR_COUNT_PATTERN = re.compile(
    rf'(?:\b(?P<rank>{RANKING_WORD})\s+)?\b(?P<num>[0-9](?:\.[0-9]+)?)\s*(?P<plus>\+)?\s*(?:(?P<rank2>{RANKING_WORD})\s+)?stars?\b'
    rf'(?:\s+(?P<rank3>{RANKING_WORD}))?(?:\s+(?:rating|rank))?\s*(?P<suffix>or\s+(?:higher|more|above|better)|or\s+(?:lower|less|below|worse))?', re.I)
STAR_CRITERIA = {'>=': ComparisonCriteria.GREATER_THAN_EQUAL, 'at least': ComparisonCriteria.GREATER_THAN_EQUAL,
                 '<=': ComparisonCriteria.LESS_THAN_EQUAL, 'at most': ComparisonCriteria.LESS_THAN_EQUAL,
                 '>': ComparisonCriteria.GREATER_THAN, 'greater than': ComparisonCriteria.GREATER_THAN,
                 'more than': ComparisonCriteria.GREATER_THAN, 'above': ComparisonCriteria.GREATER_THAN,
                 'over': ComparisonCriteria.GREATER_THAN, '<': ComparisonCriteria.LESS_THAN,
                 'less than': ComparisonCriteria.LESS_THAN, 'below': ComparisonCriteria.LESS_THAN,
                 'under': ComparisonCriteria.LESS_THAN, '=': ComparisonCriteria.EQUAL}
# A label with no ranking word next to it: "Good outlook". Rule 7 of the prompt: it means Fundamental.
LONE_OUTLOOK_PATTERN = re.compile(rf'\b(?P<label>{LABEL_WORD})\s+outlooks?\b', re.I)
# The words before a comparison that name a ranking rather than a metric ("Technical rank >= 4").
RANKING_PHRASE_PATTERN = re.compile(r'\b(?:star\s+rating|stars?|rating|rank(?:ing)?|outlook)\s*(?:of|is)?\s*$', re.I)
# Technical (price, volume or return based) measures that are not in the catalog. They cannot be built from
# XBRL facts, so they are reported as out of scope instead of being sent to the XBRL resolver and saved.
OUT_OF_SCOPE_TECHNICAL_PATTERN = re.compile(
    r'\b(?:macd|moving\s+averages?|sma|ema|bollinger(?:\s+bands?)?|stochastic(?:\s+oscillator)?|atr|average\s+true\s+range|adx|'
    r'momentum|williams\s*%?\s*r|cci|obv|on[- ]balance\s+volume|vwap|sortino(?:\s+ratio)?|treynor(?:\s+ratio)?|calmar(?:\s+ratio)?|'
    r'volatility|standard\s+deviation|upside\s+capture|downside\s+capture|52[- ]week(?:\s+(?:high|low))?|golden\s+cross|'
    r'death\s+cross|fibonacci|ichimoku|parabolic\s+sar|aroon|keltner|donchian|money\s+flow(?:\s+index)?|mfi|candlestick|'
    r'support\s+levels?|resistance\s+levels?|relative\s+strength|r[- ]squared|trading\s+volume|price\s+(?:change|momentum)|'
    r'(?:\d+[- ]?(?:day|week|month|year)s?|ytd|year[- ]to[- ]date|annual(?:ised|ized)?|daily|weekly|monthly)\s+(?:price\s+)?'
    r'(?:return|change|performance))\b', re.I)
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


# The qualitative pillar "Reputation & Sentiment" contains a ranking word ("sentiment") but names a metric.
PILLAR_NAME_PATTERN = re.compile(r'\breputation\s*(?:&|and)\s*sentiment\b', re.I)


def ranking_text(text: str) -> str:
    """The inquiry without pillar names, for finding ranking words."""
    return PILLAR_NAME_PATTERN.sub(' ', text)


def named_ranking(text: str) -> RankingType | None:
    """The one ranking type the inquiry names (Fundamental, Technical or Qualitative), or None."""
    found = named_rankings(text)
    return found[0] if len(found) == 1 else None


def named_rankings(text: str) -> list[RankingType]:
    text = ranking_text(text)
    return [ranking for ranking, pattern in RANKING_PATTERNS if pattern.search(text)]


def ranking_of(word: str) -> RankingType:
    return next(ranking for ranking, pattern in RANKING_PATTERNS if pattern.search(word))


def outlook_of(word: str) -> RankingOutlook:
    return named_outlook(word)


def named_outlooks(text: str) -> dict[RankingType, RankingOutlook]:
    """Outlook label per ranking where the inquiry ties a label to ranking words. A ranking given two different
    labels is left out (the model's findings are kept for it)."""
    found: dict[RankingType, set[RankingOutlook]] = {}
    for pattern in (OUTLOOK_BEFORE_PATTERN, OUTLOOK_AFTER_PATTERN):
        for match in pattern.finditer(text):
            label = outlook_of(match.group('label'))
            for word in re.findall(RANKING_WORD, match.group('ranks'), re.I):
                found.setdefault(ranking_of(word), set()).add(label)
    return {ranking: labels.pop() for ranking, labels in found.items() if len(labels) == 1}


def star_findings(text: str) -> dict[RankingType, RankingSearchFinding]:
    """Star-rating filters stated in the inquiry, per ranking (Fundamental when no ranking word is next to it)."""
    found: dict[RankingType, RankingSearchFinding] = {}
    matches = sorted([*STAR_FINDING_PATTERN.finditer(text), *STAR_COUNT_PATTERN.finditer(text)], key=lambda m: m.start())
    for match in matches:
        groups = match.groupdict()
        word = groups.get('rank') or groups.get('rank2') or groups.get('rank3')
        ranking = ranking_of(word) if word else RankingType.FUNDAMENTAL
        suffix = (groups.get('suffix') or '').casefold()
        if suffix:
            criteria = ComparisonCriteria.LESS_THAN_EQUAL if re.search(r'lower|less|below|worse', suffix) else ComparisonCriteria.GREATER_THAN_EQUAL
        elif groups.get('plus'):
            criteria = ComparisonCriteria.GREATER_THAN_EQUAL
        else:
            criteria = STAR_CRITERIA.get(re.sub(r'\s+', ' ', (groups.get('cmp') or '=').casefold()), ComparisonCriteria.EQUAL)
        found.setdefault(ranking, RankingSearchFinding(Ranking=ranking, ColumnName=f'{ranking.value}Rank', Criteria=criteria,
                                                       Threshold=float(match.group('num'))))
    return found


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
    """Apply the ranking filters stated in the inquiry: outlook labels tied to ranking words, star ratings,
    or one label with at most one ranking named (Fundamental by default). They replace the model's ranking
    findings for the same ranking; findings for other rankings are kept."""
    text = ranking_text(text)
    stated: dict[RankingType, RankingSearchFinding] = {}
    for ranking, outlook in named_outlooks(text).items():
        stated[ranking] = RankingSearchFinding(Ranking=ranking, ColumnName=f'{ranking.value}Outlook',
                                               Criteria=ComparisonCriteria.EQUAL, Threshold=outlook)
    for ranking, finding in star_findings(text).items():
        stated.setdefault(ranking, finding)
    if stated and RankingType.FUNDAMENTAL not in stated:
        rest = OUTLOOK_AFTER_PATTERN.sub(' ', OUTLOOK_BEFORE_PATTERN.sub(' ', text))
        labels = {outlook_of(m.group('label')) for m in LONE_OUTLOOK_PATTERN.finditer(rest)}
        if len(labels) == 1:
            stated[RankingType.FUNDAMENTAL] = RankingSearchFinding(Ranking=RankingType.FUNDAMENTAL, ColumnName='FundamentalOutlook',
                                                                   Criteria=ComparisonCriteria.EQUAL, Threshold=labels.pop())
    if not stated:
        outlook = named_outlook(text)
        rankings = named_rankings(text)
        if outlook is None or len(rankings) > 1 or named_star(text) is not None:
            return  # no label, one label but several rankings, or a star rating: keep what the model extracted
        ranking = rankings[0] if rankings else RankingType.FUNDAMENTAL
        stated[ranking] = RankingSearchFinding(Ranking=ranking, ColumnName=f'{ranking.value}Outlook',
                                               Criteria=ComparisonCriteria.EQUAL, Threshold=outlook)
    kept = [finding for finding in analysis.SearchFindings
            if not (isinstance(finding, RankingSearchFinding) and finding.Ranking in stated)]
    analysis.SearchFindings = [stated[ranking] for ranking in RANKING_ORDER if ranking in stated] + kept
    analysis.ErrorFindings = [error for error in analysis.ErrorFindings if error.Type != FindingType.RANKING]


def screen_out_of_scope_metrics(analysis: BeeAICoordinatorOutput, ref: TradelyticsReferenceData) -> None:
    """Unmatched technical measures (e.g. MACD, moving averages) become an error instead of an XBRL resolution,
    so nothing is saved to the dictionary for them."""
    technical = sorted(m.MetricName for m in ref.AvailableMetrics
                       if m.Category == MetricCategory.TECHNICAL and m.Availability == MetricAvailability.AVAILABLE)
    kept = []
    for finding in analysis.MetricFindings:
        name = finding.MetricName
        if not any(OUT_OF_SCOPE_TECHNICAL_PATTERN.search(t) for t in (name, finding.OriginalUserText or '')):
            kept.append(finding)
            continue
        analysis.ErrorFindings = [e for e in analysis.ErrorFindings
                                  if not (e.Code == ErrorCode.UNKNOWN_METRIC and (e.RequestedValue or '').casefold() == name.casefold())]
        if not any(e.Code == ErrorCode.OUT_OF_SCOPE_METRIC and (e.RequestedValue or '').casefold() == name.casefold()
                   for e in analysis.ErrorFindings):
            analysis.ErrorFindings.append(ErrorFinding(
                Type=FindingType.METRIC, Code=ErrorCode.OUT_OF_SCOPE_METRIC, RequestedValue=name, AvailableValues=technical,
                ErrorMessage=f'{name} is a technical metric that is not available. Available technical metrics: {", ".join(technical)}.'))
    analysis.MetricFindings = kept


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


COLOUR_WORD = r'green|yellow|red|positive|neutral|negative'


def colour_filters(text: str, ref: TradelyticsReferenceData) -> dict[str, MetricSearchFinding]:
    """Outlook colour filters stated in the inquiry, by metric id: "Governance outlook is green",
    "red Overall Outlook", "Regulatory & Legal Outlook not red". A metric given two colours is left out."""
    names = {}
    for metric in ref.AvailableMetrics:
        if metric.SupportedColours and metric.Availability == MetricAvailability.AVAILABLE:
            for name in [metric.MetricName, *metric.Aliases]:
                names[name.casefold()] = metric
    if not names:
        return {}
    def pattern_of(name):  # "Governance & Integrity Outlook" also matches "governance and integrity outlook"
        return r'\s+'.join(r'(?:&|and)' if word == '&' else re.escape(word) for word in name.split())
    alternatives = '|'.join(pattern_of(n) for n in sorted(names, key=len, reverse=True))
    after = re.compile(rf'\b(?P<name>{alternatives})\s*(?:is|of|:|=|as|should\s+be)?\s*(?P<neg>not\s+)?(?P<colour>{COLOUR_WORD})\b', re.I)
    before = re.compile(rf'\b(?P<colour>{COLOUR_WORD})\s+(?P<name>{alternatives})\b', re.I)
    found: dict[str, set[tuple]] = {}
    metrics: dict[str, MetricDefinition] = {}
    for regex in (after, before):
        for match in regex.finditer(text):
            metric = names[re.sub(r'\s+', ' ', re.sub(r'\s+and\s+', ' & ', match.group('name'))).casefold()]
            criteria = ComparisonCriteria.NOT_EQUAL if (match.groupdict().get('neg')) else ComparisonCriteria.EQUAL
            found.setdefault(metric.MetricId, set()).add((criteria, match.group('colour').casefold()))
            metrics[metric.MetricId] = metric
    return {metric_id: MetricSearchFinding(MetricId=metric_id, MetricName=metrics[metric_id].MetricName,
                                           ColumnName=metrics[metric_id].ColumnName, Unit=metrics[metric_id].Unit,
                                           Criteria=criteria, Threshold=colour)
            for metric_id, values in found.items() if len({(c, OUTLOOK_COLOUR_WORDS[w]) for c, w in values}) == 1
            for criteria, colour in [next(iter(values))]}


def reconcile_inquiry_filters(text: str, analysis: BeeAICoordinatorOutput, ref: TradelyticsReferenceData) -> None:
    """Keep every sector and metric stated in the inquiry, including more than one metric."""
    # Outlook colours stated in the inquiry replace the model's filters on the same outlook.
    colours = colour_filters(text, ref)
    if colours:
        analysis.SearchFindings = [f for f in analysis.SearchFindings
                                   if not (isinstance(f, MetricSearchFinding) and f.MetricId in colours)] + list(colours.values())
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
        if not phrase or named_outlook(phrase) or named_star(phrase) is not None or RANKING_PHRASE_PATTERN.search(phrase):
            continue  # a ranking, not a metric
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
