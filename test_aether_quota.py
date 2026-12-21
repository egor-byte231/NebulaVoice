import sqlite3
import ast
import asyncio
import time
from pathlib import Path
import unittest
from datetime import datetime
import nebulla_aether_quota as q
from nebulla_text_providers import AETHER_ROUTES, new_text_config, user_traffic_allowed, provider_pace, rate_limit_routes

class AetherTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        q.init(self.db)
        self.now=datetime(2026,12,21,19,30,tzinfo=q.WARSAW)
        self.day=q.provider_day(self.now)
        self.names=[r[0] for r in AETHER_ROUTES]
        self.payload={'messages':[{'role':'user','content':'Привіт'}],'max_tokens':512}

    def test_calendar_and_summer_reminder(self):
        self.assertEqual(self.day,'2026-12-22')
        self.assertEqual(q.reminder(self.now),('2026-12-21','19:30',True))
        summer=datetime(2027,7,10,19,30,tzinfo=q.WARSAW)
        self.assertEqual(q.reminder(summer),('2027-07-10','20:30',False))
        self.assertIsNone(q.reminder(self.now.replace(hour=18)))
        self.assertEqual(q.provider_day(summer),'2027-07-10')
        self.assertLessEqual(q.DAILY_LIMIT*31,q.MONTHLY_LIMIT)
        self.assertLess(q.MONTHLY_LIMIT,50_000_000)

    def test_shared_daily_reservation_and_settlement(self):
        a,b=self.names[:2]
        amount=q.estimate(self.payload)
        self.db.execute('INSERT INTO aether_quota VALUES (?,?,?,?)',(self.day,a,q.DAILY_LIMIT-amount,1)); self.db.commit()
        hold=q.reserve(self.db,b,self.payload,self.now)
        with self.assertRaises(q.AetherBudgetExceeded): q.reserve(self.db,a,self.payload,self.now)
        q.settle(self.db,b,hold,{'total_tokens':50})
        self.assertEqual(q.totals(self.db,self.day)[0],q.DAILY_LIMIT-amount+50)
        q.settle(self.db,b,hold,None)
        self.assertEqual(q.totals(self.db,self.day)[0],q.DAILY_LIMIT-amount+50)

    def test_month_and_frontier_caps(self):
        a=self.names[0]
        self.db.execute('INSERT INTO aether_quota VALUES (?,?,?,?)',('2026-12-01',a,q.MONTHLY_LIMIT,1)); self.db.commit()
        with self.assertRaises(q.AetherBudgetExceeded): q.reserve(self.db,a,self.payload,self.now)
        self.db.execute('DELETE FROM aether_quota'); self.db.commit()
        f,g=sorted(q.FRONTIER)
        self.db.execute('INSERT INTO aether_quota VALUES (?,?,?,?)',(self.day,f,q.FRONTIER_LIMIT,1)); self.db.commit()
        with self.assertRaises(q.AetherBudgetExceeded): q.reserve(self.db,g,self.payload,self.now)
        q.reserve(self.db,a,self.payload,self.now)

    def test_unused_rollover_and_month_reset(self):
        q.start_account(self.db,'2026-12-01')
        a=self.names[0]
        self.db.execute('INSERT INTO aether_quota VALUES (?,?,?,?)',('2026-12-01',a,1_000_000,20))
        self.db.commit()
        d2=q.snapshot(self.db,'2026-12-02')
        self.assertEqual((d2['carry'],d2['limit']), (500_000,2_000_000))
        self.db.execute('INSERT INTO aether_quota VALUES (?,?,?,?)',('2026-12-02',a,1_000_000,20))
        self.db.commit()
        d3=q.snapshot(self.db,'2026-12-03')
        self.assertEqual((d3['carry'],d3['limit']), (1_000_000,2_500_000))
        d8=q.snapshot(self.db,'2026-12-08')
        self.assertEqual(d8['limit'],5_000_000)
        self.db.execute('INSERT INTO aether_quota VALUES (?,?,?,?)',('2026-12-08',a,5_000_000,50))
        self.db.commit()
        d8=q.snapshot(self.db,'2026-12-08')
        self.assertEqual((d8['remaining'],d8['carry_next']), (0,5_000_000))
        d9=q.snapshot(self.db,'2026-12-09')
        self.assertEqual((d9['carry'],d9['limit']), (5_000_000,5_000_000))
        end=q.snapshot(self.db,'2026-12-31')
        self.assertEqual(end['carry_next'],0)
        self.assertGreater(end['expiring'],0)
        new=q.snapshot(self.db,'2027-01-01')
        self.assertEqual((new['carry'],new['limit'],new['month_used']), (0,1_500_000,0))
        history=q.panel_snapshot(self.db,'2026-12-09')['history']
        self.assertEqual(history[0]['month_used'],1_000_000)
        self.assertEqual(history[1]['carry'],500_000)
        self.assertEqual(history[-1]['day'],'2026-12-09')

    def test_reserve_respects_rolled_limit_and_no_backdated_grants(self):
        q.start_account(self.db,'2026-12-22')
        self.assertEqual(q.snapshot(self.db,'2026-12-22')['limit'],1_500_000)
        q.start_account(self.db,'2026-12-23')
        self.assertEqual(q.snapshot(self.db,'2026-12-23')['limit'],3_000_000)
        a=self.names[0]
        now=datetime(2026,12,23,1,tzinfo=q.IST)
        amount=q.estimate(self.payload)
        self.db.execute('INSERT INTO aether_quota VALUES (?,?,?,?)',('2026-12-23',a,3_000_000-amount,10)); self.db.commit()
        q.reserve(self.db,a,self.payload,now)
        with self.assertRaises(q.AetherBudgetExceeded): q.reserve(self.db,a,self.payload,now)
        self.assertEqual(q.snapshot(self.db,'2026-12-24')['carry'],0)

    def test_routes_are_opt_in_and_share_pacing(self):
        for route in AETHER_ROUTES:
            name=route[0]
            self.assertIsNone(new_text_config(route,{'AETHERCOMPUTEE_API_KEY':'test'})[0])
            env={'AETHERCOMPUTEE_API_KEY':'test','AETHERCOMPUTEE_FREE_PLAN_CONFIRMED':'1'}
            self.assertEqual(new_text_config(route,env),('test',route[2],route[3]))
            self.assertFalse(user_traffic_allowed(name,env))
            self.assertEqual(provider_pace(name),('AetherComputee',0.0))
            self.assertEqual(set(rate_limit_routes(name)),set(self.names))
            env['AETHERCOMPUTEE_USER_TRAFFIC']='1'
            self.assertTrue(user_traffic_allowed(name,env))


class AetherPacingTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_fixed_rpm_and_shared_concurrency_gate(self):
        mod=ast.parse(Path(__file__).with_name('main.py').read_text())
        node=next(n for n in mod.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='text_api_pace')
        slots=asyncio.Semaphore(5)
        until=[0]
        ns={'aether_slots':slots,'blocked':lambda n:until[0],'time':time,'MUNITO_MODELS':{}}
        exec(compile(ast.Module(body=[node],type_ignores=[]),'<pace>','exec'),ns)
        pace=ns['text_api_pace']
        names=[r[0] for r in AETHER_ROUTES]
        # Thirty immediate admissions are not throttled by a minute counter.
        for i in range(30):
            self.assertTrue(await pace(names[i%5]))
        for _ in range(5): await slots.acquire()
        self.assertFalse(await pace(names[0]))
        slots.release()
        self.assertTrue(await pace(names[1]))
        until[0]=time.time()+30
        self.assertFalse(await pace(names[2]))
