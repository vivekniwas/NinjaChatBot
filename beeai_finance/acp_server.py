from acp_sdk.models import Message, MessagePart
from acp_sdk.server import Server, Context
from schemas import DiscoveryRequest
from finance_agent import analyze
server=Server()

@server.agent()
async def financial_analysis(input: list[Message], context: Context):
    """Discover financial metrics and calculate them from normalized XBRL."""
    request=DiscoveryRequest.model_validate_json(input[-1].parts[0].content)
    result=await analyze(request)
    yield Message(parts=[MessagePart(content=result.model_dump_json(),content_type='application/json')])

if __name__=='__main__': server.run(host='127.0.0.1',port=8002)
