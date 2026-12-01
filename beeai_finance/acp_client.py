from acp_sdk.client import Client
from acp_sdk.models import Message, MessagePart
from schemas import DiscoveryResponse
from config import env

async def delegate(request):
    async with Client(base_url=env('ACP_URL','http://127.0.0.1:8002')) as client:
        run=await client.run_sync(agent='financial_analysis',input=[Message(parts=[MessagePart(content=request.model_dump_json(),content_type='application/json')])])
        if not run.output: raise RuntimeError('ACP returned no output')
        return DiscoveryResponse.model_validate_json(run.output[-1].parts[0].content)
