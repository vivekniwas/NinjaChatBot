from datetime import date
from mcp.server.fastmcp import FastMCP
from repository import repository
from schemas import MetricDefinition
from config import env
mcp=FastMCP('tradelytics',host='127.0.0.1',port=8001)

@mcp.tool()
def get_catalog() -> dict:
    """Return authoritative sectors, categories and implemented metric registry."""
    return repository().catalog()

@mcp.tool()
def screen_universe(as_of: str) -> list[dict]:
    """Retrieve the complete point-in-time instrument universe; caller evaluates predicates."""
    return [x.model_dump(mode='json') for x in repository().universe(date.fromisoformat(as_of))]

@mcp.tool()
def get_xbrl_facts(symbol: str, as_of: str, tags: list[str]) -> list[dict]:
    """Retrieve cleaned facts available by as_of; empty tags returns all facts."""
    return [x.model_dump(mode='json') for x in repository().facts(symbol,date.fromisoformat(as_of),tags)]

@mcp.tool()
def register_discovered_metric(definition: dict) -> dict:
    """Save a proposed metric for human review, never publish it."""
    return repository().register(MetricDefinition.model_validate(definition))

if __name__=='__main__': mcp.run(transport='streamable-http')
