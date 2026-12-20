"""Test-group-only scheduled activity rewards and Social achievement announcements."""
import asyncio
from contextlib import closing
from datetime import datetime, time, timedelta
import html
import logging
import re
import sqlite3
from zoneinfo import ZoneInfo

CHAT = -1003926014033
KYIV = ZoneInfo("Europe/Kyiv")
PRIZES = {"daily": (100, 75, 50, 30, 20), "weekly": (500, 350, 250, 150, 100)}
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
    db.execute("CREATE TABLE IF NOT EXISTS group_digest_achievements (chat INTEGER NOT NULL,uid INTEGER NOT NULL,achievement TEXT NOT NULL,PRIMARY KEY(chat,uid,achievement))")


def has_table(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())


def name_link(db, uid, name, message):
    # A plain URL entity never uses Telegram's text_mention entity. With no
    # username, link to an actual message in this very group, not a DM mention.
    username = None
    if has_table(db,'group_roster'):
        row = db.execute("SELECT username FROM group_roster WHERE chat=? AND user_id=?",(CHAT,uid)).fetchone()
        username = row[0] if row else None
    label = html.escape(str(name or 'Учасник')[:80])
    if username and re.fullmatch(r'[A-Za-z0-9_]+',username):
        url = 'https://t.me/'+username
    elif message:
        url = f'https://t.me/c/{str(CHAT)[4:]}/{int(message)}'
    else:
        return label
    return f'<a href="{url}">{label}</a>'


def format_report(db, kind, start, end, preview):
    params = (CHAT,int(start.timestamp()),int(end.timestamp()))
    total, users = db.execute("SELECT COUNT(*),COUNT(DISTINCT author) FROM social_messages WHERE chat=? AND at>=? AND at<? AND author>0",params).fetchone()
    rows = db.execute("""SELECT m.author,COUNT(*) n,COALESCE(s.name,'Учасник'),MAX(m.message)
       FROM social_messages m LEFT JOIN social_message_names s ON s.id=m.author
       WHERE m.chat=? AND m.at>=? AND m.at<? AND m.author>0
       GROUP BY m.author ORDER BY n DESC,m.author ASC LIMIT 5""",params).fetchall()
    daily = kind=='daily'
    heading = '📊 <b>Статистика групи за день</b>' if daily else '🏆 <b>Статистика групи за тиждень</b>'
    if preview: heading += '\n🧪 Тестовий показ · без нарахування монет'
    period = f'{start:%d.%m.%Y %H:%M} — {end:%d.%m.%Y %H:%M}'
    lines = []
    rewards = []
    for i,(uid,n,name,msg) in enumerate(rows):
        prize=PRIZES[kind][i]
        medal=('🥇','🥈','🥉','4.','5.')[i]
        lines.append(f'{medal} {name_link(db,uid,name,msg)} — <b>{n}</b> повід. · +{prize} N-Coins')
        rewards.append((uid,prize))
    if not lines: lines=['За цей період ще немає зафіксованих повідомлень.']
    body=(f'{heading}\n{period} (Київ)\n\n💬 Повідомлень: <b>{total}</b>\n👥 Активних учасників: <b>{users}</b>'
          +'\n\n<b>Топ-5 активних учасників</b>\n<blockquote expandable>'+'\n'.join(lines)
          +'</blockquote>\n\n🪙 N-Coins можна витратити в /social: кейси, рулетки та RP-предмети.')
    return body,rewards


def enqueue_report(db, kind, start, end, due, preview=False):
    ref = f'preview-v1:{kind}' if preview else f'{kind}:{due.date().isoformat()}'
    if db.execute("SELECT 1 FROM group_digest_outbox WHERE chat=? AND ref=?",(CHAT,ref)).fetchone():
        return
    body,rewards = format_report(db,kind,start,end,preview)
    db.execute("INSERT INTO group_digest_outbox(chat,ref,body) VALUES (?,?,?)",(CHAT,ref,body))
    if not preview:
        for uid,prize in rewards:
            db.execute("INSERT OR IGNORE INTO social_ledger(uid,ref,delta) VALUES (?,?,?)",
                       (uid,f'group-digest:{CHAT}:{ref}',prize))


def achievements(db):
    if not has_table(db,'social_release') or not has_table(db,'mini_events'):
        return []
    release = db.execute("SELECT started FROM social_release WHERE id=1").fetchone()
    if not release: return []
    release = release[0]
    roster = has_table(db,'group_roster')
    sql = """SELECT m.author,COALESCE(s.name,'Учасник'),MAX(m.message)
      FROM social_messages m LEFT JOIN social_message_names s ON s.id=m.author
      WHERE m.chat=? AND m.author>0"""
    if roster:
        sql += " AND NOT EXISTS(SELECT 1 FROM group_roster r WHERE r.chat=m.chat AND r.user_id=m.author AND r.present=0)"
    sql += " GROUP BY m.author"
    results=[]
    for uid,name,msg in db.execute(sql,(CHAT,)).fetchall():
        counts=dict(db.execute("SELECT kind,COUNT(*) FROM mini_events WHERE author=? AND at>=? GROUP BY kind",(uid,release)))
        days=db.execute("""SELECT COUNT(*) FROM (
            SELECT CAST(at/86400 AS INTEGER) AS day FROM mini_events WHERE author=? AND at>=?
            UNION SELECT CAST(at/86400 AS INTEGER) FROM social_messages WHERE author=? AND at>=?
            UNION SELECT day FROM social_active_days WHERE author=? AND day>?)""",
            (uid,release,uid,release,uid,release//86400)).fetchone()[0]
        unlocked=[a for a in achievement_list(counts,days) if a['progress']>=a['target']]
        results.append((uid,name,msg,unlocked))
    return results


def enqueue_achievements(db, baseline):
    results = achievements(db)
    if baseline:
        lines=[]
        for uid,name,msg,unlocked in sorted(results,key=lambda r:(-len(r[3]),r[0]))[:5]:
            if unlocked:
                a=unlocked[-1]
                lines.append(f'{name_link(db,uid,name,msg)} — {html.escape(a["name"])} · {html.escape(a["tier"])} (+{a["reward"]} N-Coins)')
        text=('🏅 <b>Досягнення Nebulla Social</b>\n🧪 Тестовий показ (без нових нагород)\n\n'
              +'<blockquote expandable>'+('\n'.join(lines) if lines else 'Немає зафіксованих завершених досягнень.')+'</blockquote>'
              +'\n\nНові досягнення з’являтимуться тут автоматично. Забирай нагороди в /social.')
        db.execute("INSERT OR IGNORE INTO group_digest_outbox(chat,ref,body) VALUES (?,?,?)",(CHAT,'preview-v1:achievements',text))
    for uid,name,msg,unlocked in results:
        new=[]
        for a in unlocked:
            change=db.execute("INSERT OR IGNORE INTO group_digest_achievements VALUES (?,?,?)",(CHAT,uid,a['id']))
            if change.rowcount: new.append(a)
        if new and not baseline:
            for a in new:
                body=(f'🏅 <b>Нове досягнення!</b>\n{name_link(db,uid,name,msg)}\n'
                      f'<blockquote expandable>{html.escape(a["name"])} · {html.escape(a["tier"])}\n'
                      f'Нагорода: {a["reward"]} N-Coins</blockquote>\nЗабери нагороду в /social.')
                db.execute("INSERT OR IGNORE INTO group_digest_outbox(chat,ref,body) VALUES (?,?,?)",
                    (CHAT,f'achievement:{uid}:{a["id"]}',body))
    db.execute("UPDATE group_digest_config SET baseline=1 WHERE chat=?",(CHAT,))


def prepare(path, now, scan_achievements=True):
    with closing(sqlite3.connect(path,timeout=5)) as db, db:
        schema(db)
        db.execute("INSERT OR IGNORE INTO group_digest_config(chat,started) VALUES (?,?)",(CHAT,int(now.timestamp())))
        started,baseline=db.execute("SELECT started,baseline FROM group_digest_config WHERE chat=?",(CHAT,)).fetchone()
        for kind,start,end,due in periods(now,True):
            enqueue_report(db,kind,start,end,due,True)
        for kind,start,end,due in periods(now):
            if int(due.timestamp())>=started:
                enqueue_report(db,kind,start,end,due)
        if scan_achievements or not baseline:
            enqueue_achievements(db,not baseline)
        return db.execute("SELECT ref,body FROM group_digest_outbox WHERE chat=? AND sent=0 ORDER BY rowid LIMIT 20",(CHAT,)).fetchall()


def mark_sent(path,ref):
    with closing(sqlite3.connect(path,timeout=5)) as db, db:
        db.execute("UPDATE group_digest_outbox SET sent=1 WHERE chat=? AND ref=?",(CHAT,ref))


async def monitor(bot,path='state.db'):
    tick=0
    while True:
        try:
            rows=await asyncio.to_thread(prepare,path,datetime.now(KYIV),tick%4==0)
            for ref,body in rows:
                await bot.send_message(CHAT,body,parse_mode='HTML',disable_web_page_preview=True,disable_notification=True)
                await asyncio.to_thread(mark_sent,path,ref)
                await asyncio.sleep(.2)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.warning("Test group digest delivery deferred: %s",type(exc).__name__)
        tick+=1
        await asyncio.sleep(15)
