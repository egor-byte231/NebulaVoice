import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import nebulla_social as social


class CaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('CREATE TABLE mini_events(author INTEGER,kind TEXT,at INTEGER)')
        self.app = SimpleNamespace(query=self.query,owner_id=42)
        self.enterContext(patch.object(social,'rp_photo_path',return_value=Path(__file__)))
        self.enterContext(patch.object(social,'item_path',return_value=Path(__file__)))
        self.enterContext(patch.dict(social.SHOP))
        self.enterContext(patch.dict(social.SHOP_CATEGORIES))
        self.initial = await self.api('view')
        self.skin = self.initial['roulettes'][0]['items'][0]['id']

    async def query(self,sql,params=()):
        with self.db:
            return [dict(row) for row in self.db.execute(sql,params).fetchall()]

    async def api(self,op,key='rp-wheel:1'):
        response = await social.social_api(self.app,10,{'op':op,'id':key})
        return json.loads(response.body)

    def grant(self,n):
        self.db.execute('INSERT INTO social_ledger(uid,delta) VALUES (10,?)',(n,))

    async def test_ten_identical(self):
        self.grant(1800)
        with patch.object(social.secrets,'randbelow',return_value=99), patch.object(social.secrets,'choice',return_value=self.skin) as choose:
            first=await self.api('buy_bulk')
            second=await self.api('buy_bulk')
        self.assertEqual(choose.call_count,20)
        self.assertEqual([x['repeat'] for x in first['case_draws']], [False]+[True]*9)
        self.assertEqual([x['repeat'] for x in second['case_draws']], [True]*10)
        self.assertEqual([first['balance'],second['balance']],[900,0])
        self.assertEqual([i['count'] for i in second['inventory'] if i['id']==self.skin],[1])

    async def test_coins(self):
        self.grant(100)
        with patch.object(social.secrets,'randbelow',return_value=19):
            result=await self.api('buy')
        self.assertEqual(result['case_draws'],[{'coins':200}])
        self.assertEqual(result['balance'],200)
        self.assertFalse(any(i['owned'] for i in result['roulettes'][0]['items']))

    async def test_mixed(self):
        self.grant(900)
        with patch.object(social.secrets,'randbelow',side_effect=[0,12,18,20,20,20,20,20,20,20]), patch.object(social.secrets,'choice',return_value=self.skin):
            result=await self.api('buy_bulk')
        self.assertEqual(result['balance'],350)
        self.assertEqual(result['case_draws'][:3],[{'coins':50},{'coins':100},{'coins':200}])
        self.assertEqual(sum(d.get('repeat',False) for d in result['case_draws']),6)

    async def test_funds(self):
        self.grant(899)
        with patch.object(social.secrets,'randbelow',return_value=19):
            result=await self.api('buy_bulk')
        self.assertEqual(result['case_draws'],[])
        self.assertEqual(result['balance'],899)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM social_ledger').fetchone()[0],1)

    async def test_old_legend_and_selection(self):
        self.grant(1000)
        skin='legend:обійняти'
        self.db.execute('INSERT INTO social_ledger VALUES(NULL,10,?,?,-500)',('purchase:'+skin,skin))
        self.db.execute("INSERT INTO social_rp_selection VALUES(10,'обійняти','rp:обійняти')")
        with patch.object(social.secrets,'randbelow',return_value=25), patch.object(social.secrets,'choice',return_value=skin):
            result=await self.api('buy','legend-wheel:1')
        self.assertEqual(result['balance'],0)
        self.assertEqual(result['case_draws'],[dict(item=skin,repeat=True)])
        self.assertEqual(self.db.execute('SELECT item FROM social_rp_selection').fetchone()[0],'rp:обійняти')

    async def test_full_collection(self):
        for i in self.initial['roulettes'][0]['items']:
            self.db.execute('INSERT INTO social_ledger(uid,item,delta) VALUES (10,?,-100)',(i['id'],))
        self.grant(1700)
        with patch.object(social.secrets,'randbelow',return_value=30):
            result=await self.api('buy')
        self.assertTrue(result['case_draws'][0]['repeat'])
        self.assertEqual(result['balance'],0)
