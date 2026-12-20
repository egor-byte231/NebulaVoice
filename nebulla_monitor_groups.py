"""Owner monitor: aggregate group counters and cached Telegram metadata, no message bodies."""
import asyncio
import datetime as dt
import io
import logging
import re
import sqlite3
import time
from pathlib import Path

LOG = logging.getLogger("nebulla.monitor")
PATH = "monitor-events.db"
KINDS = ("messages","joins","leaves","voice_received","circle_received","bot_sends",
         "bot_api_errors","bans","unbans","restrictions","deletions","pins",
         "ai_completed","ai_failed","ai_attempts")
OPS = {"BanChatMember":"bans","UnbanChatMember":"unbans","RestrictChatMember":"restrictions",
       "DeleteMessage":"deletions","DeleteMessages":"deletions","PinChatMessage":"pins"}
GAME = frozenset(("/game","/mafiagame","/whoami","/words","/truthordare","/mafiaprofile","/mafiainvites","/mafiasettings"))
ECON = frozenset(("/social","зп","баланс","/balance","/shop","/case"))
MOD = frozenset(("!мут","!бан","варн","!розмут","!розбан","!зняти варн","!репорт","!кік","!очистити"))
SEND = ("Send","CopyMessage","ForwardMessage")
_metadata_task = None
_pending = {}

def day():
    return dt.datetime.now(dt.timezone.utc).date().isoformat()

def write_db(path=PATH):
    return sqlite3.connect(path,timeout=2)

def schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS monitor_group_meta(chat INTEGER PRIMARY KEY,title TEXT,username TEXT,link TEXT,avatar BLOB,photo_id TEXT,updated REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS monitor_group_daily(day TEXT,chat INTEGER,kind TEXT,n INTEGER NOT NULL,PRIMARY KEY(day,chat,kind))")
    db.execute("CREATE TABLE IF NOT EXISTS monitor_group_active(day TEXT,chat INTEGER,uid INTEGER,PRIMARY KEY(day,chat,uid))")
    db.execute("CREATE TABLE IF NOT EXISTS monitor_group_models(day TEXT,chat INTEGER,model TEXT,n INTEGER,PRIMARY KEY(day,chat,model))")

def inc(db, chat, kind, n=1):
    if n and kind in KINDS:
        db.execute("INSERT INTO monitor_group_daily VALUES(?,?,?,?) ON CONFLICT(day,chat,kind) DO UPDATE SET n=n+excluded.n",(day(),chat,kind,n))

def record_activity(chat, title, username, uid, kind, joins=0, leaves=0, path=PATH):
    with write_db(path) as db:
        schema(db)
        db.execute("""INSERT INTO monitor_group_meta(chat,title,username,updated) VALUES(?,?,?,0)
            ON CONFLICT(chat) DO UPDATE SET title=excluded.title,username=excluded.username""",(chat,title,username))
        # A zero-valued coverage row marks observation even on a service update.
        db.execute("INSERT OR IGNORE INTO monitor_group_daily VALUES(?,?,?,0)",(day(),chat,"messages"))
        if kind=="message" or kind in ("voice_received","circle_received"):
            inc(db,chat,"messages")
            if kind!="message": inc(db,chat,kind)
            if uid: db.execute("INSERT OR IGNORE INTO monitor_group_active VALUES(?,?,?)",(day(),chat,uid))
        inc(db,chat,"joins",joins); inc(db,chat,"leaves",leaves)

def record_operation(chat, kind, n=1, path=PATH):
    if not isinstance(chat,int) or chat>=0 or kind not in KINDS: return
    with write_db(path) as db:
        schema(db); inc(db,chat,kind,n)

def record_ai(chat, diagnostic, model, path=PATH):
    if not isinstance(chat,int) or chat>=0: return
    with write_db(path) as db:
        schema(db)
        failed=diagnostic.get("status")=="failed"
        inc(db,chat,"ai_failed" if failed else "ai_completed")
        inc(db,chat,"ai_attempts",len(diagnostic.get("attempts",[])))
        if not failed and model!="none":
            db.execute("INSERT INTO monitor_group_models VALUES(?,?,?,1) ON CONFLICT(day,chat,model) DO UPDATE SET n=n+1",(day(),chat,model))

def read(path, query, args=()):
    try:
        with sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=.5) as db:
            return db.execute(query,args).fetchall()
    except sqlite3.Error:
        return None

def known_groups(state, events):
    result=set()
    for path,tables in ((state,("publication_membership","group_roster","broadcast_chats","text_groups","text_group_usage","group_overview_daily")),
                        (events,("command_daily","monitor_group_meta","monitor_group_daily"))):
        for table in tables:
            rows=read(path,f"SELECT DISTINCT chat FROM {table} WHERE chat<0")
            if rows: result.update(int(r[0]) for r in rows)
    rows=read(state,"SELECT id FROM social_message_names WHERE id<0")
    if rows: result.update(int(r[0]) for r in rows)
    return result

def safe_link(username, link):
    if username and re.fullmatch(r"[A-Za-z0-9_]{1,64}",username):
        return "https://t.me/"+username
    if isinstance(link,str) and re.fullmatch(r"https://t\.me/(?:\+|joinchat/)[A-Za-z0-9_-]+",link):
        return link
    return None

def metadata(path,state=None):
    rows=read(path,"SELECT chat,title,username,link,avatar IS NOT NULL,updated FROM monitor_group_meta") or []
    result={r[0]:dict(title=r[1],username=r[2],link=safe_link(r[2],r[3]),avatar=bool(r[4]),metadata_at=r[5]) for r in rows}
    if state is not None:
        for chat,title in read(state,"SELECT id,name FROM social_message_names WHERE id<0") or []:
            if not result.get(chat,{}).get("title"): result.setdefault(chat,{})["title"]=title
    return result

def avatar(path, chat):
    rows=read(path,"SELECT avatar FROM monitor_group_meta WHERE chat=?",(chat,))
    return rows[0][0] if rows and rows[0][0] else None

def _save_meta(chat, title, username, link, photo_id, photo, path=PATH):
    with write_db(path) as db:
        schema(db)
        db.execute("""INSERT INTO monitor_group_meta VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(chat) DO UPDATE SET title=excluded.title,username=excluded.username,link=excluded.link,
            avatar=CASE WHEN excluded.photo_id=monitor_group_meta.photo_id AND excluded.avatar IS NULL THEN monitor_group_meta.avatar ELSE excluded.avatar END,
            photo_id=excluded.photo_id,updated=excluded.updated""",(chat,title,username,link,photo,photo_id,time.time()))

async def refresh_meta(bot,chat):
    try:
        info=await asyncio.wait_for(bot.get_chat(chat),8)
        if getattr(info,"type",None) not in ("group","supergroup"): return
        photo=getattr(info,"photo",None)
        photo_id=getattr(photo,"small_file_unique_id",None)
        file_id=getattr(photo,"small_file_id",None)
        old=await asyncio.to_thread(read,PATH,"SELECT photo_id,avatar IS NOT NULL FROM monitor_group_meta WHERE chat=?",(chat,))
        data=None
        if file_id and not (old and old[0]==(photo_id,1)):
            try:
                dest=io.BytesIO()
                await asyncio.wait_for(bot.download(file_id,destination=dest),10)
                raw=dest.getvalue()
                if 0<len(raw)<=256000 and raw.startswith(b"\\xff\\xd8"): data=raw
            except Exception:
                pass
        await asyncio.to_thread(_save_meta,chat,info.title or str(chat),getattr(info,"username",None),
                                safe_link(getattr(info,"username",None),getattr(info,"invite_link",None)),photo_id,data)
    except Exception:
        pass

async def metadata_loop(bot):
    while True:
        try:
            groups=await asyncio.to_thread(known_groups,"state.db",PATH)
            meta=await asyncio.to_thread(metadata,PATH)
            groups.update(_pending)
            _pending.clear()
            for chat in sorted(groups):
                if time.time()-float(meta.get(chat,{}).get("metadata_at",0) or 0)<21600: continue
                await refresh_meta(bot,chat)
                await asyncio.sleep(.2)
        except Exception:
            LOG.warning("Monitor group metadata unavailable")
        await asyncio.sleep(90)

def schedule_metadata(bot, chat):
    global _metadata_task
    if bot is None: return
    _pending[chat]=True
    if _metadata_task is None or _metadata_task.done():
        _metadata_task=asyncio.create_task(metadata_loop(bot))

def period_bounds(period):
    today=dt.datetime.now(dt.timezone.utc).date()
    if period not in ("day","week","month","all"): raise ValueError("period")
    days={"day":1,"week":7,"month":30}.get(period)
    return ((today-dt.timedelta(days=days-1)).isoformat() if days else "0001-01-01",today.isoformat())

def group_detail(state, events, chat, period):
    start,end=period_bounds(period)
    args=(chat,start,end)
    totals={}; coverage={}; activity={}; unavailable=[]
    def series(path,key,query,columns):
        rows=read(path,query,args)
        table=query.split(" FROM ",1)[1].split(" ",1)[0]
        first=read(path,f"SELECT MIN(day) FROM {table} WHERE chat=?",(chat,)) if rows is not None else None
        if rows is None or not first or first[0][0] is None:
            unavailable.append(key)
            for col in columns: totals[col]=None
            return
        coverage[key]=str(first[0][0])
        # No records before the source's known first day: never report historical zero.
        for col in columns: totals[col]=None if end<coverage[key] else 0
        for row in rows:
            bucket=activity.setdefault(row[0],{})
            for col,v in zip(columns,row[1:]):
                n=int(v or 0); totals[col]=(totals[col] or 0)+n; bucket[col]=n
    series(state,"overview","SELECT day,voices,circles,requests FROM group_overview_daily WHERE chat=? AND day>=? AND day<=?",("voices","circles","requests"))
    series(state,"tokens","SELECT day,tokens FROM text_group_usage WHERE chat=? AND day>=? AND day<=?",("tokens",))
    series(events,"commands","SELECT day,SUM(received),SUM(replied),SUM(silent),SUM(failed) FROM command_daily WHERE chat=? AND day>=? AND day<=? GROUP BY day",("received","replied","silent","failed"))
    rows=read(events,"SELECT day,kind,n FROM monitor_group_daily WHERE chat=? AND day>=? AND day<=?",args)
    first=read(events,"SELECT MIN(day) FROM monitor_group_daily WHERE chat=?",(chat,))
    first=first[0][0] if first else None
    if first:
        coverage["activity"]=first
    else: unavailable.append("activity")
    for kind in KINDS: totals[kind]=0 if first and end>=first else None
    for stamp,kind,n in rows or []:
        if kind in KINDS:
            totals[kind]=(totals[kind] or 0)+n
            activity.setdefault(stamp,{})[kind]=n
    active=read(events,"SELECT COUNT(DISTINCT uid) FROM monitor_group_active WHERE chat=? AND day>=? AND day<=?",args)
    totals["active_users"]=active[0][0] if first and active else None
    commands=read(events,"SELECT command,SUM(received),SUM(replied),SUM(silent),SUM(failed) FROM command_daily WHERE chat=? AND day>=? AND day<=? GROUP BY command ORDER BY SUM(received) DESC",args)
    commands=[dict(name=k,received=n,replied=r,silent=s,failed=f) for k,n,r,s,f in (commands or []) if re.fullmatch(r"[\w./!+ -]{1,90}",k)]
    for key,labels in (("game_commands",GAME),("economy_commands",ECON),("moderation_commands",MOD)):
        totals[key]=sum(c["received"] for c in commands if c["name"] in labels) if totals.get("received") is not None else None
    models=read(events,"SELECT model,SUM(n) FROM monitor_group_models WHERE chat=? AND day>=? AND day<=? GROUP BY model ORDER BY SUM(n) DESC",args)
    roster=read(state,"SELECT COUNT(*),SUM(present) FROM group_roster WHERE chat=?",(chat,))
    roster=roster[0] if roster and roster[0][0] else (None,None)
    # Existing historical tables: aggregate only, never select message body, reason, author IDs or names.
    first_date=read(state,"SELECT date(MIN(at),'unixepoch') FROM social_messages WHERE chat=?",(chat,))
    if first_date and first_date[0][0]:
        coverage["social_messages"]=first_date[0][0]
        social=read(state,"SELECT COUNT(*),COUNT(DISTINCT author) FROM social_messages WHERE chat=? AND at>=CAST(strftime('%s',?) AS INTEGER) AND at<CAST(strftime('%s',?, '+1 day') AS INTEGER)",args)
        if social:
            totals["historical_messages"],totals["historical_active"]=social[0]
        history=read(state,"SELECT date(at,'unixepoch'),COUNT(*) FROM social_messages WHERE chat=? AND at>=CAST(strftime('%s',?) AS INTEGER) AND at<CAST(strftime('%s',?, '+1 day') AS INTEGER) GROUP BY date(at,'unixepoch')",args)
        for stamp,n in history or []: activity.setdefault(stamp,{})["historical_messages"]=n
    else:
        totals.update(historical_messages=None,historical_active=None)
    for kind,key in (("audio","completed_transcripts"),("text","completed_text")):
        first=read(state,"SELECT date(MIN(at),'unixepoch') FROM mini_events WHERE chat=? AND kind=?",(chat,kind))
        rows=read(state,"SELECT COUNT(*) FROM mini_events WHERE chat=? AND kind=? AND at>=CAST(strftime('%s',?) AS INTEGER) AND at<CAST(strftime('%s',?, '+1 day') AS INTEGER)",(chat,kind,start,end))
        totals[key]=rows[0][0] if first and first[0][0] and rows else None
        if first and first[0][0]: coverage[key]=first[0][0]
    mod_first=read(state,"SELECT date(MIN(at),'unixepoch') FROM nebulla_mod_log WHERE chat=?",(chat,))
    mod_rows=read(state,"SELECT command,COUNT(*) FROM nebulla_mod_log WHERE chat=? AND at>=CAST(strftime('%s',?) AS INTEGER) AND at<CAST(strftime('%s',?, '+1 day') AS INTEGER) GROUP BY command",args)
    if mod_first and mod_first[0][0]: coverage["mod_log"]=mod_first[0][0]
    totals["moderation_log"]=sum(r[1] for r in mod_rows) if mod_first and mod_first[0][0] and mod_rows is not None else None
    moderation=[dict(name=k,count=n) for k,n in mod_rows or [] if re.fullmatch(r"[\\w!:+ -]{1,60}",k)]
    bonus=read(state,"SELECT balance FROM mini_bonus_v2 WHERE chat=?",(chat,))
    meta=metadata(events,state).get(chat,{})
    membership=read(state,"SELECT present FROM publication_membership WHERE chat=?",(chat,))
    present=bool(membership[0][0]) if membership else None
    return dict(chat=str(chat),period=period,start=None if period=="all" else start,end=end,
                totals=totals,coverage=coverage,unavailable=unavailable,commands=commands,
                models=[dict(name=r[0],count=r[1]) for r in models or []],
                activity=[dict(day=k,**v) for k,v in sorted(activity.items())],
                roster_known=roster[0],roster_present=roster[1],present=present,moderation=moderation,group_bonus=bonus[0][0] if bonus else None,**meta)
