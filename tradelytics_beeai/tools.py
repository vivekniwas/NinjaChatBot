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


def data(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode='json', round_trip=True)
    if isinstance(value, list):
        return [data(v) for v in value]
    return value

def encode(value):
    return json.dumps(data(value), allow_nan=False)


class AthenaRepository:
    """Production integration seam. Implement using read-only Athena queries and a
    separately authorized Iceberg registry writer. Never interpolate untrusted SQL.
    Use Glue catalog metadata, Athena execution parameters and bounded polling.
    """
    def sectors(self):
        raise NotImplementedError('TODO: fetch canonical sectors and aliases')
    def metrics(self):
        raise NotImplementedError('TODO: fetch published and pending metric registry entries')
    def rankings(self):
        raise NotImplementedError('TODO: fetch ranking scales, columns and outlooks')
    def tags(self):
        raise NotImplementedError('TODO: fetch searchable XBRL taxonomy metadata')
    def coverage(self, request):
        raise NotImplementedError('TODO: count distinct eligible instruments and quarters by tag')
    def facts(self, tags, instruments, quarters):
        raise NotImplementedError('TODO: return bounded as-of financial fact samples')
    def search(self, query, request):
        raise NotImplementedError('TODO: translate compiled query to Athena dialect, bind values, execute and map rows')
    def save(self, finding):
        raise NotImplementedError('TODO: idempotent Iceberg MERGE into pending metric registry; return actual receipt')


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
    def search(self, query, request):
        with closing(sqlite3.connect(':memory:')) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('''CREATE TABLE InstrumentRankingAndAnalysis (Instrument TEXT, InstrumentName TEXT, Sector TEXT, TechnicalRank REAL, QualitativeRank REAL, FundamentalRank REAL, TechnicalOutlook TEXT, QualitativeOutlook TEXT, FundamentalOutlook TEXT, ReturnOnEquityTTM REAL)''')
            db.executemany('INSERT INTO InstrumentRankingAndAnalysis VALUES (?,?,?,?,?,?,?,?,?,?)', [
                ('DEMO1','Synthetic Instrument One','Semiconductors',9,8,9,'Exceptional','Very Good','Exceptional',25),
                ('DEMO2','Synthetic Instrument Two','Semiconductors',6,7,7,'Good','Good','Good',12),
                ('DEMO3','Synthetic Instrument Three','Financials',8,8,9,'Very Good','Very Good','Exceptional',22),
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

def GetInstrumentRankingSchema() -> str:
    """Return allowed columns for InstrumentRankingAndAnalysis."""
    repo = repository()
    return encode({'TableName':'InstrumentRankingAndAnalysis', 'Columns': list(dict.fromkeys(['Instrument','InstrumentName','Sector'] + [r.ColumnName for r in repo.rankings()] + [m.ColumnName for m in repo.metrics() if m.Availability == MetricAvailability.AVAILABLE]))})

def SearchXBRLTags(request: XBRLTagSearchInput) -> str:
    """Find candidate taxonomy concepts; demo uses simple token matching."""
    words = set(re.findall(r'[a-z]+', request.FinancialConcept.lower()))
    rows = [t for t in repository().tags() if t['Taxonomy'] == request.Taxonomy and (request.StatementType is None or t['FinancialStatement'] == request.StatementType.value)]
    def score(t):
        return len(words & set(re.findall(r'[a-z]+', t['TagDescription'].lower())))
    return encode([t for t in sorted(rows,key=score,reverse=True) if score(t)>0][:request.Limit])

def GetXBRLTagDefinition(Taxonomy: str, TagName: str) -> str:
    """Return exact taxonomy metadata, or null if absent."""
    return encode(next((t for t in repository().tags() if t['Taxonomy']==Taxonomy and t['TagName']==TagName), None))

def GetXBRLTagCoverage(request: XBRLTagCoverageInput) -> str:
    """Return instrument and quarter coverage statistics."""
    return encode(repository().coverage(request))

def GetXBRLFactsSample(QualifiedTagNames: list[str], Instruments: list[str], NumberOfQuarters: int = 4) -> str:
    """Return bounded financial fact samples. Demo contains no actual facts."""
    if not 1 <= NumberOfQuarters <= 40 or len(QualifiedTagNames)>30 or len(Instruments)>10:
        raise ValueError('Fact sample exceeds limits')
    return encode(repository().facts(QualifiedTagNames, Instruments, NumberOfQuarters))


def validate_metric(finding: XBRLFinding) -> MetricDefinitionValidationResult:
    """Structural and taxonomy validation only; no claim of accounting correctness."""
    errors = []
    names = {c.VariableName for c in finding.CalculationComponents}
    tags = {(t['Taxonomy'], t['TagName']):t for t in repository().tags()}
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
            known = tags.get((t.Taxonomy,t.TagName))
            if not known:
                errors.append(f'Unknown tag {t.QualifiedTagName}')
            elif known['PeriodType'] != t.PeriodType.value or t.PeriodType != c.TimePeriodRequirement.PeriodType or known['ExpectedUnit'] != t.ExpectedUnit:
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
    columns=list(dict.fromkeys(['Instrument','InstrumentName','Sector']+[r.ColumnName for r in ranks]))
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
            p,v=numeric(quote_identifier(m.ColumnName),f.Criteria,f.Threshold,f.UpperThreshold); other_parts.append(p); other_values.extend(v)
        elif isinstance(f,InstrumentSearchFinding):
            if any(not s or len(s)>64 for s in f.Instruments): raise ValueError('Invalid symbol')
            p,v=in_list('"Instrument"',f.Instruments); other_parts.append(p); other_values.extend(v)
    if not rank_parts: raise ValueError('Mandatory ranking missing')
    where=' AND '.join(['('+(' '+request.LogicalOperator.value+' ').join(rank_parts)+')',*other_parts])
    sql='SELECT '+', '.join(map(quote_identifier,columns))+' FROM "InstrumentRankingAndAnalysis" WHERE '+where+' ORDER BY "Instrument" LIMIT '+str(request.Limit)+' OFFSET '+str(request.Offset)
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
