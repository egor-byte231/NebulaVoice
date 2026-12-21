import sqlite3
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

    def test_routes_are_opt_in_and_share_pacing(self):
        for route in AETHER_ROUTES:
            name=route[0]
            self.assertIsNone(new_text_config(route,{'AETHERCOMPUTEE_API_KEY':'test'})[0])
            env={'AETHERCOMPUTEE_API_KEY':'test','AETHERCOMPUTEE_FREE_PLAN_CONFIRMED':'1'}
            self.assertEqual(new_text_config(route,env),('test',route[2],route[3]))
            self.assertFalse(user_traffic_allowed(name,env))
            self.assertEqual(provider_pace(name),('AetherComputee',12.1))
            self.assertEqual(set(rate_limit_routes(name)),set(self.names))
            env['AETHERCOMPUTEE_USER_TRAFFIC']='1'
            self.assertTrue(user_traffic_allowed(name,env))
