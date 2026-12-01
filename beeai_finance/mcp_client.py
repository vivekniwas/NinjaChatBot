import json
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from config import env

async def call(name, **args):
    async with streamablehttp_client(env('MCP_URL','http://127.0.0.1:8001/mcp')) as (r,w,_):
        async with ClientSession(r,w) as session:
            await session.initialize()
            result=await session.call_tool(name,args)
            if result.isError: raise RuntimeError(f'MCP {name} failed: {result.content}')
            # FastMCP wraps non-object returns in a result property.
            data=result.structuredContent
            if data is not None:
                return data.get('result',data) if isinstance(data,dict) else data
            texts=[x.text for x in result.content if x.type=='text']
            if len(texts)==1: return json.loads(texts[0])
            return [json.loads(x) for x in texts]
