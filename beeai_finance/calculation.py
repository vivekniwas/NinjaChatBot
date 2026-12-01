import ast
from decimal import Decimal, localcontext
from schemas import Calculation, Operand

def evaluate(expression, variables):
    if len(expression)>500: raise ValueError('formula too long')
    tree=ast.parse(expression,mode='eval')
    if sum(1 for _ in ast.walk(tree))>100: raise ValueError('formula too complex')
    def visit(n):
        if isinstance(n,ast.Name) and n.id in variables: return variables[n.id]
        if isinstance(n,ast.Constant) and type(n.value) in (int,float): return Decimal(str(n.value))
        if isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.UAdd,ast.USub)):
            x=visit(n.operand); return -x if isinstance(n.op,ast.USub) else x
        if isinstance(n,ast.BinOp):
            a,b=visit(n.left),visit(n.right)
            if isinstance(n.op,ast.Add): return a+b
            if isinstance(n.op,ast.Sub): return a-b
            if isinstance(n.op,ast.Mult): return a*b
            if isinstance(n.op,ast.Div): return a/b
        raise ValueError('unsupported arithmetic')
    with localcontext() as ctx:
        ctx.prec=38
        result=visit(tree.body)
        if not result.is_finite(): raise ValueError('nonfinite result')
        return result

def calculate(definition, plan, facts, as_of):
    result=Calculation(symbol=plan.symbol,metric_id=definition.metric_id,unit=definition.unit,formula=definition.formula)
    try:
        if set(plan.fact_ids)!=set(definition.variables): raise ValueError('missing/extra operands')
        by_id={f.fact_id:f for f in facts}
        chosen={}
        for variable,fid in plan.fact_ids.items():
            f=by_id[fid]
            if f.symbol!=plan.symbol or f.filed>as_of or f.end>as_of or f.tag not in definition.variables[variable]: raise ValueError('invalid fact provenance')
            chosen[variable]=f
        # Conservative demo: only aligned, single-fact operands; no YTD reconstruction or prior-period ratios.
        if len({f.end for f in chosen.values()})!=1: raise ValueError('unaligned dates')
        durations=[f for f in chosen.values() if f.start]
        if len({f.start for f in durations})>1: raise ValueError('unaligned duration')
        for f in durations:
            days=(f.end-f.start).days+1
            if definition.period in ('ANNUAL','TTM') and not 350<=days<=380: raise ValueError('not an annual duration')
            if definition.period=='QUARTERLY' and not 75<=days<=105: raise ValueError('not a quarterly duration')
        if len({f.unit for f in chosen.values()})!=1: raise ValueError('mixed units unsupported in demo')
        result.evidence=[Operand(variable=k,fact=f) for k,f in chosen.items()]
        result.value=evaluate(definition.formula,{k:f.value for k,f in chosen.items()})
    except (ValueError,KeyError,ArithmeticError,SyntaxError) as exc: result.error=str(exc)
    return result
