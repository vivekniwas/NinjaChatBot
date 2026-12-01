"""Demo fixture and Athena integration boundary. All demo numbers are fictional."""
import json, hashlib, sqlite3, time
from datetime import date
from config import env
from schemas import Instrument, Fact, MetricDefinition

class DemoRepository:
    def catalog(self):
        return {'sectors':['Semiconductors','Technology'],'categories':[{'assessment':'Fundamental','category':'Growth'},{'assessment':'Fundamental','category':'Quality'}], 'metrics':[{'name':'FCF Margin','id':'FCF_MARGIN','unit':'PERCENT','period':'ANNUAL'}]}
    def universe(self,as_of):
        if as_of < date(2026,3,1): return []
        return [Instrument(symbol=s,sector='Semiconductors',instrument_type='STOCK',categories=[{'assessment':'Fundamental','category':'Growth','outlook':o,'rank':r,'score':str(r/100)}],metrics={'FCF_MARGIN':m}) for s,o,r,m in [('DEMOA','Exceptional',98,30),('DEMOB','Good',60,15)]]
    def facts(self,symbol,as_of,tags):
        values={'NetCashProvidedByUsedInOperatingActivities':100,'LongTermDebtCurrent':20,'LongTermDebtNoncurrent':80,'RevenueFromContractWithCustomerExcludingAssessedTax':200,'PaymentsToAcquirePropertyPlantAndEquipment':40}
        if as_of<date(2026,3,1) or symbol not in ('DEMOA','DEMOB'): return []
        return [Fact(fact_id=f'{symbol}:{t}',symbol=symbol,tag='us-gaap:'+t,value=v,unit='USD',start=date(2025,1,1) if t not in ('LongTermDebtCurrent','LongTermDebtNoncurrent') else None,end=date(2025,12,31),filed=date(2026,3,1),accession='DEMO-FILING') for t,v in values.items() if not tags or 'us-gaap:'+t in tags]
    def register(self,definition):
        payload=definition.model_dump_json(); key=definition_key(definition)
        with sqlite3.connect(env('DISCOVERY_DB','discovery.sqlite')) as c:
            c.execute('CREATE TABLE IF NOT EXISTS discoveries (id TEXT PRIMARY KEY, payload TEXT, requests INTEGER)')
            c.execute('INSERT INTO discoveries VALUES (?,?,1) ON CONFLICT(id) DO UPDATE SET requests=requests+1',(key,payload))
        return {'id':key,'status':'PENDING_REVIEW'}

def definition_key(d):
    # Stable semantic key; production registry should additionally reconcile aliases and equivalent formulas.
    raw=json.dumps({'name':d.name.casefold().strip(),'unit':d.unit,'period':d.period,'variables':d.variables,'formula':d.formula},sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()

class AthenaRepository:
    """Expected normalized adapter views are specified in sql/contract.sql."""
    def __init__(self):
        import boto3
        self.client=boto3.client('athena',region_name=env('AWS_REGION','us-east-1'))
    def query(self,sql,params=()):
        args=dict(QueryString=sql,QueryExecutionContext={'Database':env('ATHENA_DATABASE','research')},WorkGroup=env('ATHENA_WORKGROUP','primary'),ResultConfiguration={'OutputLocation':env('ATHENA_OUTPUT')})
        if params: args['ExecutionParameters']=list(params)
        q=self.client.start_query_execution(**args)['QueryExecutionId']
        deadline=time.monotonic()+120
        while True:
            s=self.client.get_query_execution(QueryExecutionId=q)['QueryExecution']['Status']
            if s['State']=='SUCCEEDED': break
            if s['State'] in ('FAILED','CANCELLED'): raise RuntimeError(s.get('StateChangeReason','Athena failed'))
            if time.monotonic()>deadline:
                self.client.stop_query_execution(QueryExecutionId=q); raise TimeoutError('Athena timeout')
            time.sleep(.5)
        rows=[]; first=True
        for page in self.client.get_paginator('get_query_results').paginate(QueryExecutionId=q):
            names=[x['Name'] for x in page['ResultSet']['ResultSetMetadata']['ColumnInfo']]
            for row in page['ResultSet']['Rows']:
                if first: first=False; continue
                rows.append(dict(zip(names,[x.get('VarCharValue') for x in row['Data']])))
        return rows
    @staticmethod
    def literal(s): return "'"+str(s).replace("'","''")+"'"
    def catalog(self):
        rows=self.query('SELECT payload FROM tn_catalog')
        if len(rows)!=1: raise ValueError('Expected one catalog record')
        return json.loads(rows[0]['payload'])
    def universe(self,as_of):
        rows=self.query('SELECT payload FROM (SELECT payload, row_number() OVER (PARTITION BY symbol ORDER BY snapshot_date DESC) AS rn FROM tn_instrument_snapshots WHERE snapshot_date <= CAST(? AS DATE)) WHERE rn=1',(self.literal(as_of),))
        return [Instrument.model_validate_json(r['payload']) for r in rows]
    def facts(self,symbol,as_of,tags):
        sql='SELECT payload FROM tn_xbrl_facts WHERE symbol = ? AND filed_date <= CAST(? AS DATE) AND period_end <= CAST(? AS DATE)'
        params=[self.literal(symbol),self.literal(as_of),self.literal(as_of)]
        if tags:
            sql+=' AND tag IN ('+','.join('?' for _ in tags)+')'; params.extend(self.literal(t) for t in tags)
        return [Fact.model_validate_json(r['payload']) for r in self.query(sql,params)]
    def register(self,definition):
        # Athena execution parameters are limited to WHERE clauses; use safely escaped literals for MERGE.
        key=definition_key(definition); k=self.literal(key); p=self.literal(definition.model_dump_json())
        self.query(f"MERGE INTO financial_metric_discovery t USING (SELECT {k} AS id, {p} AS payload) s ON t.id=s.id WHEN MATCHED THEN UPDATE SET request_count=t.request_count+1,last_requested_at=current_timestamp WHEN NOT MATCHED THEN INSERT (id,payload,status,request_count,first_requested_at,last_requested_at) VALUES (s.id,s.payload,'PENDING_REVIEW',1,current_timestamp,current_timestamp)")
        return {'id':key,'status':'PENDING_REVIEW'}

def repository(): return AthenaRepository() if env('DATA_BACKEND','demo')=='athena' else DemoRepository()
