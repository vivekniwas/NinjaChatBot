"""Tradelytics Ninja — shared Pydantic v2 agent and MCP contracts."""
from __future__ import annotations
from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import uuid4
from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator


def new_id():
    return str(uuid4())


def utc_now():
    return datetime.now(timezone.utc)


class SchemaModel(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, allow_inf_nan=False)


class RankingType(str, Enum):
    TECHNICAL = 'Technical'
    QUALITATIVE = 'Qualitative'
    FUNDAMENTAL = 'Fundamental'


class RankingOutlook(str, Enum):
    EXCEPTIONAL = 'Exceptional'
    VERY_GOOD = 'Very Good'
    GOOD = 'Good'
    POOR = 'Poor'


class PortfolioType(str, Enum):
    """Rebalancing objective. It decides which Fundamental and Technical star ratings are used."""
    BALANCED = 'Balanced'
    GROWTH = 'Growth'
    VALUE = 'Value'
    QUALITY = 'Quality'


class MetricCategory(str, Enum):
    """Kind of metric, matching the three rankings."""
    FUNDAMENTAL = 'Fundamental'
    TECHNICAL = 'Technical'
    QUALITATIVE = 'Qualitative'


class ComparisonCriteria(str, Enum):
    GREATER_THAN = '>'
    GREATER_THAN_EQUAL = '>='
    LESS_THAN = '<'
    LESS_THAN_EQUAL = '<='
    EQUAL = '='
    NOT_EQUAL = '!='
    BETWEEN = 'BETWEEN'


class OutlookColour(str, Enum):
    """6-month news outlook colour of a qualitative pillar (bedrock_pillar_scores_tabular_iceberg)."""
    GREEN = 'green'     # positive
    YELLOW = 'yellow'   # neutral
    RED = 'red'         # negative


# Words users (or the model) may use for a colour.
OUTLOOK_COLOUR_WORDS = {'green': 'green', 'positive': 'green', 'yellow': 'yellow', 'neutral': 'yellow',
                        'red': 'red', 'negative': 'red'}


class LogicalOperator(str, Enum):
    AND = 'AND'
    OR = 'OR'


class FindingType(str, Enum):
    RANKING = 'Ranking'
    SECTOR = 'Sector'
    METRIC = 'Metric'
    INSTRUMENT = 'Instrument'
    XBRL = 'XBRL'
    SYSTEM = 'System'


class ErrorCode(str, Enum):
    MISSING_RANKING = 'MISSING_RANKING'
    INVALID_RANKING = 'INVALID_RANKING'
    INVALID_SECTOR = 'INVALID_SECTOR'
    UNKNOWN_METRIC = 'UNKNOWN_METRIC'
    OUT_OF_SCOPE_METRIC = 'OUT_OF_SCOPE_METRIC'   # a technical measure that is not in the catalog
    INVALID_THRESHOLD = 'INVALID_THRESHOLD'
    AMBIGUOUS_CRITERIA = 'AMBIGUOUS_CRITERIA'
    XBRL_RESOLUTION_FAILED = 'XBRL_RESOLUTION_FAILED'
    METRIC_SAVE_FAILED = 'METRIC_SAVE_FAILED'
    SEARCH_FAILED = 'SEARCH_FAILED'
    REFERENCE_DATA_FAILED = 'REFERENCE_DATA_FAILED'


class ResponseStatus(str, Enum):
    SUCCESS = 'Success'
    VALIDATION_ERROR = 'ValidationError'
    SYSTEM_ERROR = 'SystemError'
    NO_RESULTS = 'NoResults'


class TimePeriod(str, Enum):
    LATEST_QUARTER = 'LatestQuarter'
    TTM = 'TTM'
    ANNUAL = 'Annual'
    YTD = 'YTD'
    MULTI_QUARTER = 'MultiQuarter'
    POINT_IN_TIME = 'PointInTime'


class MetricResolutionStatus(str, Enum):
    RESOLVED = 'Resolved'
    SAVED = 'Saved'
    FAILED = 'Failed'
    PENDING_VALIDATION = 'PendingValidation'


class MetricAvailability(str, Enum):
    AVAILABLE = 'Available'
    PENDING = 'Pending'
    DISABLED = 'Disabled'


# User interaction and MCP reference catalog
class UserInquiry(SchemaModel):
    InquiryId: str = Field(default_factory=new_id)
    SessionId: str = Field(default_factory=new_id)
    InquiryText: str = Field(min_length=1, max_length=20000)
    PreviousInquiryId: str | None = None
    InquiryTimestamp: datetime = Field(default_factory=utc_now)


class SectorDefinition(SchemaModel):
    SectorId: str
    SectorName: str
    Description: str | None = None
    Aliases: list[str] = Field(default_factory=list)


class MetricDefinition(SchemaModel):
    MetricId: str
    MetricName: str
    Description: str
    ColumnName: str
    Unit: str
    Aliases: list[str] = Field(default_factory=list)
    DefaultTimePeriod: TimePeriod | None = None
    Availability: MetricAvailability = MetricAvailability.AVAILABLE
    Category: MetricCategory = MetricCategory.FUNDAMENTAL
    SupportedColours: list[OutlookColour] = Field(default_factory=list)  # set for colour metrics; empty for numeric ones


class RankingDefinition(SchemaModel):
    Ranking: RankingType
    ColumnName: str
    SupportedOutlooks: list[RankingOutlook] = Field(default_factory=list)
    MinimumRank: float | None = None
    MaximumRank: float | None = None
    HigherRankIsBetter: bool | None = None
    Description: str | None = None


class PortfolioTypeDefinition(SchemaModel):
    PortfolioType: PortfolioType
    Description: str
    IsDefault: bool = False


class TradelyticsReferenceData(SchemaModel):
    AvailableSectors: list[SectorDefinition]
    AvailableMetrics: list[MetricDefinition]
    AvailableRankings: list[RankingDefinition]
    AvailablePortfolioTypes: list[PortfolioTypeDefinition] = Field(default_factory=list)
    CatalogVersion: str | None = None
    RetrievedAt: datetime = Field(default_factory=utc_now)


# Requirement analysis findings
class ErrorFinding(SchemaModel):
    FindingId: str = Field(default_factory=new_id)
    Type: FindingType
    Code: ErrorCode
    RequestedValue: str | None = None
    ErrorMessage: str
    SuggestedCorrection: str | None = None
    AvailableValues: list[str] = Field(default_factory=list)
    IsBlocking: bool = True
    SourceAgent: str = 'BeeAICoordinator'


class NumericThreshold(SchemaModel):
    Criteria: ComparisonCriteria
    Threshold: float
    UpperThreshold: float | None = None

    @model_validator(mode='after')
    def validate_threshold(self):
        if self.Criteria == ComparisonCriteria.BETWEEN:
            if self.UpperThreshold is None or self.UpperThreshold < self.Threshold:
                raise ValueError('BETWEEN requires UpperThreshold >= Threshold.')
        elif self.UpperThreshold is not None:
            raise ValueError('UpperThreshold is only valid with BETWEEN.')
        return self


class RankingSearchFinding(SchemaModel):
    Type: Literal['Ranking'] = 'Ranking'
    Ranking: RankingType
    ColumnName: str
    Criteria: ComparisonCriteria
    Threshold: float | RankingOutlook
    UpperThreshold: float | None = None

    @model_validator(mode='after')
    def validate_ranking(self):
        if isinstance(self.Threshold, RankingOutlook):
            if self.Criteria not in (ComparisonCriteria.EQUAL, ComparisonCriteria.NOT_EQUAL) or self.UpperThreshold is not None:
                raise ValueError('Outlook requires equality or inequality without UpperThreshold.')
        else:
            NumericThreshold(Criteria=self.Criteria, Threshold=self.Threshold, UpperThreshold=self.UpperThreshold)
        return self


class SectorSearchFinding(SchemaModel):
    Type: Literal['Sector'] = 'Sector'
    SectorNames: list[str] = Field(min_length=1)
    SectorIds: list[str] = Field(default_factory=list)


class MetricSearchFinding(SchemaModel):
    Type: Literal['Metric'] = 'Metric'
    MetricId: str
    MetricName: str
    ColumnName: str
    Unit: str
    Period: TimePeriod | None = None
    Criteria: ComparisonCriteria
    Threshold: float | OutlookColour      # a colour only for colour metrics (SupportedColours)
    UpperThreshold: float | None = None

    @field_validator('Threshold', mode='before')
    @classmethod
    def colour_word(cls, value):
        if isinstance(value, str) and value.strip().casefold() in OUTLOOK_COLOUR_WORDS:
            return OUTLOOK_COLOUR_WORDS[value.strip().casefold()]   # 'positive' -> 'green', ...
        return value

    @model_validator(mode='after')
    def validate_metric_threshold(self):
        if isinstance(self.Threshold, OutlookColour):
            if self.Criteria not in (ComparisonCriteria.EQUAL, ComparisonCriteria.NOT_EQUAL) or self.UpperThreshold is not None:
                raise ValueError('A colour requires equality or inequality without UpperThreshold.')
        else:
            NumericThreshold(Criteria=self.Criteria, Threshold=self.Threshold, UpperThreshold=self.UpperThreshold)
        return self


class InstrumentSearchFinding(SchemaModel):
    Type: Literal['Instrument'] = 'Instrument'
    Instruments: list[str] = Field(min_length=1)


SearchFinding = Annotated[RankingSearchFinding | SectorSearchFinding | MetricSearchFinding | InstrumentSearchFinding, Field(discriminator='Type')]


class MetricFinding(NumericThreshold):
    FindingId: str = Field(default_factory=new_id)
    MetricName: str
    MetricDescription: str | None = None
    RequestedPeriod: TimePeriod | None = None
    RequestedUnit: str | None = None
    OriginalUserText: str | None = None


class XBRLResolverAgentInput(SchemaModel):
    InquiryId: str
    MetricFindings: list[MetricFinding] = Field(min_length=1)


# XBRL resolution contracts
class XBRLPeriodType(str, Enum):
    INSTANT = 'Instant'
    DURATION = 'Duration'


class AggregationMethod(str, Enum):
    SUM = 'Sum'
    AVERAGE = 'Average'
    LATEST = 'Latest'
    BEGINNING = 'Beginning'
    ENDING = 'Ending'
    DIFFERENCE = 'Difference'
    NONE = 'None'


class FinancialStatementType(str, Enum):
    INCOME_STATEMENT = 'IncomeStatement'
    BALANCE_SHEET = 'BalanceSheet'
    CASH_FLOW = 'CashFlowStatement'
    DISCLOSURE = 'Disclosure'


class MissingDataPolicy(str, Enum):
    RETURN_NULL = 'ReturnNull'
    USE_FALLBACK_TAG = 'UseFallbackTag'
    RAISE_ERROR = 'RaiseError'


class SignNormalization(str, Enum):
    AS_REPORTED = 'AsReported'
    ABSOLUTE = 'Absolute'
    NEGATE = 'Negate'


class XBRLTag(SchemaModel):
    Taxonomy: str = 'us-gaap'
    TagName: str
    TagDescription: str
    HeuristicPriority: int = Field(ge=1)
    FinancialStatement: FinancialStatementType
    PeriodType: XBRLPeriodType
    ExpectedUnit: str = 'USD'
    SignRule: SignNormalization = SignNormalization.AS_REPORTED
    SelectionLogic: str
    ApplicabilityConditions: list[str] = Field(default_factory=list)
    Evidence: list[str] = Field(default_factory=list)

    @computed_field
    @property
    def QualifiedTagName(self) -> str:
        return f'{self.Taxonomy}:{self.TagName}'


class XBRLTimePeriodRequirement(SchemaModel):
    Period: TimePeriod
    NumberOfQuarters: int = Field(ge=1)
    PeriodType: XBRLPeriodType
    Aggregation: AggregationMethod
    QuarterOffset: int = Field(default=0, ge=0)
    RequiredObservations: int = Field(default=1, ge=1)
    ConvertYTDToDiscreteQuarter: bool = False
    RequireConsecutiveQuarters: bool = True
    RequireFiscalPeriodAlignment: bool = True
    AsOfFilingDateOnly: bool = True
    PeriodSelectionLogic: str


class XBRLCalculationComponent(SchemaModel):
    ComponentName: str
    VariableName: str = Field(pattern=r'^[A-Za-z_][A-Za-z0-9_]*$')
    Description: str
    AlternativeTags: list[XBRLTag] = Field(min_length=1)
    TimePeriodRequirement: XBRLTimePeriodRequirement
    MissingPolicy: MissingDataPolicy = MissingDataPolicy.USE_FALLBACK_TAG
    TagSelectionLogic: str

    @model_validator(mode='after')
    def validate_tag_priorities(self):
        priorities = [tag.HeuristicPriority for tag in self.AlternativeTags]
        if len(priorities) != len(set(priorities)):
            raise ValueError('Heuristic priorities must be unique within a component.')
        return self


class XBRLCalculationLogic(SchemaModel):
    Formula: str = Field(description='Declarative expression using component variables; never execute with eval().')
    CalculationDescription: str
    CalculationSteps: list[str] = Field(min_length=1)
    RequiredQuarters: int = Field(ge=1)
    OutputUnit: str
    OutputMultiplier: float = 1.0
    DecimalPrecision: int = Field(default=4, ge=0, le=12)
    HandleDivisionByZero: Literal['ReturnNull', 'RaiseError'] = 'ReturnNull'
    MissingComponentPolicy: Literal['ReturnNull', 'RaiseError'] = 'ReturnNull'
    ValidationRules: list[str] = Field(default_factory=list)
    Assumptions: list[str] = Field(default_factory=list)


class XBRLFinding(SchemaModel):
    XBRLFindingId: str = Field(default_factory=new_id)
    SourceMetricFindingId: str
    MetricName: str
    MetricDescription: str
    MetricAliases: list[str] = Field(default_factory=list)
    CalculationComponents: list[XBRLCalculationComponent] = Field(min_length=1)
    CalculationLogic: XBRLCalculationLogic
    ResolutionConfidence: float = Field(ge=0, le=1)
    Evidence: list[str] = Field(default_factory=list)
    ResolutionNotes: list[str] = Field(default_factory=list)
    Status: MetricResolutionStatus = MetricResolutionStatus.RESOLVED
    CreatedBy: str = 'XBRLResolverAgent'
    CreatedAt: datetime = Field(default_factory=utc_now)
    DefinitionVersion: int = Field(default=1, ge=1)

    @model_validator(mode='after')
    def validate_components(self):
        names = [c.VariableName for c in self.CalculationComponents]
        if len(names) != len(set(names)):
            raise ValueError('Calculation variables must be unique.')
        required = max(c.TimePeriodRequirement.NumberOfQuarters + c.TimePeriodRequirement.QuarterOffset for c in self.CalculationComponents)
        if self.CalculationLogic.RequiredQuarters < required:
            raise ValueError('Insufficient declared quarters.')
        return self


class MetricSaveResult(SchemaModel):
    XBRLFindingId: str
    MetricName: str
    SavedSuccessfully: bool
    StoredMetricId: str | None = None
    ErrorMessage: str | None = None


class XBRLResolverAgentOutput(SchemaModel):
    InquiryId: str
    XBRLFindings: list[XBRLFinding] = Field(default_factory=list)
    ErrorFindings: list[ErrorFinding] = Field(default_factory=list)
    SaveResults: list[MetricSaveResult] = Field(default_factory=list)
    ResponseMessage: str

    @computed_field
    @property
    def ResolvedMetricCount(self) -> int:
        return len(self.XBRLFindings)

    @computed_field
    @property
    def SavedMetricCount(self) -> int:
        return sum(r.SavedSuccessfully for r in self.SaveResults)


# Coordinator contract
class BeeAICoordinatorOutput(SchemaModel):
    InquiryId: str
    ErrorFindings: list[ErrorFinding] = Field(default_factory=list)
    SearchFindings: list[SearchFinding] = Field(default_factory=list)
    MetricFindings: list[MetricFinding] = Field(default_factory=list)
    LogicalOperator: LogicalOperator = LogicalOperator.AND
    PortfolioType: PortfolioType = PortfolioType.BALANCED
    ResponseMessage: str | None = None

    @computed_field
    @property
    def HasRankingCriteria(self) -> bool:
        return any(f.Type == 'Ranking' for f in self.SearchFindings)

    @computed_field
    @property
    def RequiresXBRLResolution(self) -> bool:
        return bool(self.MetricFindings)

    @computed_field
    @property
    def HasErrors(self) -> bool:
        return bool(self.ErrorFindings)

    @computed_field
    @property
    def CanSearch(self) -> bool:
        return self.HasRankingCriteria and not self.HasErrors and not self.RequiresXBRLResolution

    @model_validator(mode='after')
    def enforce_ranking_requirement(self):
        if not self.HasRankingCriteria and not any(e.Type == FindingType.RANKING for e in self.ErrorFindings):
            self.ErrorFindings.append(ErrorFinding(Type=FindingType.RANKING, Code=ErrorCode.MISSING_RANKING, ErrorMessage='Specify at least one ranking criterion with a threshold.'))
        for metric in self.MetricFindings:
            if not any(e.Code == ErrorCode.UNKNOWN_METRIC and e.RequestedValue == metric.MetricName for e in self.ErrorFindings):
                self.ErrorFindings.append(ErrorFinding(Type=FindingType.METRIC, Code=ErrorCode.UNKNOWN_METRIC, RequestedValue=metric.MetricName, ErrorMessage=f'{metric.MetricName} is not currently available for searching.'))
        return self


# Instrument search contracts
class InstrumentSearchAgentInput(SchemaModel):
    InquiryId: str
    SearchFindings: list[SearchFinding] = Field(min_length=1)
    LogicalOperator: LogicalOperator = LogicalOperator.AND
    PortfolioType: PortfolioType = PortfolioType.BALANCED
    Limit: int = Field(default=100, ge=1, le=5000)
    Offset: int = Field(default=0, ge=0)
    SortColumn: str | None = None
    SortDescending: bool = True

    @model_validator(mode='after')
    def validate_search(self):
        if not any(f.Type == 'Ranking' for f in self.SearchFindings):
            raise ValueError('Instrument search requires a ranking criterion.')
        return self


class QueryParameter(SchemaModel):
    ParameterName: str
    ParameterValue: str | int | float | bool


class InstrumentSearchQuery(SchemaModel):
    TableName: Literal['InstrumentRankingAndAnalysis'] = 'InstrumentRankingAndAnalysis'
    SQLQuery: str
    Parameters: list[QueryParameter] = Field(default_factory=list)
    QueryDescription: str
    ExpectedColumns: list[str] = Field(min_length=1)
    ReadOnly: Literal[True] = True
    MaxResults: int = Field(default=100, ge=1, le=5000)


class InstrumentSearchResult(SchemaModel):
    Instrument: str
    InstrumentName: str | None = None
    InstrumentType: str | None = None
    Sector: str | None = None
    Industry: str | None = None
    TechnicalRank: float | None = None
    FundamentalRank: float | None = None
    QualitativeRank: float | None = None
    TechnicalOutlook: RankingOutlook | None = None
    FundamentalOutlook: RankingOutlook | None = None
    QualitativeOutlook: RankingOutlook | None = None
    MetricValues: dict[str, float | str | None] = Field(default_factory=dict)
    DataAsOf: datetime | None = None

    @computed_field
    @property
    def ResearchURL(self) -> str:
        return 'https://www.tradelyticsninja.com/Research?' + urlencode({'Instrument': self.Instrument, 'Underlying': self.Instrument, 'StrategyType': 'DurationPlacement'})


class InstrumentSearchAgentOutput(SchemaModel):
    InquiryId: str
    SearchQuery: InstrumentSearchQuery | None = None
    Instruments: list[InstrumentSearchResult] = Field(default_factory=list)
    ErrorFindings: list[ErrorFinding] = Field(default_factory=list)
    ResponseMessage: str
    QueryExecutionId: str | None = None
    ExecutionTimeMilliseconds: float | None = Field(default=None, ge=0)
    TotalMatchingInstruments: int | None = Field(default=None, ge=0)
    HasMoreResults: bool = False

    @computed_field
    @property
    def ReturnedInstrumentCount(self) -> int:
        return len(self.Instruments)


class UserInquiryResponse(SchemaModel):
    InquiryId: str
    SessionId: str
    Status: ResponseStatus
    ResponseMessage: str
    ErrorFindings: list[ErrorFinding] = Field(default_factory=list)
    SearchFindings: list[SearchFinding] = Field(default_factory=list)
    Instruments: list[InstrumentSearchResult] = Field(default_factory=list)
    NewlyResolvedMetrics: list[str] = Field(default_factory=list)
    NewlySavedMetrics: list[str] = Field(default_factory=list)
    AvailableMetrics: list[str] = Field(default_factory=list)
    AvailableSectors: list[str] = Field(default_factory=list)
    AvailableRankingTypes: list[RankingType] = Field(default_factory=list)
    RequiresUserInput: bool = False
    ResponseTimestamp: datetime = Field(default_factory=utc_now)

    @computed_field
    @property
    def InstrumentCount(self) -> int:
        return len(self.Instruments)


# Additional MCP tool contracts
class XBRLTagSearchInput(SchemaModel):
    FinancialConcept: str
    Taxonomy: str = 'us-gaap'
    StatementType: FinancialStatementType | None = None
    Limit: int = Field(default=20, ge=1, le=100)


class XBRLTagCoverageInput(SchemaModel):
    QualifiedTagNames: list[str] = Field(min_length=1)
    NumberOfQuarters: int = Field(default=20, ge=1)


class XBRLTagCoverageResult(SchemaModel):
    QualifiedTagName: str
    InstrumentsWithTag: int = Field(ge=0)
    TotalEligibleInstruments: int = Field(ge=0)
    QuartersAvailable: int = Field(ge=0)

    @model_validator(mode='after')
    def validate_counts(self):
        if self.InstrumentsWithTag > self.TotalEligibleInstruments:
            raise ValueError('Tag coverage cannot exceed eligible instruments.')
        return self

    @computed_field
    @property
    def CoveragePercentage(self) -> float:
        return self.InstrumentsWithTag / self.TotalEligibleInstruments * 100 if self.TotalEligibleInstruments else 0.0


class MetricDefinitionValidationResult(SchemaModel):
    MetricName: str
    IsValid: bool
    Errors: list[str] = Field(default_factory=list)
    Warnings: list[str] = Field(default_factory=list)
    SampleInstrumentsTested: int = Field(default=0, ge=0)


class SaveXBRLFindingsInput(SchemaModel):
    XBRLFindings: list[XBRLFinding] = Field(min_length=1)
    InitialAvailability: Literal['Pending'] = 'Pending'


class SaveXBRLFindingsOutput(SchemaModel):
    SaveResults: list[MetricSaveResult]
