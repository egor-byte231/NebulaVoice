"""Privacy-preserving command counters and journal events; never change bot behavior."""
import asyncio
import contextvars
import datetime
import json
import logging
import re
import sqlite3
import time
import nebulla_monitor_groups as groups
try:
    from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest
except ImportError:  # Monitor-only test environments need not install aiogram.
    TelegramForbiddenError = ()
    TelegramBadRequest = ()

_group = contextvars.ContextVar('monitor_group', default=None)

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

def _same_group_target(exc,chat):
    if type(chat) is not int or chat>=0:
        return False
    target=getattr(getattr(exc,"method",None),"chat_id",None)
    return (type(target) is int and target==chat) or (isinstance(target,str) and target==str(chat))

def confirmed_group_departure(exc,chat):
    """Only Telegram's explicit removal response for this exact group."""
    if not isinstance(exc,TelegramForbiddenError) or not _same_group_target(exc,chat):
        return False
    reason=str(getattr(exc,"message","") or exc).casefold()
    return any(phrase in reason for phrase in ("bot was kicked from the supergroup chat",
        "bot was kicked from the group chat","bot is not a member of the supergroup chat",
        "bot is not a member of the group chat"))

def inaccessible_group_update(exc,chat):
    """Terminal delivery failure for this group, not a permission-check result."""
    if confirmed_group_departure(exc,chat):
        return True
    if not isinstance(exc,TelegramBadRequest) or not _same_group_target(exc,chat):
        return False
    reason=str(getattr(exc,"message","") or exc).strip().casefold()
    return reason in ("chat not found","bad request: chat not found",
                      "telegram server says - bad request: chat not found")

def mark_group_departed(chat,path="state.db"):
    # Preserve the roster and historical statistics. Telegram membership events
    # already restore this flag when the bot is added again.
    with sqlite3.connect(path,timeout=2) as db:
        db.execute("CREATE TABLE IF NOT EXISTS publication_membership (chat INTEGER PRIMARY KEY,present INTEGER NOT NULL)")
        cur=db.execute("INSERT INTO publication_membership VALUES (?,0) ON CONFLICT(chat) DO UPDATE SET present=0 WHERE present<>0",(chat,))
        return bool(cur.rowcount)

async def dispatch_group_event(handler,event,data,state=None):
    try:
        return await handler(event,data)
    except Exception as exc:
        chat=event.chat.id
        if not inaccessible_group_update(exc,chat):
            raise
        # A stale group update cannot be answered: acknowledge it instead of
        # returning HTTP 500 and forcing Telegram to redeliver the same update.
        if confirmed_group_departure(exc,chat):
            try:
                changed=await asyncio.to_thread(mark_group_departed,chat)
                if changed:
                    LOG.warning("Telegram confirmed bot removed from group chat=%s; group marked absent",chat)
            except Exception:
                LOG.warning("Unable to persist Telegram group absence chat=%s",chat)
        else:
            # Chat-not-found alone does not establish a membership transition.
            # Keep group history and membership intact; do not retry stale updates.
            LOG.info("Telegram chat not found chat=%s; group update acknowledged without reply",chat)
        if state is not None:
            state["failed"]=False
        return None

def command_middleware(classify):
    async def middleware(handler, event, data):
        if getattr(getattr(event,"chat",None),"type",None) not in ("group","supergroup"):
            return await handler(event,data)
        chat=event.chat.id
        group_token=_group.set(chat)
        try:
            user=getattr(event,"from_user",None)
            kind=getattr(event,"content_type",None)
            service=kind in ("new_chat_members","left_chat_member","new_chat_title","new_chat_photo",
                             "delete_chat_photo","group_chat_created","supergroup_chat_created",
                             "pinned_message","migrate_to_chat_id","migrate_from_chat_id")
            observed="service" if service or getattr(user,"is_bot",False) else (
                "voice_received" if kind=="voice" else "circle_received" if kind=="video_note" else "message")
            try:
                await asyncio.to_thread(groups.record_activity,chat,event.chat.title or str(chat),
                    getattr(event.chat,"username",None),getattr(user,"id",None) if user and not user.is_bot else None,
                    observed,len(getattr(event,"new_chat_members",None) or []),int(bool(getattr(event,"left_chat_member",None))))
                groups.schedule_metadata(data.get("bot"),chat)
            except Exception:
                LOG.warning("Monitor activity counter unavailable")
            try:
                key = classify(getattr(event,"text",None) or "")
            except Exception:
                key = None
            if not key or not SAFE_ID.fullmatch(key):
                return await dispatch_group_event(handler,event,data)
            state = dict(chat=chat, sent=False, failed=False, active=True)
            token = _active.set(state)
            start = time.monotonic()
            try:
                return await dispatch_group_event(handler,event,data,state)
            except BaseException:
                state["failed"] = True
                raise
            finally:
                state["active"] = False
                _active.reset(token)
                status = "failed" if state["failed"] else "replied" if state["sent"] else "silent"
                try:
                    await asyncio.to_thread(record_command,chat,key,status,time.monotonic()-start)
                except Exception:
                    LOG.warning("Monitor counter unavailable")
        finally:
            _group.reset(group_token)
    return middleware

async def monitor_send(make_request, bot, method):
    state = _active.get()
    relevant = (state and state["active"] and getattr(method,"chat_id",None)==state["chat"]
                and type(method).__name__.startswith(("SendMessage","SendPhoto","SendVideo","SendAudio",
                    "SendVoice","SendDocument","SendAnimation","SendSticker","SendMediaGroup",
                    "SendVideoNote","SendPoll","SendDice","CopyMessage","ForwardMessage","EditMessage")))
    chat=getattr(method,"chat_id",None)
    name=type(method).__name__
    tracked=isinstance(chat,int) and chat<0 and (name in groups.OPS or name.startswith(groups.SEND))
    try:
        result = await make_request(bot,method)
    except Exception:
        if relevant:
            state["failed"] = True
        if tracked:
            try: await asyncio.to_thread(groups.record_operation,chat,"bot_api_errors")
            except Exception: pass
        raise
    if tracked:
        try: await asyncio.to_thread(groups.record_operation,chat,groups.OPS.get(name,"bot_sends"))
        except Exception: pass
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
    try: groups.record_ai(_group.get(),diagnostic,selected)
    except Exception: pass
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
