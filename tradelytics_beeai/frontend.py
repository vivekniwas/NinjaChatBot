"""Streamlit UI: direct coordinator invocation and per-query live diagnostics."""
import asyncio
import logging
import os
import uuid
import streamlit as st
from agents import BeeAICoordinator
from diagnostics import progress_scope
from schemas import UserInquiry, UserInquiryResponse

logging.basicConfig(level=logging.INFO)

def submit(inquiry: UserInquiry, on_progress=None) -> UserInquiryResponse:
    async def run():
        with progress_scope(on_progress):
            return await BeeAICoordinator().run(inquiry)
    parsed = asyncio.run(run())
    if parsed.InquiryId != inquiry.InquiryId or parsed.SessionId != inquiry.SessionId:
        raise RuntimeError('Response correlation mismatch')
    return parsed

st.set_page_config(page_title='Tradelytics Ninja AI',layout='wide')
st.title('Tradelytics Ninja AI')
st.caption('Inference provider: '+os.getenv('LLM_PROVIDER','embedded')+' | Native Python tools')
if 'session_id' not in st.session_state:
    st.session_state.session_id=str(uuid.uuid4())
    st.session_state.previous_id=None
    st.session_state.response=None
    st.session_state.events=[]
with st.form('inquiry_form'):
    example=('Find semiconductor instruments with Exceptional Fundamental outlook and ROE greater than 20%.' if os.getenv('TRADELYTICS_DEMO')=='1'
             else 'Find Information Technology stocks with Exceptional Fundamental outlook and revenue growth above 20%.')
    text=st.text_area('Instrument inquiry',height=180,placeholder=example)
    show_results=st.checkbox('Show tool results in diagnostic trace (may contain sensitive data)',value=False)
    submitted=st.form_submit_button('Submit inquiry')
if submitted:
    st.session_state.response=None
    st.session_state.events=[]
    if not text.strip():
        st.warning('Please enter an inquiry.')
    else:
        try:
            inquiry=UserInquiry(SessionId=st.session_state.session_id,PreviousInquiryId=st.session_state.previous_id,InquiryText=text)
            with st.status('Processing inquiry...',expanded=True) as status:
                live=st.empty()
                def progress(event):
                    if not show_results:
                        event={k:v for k,v in event.items() if k!='result'}
                    st.session_state.events.append(event)
                    status.update(label=f"{event['elapsed']}s — {event['message']}")
                    live.code('\n'.join(f"{e['elapsed']:>6}s  {e['message']}" + (f" ({e['chunks']} chunks)" if 'chunks' in e else '') for e in st.session_state.events[-20:]),language=None)
                st.session_state.response=submit(inquiry,progress)
                st.session_state.previous_id=inquiry.InquiryId
                failed=st.session_state.response.Status.value == 'SystemError'
                # Also catch the explicit error event regardless of enum spelling.
                failed=failed or any('Coordinator failed' in e['message'] for e in st.session_state.events)
                status.update(label='Inquiry failed' if failed else 'Inquiry finished',state='error' if failed else 'complete')
        except Exception as exc:
            logging.exception('Inquiry failed')
            st.error(f'Unable to complete inquiry: {type(exc).__name__}: {exc}')
response=st.session_state.response
if response is not None:
    st.subheader('Response Message')
    st.text(response.ResponseMessage)
    for instrument in response.Instruments:
        label=f'{instrument.Instrument} — {instrument.InstrumentName or ""}'
        if instrument.Instrument.startswith('DEMO') and response.ResponseMessage.startswith('DEMO'):
            st.text(label+' (synthetic; no research page)')
        else:
            st.link_button(label,url=instrument.ResearchURL)
if st.session_state.events:
    with st.expander('Execution diagnostics'):
        st.json(st.session_state.events)
