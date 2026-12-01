import json
from datetime import date
from schemas import Intent, Instrument, DiscoveryRequest, ResearchResponse
from state import State
from bee import structured
from mcp_client import call
from acp_client import delegate
from screening import predicate
from config import env

async def process(query):
    state=State(); previous=state.get(query.conversation_id)
    catalog=await call('get_catalog')
    intent=await structured('''Merge the user message into prior intent. Preserve unmodified filters, remove filters explicitly removed, reset on a new search. Do not invent sectors, thresholds or outlooks. Resolve sector/category names against catalog. Keep ambiguous terms in unresolved. Clear resolved terms. Use catalog unit/period defaults for implemented metrics; otherwise ask if ambiguous. SCREEN requires sectors or explicit all sectors and category criteria or metric thresholds. ANALYZE requires symbols; use prior results only if explicitly supplied in prior state. Use a single AND or OR across predicates; flag mixed expressions as unresolved. For general health analysis request reasonable explicitly described metrics without thresholds. Prior: '''+previous.model_dump_json()+' Catalog: '+json.dumps(catalog)+' User message: '+json.dumps(query.query_text),Intent,env('RESEARCH_MODEL','ollama:granite4.1:8b'),('get_catalog',))
    # Authoritative sector/category validation independent of the LLM.
    valid={s.casefold() for s in catalog['sectors']}
    intent.unresolved += ['Unknown sector: '+s for s in intent.sectors if s.casefold() not in valid]
    if intent.all_sectors and intent.sectors: intent.unresolved.append('all sectors versus selected sectors')
    valid_categories={(c['assessment'].casefold(),c['category'].casefold()) for c in catalog['categories']}
    intent.unresolved += ['Unknown category: '+c.category for c in intent.categories if (c.assessment.casefold(),c.category.casefold()) not in valid_categories]
    if intent.mode=='ANALYZE' and not intent.metrics: intent.unresolved.append('financial metrics to analyze')
    state.save(query.conversation_id,intent)
    def response(status,text,**kwargs): return ResearchResponse(conversation_id=query.conversation_id,status=status,intent=intent,response_text=text,**kwargs)
    if missing:=intent.missing(): return response('CLARIFY','Please clarify: '+ '; '.join(dict.fromkeys(missing)))
    as_of=intent.as_of or date.today()
    rows=[Instrument.model_validate(r) for r in await call('screen_universe',as_of=str(as_of))]
    rows=[r for r in rows if r.instrument_type in intent.instrument_types and (intent.mode=='ANALYZE' or intent.all_sectors or r.sector.casefold() in {s.casefold() for s in intent.sectors}) and (not intent.symbols or r.symbol.upper() in {s.upper() for s in intent.symbols})]
    resolved={}; missing_metrics=[]
    for m in intent.metrics:
        entry=next((x for x in catalog['metrics'] if m.name.casefold() in {x['name'].casefold(),*(a.casefold() for a in x.get('aliases',[]))} and m.unit==x['unit'] and m.period==x['period']),None)
        if entry and intent.mode=='SCREEN': resolved[m.name]=entry['id']
        else: missing_metrics.append(m)
    # Unknown predicates remain None; only definitely false candidates can be removed.
    if intent.mode=='SCREEN': rows=[r for r in rows if predicate(r,intent,resolved) is not False]
    discovery=None; registrations=[]
    if missing_metrics and rows:
        stock_symbols=[r.symbol for r in rows if r.instrument_type=='STOCK']
        if stock_symbols:
            discovery=await delegate(DiscoveryRequest(symbols=stock_symbols,metrics=missing_metrics,as_of=as_of,question=intent.question))
            for d in discovery.definitions:
                if not any(d.name.casefold() in {x['name'].casefold(), *(a.casefold() for a in x.get('aliases',[]))} and d.unit==x['unit'] and d.period==x['period'] for x in catalog['metrics']):
                    try: registrations.append(await call('register_discovered_metric',definition=d.model_dump(mode='json')))
                    except Exception as e: registrations.append({'metric_id':d.metric_id,'status':'FAILED','error':type(e).__name__})
                for m in missing_metrics:
                    if m.name.casefold()==d.name.casefold() and m.unit==d.unit and m.period==d.period: resolved[m.name]='dynamic:'+d.metric_id
                for r in rows:
                    c=next((c for c in discovery.calculations if c.symbol==r.symbol and c.metric_id==d.metric_id and not c.error),None)
                    if c: r.metrics['dynamic:'+d.metric_id]=c.value
    if intent.mode=='ANALYZE':
        return response('PARTIAL' if not discovery or discovery.warnings or not discovery.calculations or any(c.error for c in discovery.calculations) else 'COMPLETE',discovery.narrative if discovery else 'No supported corporate XBRL candidates.',instruments=rows[:intent.limit],discovery=discovery,registrations=registrations,evaluated=len(rows))
    evaluated=[(r,predicate(r,intent,resolved)) for r in rows]
    matches=[r for r,p in evaluated if p is True]; unknown=sum(p is None for r,p in evaluated)
    return response('PARTIAL' if unknown else 'COMPLETE',f'{len(matches)} confirmed matches; {unknown} indeterminate candidates.',instruments=sorted(matches,key=lambda r:r.symbol)[:intent.limit],discovery=discovery,registrations=registrations,evaluated=len(rows),indeterminate=unknown,total_matches=len(matches))
