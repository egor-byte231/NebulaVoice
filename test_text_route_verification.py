"""Ensure unavailable new models stay out of user traffic until a real successful call."""
import ast
import asyncio
import logging
import sqlite3
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from nebulla_text_providers import NEW_ROUTE_NAMES, NEW_TEXT_ROUTES
from nebulla_text_stats import model_stats
from nebulla_text_diagnostics import response_error_label


class Response:
    def __init__(self,status,body=None):
        self.status=status
        self.body=body
        self.content=self
    async def read(self,n):
        return b'{}'
    async def json(self):
        return self.body


class Session:
    def __init__(self,response):
        self.response=response
    @asynccontextmanager
    async def post(self,*args,**kwargs):
        if isinstance(self.response,Exception):
            raise self.response
        yield self.response


class VerificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.scope=dict(db=self.db,NEW_ROUTE_NAMES=NEW_ROUTE_NAMES,asyncio=asyncio,time=time,logging=logging,
                        asynccontextmanager=asynccontextmanager,response_error_label=response_error_label,text_day=lambda:'today')
        names={'ensure_text_performance','ensure_text_verification','text_route_verified','text_set_verified','measured_text_post'}
        for node in ast.parse(Path(__file__).with_name('main.py').read_text()).body:
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name in names:
                exec(compile(ast.Module(body=[node],type_ignores=[]),'main.py','exec'),self.scope)
        self.scope['ensure_text_performance']()
        self.scope['ensure_text_verification']()
        self.name=NEW_TEXT_ROUTES[0][0]
        self.ready=self.scope['text_route_verified']

    async def call(self,result):
        async with self.scope['measured_text_post'](Session(result),self.name,'https://api.invalid') as response:
            return response.status

    async def test_unverified_to_live_then_failed_then_recovery(self):
        self.assertFalse(self.ready(self.name))
        self.assertTrue(self.ready('Groq 1'))
        await self.call(Response(404))
        self.assertFalse(self.ready(self.name))
        success=Response(200,{'choices':[{'message':{'content':'OK'},'finish_reason':'stop'}]})
        await self.call(success)
        self.assertTrue(self.ready(self.name))
        await self.call(Response(429))
        self.assertTrue(self.ready(self.name))
        with self.assertRaises(asyncio.TimeoutError):
            await self.call(asyncio.TimeoutError())
        self.assertFalse(self.ready(self.name))
        self.scope['ensure_text_verification']()
        self.assertFalse(self.ready(self.name))
        await self.call(success)
        self.assertTrue(self.ready(self.name))
        await self.call(Response(200,{'choices':[{'message':{'content':''},'finish_reason':'length'}]}))
        self.assertTrue(self.ready(self.name))
        self.assertEqual(self.db.execute('SELECT status FROM text_last_status WHERE route=?',(self.name,)).fetchone()[0],
                         'HTTP 200 · вичерпано ліміт генерації')
        self.scope['text_set_verified'](self.name,False)
        await self.call(Response(200,{'choices':[{'message':{'content':'partial'},'finish_reason':'max_tokens'}]}))
        self.assertFalse(self.ready(self.name))

    def test_existing_success_migrates_but_explicit_failure_preserved(self):
        self.db.execute('INSERT INTO text_last_status VALUES (?,?,?)',(self.name,'HTTP 200 · OK',time.time()))
        self.scope['ensure_text_verification']()
        self.assertTrue(self.ready(self.name))
        self.scope['text_set_verified'](self.name,False)
        self.scope['ensure_text_verification']()
        self.assertFalse(self.ready(self.name))

    async def test_silvr_rollout_quarantine_runs_only_once(self):
        self.name='SilvR DeepSeek V4 Pro'
        success=Response(200,{'choices':[{'message':{'content':'OK'},'finish_reason':'stop'}]})
        await self.call(success)
        self.assertTrue(self.ready(self.name))
        # Simulate the first startup of this release on an existing DB.
        with self.db:
            self.db.execute('DELETE FROM text_verification_migrations')
        self.scope['ensure_text_verification']()
        self.assertFalse(self.ready(self.name))
        with self.assertRaises(asyncio.TimeoutError):
            await self.call(asyncio.TimeoutError())
        self.assertFalse(self.ready(self.name))
        await self.call(success)
        self.assertTrue(self.ready(self.name))
        self.scope['ensure_text_verification']()
        self.assertTrue(self.ready(self.name))

    def test_panel_marks_unverified(self):
        rows=model_stats(NEW_TEXT_ROUTES,{}, {}, {}, lambda r:('key',r[2],r[3]),
                         lambda _:20,lambda _:True,0,verified=self.ready)
        self.assertEqual(rows[0]['state'],'unverified')


if __name__=='__main__':
    unittest.main()
