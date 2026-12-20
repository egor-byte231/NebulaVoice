import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
import nebulla_monitor_events as monitor_events
from aiohttp.test_utils import AioHTTPTestCase
from nebulla_monitor_server import Redactor,parse_journal,scope_matches,stats,make_app,LogBuffer,journal_rows,JournalArchive,collect_journal
from nebulla_monitor_events import record_command,command_middleware,monitor_send
from nebulla_monitor_groups import record_activity,record_operation,record_ai,group_detail,_save_meta,day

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
    def test_maps_transport_errors_are_not_ai_errors(self):
        event=parse_journal({"MESSAGE":"WARNING:nebulla_maps:Nebulla Maps upstream network error provider=Transitous"})
        self.assertTrue(scope_matches(event,"errors_bot"))
        self.assertFalse(scope_matches(event,"errors_ai"))
        event=parse_journal({"MESSAGE":"WARNING:root:Audio provider groq1 failed: ValueError (API HTTP 400); trying another route"})
        self.assertTrue(scope_matches(event,"errors_ai"))
        self.assertFalse(scope_matches(event,"errors_bot"))

    def test_stable_journal_event_identity(self):
        row={"MESSAGE":"WARNING:root:retry","__REALTIME_TIMESTAMP":"1234567890000000","__CURSOR":"first"}
        event=parse_journal(row)
        self.assertEqual(event["journal_id"],parse_journal(dict(row))["journal_id"])
        self.assertNotEqual(event["journal_id"],parse_journal(dict(row,__CURSOR="second"))["journal_id"])
        self.assertEqual(event["journal_id"],parse_journal(dict(row,__CURSOR="last",_MONITOR_FIRST_CURSOR="first"))["journal_id"])
        self.assertNotIn("first",event["journal_id"])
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
    def test_group_periods_and_privacy(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)/"state.db"; events=Path(d)/"events.db"
            with sqlite3.connect(state) as con:
                con.execute("CREATE TABLE group_overview_daily(day,chat,voices,circles,requests)")
                con.execute("CREATE TABLE text_group_usage(day,chat,tokens)")
                con.execute("INSERT INTO group_overview_daily VALUES('2020-01-01',-3,2,1,5)")
                con.execute("INSERT INTO text_group_usage VALUES('2020-01-01',-3,100)")
            record_activity(-3,"Test group","testgroup",123,"message",path=events)
            record_activity(-3,"Test group","testgroup",123,"voice_received",path=events)
            record_activity(-3,"Test group","testgroup",456,"message",path=events)
            record_command(-3,"/game","replied",.1,events)
            record_operation(-3,"bans",path=events)
            record_ai(-3,dict(attempts=[1,2]),"Groq 1",events)
            _save_meta(-3,"Test group","testgroup",None,"photo",b'abc',events)
            daily=group_detail(state,events,-3,"day")
            alltime=group_detail(state,events,-3,"all")
            self.assertEqual(daily["totals"]["messages"],3)
            self.assertEqual(daily["totals"]["active_users"],2)
            self.assertEqual(daily["totals"]["game_commands"],1)
            self.assertEqual(daily["totals"]["bans"],1)
            self.assertEqual(daily["totals"]["requests"],0)
            self.assertEqual(alltime["totals"]["requests"],5)
            self.assertEqual(alltime["totals"]["tokens"],100)
            self.assertEqual(alltime["link"],"https://t.me/testgroup")
            self.assertNotIn("uid",json.dumps(alltime))
            self.assertIsNone(group_detail(state,events,-999,"week")["totals"]["messages"])
    def test_split_traceback_preserved_in_error_scope(self):
        async def run():
            stream=asyncio.StreamReader()
            lines=["WARNING:root:membership failed","Traceback (most recent call last):",
                   '  File "nebulla_mafia.py", line 100, in select_invite_members',
                   '    await bot.get_chat_member(chat,bot.id)',
                   'aiogram.exceptions.TelegramBadRequest: Telegram server says - chat not found',
                   "INFO:root:next event"]
            for i,line in enumerate(lines):
                stream.feed_data((json.dumps(dict(MESSAGE=line,_PID="1",__CURSOR=str(i)))+"\n").encode())
            stream.feed_eof()
            rows=[row async for row in journal_rows(stream)]
            self.assertEqual(len(rows),3)
            self.assertEqual(rows[1]["__CURSOR"],"4")
            event=parse_journal(rows[1])
            self.assertTrue(scope_matches(event,"errors_bot"))
            self.assertIn("chat not found",event["message"])
            self.assertIn("get_chat_member",event["message"])
            self.assertEqual(rows[2]["MESSAGE"],lines[-1])
        asyncio.run(run())

    def test_removed_bot_update_acknowledged_without_false_command_error(self):
        class FakeForbidden(Exception):
            def __init__(self,chat,message):
                self.method=SimpleNamespace(chat_id=chat)
                self.message=message
                super().__init__(message)
        class SendMessage:
            chat_id=-42
        async def run():
            with tempfile.TemporaryDirectory() as d:
                state=Path(d)/"state.db"
                with sqlite3.connect(state) as db:
                    db.execute("CREATE TABLE publication_membership(chat INTEGER PRIMARY KEY,present INTEGER)")
                    db.execute("INSERT INTO publication_membership VALUES(-42,1)")
                    db.execute("CREATE TABLE group_roster(chat INTEGER,user_id INTEGER)")
                    db.execute("INSERT INTO group_roster VALUES(-42,123)")
                real_mark=monitor_events.mark_group_departed
                event=SimpleNamespace(chat=SimpleNamespace(id=-42,type="supergroup",title="Test"),
                     from_user=SimpleNamespace(id=123,is_bot=False),content_type="text",text="!бан")
                error=FakeForbidden(-42,"Forbidden: bot was kicked from the supergroup chat")
                send=AsyncMock(side_effect=error)
                async def handler(event,data):
                    try: raise ValueError("Потрібен рівень 3 або вище.")
                    except ValueError: return await monitor_send(send,None,SendMessage())
                with (patch.object(monitor_events,"TelegramForbiddenError",FakeForbidden),
                     patch.object(monitor_events.groups,"record_activity"),
                     patch.object(monitor_events.groups,"schedule_metadata"),
                     patch.object(monitor_events.groups,"record_operation") as op,
                     patch.object(monitor_events,"record_command") as record,
                     patch.object(monitor_events,"mark_group_departed",side_effect=lambda chat: real_mark(chat,state))):
                    middleware=command_middleware(lambda text:"!бан")
                    with self.assertLogs("nebulla.monitor",level="WARNING") as logs:
                        self.assertIsNone(await middleware(handler,event,{}))
                        self.assertIsNone(await middleware(handler,event,{}))
                    self.assertEqual(len(logs.output),1)
                    self.assertEqual(record.call_args.args[2],"silent")
                    self.assertEqual(op.call_args.args,(-42,"bot_api_errors"))
                    with sqlite3.connect(state) as db:
                        self.assertEqual(db.execute("SELECT present FROM publication_membership WHERE chat=-42").fetchone(),(0,))
                        self.assertEqual(db.execute("SELECT COUNT(*) FROM group_roster").fetchone(),(1,))
                    # A different group or generic write prohibition must not be hidden.
                    with self.assertRaises(FakeForbidden):
                        await middleware(AsyncMock(side_effect=FakeForbidden(-43,error.message)),event,{})
                    with self.assertRaises(FakeForbidden):
                        await middleware(AsyncMock(side_effect=FakeForbidden(-42,"Forbidden: bot can't send messages")),event,{})
                    # Ordinary permission denial delivered normally is still a reply.
                    send.side_effect=None;send.return_value=True
                    await middleware(handler,event,{})
                    self.assertEqual(record.call_args.args[2],"replied")
        asyncio.run(run())

    def test_chat_not_found_acknowledges_webhook_without_removing_membership(self):
        class FakeBadRequest(Exception):
            def __init__(self,chat,message):
                self.method=SimpleNamespace(chat_id=chat)
                self.message=message
                super().__init__(message)
        class SendMessage:
            chat_id=-42
        async def run():
            event=SimpleNamespace(chat=SimpleNamespace(id=-42,type="supergroup",title="Test"),
                     from_user=SimpleNamespace(id=123,is_bot=False),content_type="text",text="!бан")
            error=FakeBadRequest(-42,"Bad Request: chat not found")
            send=AsyncMock(side_effect=error)
            async def handler(event,data):
                try: raise ValueError("Потрібен рівень 3 або вище.")
                except ValueError: return await monitor_send(send,None,SendMessage())
            with (patch.object(monitor_events,"TelegramBadRequest",FakeBadRequest),
                 patch.object(monitor_events.groups,"record_activity"),
                 patch.object(monitor_events.groups,"schedule_metadata"),
                 patch.object(monitor_events.groups,"record_operation") as op,
                 patch.object(monitor_events,"record_command") as record,
                 patch.object(monitor_events,"mark_group_departed") as mark):
                middleware=command_middleware(lambda text:"!бан")
                with self.assertLogs("nebulla.monitor",level="INFO") as logs:
                    self.assertIsNone(await middleware(handler,event,{}))
                self.assertIn("acknowledged without reply",logs.output[0])
                self.assertEqual(send.await_count,1)
                self.assertEqual(record.call_args.args[2],"silent")
                self.assertEqual(op.call_args.args,(-42,"bot_api_errors"))
                mark.assert_not_called()
                self.assertTrue(monitor_events.inaccessible_group_update(FakeBadRequest("-42","chat not found"),-42))
                for exc in (FakeBadRequest(-43,error.message),
                            FakeBadRequest(-42,"Bad Request: message to be replied not found"),
                            FakeBadRequest(-42,"Bad Request: not enough rights to restrict/unrestrict chat member"),
                            FakeBadRequest(None,error.message),ValueError("chat not found")):
                    with self.assertRaises(type(exc)):
                        await middleware(AsyncMock(side_effect=exc),event,{})
                send.side_effect=None;send.return_value=True
                await middleware(handler,event,{})
                self.assertEqual(record.call_args.args[2],"replied")
        asyncio.run(run())

    def test_archive_restart_dedup_filters_and_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"archive.db"
            archive=JournalArchive(path);archive.initialize()
            redact=Redactor(Path(d)/".env",("private-owner-secret",))
            rows=[dict(MESSAGE="ERROR:root:Groq failed private-owner-secret",__CURSOR="one",__REALTIME_TIMESTAMP="1000000"),
                  dict(MESSAGE="INFO:root:normal",__CURSOR="two",__REALTIME_TIMESTAMP="2000000")]
            self.assertEqual(len(archive.append(rows,redact)),2)
            self.assertEqual(archive.cursor(),"two")
            restarted=JournalArchive(path);restarted.initialize()
            self.assertEqual(restarted.cursor(),"two")
            self.assertEqual(restarted.append(rows,redact),[])
            self.assertEqual(restarted.high_water(),2)
            errors=restarted.page("errors_ai",1,2,2,None)
            self.assertEqual(len(errors),1)
            self.assertNotIn("private-owner-secret",errors[0][2])
            self.assertEqual(len(restarted.page("all",2,None,2,None)),1)
            with self.assertRaises(ValueError):
                restarted.append([dict(rows[0],__CURSOR="three"),{"MESSAGE":"invalid"}],redact)
            self.assertEqual(restarted.cursor(),"two")
            self.assertEqual(restarted.high_water(),2)

    def test_single_catchup_and_follow_checkpoint(self):
        async def run():
            with tempfile.TemporaryDirectory() as d:
                archive=JournalArchive(Path(d)/"a.db");archive.initialize()
                buffer=LogBuffer()
                def process(cursor,message):
                    stream=asyncio.StreamReader()
                    stream.feed_data((json.dumps(dict(MESSAGE=message,__CURSOR=cursor,__REALTIME_TIMESTAMP="1000000"))+"\n").encode())
                    stream.feed_eof()
                    return SimpleNamespace(stdout=stream,returncode=0,wait=AsyncMock(return_value=0))
                with patch("nebulla_monitor_server.asyncio.create_subprocess_exec",AsyncMock(side_effect=[process("old","old log"),process("new","new log")])) as spawn:
                    self.assertEqual(await collect_journal(archive,buffer,Redactor(),None,False,False),0)
                    self.assertEqual(await collect_journal(archive,buffer,Redactor(),archive.cursor(),True,True),0)
                    self.assertEqual(spawn.await_count,2)
                    self.assertIn("--follow",spawn.call_args.args)
                    self.assertEqual(spawn.call_args.args[-2:],("--after-cursor","old"))
                    self.assertEqual(archive.cursor(),"new")
                    self.assertEqual(archive.high_water(),2)
                    self.assertEqual(buffer.items[-1][1]["message"],"new log")
        asyncio.run(run())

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
    async def test_unavailable_archive_does_not_break_snapshot(self):
        from aiohttp.test_utils import TestClient,TestServer
        blocked=Path(self.temp.name)/"blocked"
        blocked.write_text("not a directory")
        app=make_app(self.token,Path(self.temp.name)/"state.db",Path(self.temp.name)/"commands.db",archive_path=blocked/"journal.db")
        async with TestClient(TestServer(app)) as client:
            async with client.get("/v1/snapshot",headers=self.headers) as response:
                self.assertEqual(response.status,200)
                self.assertFalse((await response.json())["journal_ready"])
            async with client.get("/v1/history",headers=self.headers) as response:
                self.assertEqual(response.status,503)

    async def test_history_uses_archive_without_spawning_journalctl(self):
        archive=JournalArchive(Path(self.temp.name)/"monitor-journal.db")
        archive.append([dict(MESSAGE="ERROR:root:Groq failure",__CURSOR=str(i),__REALTIME_TIMESTAMP=str((i+1)*1000000))
                        for i in range(450)],Redactor())
        with patch("nebulla_monitor_server.asyncio.create_subprocess_exec",AsyncMock(side_effect=AssertionError("history must not spawn journalctl"))) as spawn:
            for endpoint,n in (("/v1/history",450),("/v1/history?scope=errors_ai&since=100&until=300",201),("/v1/history?scope=errors_bot",0)):
                async with self.client.get(endpoint,headers=self.headers) as response:
                    self.assertEqual(response.status,200)
                    records=[json.loads(line) for line in (await response.text()).splitlines()]
                    self.assertEqual(records[0],{"type":"begin"})
                    self.assertEqual(records[-1],{"type":"end","count":n,"complete":True})
                    self.assertEqual(len({event["journal_id"] for event in records[1:-1]}),n)
            spawn.assert_not_awaited()

    async def test_auth_and_range(self):
        for endpoint in ("/v1/snapshot","/v1/logs","/v1/history","/v1/groups/-3","/v1/groups/-3/avatar"):
            async with self.client.get(endpoint) as response:self.assertEqual(response.status,401)
        async with self.client.get("/v1/snapshot",headers=self.headers) as response:
            self.assertEqual(response.status,200);data=await response.json();self.assertIn("system",data)
        record_activity(-3,"Test group","testgroup",123,"message",path=Path(self.temp.name)/"commands.db")
        for period in ("day","week","month","all"):
            async with self.client.get("/v1/groups/-3?period="+period,headers=self.headers) as response:
                self.assertEqual(response.status,200); self.assertEqual((await response.json())["totals"]["messages"],1)
        async with self.client.get("/v1/groups/-3?period=bad",headers=self.headers) as response:self.assertEqual(response.status,400)
        async with self.client.get("/v1/groups/-999",headers=self.headers) as response:self.assertEqual(response.status,404)
        async with self.client.get("/v1/history?scope=all&since=1000&until=999",headers=self.headers) as response:
            self.assertEqual(response.status,400)

if __name__=="__main__":unittest.main()

