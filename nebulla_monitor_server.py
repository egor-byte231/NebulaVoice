"""Read-only, owner-token authenticated monitoring daemon (independent of bot)."""
import argparse
import ast
import asyncio
import collections
import datetime
import hmac
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import time
from urllib.parse import quote,quote_plus

from aiohttp import web
from dotenv import dotenv_values
from nebulla_text_providers import NEW_TEXT_ROUTES
import nebulla_monitor_groups as group_stats

BASE = Path(__file__).resolve().parent
SAFE_NAME = re.compile(r"[\w./!+ -]{1,90}\Z")
STATUS = re.compile(r"(?:HTTP \d{3}(?: OK| incomplete)?|TimeoutError|API error)\Z")
LOGGER = re.compile(r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL):([\w.]{1,100}):")
# Every journal entry is represented; credential values are removed before any
# network response. Raw prompts / payload dumps are omitted if explicitly marked.
class Redactor:
    SECRET_NAME = re.compile(r"(?:TOKEN|KEY|SECRET|PASS|AUTH|CREDENTIAL|COOKIE|DSN|HASH|SESSION)", re.I)
    PATTERNS = [
        (r"-----BEGIN [^-]+PRIVATE KEY-----[\s\S]*?-----END [^-]+PRIVATE KEY-----", "[PRIVATE KEY REDACTED]"),
        (r"(?i)\b(?:Bearer|Basic)\s+[^\s,;\"']+", "[AUTH REDACTED]"),
        (r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b", "[BOT TOKEN REDACTED]"),
        (r"(?i)\b(?:sk[-_]|gh[pousr]_|github_pat_|AIza)[A-Za-z0-9_\-]{10,}", "[API KEY REDACTED]"),
        (r"(?i)(https?://)[^/\s@]+:[^/\s@]+@", r"\1[AUTH REDACTED]@"),
        (r"(?i)([?&](?:[^=&\s]*(?:key|token|secret|password|signature|auth)[^=&\s]*)=)[^&\s]+", r"\1[REDACTED]"),
        (r"(?i)([\"']?[\w.-]*(?:api[_-]?key|token|secret|password|authorization|cookie|credential|session)[\w.-]*[\"']?\s*[:=]\s*)(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;]+)", r"\1[REDACTED]"),
        (r"(?m)^[A-Za-z0-9+/=_-]{40,}$", "[OPAQUE DATA REDACTED]"),
    ]
    def __init__(self, path=None, extra=()):
        self.path=Path(path or BASE/".env"); self.extra=tuple(extra); self.stamp=None; self.values=[]
    def reload(self):
        try: stamp=self.path.stat().st_mtime_ns
        except OSError: stamp=0
        if stamp!=self.stamp:
            self.stamp=stamp
            pairs=list(os.environ.items())
            if stamp:
                pairs.extend(dotenv_values(self.path).items())
                pairs.extend(dotenv_values(self.path,interpolate=False).items())
            values={str(v) for k,v in pairs if v and self.SECRET_NAME.search(k) and len(str(v))>=4}
            values.update(v for v in self.extra if v)
            values.update(quote(v,safe="") for v in tuple(values))
            values.update(quote_plus(v,safe="") for v in tuple(values))
            self.values=sorted(values,key=len,reverse=True)
    def __call__(self, raw):
        try: self.reload()
        except Exception: return "[LOG REDACTED: configuration unavailable]"
        for value in self.values: raw=raw.replace(value,"[REDACTED]")
        for pattern,replacement in self.PATTERNS: raw=re.sub(pattern,replacement,raw)
        # Do not forward explicit dumps of user messages, prompts, headers or responses.
        if re.search(r"(?im)^\s*(?:raw[_ ]?(?:request|response)|request[_ ]?body|response[_ ]?body|headers|system[_ ]?prompt|messages)\s*[:=]",raw):
            return "[PAYLOAD REDACTED]"
        return raw

def journal_message(row):
    raw=row.get("MESSAGE","")
    if isinstance(raw,list):
        try: raw=bytes(raw).decode("utf-8","replace")
        except (ValueError,TypeError): raw="[binary log]"
    return raw if isinstance(raw,str) else "[non-text journal entry]"

def parse_journal(row,redact=None):
    event=_parse_journal(row,redact)
    cursor=row.get('_MONITOR_FIRST_CURSOR') or row.get('__CURSOR')
    if isinstance(cursor,str) and cursor:
        event['journal_id']=hashlib.sha256(cursor.encode()).hexdigest()
    return event

def _parse_journal(row,redact=None):
    raw=journal_message(row)
    redact=redact or Redactor()
    try: stamp=int(row.get("__REALTIME_TIMESTAMP",0))/1e6 or time.time()
    except (ValueError,TypeError): stamp=time.time()
    level={"0":"error","1":"error","2":"error","3":"error","4":"warning","7":"debug"}.get(str(row.get("PRIORITY")),"info")
    match=LOGGER.match(raw)
    if match: level={"DEBUG":"debug","INFO":"info","WARNING":"warning","ERROR":"error","CRITICAL":"error"}[match[1]]
    category="system" if str(row.get("_PID"))=="1" or row.get("SYSLOG_IDENTIFIER")=="systemd" else "bot"
    marker="INFO:nebulla.monitor:NEBULLA_MONITOR "
    if raw.startswith(marker):
        try:
            data=json.loads(raw[len(marker):]); ms=int(data["ms"])
            if not 0<=ms<=86400000: raise ValueError()
            if data["kind"]=="command":
                name=data["command"]; status=data["status"]; chat=int(data["chat"])
                if not SAFE_NAME.fullmatch(name) or status not in ("replied","silent","failed") or chat>=0: raise ValueError()
                return dict(ts=stamp,category="command",level="error" if status=="failed" else "info",
                            message=redact(f"{name} · {chat} · {status} · {ms} мс"))
            if data["kind"] in ("text","draft"):
                name=data["route"]; status=data["status"]; number=int(data["number"])
                if not SAFE_NAME.fullmatch(name) or not re.fullmatch(r"[a-zA-Z _-]{1,100}",status): raise ValueError()
                if data["kind"]=="draft":
                    return dict(ts=stamp,category="ai",level="error",message=redact(f"#{number} · {name} · rejected: {status}"))
                attempts=int(data["attempts"])
                return dict(ts=stamp,category="ai",level="error" if status=="failed" else "info",
                            message=redact(f"#{number} · {name} · {status} · {attempts} API · {ms} мс"))
            if data["kind"]=="api":
                name=data["route"]; status=data["status"]
                if not SAFE_NAME.fullmatch(name) or not STATUS.fullmatch(status): raise ValueError()
                return dict(ts=stamp,category="ai",level="info" if status=="HTTP 200 OK" else "error",
                            message=redact(f"{name} · {status} · {ms} мс"))
        except (ValueError,TypeError,KeyError): pass
    if match and match[2]=="aiogram.event": category="telegram"
    if re.search(r"(?i)\b(?:text AI|text API|provider|SmartMod|AI request|text performance|Gemini|Groq|DeepSeek|SandBase|SilvR|Vaaya|Vireonix|OpenRouter|Qwen|Inferway|LLM)\b",raw):
        category="ai"
    if re.search(r"(?i)main process exited|failed with result|traceback \(most recent call last\)|uncaught exception",raw):
        level="error"
    return dict(ts=stamp,level=level,category=category,message=redact(raw))

class LogBuffer:
    def __init__(self, size=1500):
        self.items=collections.deque(maxlen=size); self.seq=0
        self.epoch=secrets.token_hex(8); self.changed=asyncio.Condition()
    async def add(self,event):
        async with self.changed:
            self.seq+=1
            self.items.append((self.seq,event))
            self.changed.notify_all()
    def cursor(self,n): return f"{self.epoch}:{n}"
    def initial(self,after):
        try:
            epoch,num=after.split(":"); n=int(num)
            if epoch==self.epoch and 0<=n<=self.seq:
                oldest=self.items[0][0] if self.items else self.seq+1
                return max(n,oldest-1), n<oldest-1
        except (ValueError,AttributeError): pass
        return max(0,self.seq-150),bool(after)
    async def batch(self,n):
        async with self.changed:
            try: await asyncio.wait_for(self.changed.wait_for(lambda:self.seq>n),15)
            except asyncio.TimeoutError: return [],False
            oldest=self.items[0][0] if self.items else self.seq+1
            return [(i,e) for i,e in self.items if i>n],n<oldest-1

class JournalTracebacks:
    """Journald can split stderr into one row per Python traceback line.
    Keep the raw lines together before classification and secret redaction."""
    def __init__(self):
        self.pending=None
        self.size=0

    @staticmethod
    def source(row):
        return (row.get("_BOOT_ID"),row.get("_PID"),row.get("_STREAM_ID"))

    def flush(self):
        row=self.pending
        self.pending=None
        self.size=0
        return [row] if row is not None else []

    def feed(self,row):
        raw=journal_message(row)
        start=raw.startswith("Traceback (most recent call last):") or raw.startswith("Exception Group Traceback (most recent call last):")
        continuation=(start or raw.startswith((" ","\t","File \"", "During handling of the above exception,",
                     "The above exception was the direct cause", "+-", "|"))
                     or not raw.strip()
                     or (not LOGGER.match(raw) and bool(re.match(r"^(?:[A-Za-z_][\w]*\.)*[A-Z][\w]*(?::|$)",raw))))
        result=[]
        if self.pending is not None:
            if self.source(row)==self.source(self.pending) and continuation and self.size+len(raw)<128000:
                self.pending["MESSAGE"]+="\n"+raw
                self.size+=len(raw)+1
                if row.get("__CURSOR"): self.pending["__CURSOR"]=row["__CURSOR"]
                return result
            result.extend(self.flush())
        if start:
            self.pending=dict(row,MESSAGE=raw,_MONITOR_FIRST_CURSOR=row.get("__CURSOR"))
            self.size=len(raw)
        else:
            result.append(row)
        return result

async def journal_rows(stdout,live=False):
    """Flush an incomplete live trace after a short quiet interval without
    cancelling a pending pipe read. Historical exports flush at EOF."""
    assembly=JournalTracebacks()
    task=None
    try:
        while True:
            if task is None: task=asyncio.create_task(stdout.readline())
            if live and assembly.pending is not None:
                done,_=await asyncio.wait((task,),timeout=.4)
                if not done:
                    for row in assembly.flush(): yield row
                    continue
            line=await task
            task=None
            if not line: break
            try:
                row=json.loads(line)
                if not isinstance(row,dict): continue
            except (ValueError,TypeError): continue
            for ready in assembly.feed(row): yield ready
        for row in assembly.flush(): yield row
    finally:
        if task is not None:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

async def read_journal(buffer,redactor):
    cursor=None
    while True:
        proc=None
        try:
            args=["journalctl","-u","nebulavoice.service","--output=json","--all","--no-pager","--follow"]
            args+=["--after-cursor",cursor] if cursor else ["-n","150"]
            proc=await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.DEVNULL,limit=2**20)
            async for row in journal_rows(proc.stdout,live=True):
                try:
                    cursor=row.get("__CURSOR") or cursor
                    await buffer.add(parse_journal(row,redactor))
                except (ValueError,TypeError): continue
            if await proc.wait()!=0: cursor=None
        except asyncio.CancelledError: raise
        except Exception: pass
        finally:
            if proc and proc.returncode is None:
                proc.terminate()
                await proc.wait()
        await buffer.add(dict(ts=time.time(),level="warning",category="system",
                              message="Журнал недоступний; повторне підключення"))
        await asyncio.sleep(5)

def sql_read(path, statements):
    result={}; errors=[]
    try:
        uri=Path(path).resolve().as_uri()+"?mode=ro"
        with sqlite3.connect(uri,uri=True,timeout=0.4) as db:
            db.execute("PRAGMA query_only=ON")
            for key,query,args in statements:
                try: result[key]=db.execute(query,args).fetchall()
                except sqlite3.Error: errors.append(key)
    except sqlite3.Error: errors.extend(x[0] for x in statements)
    return result,errors

def route_catalog():
    routes=[(row[0],row[3]) for row in NEW_TEXT_ROUTES]
    # Read declarations as literals only. Never import main (starts bot) or read env.
    try:
        tree=ast.parse((BASE/"main.py").read_text())
        for node in tree.body:
            if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="TEXT_ROUTES" for t in node.targets):
                for elt in node.value.elts:
                    if isinstance(elt,ast.Tuple):
                        row=ast.literal_eval(elt); routes.append((row[0],row[3]))
                break
    except (OSError,ValueError,SyntaxError,AttributeError): pass
    return routes+[("Local Qwen","qwen3.5:2b")]

CATALOG=route_catalog()
def safe_status(status):
    if not isinstance(status,str): return None
    m=re.match(r"HTTP (\d{3})",status)
    if m: return "HTTP "+m[1]+(" OK" if status=="HTTP 200 · OK" else " incomplete" if m[1]=="200" else "")
    return "TimeoutError" if status=="TimeoutError" else "API error"

def stats(db_path,command_path):
    day=datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    data,err=sql_read(db_path,[
        ("overview","SELECT COALESCE(SUM(requests),0) FROM overview_daily WHERE day=?",(day,)),
        ("overview_total","SELECT COALESCE(SUM(requests),0) FROM overview_daily",()),
        ("usage","SELECT route,tokens,attempts FROM text_usage WHERE day=?",(day,)),
        ("performance","SELECT route,ok,errors,ms FROM text_performance WHERE day=?",(day,)),
        ("last","SELECT route,status,ts FROM text_last_status",()),
        ("verified","SELECT route,verified FROM text_verified_routes",()),
        ("groups","SELECT chat,present FROM publication_membership",()),
        ("daily","SELECT chat,voices,circles,requests FROM group_overview_daily WHERE day=?",(day,)),
        ("group_tokens","SELECT chat,tokens FROM text_group_usage WHERE day=?",(day,)),
    ])
    commands,ce=sql_read(command_path,[("commands","SELECT chat,command,received,replied,silent,failed FROM command_daily WHERE day=? ORDER BY received DESC",(day,))])
    use={r[0]:r[1:] for r in data.get("usage",[])}
    perf={r[0]:r[1:] for r in data.get("performance",[])}
    last={r[0]:r[1:] for r in data.get("last",[])}
    verified=dict(data.get("verified",[]))
    models=[]
    for name,model in CATALOG:
        tokens,attempts=use.get(name,(0,0)); ok,errors,ms=perf.get(name,(0,0,0))
        status,ts=last.get(name,(None,None))
        models.append(dict(name=name,model=model,tokens=tokens,attempts=attempts,ok=ok,errors=errors,
            latency_ms=round(ms/ok) if ok else None,last=safe_status(status),last_ts=ts,verified=verified.get(name)))
    groups={}
    def group(chat):
        return groups.setdefault(chat,dict(chat=str(chat),present=None,voices=0,circles=0,requests=0,tokens=0,received=0,replied=0,silent=0,failed=0,commands=[]))
    for chat,present in data.get("groups",[]): group(chat)["present"]=bool(present)
    for chat,voices,circles,requests in data.get("daily",[]): group(chat).update(voices=voices,circles=circles,requests=requests)
    for chat,tokens in data.get("group_tokens",[]):
        if chat<0: group(chat)["tokens"]=tokens
    for chat,key,n,r,s,f in commands.get("commands",[]):
        if not SAFE_NAME.fullmatch(key): continue
        g=group(chat)
        for k,v in zip(("received","replied","silent","failed"),(n,r,s,f)): g[k]+=v
        g["commands"].append(dict(name=key,received=n,replied=r,silent=s,failed=f))
    meta=group_stats.metadata(command_path,db_path)
    for chat in group_stats.known_groups(db_path,command_path):
        group(chat).update(meta.get(chat,{}))
    return dict(day=day,text_requests=data.get("overview",[(None,)])[0][0],text_requests_total=data.get("overview_total",[(None,)])[0][0],models=models,groups=sorted(groups.values(),key=lambda g:(g["present"] is not True,-g["received"],-g["requests"])),
        unavailable=err+ce)

class SystemMetrics:
    def __init__(self): self.cpu=None
    def read(self):
        out=dict(cpu=None,ram_used=None,ram_total=None,uptime=None,disk_used=None,disk_total=None,bot_state="unknown",bot_pid=None,bot_restarts=None,bot_uptime=None)
        try:
            cpu=list(map(int,Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
            total=sum(cpu); idle=cpu[3]+cpu[4]
            if self.cpu and total>self.cpu[0]: out["cpu"]=round(100*(1-(idle-self.cpu[1])/(total-self.cpu[0])),1)
            self.cpu=(total,idle)
            mem={line.split(":")[0]:int(line.split()[1])*1024 for line in Path("/proc/meminfo").read_text().splitlines() if len(line.split())>=2}
            out.update(ram_total=mem["MemTotal"],ram_used=mem["MemTotal"]-mem["MemAvailable"],uptime=float(Path("/proc/uptime").read_text().split()[0]))
            disk=shutil.disk_usage(BASE); out.update(disk_used=disk.used,disk_total=disk.total)
        except (OSError,ValueError,KeyError): pass
        try:
            result=subprocess.run(["systemctl","show","nebulavoice.service","-p","ActiveState","-p","MainPID","-p","NRestarts","-p","ExecMainStartTimestampMonotonic"],capture_output=True,text=True,timeout=2,check=True)
            fields=dict(line.split("=",1) for line in result.stdout.splitlines() if "=" in line)
            out.update(bot_state=fields.get("ActiveState","unknown"),bot_pid=int(fields.get("MainPID",0)),bot_restarts=int(fields.get("NRestarts",0)))
            since=int(fields.get("ExecMainStartTimestampMonotonic",0))/1e6
            if out["bot_state"]=="active" and since: out["bot_uptime"]=max(0,time.monotonic()-since)
        except (OSError,ValueError,subprocess.SubprocessError): pass
        return out

def scope_matches(event,scope):
    category=event["category"]; error=event["level"] in ("error","warning")
    return (scope=="all" or scope=="server" and category=="system" or
            scope=="ai" and category=="ai" or scope=="bot" and category not in ("ai","command") or scope=="groups" and category=="command" or
            scope=="errors_ai" and category=="ai" and error or
            scope=="errors_bot" and category!="ai" and error)

def make_app(token,db_path,command_path,collect=True):
    if len(token)<48: raise ValueError("Monitor token too short")
    buffer=LogBuffer(); metrics=SystemMetrics(); snapshot_lock=asyncio.Lock()
    cached=None; clients=0; history_clients=0
    redactor=Redactor(extra=(token,))
    @web.middleware
    async def auth(request,handler):
        supplied=request.headers.get("Authorization","")
        if not hmac.compare_digest(supplied.encode(),"Bearer ".encode()+token.encode()):
            return web.json_response({"error":"unauthorized"},status=401,headers={"Cache-Control":"no-store"})
        response=await handler(request)
        return response
    async def snapshot(request):
        nonlocal cached
        async with snapshot_lock:
            if cached is None or time.time()-cached["ts"]>3:
                system=await asyncio.to_thread(metrics.read)
                daily=await asyncio.to_thread(stats,db_path,command_path)
                cached=dict(ts=time.time(),system=system,**daily)
        return web.json_response(cached,headers={"Cache-Control":"no-store"})
    async def group_detail(request):
        try:
            chat=int(request.match_info["chat"])
            period=request.query.get("period","day")
            if not -10**16<chat<0 or period not in ("day","week","month","all"): raise ValueError()
        except ValueError: return web.Response(status=400)
        if chat not in await asyncio.to_thread(group_stats.known_groups,db_path,command_path):
            return web.Response(status=404)
        result=await asyncio.to_thread(group_stats.group_detail,db_path,command_path,chat,period)
        return web.json_response(result,headers={"Cache-Control":"no-store"})
    async def group_avatar(request):
        try:
            chat=int(request.match_info["chat"])
            if not -10**16<chat<0: raise ValueError()
        except ValueError: return web.Response(status=400)
        image=await asyncio.to_thread(group_stats.avatar,command_path,chat)
        if not image: return web.Response(status=404)
        return web.Response(body=image,content_type="image/jpeg",headers={"Cache-Control":"private, max-age=300"})
    async def history(request):
        nonlocal history_clients
        scope=request.query.get("scope","all")
        if scope not in ("all","server","ai","groups","bot","errors_ai","errors_bot"):
            return web.Response(status=400)
        args=["journalctl","-u","nebulavoice.service","--output=json","--all","--no-pager"]
        limits=[]
        for key in ("since","until"):
            value=request.query.get(key)
            if value is not None:
                if not value.isdecimal() or not 0<int(value)<4102444800: return web.Response(status=400)
                limits.append(int(value)); args += ["--"+key,"@"+value]
        if len(limits)==2 and limits[0]>limits[1]: return web.Response(status=400)
        if history_clients>=1: return web.Response(status=429)
        history_clients+=1
        proc=None
        response=web.StreamResponse(headers={"Content-Type":"application/x-ndjson; charset=utf-8","Cache-Control":"no-store","X-Accel-Buffering":"no"})
        try:
            proc=await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,limit=2**20)
            await response.prepare(request)
            await response.write(b'{"type":"begin"}\n')
            count=0
            async for row in journal_rows(proc.stdout):
                try: event=parse_journal(row,redactor)
                except (ValueError,TypeError): continue
                if scope_matches(event,scope):
                    await response.write((json.dumps(event,ensure_ascii=False)+"\n").encode())
                    count+=1
            code=await proc.wait()
            await response.write((json.dumps({"type":"end","count":count,"complete":code==0})+"\n").encode())
        except (ConnectionError,asyncio.CancelledError): pass
        finally:
            history_clients-=1
            if proc and proc.returncode is None:
                proc.terminate(); await proc.wait()
        return response
    async def stream(request):
        nonlocal clients
        if clients>=3: return web.Response(status=429)
        clients+=1
        try:
            response=web.StreamResponse(headers={"Content-Type":"text/event-stream","Cache-Control":"no-store","X-Accel-Buffering":"no"})
            await response.prepare(request)
            await response.write(b": connected\n\n")
            n,gap=buffer.initial(request.headers.get("Last-Event-ID") or request.query.get("after",""))
            while True:
                batch,lost=await buffer.batch(n)
                if gap or lost:
                    await response.write(b"event: gap\ndata: {}\n\n"); gap=False
                if not batch: await response.write(b": heartbeat\n\n")
                for i,event in batch:
                    packet=f"id: {buffer.cursor(i)}\ndata: {json.dumps(event,ensure_ascii=False)}\n\n"
                    await response.write(packet.encode())
                    n=i
        except (ConnectionError,asyncio.CancelledError): pass
        finally: clients-=1
        return response
    async def lifecycle(app):
        task=asyncio.create_task(read_journal(buffer,redactor)) if collect else None
        yield
        if task:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    app=web.Application(middlewares=[auth],client_max_size=1024)
    app.cleanup_ctx.append(lifecycle)
    app.router.add_get("/v1/snapshot",snapshot)
    app.router.add_get("/v1/groups/{chat}",group_detail)
    app.router.add_get("/v1/groups/{chat}/avatar",group_avatar)
    app.router.add_get("/v1/logs",stream)
    app.router.add_get("/v1/history",history)
    app[web.AppKey("buffer",LogBuffer)]=buffer
    return app

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--token-file",required=True)
    parser.add_argument("--db",default=str(BASE/"state.db"))
    parser.add_argument("--commands",default=str(BASE/"monitor-events.db"))
    parser.add_argument("--port",type=int,default=8781)
    args=parser.parse_args()
    token=Path(args.token_file).read_text().strip()
    web.run_app(make_app(token,args.db,args.commands),host="127.0.0.1",port=args.port,access_log=None)
if __name__=="__main__": main()
