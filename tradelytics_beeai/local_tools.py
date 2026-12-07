"""Native tool binding and validated direct dispatch; no transport required."""
import asyncio
import inspect
import json
from typing import get_type_hints
from pydantic import TypeAdapter
from tools import TOOL_FUNCTIONS
from diagnostics import emit
import time

async def call_tool(name: str, arguments: dict | None = None):
    fn = TOOL_FUNCTIONS[name]
    bound = inspect.signature(fn).bind(**(arguments or {}))
    bound.apply_defaults()
    hints = get_type_hints(fn)
    kwargs = {k: TypeAdapter(hints[k]).validate_python(v) for k, v in bound.arguments.items()}
    emit(f'Tool: {name} started', tool=name)
    start = time.monotonic()
    try:
        result = json.loads(await asyncio.to_thread(fn, **kwargs))
    except Exception:
        emit(f'Tool: {name} failed', tool=name)
        raise
    emit(f'Tool: {name} completed', tool=name, seconds=round(time.monotonic()-start,2), result=result)
    return result


def native_tools(names: set[str]):
    from beeai_framework.tools import tool
    return [tool(TOOL_FUNCTIONS[name]) for name in sorted(names)]
