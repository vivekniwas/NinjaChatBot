from fastapi import FastAPI
from schemas import UserInQuery, ResearchResponse
from research_agent import process
from state import State
import logging
app=FastAPI(title='Tradelytics Ninja Research')

@app.post('/chat',response_model=ResearchResponse)
async def chat(query: UserInQuery):
    try: return await process(query)
    except Exception:
        logging.exception('Research request failed')
        return ResearchResponse(conversation_id=query.conversation_id,status='ERROR',intent=State().get(query.conversation_id),response_text='Research request failed; inspect server logs.')
