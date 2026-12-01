from decimal import Decimal
from datetime import date
import pytest
from schemas import Intent, Threshold, MetricDefinition, CalculationPlan
from calculation import evaluate,calculate
from screening import combine
from repository import DemoRepository

def test_intent():
    assert Intent().missing()
    assert Threshold(op='GT',value=25).matches(Decimal(26))
    assert combine([False,None],'AND') is False
    assert combine([False,None],'OR') is None

def test_formula():
    assert evaluate('(a-b)/c*100',dict(a=Decimal(100),b=Decimal(40),c=Decimal(200)))==30
    with pytest.raises(ValueError): evaluate('__import__("os")',{})

def test_evidence():
    d=MetricDefinition(metric_id='FCF',name='FCF Margin',description='demo',unit='PERCENT',period='ANNUAL',variables={'a':['us-gaap:NetCashProvidedByUsedInOperatingActivities'],'b':['us-gaap:PaymentsToAcquirePropertyPlantAndEquipment'],'c':['us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax']},formula='(a-b)/c*100',calculation_logic='demo',period_alignment_logic='same year')
    facts=DemoRepository().facts('DEMOA',date(2026,12,1),[])
    p=CalculationPlan(symbol='DEMOA',metric_id='FCF',fact_ids={k:next(f.fact_id for f in facts if f.tag==v[0]) for k,v in d.variables.items()})
    result=calculate(d,p,facts,date(2026,12,1))
    assert result.value==30 and len(result.evidence)==3
    assert calculate(d,p,facts,date(2025,12,31)).value is None
