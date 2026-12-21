import ast
import asyncio
import logging
import sqlite3
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
import nebulla_text_recovery as r
from nebulla_text_diagnostics import DiagnosticProgress
from nebulla_text_providers import NEW_ROUTE_NAMES, provider_pace


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE text_last_status (route TEXT PRIMARY KEY,status TEXT,ts REAL)')
        self.db.execute('CREATE TABLE text_usage (day TEXT,route TEXT,tokens INTEGER,attempts INTEGER)')
        r.init(self.db)

    def test_schedule_persists_and_backs_off(self):
        self.db.execute('INSERT INTO text_last_status VALUES (?,?,?)',('a','Timeout',1000)); self.db.commit()
        self.assertFalse(r.due(self.db,'a',1299)[0]); self.assertTrue(r.due(self.db,'a',1300)[0])
        self.assertTrue(r.scope_ready(self.db,'A',1300,'day'))
        r.claim(self.db,'a','A',1300,'day')
        r.finish(self.db,'a',1320,'error')
        self.assertFalse(r.scope_ready(self.db,'A',1599,'day'))
        self.assertTrue(r.scope_ready(self.db,'A',1600,'day'))
        self.assertFalse(r.due(self.db,'a',1919)[0]); self.assertTrue(r.due(self.db,'a',1920)[0])
        r.claim(self.db,'a','A',1920,'day');r.finish(self.db,'a',1921,'error')
        r.init(self.db)
        self.assertTrue(r.due(self.db,'a',3121)[0]); self.assertFalse(r.due(self.db,'a',3120)[0])
        r.reset_verified(self.db,'a')
        self.assertTrue(r.due(self.db,'a',1922)[0])

    def test_scope_and_daily_quota(self):
        now=10000
        for i in range(r.DAILY_PROBE_CAP): r.claim(self.db,str(i),'A',now+i*300,'d')
        self.assertFalse(r.scope_ready(self.db,'A',now+24*300,'d'))
        self.assertTrue(r.scope_ready(self.db,'A',now+24*300,'next'))
        self.db.execute("INSERT INTO text_usage VALUES ('1970-01-01','SandBase one',0,199)")
        self.assertFalse(r.quota_room(self.db,'SandBase',now))

    async def test_real_monitor_recovers_only_eligible_and_idle(self):
        name='SandBase GLM 5.3 Flash'; other='SandBase DeepSeek V4.1 Flash'
        states={name:False,other:False}
        async def probe(routes,p,automatic=False):
            self.assertTrue(automatic)
            self.assertEqual(routes[0][0],name)
            states[name]=True;p.set(name,'ok','HTTP 200')
        gate=SimpleNamespace(active=1,waiting=0)
        probe=AsyncMock(side_effect=probe)
        ns=dict(logging=logging,text_diagnose_lock=asyncio.Lock(),azure_text_gate=gate,time=time,text_day=lambda:'2026-12-21',
                TEXT_ROUTES=[(name,),(other,)],NEW_ROUTE_NAMES=NEW_ROUTE_NAMES,user_traffic_allowed=lambda n:n==name,
                text_route_verified=lambda n:states[n],text_recovery=r,db=self.db,text_config=lambda x:('key','https://api.invalid','model'),
                blocked=lambda x:0,provider_pace=provider_pace,DiagnosticProgress=DiagnosticProgress,text_diagnose_provider=probe)
        tree=ast.parse(Path(__file__).with_name('main.py').read_text())
        node=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='text_recovery_once')
        exec(compile(ast.Module(body=[node],type_ignores=[]),'<monitor>','exec'),ns)
        await ns['text_recovery_once']();probe.assert_not_awaited()
        gate.active=0
        await ns['text_recovery_once']();probe.assert_awaited_once()
        self.assertTrue(states[name]);self.assertFalse(states[other])
        await ns['text_recovery_once']();probe.assert_awaited_once()
