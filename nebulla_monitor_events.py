"""Privacy-preserving command counters and journal events; never change bot behavior."""
import asyncio
import contextvars
import datetime
import json
import logging
import re
import sqlite3
import time

_active = contextvars.ContextVar("monitor_command", default=None)
LOG = logging.getLogger("nebulla.monitor")
SAFE_ID = re.compile(r"[\w./!+ -]{1,90}\Z")

def emit(kind, **fields):
    # Only callers passing fixed labels and numeric metrics may use this helper.
    LOG.info("NEBULLA_MONITOR %s", json.dumps(dict(kind=kind, **fields), ensure_ascii=False))

def record_command(chat, command, status, seconds, path="monitor-events.db"):
    day = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    with sqlite3.connect(path, timeout=1) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS command_daily (
            day TEXT, chat INTEGER, command TEXT, received INTEGER, replied INTEGER,
            silent INTEGER, failed INTEGER, PRIMARY KEY(day,chat,command))""")
        db.execute("""INSERT INTO command_daily VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(day,chat,command) DO UPDATE SET received=received+1,
            replied=replied+excluded.replied,silent=silent+excluded.silent,
            failed=failed+excluded.failed""",
            (day,chat,command,1,int(status=="replied"),int(status=="silent"),int(status=="failed")))
    emit("command", chat=chat, command=command, status=status, ms=round(seconds*1000))

def command_middleware(classify):
    async def middleware(handler, event, data):
        if getattr(getattr(event,"chat",None),"type",None) not in ("group","supergroup"):
            return await handler(event,data)
        try:
            key = classify(getattr(event,"text",None) or "")
        except Exception:
            key = None
        if not key or not SAFE_ID.fullmatch(key):
            return await handler(event,data)
        state = dict(chat=event.chat.id, sent=False, failed=False, active=True)
        token = _active.set(state)
        start = time.monotonic()
        try:
            return await handler(event,data)
        except BaseException:
            state["failed"] = True
            raise
        finally:
            state["active"] = False
            _active.reset(token)
            status = "failed" if state["failed"] else "replied" if state["sent"] else "silent"
            try:
                await asyncio.to_thread(record_command,event.chat.id,key,status,time.monotonic()-start)
            except Exception:
                LOG.warning("Monitor counter unavailable")
    return middleware

async def monitor_send(make_request, bot, method):
    state = _active.get()
    relevant = (state and state["active"] and getattr(method,"chat_id",None)==state["chat"]
                and type(method).__name__.startswith(("SendMessage","SendPhoto","SendVideo","SendAudio",
                    "SendVoice","SendDocument","SendAnimation","SendSticker","SendMediaGroup",
                    "SendVideoNote","SendPoll","SendDice","CopyMessage","ForwardMessage","EditMessage")))
    try:
        result = await make_request(bot,method)
    except Exception:
        if relevant:
            state["failed"] = True
        raise
    if relevant:
        state["sent"] = True
    return result

def log_api(name, status, elapsed):
    # API status is derived from the local measurement, never provider body.
    if not SAFE_ID.fullmatch(name):
        return
    match = re.match(r"HTTP (\d{3})",status)
    label = ("HTTP "+match.group(1) if match else
             "TimeoutError" if status=="TimeoutError" else "API error")
    if status.startswith("HTTP 200"):
        label = "HTTP 200 OK" if status=="HTTP 200 · OK" else "HTTP 200 incomplete"
    emit("api", route=name, status=label, ms=round(elapsed*1000))


def log_text_diagnostic(diagnostic):
    """Report one final request and each rejected draft without user/model text."""
    number=diagnostic.get("number")
    number=number if type(number) is int else 0
    elapsed=round(float(diagnostic.get("elapsed_seconds",0))*1000)
    selected=str(diagnostic.get("selected","")).partition(" • ")[0]
    if not SAFE_ID.fullmatch(selected): selected="none"
    attempts=diagnostic.get("attempts",[])
    emit("text",number=number,route=selected,status="failed" if diagnostic.get("status")=="failed" else "completed",
         attempts=len(attempts),ms=elapsed)
    for attempt in attempts:
        status=str(attempt.get("status",""))
        if status=="accepted" or not status.startswith(("rejected:","blocked external")): continue
        name=str(attempt.get("model","")).partition(" • ")[0]
        if not SAFE_ID.fullmatch(name): continue
        reason=status.partition(":")[2].strip() if ":" in status else "blocked external"
        if not re.fullmatch(r"[a-zA-Z _-]{1,100}",reason): reason="quality check"
        emit("draft",number=number,route=name,status=reason,ms=elapsed)
