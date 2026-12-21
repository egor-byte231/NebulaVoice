import sqlite3
import unittest
from datetime import datetime, timezone, timedelta
from nebulla_text_providers import MUNITO_MODELS, MUNITO_ROUTES, new_text_config, user_traffic_allowed, provider_pace, rate_limit_routes
import nebulla_munito_quota as q
from nebulla_text_diagnostics import classify_error

class MunitoTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        q.init(self.db)
        self.now=datetime(2026,12,21,23,59,tzinfo=timezone.utc)
        self.payload={'messages':[{'role':'user','content':'OK'}],'max_tokens':128}
    def test_separate_daily_limits(self):
        a,b=list(MUNITO_MODELS)[:2]
        r=q.reserve(self.db,a,self.payload,self.now)
        q.settle(self.db,a,r,{'total_tokens':50})
        self.assertEqual(q.used(self.db,a,q.day(self.now)),50)
        self.assertEqual(q.used(self.db,b,q.day(self.now)),0)
        q.mark_exhausted(self.db,a,q.day(self.now))
        with self.assertRaises(q.MunitoBudgetExceeded):
            q.reserve(self.db,a,self.payload,self.now)
        q.reserve(self.db,b,self.payload,self.now)
        q.reserve(self.db,a,self.payload,self.now+timedelta(minutes=1))
        self.assertEqual(q.reset_seconds(self.now),60)
    def test_config_pacing(self):
        self.assertEqual(sum(m[1] for m in MUNITO_MODELS.values()),18_000_000)
        for r in MUNITO_ROUTES:
            n=r[0]
            self.assertIsNone(new_text_config(r,{'MUNITO_API_KEY':'key'})[0])
            self.assertEqual(new_text_config(r,{'MUNITO_API_KEY':'key','MUNITO_FREE_PLAN_CONFIRMED':'1'}),('key',r[2],r[3]))
            self.assertFalse(user_traffic_allowed(n,{}))
            self.assertFalse(user_traffic_allowed(n,{'MUNITO_USER_TRAFFIC':'1'}))
            self.assertTrue(user_traffic_allowed(n,{'MUNITO_FREE_PLAN_CONFIRMED':'1'}))
            self.assertTrue(user_traffic_allowed(n,{'MUNITO_FREE_PLAN_CONFIRMED':'1','MUNITO_USER_TRAFFIC':'1'}))
            self.assertFalse(user_traffic_allowed(n,{'MUNITO_FREE_PLAN_CONFIRMED':'1','MUNITO_USER_TRAFFIC':'0'}))
            self.assertEqual(provider_pace(n),(n,60/MUNITO_MODELS[n][2]))
            self.assertEqual(rate_limit_routes(n),[n])
        self.assertEqual(classify_error(429,'free_daily_limit_exceeded'),'денна квота Munito вичерпана')
    def test_timeout_keeps_reservation(self):
        n=next(iter(MUNITO_MODELS))
        r=q.reserve(self.db,n,self.payload,self.now)
        q.settle(self.db,n,r,None)
        self.assertEqual(q.used(self.db,n,r[0]),r[1])
