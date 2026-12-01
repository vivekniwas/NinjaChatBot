from decimal import Decimal

def combine(values, mode):
    if not values: return True
    if mode=='AND': return False if False in values else None if None in values else True
    return True if True in values else None if None in values else False

def category_match(instrument, criterion):
    c=next((x for x in instrument.categories if x['category'].casefold()==criterion.category.casefold() and x['assessment'].casefold()==criterion.assessment.casefold()),None)
    if c is None: return None
    tests=[]
    if criterion.outlooks: tests.append(c.get('outlook') in criterion.outlooks if c.get('outlook') is not None else None)
    for name in ('rank','score'):
        t=getattr(criterion,name)
        if t: tests.append(t.matches(Decimal(str(c[name])) if c.get(name) is not None else None))
    return combine(tests,'AND')

def predicate(instrument,intent,resolved):
    checks=[category_match(instrument,c) for c in intent.categories]
    checks.extend(m.threshold.matches(instrument.metrics.get(resolved.get(m.name,''))) for m in intent.metrics)
    return combine(checks,intent.join)
