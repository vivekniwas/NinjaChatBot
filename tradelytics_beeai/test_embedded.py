"""Offline regression tests: fake generation, real schemas and native tools."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from pydantic import BaseModel
from agents import BeeAICoordinator
from schemas import UserInquiry, ResponseStatus
from embedded_chat_model import EmbeddedChatModel
from embedded_llm import EmbeddedRuntime, Settings
from diagnostics import progress_scope

class FakeRuntime:
    settings=SimpleNamespace(iterations=3)
    def __init__(self, responses):
        self.responses=iter(responses)
        self.calls=[]
    async def generate(self,messages,schema=None):
        self.calls.append((messages,schema))
        return json.dumps(next(self.responses))

class Answer(BaseModel):
    answer: str

class EmbeddedTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{'TRADELYTICS_DEMO':'1','DEMO_REGISTRY_PATH':tmp.name+'/registry.sqlite'})
        env.start(); self.addCleanup(env.stop)

    async def test_full_coordinator_to_search(self):
        inquiry=UserInquiry(SessionId='test-session',InquiryText='Exceptional fundamental semiconductors')
        runtime=FakeRuntime([{'InquiryId':inquiry.InquiryId,'SearchFindings':[
            {'Type':'Ranking','Ranking':'Fundamental','ColumnName':'FundamentalOutlook','Criteria':'=','Threshold':'Exceptional'},
            {'Type':'Sector','SectorNames':['Semiconductors']}]}])
        events=[]
        with progress_scope(events.append):
            result=await BeeAICoordinator(EmbeddedChatModel(runtime)).run(inquiry)
        self.assertEqual(result.Status,ResponseStatus.SUCCESS)
        self.assertEqual([i.Instrument for i in result.Instruments],['DEMO1'])
        self.assertEqual(len(runtime.calls),1)
        self.assertTrue(any(e.get('tool')=='SearchInstruments' for e in events))

    async def test_coordinator_replaces_model_inquiry_id(self):
        inquiry=UserInquiry(SessionId='test-session',InquiryText='Exceptional fundamental semiconductors')
        runtime=FakeRuntime([{'InquiryId':'model-generated-id','SearchFindings':[
            {'Type':'Ranking','Ranking':'Fundamental','ColumnName':'FundamentalOutlook','Criteria':'=','Threshold':'Exceptional'},
            {'Type':'Sector','SectorNames':['Semiconductors']}]}])
        events=[]
        with progress_scope(events.append):
            result=await BeeAICoordinator(EmbeddedChatModel(runtime)).run(inquiry)
        self.assertEqual(result.Status,ResponseStatus.SUCCESS)
        self.assertEqual(result.InquiryId,inquiry.InquiryId)
        self.assertEqual([i.Instrument for i in result.Instruments],['DEMO1'])
        self.assertTrue(any(e['message']=='Replaced model InquiryId with request InquiryId' for e in events))

    async def test_xbrl_native_tool_observation(self):
        runtime=FakeRuntime([{'action':'tool','tool':'SearchXBRLTags','arguments_json':'{"request":{"FinancialConcept":"cash flow"}}'},
                             {'action':'final','tool':'','arguments_json':'{}'}, {'answer':'done'}])
        result=await EmbeddedChatModel(runtime).reason('test',{},Answer,{'SearchXBRLTags'},'XBRLResolverAgent')
        self.assertEqual(result.answer,'done')
        self.assertIn('Tool observation',str(runtime.calls[-1][0]))
        self.assertIn('NetCashProvided',str(runtime.calls[-1][0]))

    async def test_retry_invalid_output(self):
        runtime=FakeRuntime([{}, {'answer':'corrected'}])
        result=await EmbeddedChatModel(runtime).reason('test',{},Answer,set(),'BeeAICoordinator')
        self.assertEqual(result.answer,'corrected')
        self.assertEqual(len(runtime.calls),2)

    async def test_disallowed_tool(self):
        runtime=FakeRuntime([{'action':'tool','tool':'SaveXBRLFindings','arguments_json':'{}'},
                             {'action':'final','tool':'','arguments_json':'{}'}, {'answer':'done'}])
        await EmbeddedChatModel(runtime).reason('test',{},Answer,{'SearchXBRLTags'},'XBRLResolverAgent')
        self.assertIn('Tool is not allowed',str(runtime.calls[-1][0]))

    async def test_stream_aggregation(self):
        class FakeModel:
            def create_chat_completion(self,**kwargs):
                assert kwargs['stream']
                yield {'choices':[{'delta':{'content':'hello'}}]}
                yield {'choices':[{'delta':{'content':' world'},'finish_reason':'stop'}]}
        settings=Settings('fake',4096,2,0,128,5,3,None)
        with patch('embedded_llm._load',return_value=FakeModel()):
            self.assertEqual(await EmbeddedRuntime(settings).generate([{'role':'user','content':'hi'}]),'hello world')

if __name__=='__main__':
    unittest.main()
