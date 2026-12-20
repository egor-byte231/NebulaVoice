import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from aiohttp.test_utils import AioHTTPTestCase
from nebulla_monitor_server import Redactor,parse_journal,scope_matches,stats,make_app,LogBuffer
from nebulla_monitor_events import record_command,command_middleware,monitor_send

class MonitorTests(unittest.TestCase):
    def test_redact_and_preserve_traceback(self):
        with tempfile.TemporaryDirectory() as d:
            env=Path(d)/".env"
            env.write_text("BOT_TOKEN=12345678:abcdefghijklmnopqrstuv\nGROQ_API_KEY=very_secret_key123\n")
            redact=Redactor(env,("owner_monitor_secret",))
            raw="ERROR:root:Groq failed 12345678:abcdefghijklmnopqrstuv very_secret_key123 owner_monitor_secret\nTraceback (most recent call last):\nValueError: unexpected"
            event=parse_journal({"MESSAGE":raw},redact)
            self.assertEqual(event["category"],"ai")
            self.assertEqual(event["level"],"error")
            self.assertIn("Traceback",event["message"])
            self.assertIn("ValueError: unexpected",event["message"])
            for secret in ("abcdefghijklmnopqrstuv","very_secret_key123","owner_monitor_secret"):
                self.assertNotIn(secret,event["message"])
            self.assertIn("ordinary log",parse_journal({"MESSAGE":"ordinary log"},redact)["message"])
            self.assertTrue(scope_matches(event,"errors_ai"))
            self.assertFalse(scope_matches(event,"errors_bot"))
    def test_command_and_ai_events(self):
        msg=lambda obj:{"MESSAGE":"INFO:nebulla.monitor:NEBULLA_MONITOR "+json.dumps(obj)}
        api=parse_journal(msg(dict(kind="api",route="Groq 1",status="HTTP 503",ms=50)))
        self.assertEqual(api["level"],"error");self.assertTrue(scope_matches(api,"errors_ai"))
        cmd=parse_journal(msg(dict(kind="command",chat=-3,command="анрег",status="failed",ms=100)))
        self.assertTrue(scope_matches(cmd,"groups"));self.assertTrue(scope_matches(cmd,"errors_bot"))
    def test_stats_readonly_and_counter(self):
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/"state.db"; cmd=Path(d)/"events.db"
            with sqlite3.connect(db) as con:
                con.execute("CREATE TABLE text_usage(day,route,tokens,attempts)")
                con.execute("INSERT INTO text_usage VALUES(date('now'),'Groq 1',300,2)")
            record_command(-3,"калл","replied",0.1,cmd)
            record_command(-3,"калл","silent",0.1,cmd)
            data=stats(db,cmd)
            self.assertEqual(next(row for row in data["models"] if row["name"]=="Groq 1")["tokens"],300)
            self.assertEqual(data["groups"][0]["received"],2)
            self.assertEqual(data["groups"][0]["replied"],1)
            self.assertIn("performance",data["unavailable"])
    def test_ring_gap(self):
        async def run():
            ring=LogBuffer(2)
            for i in range(3):await ring.add({"i":i})
            self.assertEqual(ring.initial(ring.cursor(0)),(1,True))
            batch,lost=await ring.batch(0)
            self.assertTrue(lost);self.assertEqual(len(batch),2)
        asyncio.run(run())

class HttpTests(AioHTTPTestCase):
    async def get_application(self):
        self.temp=tempfile.TemporaryDirectory()
        self.token="a"*64; self.headers={"Authorization":"Bearer "+self.token}
        return make_app(self.token,Path(self.temp.name)/"state.db",Path(self.temp.name)/"commands.db",collect=False)
    async def asyncTearDown(self):
        await super().asyncTearDown()
        self.temp.cleanup()
    async def test_auth_and_range(self):
        for endpoint in ("/v1/snapshot","/v1/logs","/v1/history"):
            async with self.client.get(endpoint) as response:self.assertEqual(response.status,401)
        async with self.client.get("/v1/snapshot",headers=self.headers) as response:
            self.assertEqual(response.status,200);data=await response.json();self.assertIn("system",data)
        async with self.client.get("/v1/history?scope=all&since=1000&until=999",headers=self.headers) as response:
            self.assertEqual(response.status,400)

if __name__=="__main__":unittest.main()
