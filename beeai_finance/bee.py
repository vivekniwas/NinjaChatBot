from beeai_framework.agents.requirement import RequirementAgent
from beeai_framework.backend import ChatModel
from beeai_framework.tools.mcp import MCPTool
from mcp.client.streamable_http import streamablehttp_client
from config import env

async def structured(prompt, schema, model, allowed_tools=()):
    tools=[]
    if allowed_tools:
        tools=await MCPTool.from_client(streamablehttp_client(env('MCP_URL','http://127.0.0.1:8001/mcp')))
        tools=[t for t in tools if t.name in allowed_tools]
    agent=RequirementAgent(llm=ChatModel.from_name(model),tools=tools)
    result=await agent.run(prompt,expected_output=schema)
    return schema.model_validate(result.output_structured)
