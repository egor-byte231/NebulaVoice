import asyncio
from email.utils import parsedate_to_datetime
import logging
import math
import time
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock
import aiohttp
from test_public_access_regression import extract

class MusicRecovery(unittest.IsolatedAsyncioTestCase):
    def env(self):
        return extract('music_search.py',{'openverse_retry_delay','openverse'},dict(
            aiohttp=aiohttp,asyncio=asyncio,time=time,math=math,parsedate_to_datetime=parsedate_to_datetime,
            logging=logging,OpenverseBackoff=type('OpenverseBackoff',(RuntimeError,),{}),
            _OPENVERSE_LOCK=asyncio.Lock(),_openverse_retry_at=0.0,_openverse_failure=''))
    async def test_rate_limit_only_one_request_and_resumes(self):
        e=self.env()
        error=aiohttp.ClientResponseError(Obj(real_url='https://api.openverse.org/v1/audio/'),(),status=429,
                                         headers={'Retry-After':'1800'})
        request=AsyncMock(side_effect=error);e['_openverse_search']=request
        with self.assertLogs(level='WARNING') as logs:
            results=await asyncio.gather(*(e['openverse'](None,'song') for _ in range(4)),return_exceptions=True)
        request.assert_awaited_once()
        self.assertEqual(len(logs.output),1)
        self.assertIn('HTTP 429',logs.output[0])
        self.assertGreaterEqual(e['_openverse_retry_at']-time.monotonic(),1799)
        self.assertTrue(all(isinstance(x,e['OpenverseBackoff']) for x in results))
        e['_openverse_retry_at']=0;request.side_effect=None;request.return_value=['track']
        self.assertEqual(await e['openverse'](None,'song'),['track'])
    async def test_bad_request_does_not_block_unrelated_queries(self):
        e=self.env()
        err=aiohttp.ClientResponseError(Obj(real_url='https://api.openverse.org'),(),status=400)
        request=AsyncMock(side_effect=err);e['_openverse_search']=request
        with self.assertRaises(aiohttp.ClientResponseError): await e['openverse'](None,'bad')
        self.assertEqual(e['_openverse_retry_at'],0)
        request.side_effect=None;request.return_value=['track']
        self.assertEqual(await e['openverse'](None,'good'),['track'])
    async def test_transient_and_credential_backoff(self):
        e=self.env()
        for code,delay in ((401,900),(403,900),(503,60)):
            exc=aiohttp.ClientResponseError(Obj(real_url='https://api.openverse.org'),(),status=code)
            self.assertEqual(e['openverse_retry_delay'](exc),delay)
        self.assertEqual(e['openverse_retry_delay'](asyncio.TimeoutError()),30)

class RuntimeCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_init_failure_closes_both_sessions(self):
        calls=[]
        async def close_http(): calls.append('http')
        async def close_bot(): calls.append('bot')
        async def close_miniapp(): calls.append('miniapp')
        http=Obj(close=close_http)
        e=extract('main.py',{'main'},dict(aiohttp=Obj(ClientSession=lambda **kw:http,ClientTimeout=lambda **kw:None),
            asyncio=asyncio,local_initialize=AsyncMock(side_effect=ValueError('init failed')),
            miniapp=Obj(close=close_miniapp),bot=Obj(session=Obj(close=close_bot)),
            history_session=None,logging=logging))
        with self.assertRaisesRegex(ValueError,'init failed'): await e['main']()
        self.assertEqual(calls,['miniapp','http','bot'])
        self.assertIsNone(e['history_session'])
    async def test_bot_is_closed_even_if_http_close_fails(self):
        http=Obj(close=AsyncMock(side_effect=RuntimeError('close failed')))
        bot=Obj(session=Obj(close=AsyncMock()))
        e=extract('main.py',{'main'},dict(aiohttp=Obj(ClientSession=lambda **kw:http,ClientTimeout=lambda **kw:None),
            asyncio=asyncio,local_initialize=AsyncMock(side_effect=ValueError('init failed')),
            miniapp=Obj(close=AsyncMock()),bot=bot,history_session=None,logging=logging))
        with self.assertRaisesRegex(RuntimeError,'close failed'): await e['main']()
        bot.session.close.assert_awaited_once()
