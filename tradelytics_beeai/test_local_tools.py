import os
import tempfile
import unittest
from unittest.mock import patch
from local_tools import call_tool
from pydantic import ValidationError

class NativeToolsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {'TRADELYTICS_DEMO':'1','DEMO_REGISTRY_PATH':self.tmp.name+'/registry.sqlite'})
        self.env.start(); self.addCleanup(self.env.stop)

    async def test_catalog(self):
        self.assertEqual((await call_tool('GetAvailableSectors'))[0]['SectorName'],'Semiconductors')

    async def test_xbrl(self):
        self.assertTrue(await call_tool('SearchXBRLTags', {'request':{'FinancialConcept':'cash flow'}}))

    async def test_search(self):
        result = await call_tool('SearchInstruments', {'request':{'InquiryId':'test','SearchFindings':[
            {'Type':'Ranking','Ranking':'Fundamental','ColumnName':'FundamentalOutlook','Criteria':'=','Threshold':'Exceptional'},
            {'Type':'Sector','SectorNames':['Semiconductors']}]}})
        self.assertEqual([x['Instrument'] for x in result['Instruments']], ['DEMO1'])

    async def test_missing_rank(self):
        with self.assertRaises(ValidationError):
            await call_tool('SearchInstruments', {'request':{'InquiryId':'test','SearchFindings':[{'Type':'Sector','SectorNames':['Semiconductors']}]}})

if __name__ == '__main__':
    unittest.main()
