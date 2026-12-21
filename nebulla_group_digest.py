"""Live group activity digests and event-driven Social achievement announcements."""
import asyncio
from contextlib import closing
from datetime import datetime, time, timedelta
import time as clock
import html
import logging
import re
import sqlite3
from zoneinfo import ZoneInfo

CHAT = -1003926014033  # Legacy test group, retained for migration/tests.
_WAKE = asyncio.Event()
KYIV = ZoneInfo("Europe/Kyiv")
PRIZES = {"daily": (100, 75, 50, 30, 20), "weekly": (500, 350, 250, 150, 100)}
MIN_MESSAGES = {"daily": 100, "weekly": 200}
MIN_GROUP_MEMBERS = 20
PAGE_SIZE = 20
PAGE_PREFIX = "socialtop:digest:"
TIERS = [('Бронза',50),('Срібло',150),('Золото',400),('Легендарне',1000),('Міфічне',2500)]
LOG = logging.getLogger(__name__)


def achievement_list(counts, days):
    result = []
    for category, name, value in [('audio','🎙️ Транскрипції',counts.get('audio',0)),
            ('text','🤖 Запити ШІ',counts.get('text',0)),('all','🌌 Дії в Nebulla',sum(counts.values())),
            ('days','🔥 Активні дні',days)]:
        targets = [1,3,7,14,30,45,60,90,120,180] if category=='days' else [1,5,10,20,50,100,200,500,1000,2500]
        for idx,target in enumerate(targets):
            tier,reward = TIERS[idx//2]
            result.append(dict(id=f'{category}:{target}',name=f'{name} · {target}',progress=min(value,target),
                               target=target,tier=tier,reward=reward))
    return result


def at(day, hour=0):
    return datetime.combine(day, time(hour), KYIV)


def periods(now, preview=False):
    now = now.astimezone(KYIV)
    today = now.date()
    monday = today - timedelta(days=today.weekday())
    if preview:
        return [('daily', at(today), now, now), ('weekly', at(today-timedelta(days=6)), now, now)]
    daily_due = at(today,21)
    if now < daily_due:
        daily_due = at(today-timedelta(days=1),21)
    weekly_due = at(monday,21)
    if now < weekly_due:
        weekly_due = at(monday-timedelta(days=7),21)
    # Monday's weekly digest covers the previous complete Monday-Sunday.
    return [('daily',at(daily_due.date()),daily_due,daily_due),
            ('weekly',at(weekly_due.date()-timedelta(days=7)),at(weekly_due.date()),weekly_due)]


def schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS social_messages (chat INTEGER NOT NULL,message INTEGER NOT NULL,author INTEGER NOT NULL,at INTEGER NOT NULL,PRIMARY KEY(chat,message))")
    db.execute("CREATE INDEX IF NOT EXISTS group_digest_period ON social_messages(chat,at,author)")
    db.execute("CREATE INDEX IF NOT EXISTS group_digest_author_at ON social_messages(author,at)")
    db.execute("CREATE TABLE IF NOT EXISTS social_message_names (id INTEGER PRIMARY KEY,name TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS social_active_days (author INTEGER NOT NULL,day INTEGER NOT NULL,PRIMARY KEY(author,day))")
    db.execute("CREATE TABLE IF NOT EXISTS social_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT,uid INTEGER NOT NULL,ref TEXT,item TEXT,delta INTEGER NOT NULL,UNIQUE(uid,ref))")
    db.execute("CREATE TABLE IF NOT EXISTS group_digest_config (chat INTEGER PRIMARY KEY,started INTEGER NOT NULL,baseline INTEGER NOT NULL DEFAULT 0)")
    db.execute("CREATE TABLE IF NOT EXISTS group_digest_outbox (chat INTEGER NOT NULL,ref TEXT NOT NULL,body TEXT NOT NULL,sent INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(chat,ref))")
    db.execute("CREATE TABLE IF NOT EXISTS group_digest_pages (chat INTEGER NOT NULL, ref TEXT NOT NULL, page INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY(chat,ref,page))")
    db.execute("CREATE TABLE IF NOT EXISTS group_digest_retry (chat INTEGER PRIMARY KEY, retry_at INTEGER NOT NULL, reason TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS group_digest_achievements (chat INTEGER NOT NULL,uid INTEGER NOT NULL,achievement TEXT NOT NULL,PRIMARY KEY(chat,uid,achievement))")


def has_table(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())


def name_link(db, chat, uid, name, message):
    # A plain URL entity never uses Telegram's text_mention entity. With no
    # username, link to an actual message in this very group, not a DM mention.
    username = None
    if has_table(db,'group_roster'):
        row = db.execute("SELECT username FROM group_roster WHERE chat=? AND user_id=?",(chat,uid)).fetchone()
        username = row[0] if row else None
    label = html.escape(str(name or 'Учасник').encode('utf-16-le')[:160].decode('utf-16-le','ignore'))
    if username and re.fullmatch(r'[A-Za-z0-9_]+',username):
        url = 'https://t.me/'+username
    elif message and str(chat).startswith("-100"):
        url = f'https://t.me/c/{str(chat)[4:]}/{int(message)}'
    else:
        # Basic Telegram groups do not have t.me/c deep links.
        return f'<a href="tg://openmessage?user_id={int(uid)}">{label}</a>'
    return f'<a href="{url}">{label}</a>'


def format_report_pages(db, chat, kind, start, end, preview=False, *, member_count=None):
    params = (chat,int(start.timestamp()),int(end.timestamp()))
    total, users = db.execute("SELECT COUNT(*),COUNT(DISTINCT author) FROM social_messages WHERE chat=? AND at>=? AND at<? AND author>0",params).fetchone()
    rows = db.execute("""SELECT m.author,COUNT(*) n,COALESCE(s.name,'Учасник'),MAX(m.message)
       FROM social_messages m LEFT JOIN social_message_names s ON s.id=m.author
       WHERE m.chat=? AND m.at>=? AND m.at<? AND m.author>0
       GROUP BY m.author ORDER BY n DESC,m.author ASC""",params).fetchall()
    daily = kind=='daily'
    heading = '📊 <b>Статистика групи за день</b>' if daily else '🏆 <b>Статистика групи за тиждень</b>'
    if preview: heading += '\n🧪 Тестовий показ · без нарахування монет'
    period = f'{start:%d.%m.%Y %H:%M} — {end:%d.%m.%Y %H:%M}'
    header=(f'{heading}\n{period} (Київ)\n\n💬 Повідомлень: <b>{total}</b>\n👥 Активних учасників: <b>{users}</b>'
            +'\n\n<b>Рейтинг активних учасників</b>')
    minimum=MIN_MESSAGES[kind]
    group_reason=None
    if member_count is None:
        group_reason='не вдалося перевірити кількість учасників групи'
    elif member_count < MIN_GROUP_MEMBERS:
        group_reason=f'у групі {member_count} учасн., потрібно щонайменше {MIN_GROUP_MEMBERS}'
    lines = []
    rewards = []
    for i,(uid,n,name,msg) in enumerate(rows):
        rank=i+1
        medal={1:'🥇',2:'🥈',3:'🥉'}.get(rank,f'{rank}.')
        line=f'{medal} {name_link(db,chat,uid,name,msg)} — <b>{n}</b> повід.'
        if i<len(PRIZES[kind]):
            if not group_reason and n >= minimum:
                prize=PRIZES[kind][i]
                line+=f' · +{prize} N-Coins'
                rewards.append((uid,prize))
            elif n < minimum:
                line+=f' · без нагороди (мін. {minimum} повід.)'
        lines.append(line)
    footer=f'🏅 N-Coins отримують лише перші 5 учасників: від {minimum} повід. за період; від {MIN_GROUP_MEMBERS} учасників у групі.'
    if group_reason:
        footer+=f'\n❌ Нагороди не видано: {group_reason}.'
    elif not rewards:
        footer+=f'\n❌ Нагороди не видано: ніхто не набрав {minimum} повідомлень.'
    elif len(rows)<len(PRIZES[kind]):
        footer+=f'\nℹ️ Не всі призові місця зайнято: активних учасників — {len(rows)}.'
    count=max(1,(len(lines)+PAGE_SIZE-1)//PAGE_SIZE)
    pages=[]
    for page in range(count):
        chunk=lines[page*PAGE_SIZE:(page+1)*PAGE_SIZE] or ['За цей період ще немає зафіксованих повідомлень.']
        position=f' · {page+1}/{count}' if count>1 else ''
        pages.append(header+position+'\n<blockquote expandable>'+'\n'.join(chunk)
            +'</blockquote>\n\n'+footer
            +'\n🪙 N-Coins можна витратити в /social: кейси, рулетки та RP-предмети.')
    return pages,rewards


def format_report(db,chat,kind,start,end,preview=False,*,member_count=None):
    pages,rewards=format_report_pages(db,chat,kind,start,end,preview,member_count=member_count)
    return pages[0],rewards


def enqueue_report(db,chat,kind,start,end,due):
    ref=f'{kind}:{due.date().isoformat()}'
    if db.execute("SELECT 1 FROM group_digest_outbox WHERE chat=? AND ref=?",(chat,ref)).fetchone():
        return
    pages,rewards=format_report_pages(db,chat,kind,start,end)
    db.execute("INSERT INTO group_digest_outbox(chat,ref,body) VALUES (?,?,?)",(chat,ref,pages[0]))
    db.executemany("INSERT INTO group_digest_pages(chat,ref,page,body) VALUES (?,?,?,?)",
                   ((chat,ref,i,body) for i,body in enumerate(pages)))
    for uid,prize in rewards:
        db.execute("INSERT OR IGNORE INTO group_digest_awards VALUES (?,?,?,?)",(chat,ref,uid,prize))


def refresh_pending_report(path,chat,ref,member_count):
    """Finalize a pending report using the current membership and reward rules.

    Also replaces legacy pending award plans; already delivered snapshots are untouched.
    """
    kind,date=ref.split(':',1)
    due=at(datetime.fromisoformat(date).date(),21)
    start,end=(at(due.date()),due) if kind=='daily' else (at(due.date()-timedelta(days=7)),at(due.date()))
    with closing(sqlite3.connect(path,timeout=5)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT sent FROM group_digest_outbox WHERE chat=? AND ref=?",(chat,ref)).fetchone()
        if not row or row[0]!=0:
            return None
        pages,rewards=format_report_pages(db,chat,kind,start,end,member_count=member_count)
        db.execute("UPDATE group_digest_outbox SET body=? WHERE chat=? AND ref=?",(pages[0],chat,ref))
        db.execute("DELETE FROM group_digest_pages WHERE chat=? AND ref=?",(chat,ref))
        db.execute("DELETE FROM group_digest_awards WHERE chat=? AND ref=?",(chat,ref))
        db.executemany("INSERT INTO group_digest_pages(chat,ref,page,body) VALUES (?,?,?,?)",
                       ((chat,ref,i,body) for i,body in enumerate(pages)))
        db.executemany("INSERT INTO group_digest_awards(chat,ref,uid,amount) VALUES (?,?,?,?)",
                       ((chat,ref,uid,amount) for uid,amount in rewards))
        return pages[0],len(pages)


def saved_page(path,chat,ref,page):
    with closing(sqlite3.connect(path,timeout=5)) as db:
        row=db.execute("SELECT body FROM group_digest_pages WHERE chat=? AND ref=? AND page=?",(chat,ref,page)).fetchone()
        if not row:
            return None
        total=db.execute("SELECT COUNT(*) FROM group_digest_pages WHERE chat=? AND ref=?",(chat,ref)).fetchone()[0]
        return row[0],total


def page_buttons(ref,page,total):
    if total<=1:
        return []
    buttons=[]
    if page>0: buttons.append(('◀️',f'{PAGE_PREFIX}{ref}:{page-1}'))
    buttons.append((f'{page+1} / {total}',f'{PAGE_PREFIX}{ref}:noop'))
    if page+1<total: buttons.append(('▶️',f'{PAGE_PREFIX}{ref}:{page+1}'))
    return buttons


def page_markup(ref,page,total):
    buttons=page_buttons(ref,page,total)
    if not buttons:
        return None
    from aiogram.types import InlineKeyboardMarkup,InlineKeyboardButton
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text,callback_data=data) for text,data in buttons]])


async def digest_page_callback(c):
    from aiogram.exceptions import TelegramBadRequest,TelegramForbiddenError
    from aiogram.types import Message
    msg=c.message
    if not isinstance(msg,Message) or msg.chat.type not in ('group','supergroup'):
        return await c.answer()
    match=re.fullmatch(r'socialtop:digest:((?:daily|weekly):\d{4}-\d{2}-\d{2}):(\d{1,8}|noop)',c.data or '')
    if not match or match[2]=='noop':
        return await c.answer()
    ref,page=match[1],int(match[2])
    saved=await asyncio.to_thread(saved_page,'state.db',msg.chat.id,ref,page)
    if not saved:
        return await c.answer('Ця сторінка недоступна.',show_alert=True)
    body,total=saved
    try:
        await msg.edit_text(body,parse_mode='HTML',disable_web_page_preview=True,
                            reply_markup=page_markup(ref,page,total))
    except TelegramBadRequest as exc:
        if 'message is not modified' not in str(exc).casefold():
            LOG.warning('Group digest page edit unavailable chat=%s',msg.chat.id)
            return await c.answer('Не вдалося відкрити сторінку.',show_alert=True)
    except TelegramForbiddenError:
        return await c.answer('Не вдалося відкрити сторінку.',show_alert=True)
    await c.answer()


def initialize(path='state.db'):
    with closing(sqlite3.connect(path,timeout=5)) as db, db:
        schema(db)
        db.execute("CREATE TABLE IF NOT EXISTS social_release (id INTEGER PRIMARY KEY,started INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS group_digest_awards (chat INTEGER,ref TEXT,uid INTEGER,amount INTEGER,PRIMARY KEY(chat,ref,uid))")
        db.execute("CREATE TABLE IF NOT EXISTS group_digest_global_achievements (uid INTEGER,achievement TEXT,PRIMARY KEY(uid,achievement))")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS group_digest_unique_achievement ON group_digest_outbox(ref) WHERE ref LIKE 'achievement:%'")
        cols={r[1] for r in db.execute("PRAGMA table_info(group_digest_outbox)")}
        if 'retry_at' not in cols:
            db.execute("ALTER TABLE group_digest_outbox ADD COLUMN retry_at INTEGER NOT NULL DEFAULT 0")
        # Never replay old previews or announcements from the test-only scanner.
        if db.execute("INSERT OR IGNORE INTO group_digest_config(chat,started,baseline) VALUES (0,?,1)",(int(clock.time()),)).rowcount:
            db.execute("INSERT OR IGNORE INTO group_digest_global_achievements SELECT uid,achievement FROM group_digest_achievements")
            db.execute("UPDATE group_digest_outbox SET sent=2 WHERE sent=0 AND (ref LIKE 'preview-v1:%' OR ref LIKE 'achievement:%')")


def eligible_chats(db):
    candidates=set()
    for table in ('publication_membership','group_roster','social_messages'):
        if has_table(db,table):
            if table=='publication_membership':
                candidates.update(r[0] for r in db.execute("SELECT chat FROM publication_membership WHERE chat<0 AND present=1"))
            else:
                candidates.update(r[0] for r in db.execute(f"SELECT DISTINCT chat FROM {table} WHERE chat<0"))
    if has_table(db,'publication_membership'):
        candidates.difference_update(r[0] for r in db.execute("SELECT chat FROM publication_membership WHERE present=0"))
    if has_table(db,'social_top_disabled'):
        candidates.difference_update(r[0] for r in db.execute("SELECT chat FROM social_top_disabled"))
    return sorted(candidates)


def prepare(path,now):
    with closing(sqlite3.connect(path,timeout=5)) as db, db:
        chats=eligible_chats(db)
        for chat in chats:
            db.execute("INSERT OR IGNORE INTO group_digest_config(chat,started,baseline) VALUES (?,?,1)",(chat,int(now.timestamp())))
        for kind,start,end,due in periods(now):
            for chat in chats:
                started=db.execute("SELECT started FROM group_digest_config WHERE chat=?",(chat,)).fetchone()[0]
                if int(due.timestamp())>=started:
                    enqueue_report(db,chat,kind,start,end,due)
        if has_table(db,'publication_membership'):
            db.execute("""UPDATE group_digest_outbox SET sent=2 WHERE sent=0 AND chat IN
                (SELECT chat FROM publication_membership WHERE present=0)""")
        if has_table(db,'social_top_disabled'):
            db.execute("""UPDATE group_digest_outbox SET sent=2 WHERE sent=0 AND (ref LIKE 'daily:%' OR ref LIKE 'weekly:%')
                AND chat IN (SELECT chat FROM social_top_disabled)""")
        return pending(db,now)


def pending(db,now):
    return db.execute("""SELECT chat,ref,body FROM group_digest_outbox
        WHERE sent=0 AND retry_at<=? AND NOT EXISTS (
            SELECT 1 FROM group_digest_retry r WHERE r.chat=group_digest_outbox.chat AND r.retry_at>?
        ) ORDER BY CASE WHEN ref LIKE 'achievement:%' THEN 0 ELSE 1 END,rowid LIMIT 20""",
        (int(now.timestamp()),int(now.timestamp()))).fetchall()


def pending_only(path,now):
    with closing(sqlite3.connect(path,timeout=5)) as db:
        return pending(db,now)


def mark_sent(path,chat,ref):
    # Credit only after Telegram accepts the report; a stable reference protects
    # both the legacy test payouts and retried delivery from double credits.
    with closing(sqlite3.connect(path,timeout=5)) as db, db:
        for uid,amount in db.execute("SELECT uid,amount FROM group_digest_awards WHERE chat=? AND ref=?",(chat,ref)):
            db.execute("INSERT OR IGNORE INTO social_ledger(uid,ref,delta) VALUES (?,?,?)",
                       (uid,f'group-digest:{chat}:{ref}',amount))
        db.execute("UPDATE group_digest_outbox SET sent=1 WHERE chat=? AND ref=?",(chat,ref))


def postpone(path,chat,ref,delay=None):
    with closing(sqlite3.connect(path,timeout=5)) as db, db:
        if delay is None:
            db.execute("UPDATE group_digest_outbox SET sent=2 WHERE chat=? AND ref=?",(chat,ref))
        else:
            db.execute("UPDATE group_digest_outbox SET retry_at=? WHERE chat=? AND ref=?",
                       (int(clock.time()+delay),chat,ref))


def postpone_chat(path, chat, delay, reason):
    # One persisted circuit breaker for all reports (including new outbox rows).
    # Never infer departure from chat-not-found; keep statistics, pages and rewards.
    with closing(sqlite3.connect(path,timeout=5)) as db, db:
        db.execute("""INSERT INTO group_digest_retry(chat,retry_at,reason) VALUES (?,?,?)
            ON CONFLICT(chat) DO UPDATE SET retry_at=MAX(group_digest_retry.retry_at,excluded.retry_at),reason=excluded.reason""",
            (chat,int(clock.time()+delay),reason))


def clear_chat_retry(path, chat):
    with closing(sqlite3.connect(path,timeout=5)) as db, db:
        if has_table(db,'group_digest_retry'):
            db.execute("DELETE FROM group_digest_retry WHERE chat=?",(chat,))


def digest_failure(exc):
    reason=str(getattr(exc,'message','') or exc).casefold()
    if any(x in reason for x in ('chat not found','bot was kicked','bot is not a member','group chat was deactivated')):
        return 'chat_unavailable',6*3600
    if any(x in reason for x in ('not enough rights','have no rights',"bot can't send","not allowed to send","chat write forbidden")):
        return 'send_permission',3600
    if type(exc).__name__=='TelegramForbiddenError':
        return 'forbidden',3600
    return 'request_rejected',0


async def day_before(q,uid,stamp):
    """Return whether this event adds a day to the same counters as /social."""
    rows=await q("SELECT started FROM social_release WHERE id=1")
    if not rows or stamp<rows[0]['started']:
        return None
    release=rows[0]['started']
    day=stamp//86400
    lower=max(release,day*86400)
    upper=(day+1)*86400
    row=(await q("""SELECT CASE WHEN EXISTS(SELECT 1 FROM social_active_days WHERE author=? AND day=? AND day>?) THEN 1
        WHEN EXISTS(SELECT 1 FROM social_messages WHERE author=? AND at>=? AND at<?) THEN 1
        WHEN EXISTS(SELECT 1 FROM mini_events WHERE author=? AND at>=? AND at<?) THEN 1 ELSE 0 END AS seen""",
        (uid,day,release//86400,uid,lower,upper,uid,lower,upper)))[0]
    return (release,not bool(row['seen']))


async def completed(q,event,before,kind=None):
    if not before or event.chat.type not in ('group','supergroup') or not event.from_user or event.from_user.is_bot:
        return
    release,new_day=before
    uid=event.from_user.id;chat=event.chat.id
    counts={}
    if kind:
        counts={r['kind']:r['n'] for r in await q("SELECT kind,COUNT(*) n FROM mini_events WHERE author=? AND at>=? GROUP BY kind",(uid,release))}
    days=0
    if new_day:
        days=(await q("""SELECT COUNT(*) n FROM (
            SELECT CAST(at/86400 AS INTEGER) AS day FROM mini_events WHERE author=? AND at>=?
            UNION SELECT CAST(at/86400 AS INTEGER) FROM social_messages WHERE author=? AND at>=?
            UNION SELECT day FROM social_active_days WHERE author=? AND day>?)""",
            (uid,release,uid,release,uid,release//86400)))[0]['n']
    values={**counts,'all':sum(counts.values()),'days':days}
    categories={kind,'all'} if kind else set()
    if new_day: categories.add('days')
    for a in achievement_list(counts,days):
        category=a['id'].split(':',1)[0]
        if category not in categories or values.get(category)!=a['target']:
            continue
        # The threshold must be crossed by this event, not merely be historical.
        # Global deduplication prevents broadcasting the same achievement in other chats.
        name=html.escape(str(event.from_user.full_name)[:80])
        uname=getattr(event.from_user,'username',None)
        if uname and re.fullmatch(r'[A-Za-z0-9_]+',uname):
            name=f'<a href="https://t.me/{uname}">{name}</a>'
        elif str(chat).startswith('-100'):
            name=f'<a href="https://t.me/c/{str(chat)[4:]}/{int(event.message_id)}">{name}</a>'
        else:
            from nebulla_profile_links import profile_link
            name=profile_link(uid,event.from_user.full_name)
        body=(f'🏅 <b>Нове досягнення!</b>\n{name}\n'
              f'<blockquote expandable>{html.escape(a["name"])} · {html.escape(a["tier"])}\n'
              f'Нагорода: {a["reward"]} N-Coins</blockquote>\nЗабери нагороду в /social.')
        ref=f'achievement:{uid}:{a["id"]}'
        # One atomic outbox insert; its partial unique index prevents the
        # same global achievement from being announced in multiple groups.
        inserted=await q("""INSERT OR IGNORE INTO group_digest_outbox(chat,ref,body)
            SELECT ?,?,? WHERE NOT EXISTS(SELECT 1 FROM group_digest_global_achievements WHERE uid=? AND achievement=?)
            RETURNING ref""",(chat,ref,body,uid,a['id']))
        if inserted: _WAKE.set()


async def monitor(bot,path='state.db'):
    from aiogram.exceptions import TelegramForbiddenError,TelegramBadRequest,TelegramRetryAfter
    await asyncio.to_thread(initialize,path)
    next_schedule=0
    while True:
        _WAKE.clear()
        try:
            if clock.monotonic()>=next_schedule:
                next_schedule=clock.monotonic()+15
                rows=await asyncio.to_thread(prepare,path,datetime.now(KYIV))
            else:
                rows=await asyncio.to_thread(pending_only,path,datetime.now(KYIV))
            deferred_chats=set()
            member_counts={}
            for chat,ref,body in rows:
                if chat in deferred_chats:
                    continue
                try:
                    kwargs={}
                    if ref.startswith(('daily:','weekly:')):
                        if chat not in member_counts:
                            try:
                                member_counts[chat]=await asyncio.wait_for(bot.get_chat_member_count(chat),timeout=5)
                            except TelegramRetryAfter:
                                raise
                            except Exception as exc:
                                LOG.warning('Group digest member count unavailable chat=%s type=%s',chat,type(exc).__name__)
                                member_counts[chat]=None
                        saved=await asyncio.to_thread(refresh_pending_report,path,chat,ref,member_counts[chat])
                        if not saved:
                            continue
                        body,total_pages=saved
                        if total_pages>1:
                            kwargs['reply_markup']=page_markup(ref,0,total_pages)
                    await bot.send_message(chat,body,parse_mode='HTML',disable_web_page_preview=True,disable_notification=True,**kwargs)
                except TelegramRetryAfter as exc:
                    await asyncio.to_thread(postpone,path,chat,ref,max(1,exc.retry_after))
                    await asyncio.sleep(max(1,exc.retry_after))
                    break
                except (TelegramForbiddenError,TelegramBadRequest) as exc:
                    reason,delay=digest_failure(exc)
                    if delay:
                        await asyncio.to_thread(postpone_chat,path,chat,delay,reason)
                        deferred_chats.add(chat)
                    else:
                        await asyncio.to_thread(postpone,path,chat,ref,300)
                    LOG.warning('Group digest unavailable chat=%s type=%s reason=%s retry=%ss',chat,type(exc).__name__,reason,delay or 300)
                except Exception as exc:
                    await asyncio.to_thread(postpone,path,chat,ref,60)
                    LOG.warning('Group digest delivery deferred chat=%s type=%s',chat,type(exc).__name__)
                else:
                    await asyncio.to_thread(mark_sent,path,chat,ref)
                await asyncio.sleep(.2)
                if _WAKE.is_set(): break
            if _WAKE.is_set() or len(rows)>=20:
                continue
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.warning('Group digest worker deferred: %s',type(exc).__name__)
        try: await asyncio.wait_for(_WAKE.wait(),timeout=max(.1,min(15,next_schedule-clock.monotonic())))
        except asyncio.TimeoutError: pass
