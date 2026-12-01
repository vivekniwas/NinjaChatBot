from datetime import date
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)

class UserInQuery(Model):
    conversation_id: str = Field(min_length=1)
    query_text: str = Field(min_length=1)

class Threshold(Model):
    op: Literal['GT','GTE','LT','LTE','EQ','BETWEEN']
    value: Decimal
    upper: Decimal | None = None
    @model_validator(mode='after')
    def check(self):
        if self.op == 'BETWEEN':
            if self.upper is None or self.upper < self.value: raise ValueError('invalid range')
        elif self.upper is not None: raise ValueError('unexpected upper')
        return self
    def matches(self, x: Decimal | None):
        if x is None: return None
        if self.op == 'BETWEEN': return self.value <= x <= self.upper
        return {'GT':x>self.value,'GTE':x>=self.value,'LT':x<self.value,'LTE':x<=self.value,'EQ':x==self.value}[self.op]

class CategoryFilter(Model):
    assessment: str
    category: str
    outlooks: list[Literal['Exceptional','Very Good','Good','Bad']] = Field(default_factory=list)
    rank: Threshold | None = None
    score: Threshold | None = None
    @model_validator(mode='after')
    def check(self):
        if not (self.outlooks or self.rank or self.score): raise ValueError('empty category filter')
        return self

class MetricFilter(Model):
    name: str
    unit: str | None = None
    period: Literal['ANNUAL','TTM','QUARTERLY','POINT_IN_TIME'] | None = None
    threshold: Threshold | None = None

class Intent(Model):
    mode: Literal['SCREEN','ANALYZE'] = 'SCREEN'
    sectors: list[str] = Field(default_factory=list)
    all_sectors: bool = False
    instrument_types: list[Literal['STOCK','ETF']] = Field(default_factory=lambda:['STOCK','ETF'])
    symbols: list[str] = Field(default_factory=list)
    categories: list[CategoryFilter] = Field(default_factory=list)
    metrics: list[MetricFilter] = Field(default_factory=list)
    join: Literal['AND','OR'] = 'AND'
    question: str = ''
    unresolved: list[str] = Field(default_factory=list)
    as_of: date | None = None
    limit: int = Field(default=25, ge=1, le=100)
    def missing(self):
        missing = list(self.unresolved)
        if self.mode == 'SCREEN':
            if not (self.sectors or self.all_sectors): missing.append('sectors')
            if not (self.categories or self.metrics): missing.append('category outlooks or metric thresholds')
        elif not self.symbols: missing.append('symbol')
        for m in self.metrics:
            if not m.unit or not m.period or (self.mode=='SCREEN' and m.threshold is None): missing.append(m.name+' unit/period/threshold')
        return missing

class Instrument(Model):
    symbol: str
    sector: str
    instrument_type: Literal['STOCK','ETF']
    categories: list[dict] = Field(default_factory=list)
    metrics: dict[str, Decimal | None] = Field(default_factory=dict)

class MetricDefinition(Model):
    metric_id: str
    name: str
    description: str
    unit: str
    period: Literal['ANNUAL','TTM','QUARTERLY','POINT_IN_TIME']
    variables: dict[str,list[str]] # ordered alternative tags; not additive
    formula: str
    calculation_logic: str
    period_alignment_logic: str
    limitations: list[str] = Field(default_factory=list)
    applicable_instrument_types: list[Literal['STOCK','ETF']] = Field(default_factory=lambda:['STOCK'])

class Fact(Model):
    fact_id: str
    symbol: str
    tag: str
    value: Decimal
    unit: str
    start: date | None = None
    end: date
    filed: date
    accession: str

class Operand(Model):
    variable: str
    fact: Fact

class CalculationPlan(Model):
    symbol: str
    metric_id: str
    fact_ids: dict[str,str]

class Calculation(Model):
    symbol: str
    metric_id: str
    value: Decimal | None = None
    unit: str
    formula: str
    evidence: list[Operand] = Field(default_factory=list)
    error: str | None = None

class DiscoveryRequest(Model):
    symbols: list[str]
    metrics: list[MetricFilter]
    as_of: date
    question: str = ''

class Proposal(Model):
    definitions: list[MetricDefinition]
    unresolved: list[str] = Field(default_factory=list)

class Plans(Model):
    plans: list[CalculationPlan]

class Narrative(Model):
    narrative: str

class DiscoveryResponse(Model):
    definitions: list[MetricDefinition]
    calculations: list[Calculation]
    narrative: str
    warnings: list[str] = Field(default_factory=list)

class ResearchResponse(Model):
    conversation_id: str
    status: Literal['CLARIFY','COMPLETE','PARTIAL','ERROR']
    intent: Intent
    response_text: str
    instruments: list[Instrument] = Field(default_factory=list)
    discovery: DiscoveryResponse | None = None
    registrations: list[dict] = Field(default_factory=list)
    evaluated: int = 0
    indeterminate: int = 0
    total_matches: int = 0
