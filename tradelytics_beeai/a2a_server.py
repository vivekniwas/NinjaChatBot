"""A2A 0.3 JSON-RPC server hosting three independently discoverable agents.
Uses a2a-sdk 0.3.x, not the incompatible 1.x server API.
Local development only; add authentication/TLS/authorization before exposure.
"""
import logging
import os
import uvicorn
from starlette.applications import Starlette
from starlette.routing import Mount
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore
from a2a.server.apps import A2AStarletteApplication
from a2a.types import AgentCard, AgentCapabilities, AgentSkill, UnsupportedOperationError
from a2a.utils import new_agent_text_message
from a2a.utils.errors import ServerError
from agents import BeeAICoordinator, XBRLResolverAgent, InstrumentSearchAgent, wire
from schemas import UserInquiry, XBRLResolverAgentInput, InstrumentSearchAgentInput
import json

A2A_BASE = os.getenv("A2A_BASE_URL", f"http://127.0.0.1:{os.getenv('A2A_PORT', '8002')}").rstrip("/")

class TradelyticsExecutor(AgentExecutor):
    def __init__(self, agent_type, input_type):
        self.agent_type=agent_type
        self.input_type=input_type
    async def execute(self, context: RequestContext, event_queue: EventQueue):
        request=self.input_type.model_validate_json(context.get_user_input())
        result=await self.agent_type().run(request)
        await event_queue.enqueue_event(new_agent_text_message(json.dumps(wire(result)), context_id=context.context_id))
    async def cancel(self, context: RequestContext, event_queue: EventQueue):
        # The synchronous message-only skeleton does not implement task cancellation.
        raise ServerError(error=UnsupportedOperationError())


def agent_app(role, name, description, agent_type, input_type):
    card=AgentCard(name=name, description=description, url=f'{A2A_BASE}/{role}/', version='0.1.0', default_input_modes=['text/plain'], default_output_modes=['text/plain'], capabilities=AgentCapabilities(streaming=False), skills=[AgentSkill(id=role,name=name,description=description,tags=['finance','tradelytics'],examples=[])])
    handler=DefaultRequestHandler(agent_executor=TradelyticsExecutor(agent_type,input_type),task_store=InMemoryTaskStore())
    return A2AStarletteApplication(agent_card=card,http_handler=handler).build()

app=Starlette(routes=[
    Mount('/coordinator',app=agent_app('coordinator','BeeAICoordinator','Validate inquiries and orchestrate other agents',BeeAICoordinator,UserInquiry)),
    Mount('/xbrl',app=agent_app('xbrl','XBRLResolverAgent','Resolve and save pending financial metric definitions',XBRLResolverAgent,XBRLResolverAgentInput)),
    Mount('/search',app=agent_app('search','InstrumentSearchAgent','Search validated instrument criteria',InstrumentSearchAgent,InstrumentSearchAgentInput)),
])

if __name__=='__main__':
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(app,host='127.0.0.1',port=int(os.getenv('A2A_PORT','8002')))
