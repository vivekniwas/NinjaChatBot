"""Optional MCP adapter; not required by the local application."""
import os
from mcp.server.fastmcp import FastMCP
from tools import TOOL_FUNCTIONS

mcp = FastMCP('Tradelytics', host='127.0.0.1', port=int(os.getenv('MCP_PORT','8001')), stateless_http=True, json_response=True)
for fn in TOOL_FUNCTIONS.values():
    mcp.tool()(fn)

if __name__ == '__main__':
    mcp.run(transport='streamable-http')
