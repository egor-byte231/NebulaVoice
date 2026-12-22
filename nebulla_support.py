"""Public join-promo broadcast and the owner-bound error report flow."""
import asyncio
import datetime
import html
import json
import logging
import os
import sqlite3
import time
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import nebulla_join_bounty as bounty

PROMO_TEXT = """🎄✨ <b>Новорічна акція: +500 N-Coins</b> ✨🎄

Додай мене в групу з <b>10+ учасників</b> до <b>26 грудня 2026, 23:59</b> — і одразу отримай <b>+500 N-Coins</b> на свій баланс.

⚠️ Якщо протягом <b>6 годин</b> мене приберуть із групи, спишеться <b>500 N-Coins</b>. Баланс може піти в мінус.

🎅 Збирай N-Coins, відкривай кейси й купуй RP-предмети в /social.
📊 Перевірити баланс — команда «баланс».

❄️ Акція діє до 26.12.2026 23:59 (Київ).
🎁 З Новим роком!"""


def active(now=None):
    return bounty.active(now)


ASK_TEXT = """🛠 <b>Виникла помилка?</b>

Опиши її одним повідомленням: що ти робив(-ла), що сталося і в якому чаті.
Можна додати скріншот або фото.

Повідомлення отримає власник Nebulla.
Щоб скасувати — надішли /start."""

PENDING_TTL = 6 * 60 * 60
CAMPAIGN = 'join-promo-2026-newyear'


def schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS support_pending (uid INTEGER PRIMARY KEY, since INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS promo_campaigns (campaign TEXT PRIMARY KEY, status TEXT NOT NULL, '
               'started_at INTEGER, finished_at INTEGER, result TEXT)')
    db.commit()


def promo_keyboard(username):
    name=(username or 'Nebulavcbot').lstrip('@')
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='🎄 Додати Nebulla в групу', url=f'https://t.me/{name}?startgroup=true')],
        [InlineKeyboardButton(text='❓ Виникла помилка?', url=f'https://t.me/{name}?start=error')],
    ])


def recipients(db):
    chats=set()
    for sql in ('SELECT chat FROM broadcast_chats',
                "SELECT DISTINCT user_id FROM overview_users WHERE scope='private'",
                'SELECT chat FROM text_groups WHERE chat<0',
                'SELECT DISTINCT chat FROM group_overview_daily'):
        try:
            chats.update(row[0] for row in db.execute(sql))
        except sqlite3.Error:
            pass
    try:
        membership=dict(db.execute('SELECT chat,present FROM publication_membership'))
    except sqlite3.Error:
        membership={}
    chats.update(chat for chat,present in membership.items() if present)
    chats.difference_update(chat for chat,present in membership.items() if not present)
    chats.discard(0)
    return chats


async def broadcast_promo(bot, db, username, progress=None):
    if not active():
        logging.info('Join promo is over; broadcast skipped')
        return None
    chats=sorted(recipients(db))
    counts={'groups':[0,0],'private':[0,0]}
    keyboard=promo_keyboard(username)
    for index, chat in enumerate(chats,1):
        scope='groups' if chat<0 else 'private'
        try:
            await bot.send_message(chat,PROMO_TEXT,parse_mode='HTML',reply_markup=keyboard,
                                   disable_web_page_preview=True)
            counts[scope][0]+=1
        except Exception:
            counts[scope][1]+=1
            logging.warning('Join promo delivery failed for chat %s',chat)
        if progress and index%25==0:
            await progress(index,len(chats),counts)
        await asyncio.sleep(0.12)
    return counts


def counts_text(counts):
    return (f"📢 Розсилку завершено.\n"
            f"👥 Групи: ✅ {counts['groups'][0]} · ❌ {counts['groups'][1]}\n"
            f"👤 ЛС: ✅ {counts['private'][0]} · ❌ {counts['private'][1]}")


async def auto_promo(bot, db, username, delay=8):
    """Send the campaign once per deployment database, then never again."""
    if os.getenv('NEBULA_JOIN_PROMO_AUTO','1')=='0':
        logging.info('Auto join promo disabled by NEBULA_JOIN_PROMO_AUTO=0')
        return None
    schema(db)
    with db:
        claimed=db.execute("INSERT OR IGNORE INTO promo_campaigns(campaign,status,started_at) VALUES (?,'running',?)",
                           (CAMPAIGN,int(time.time()))).rowcount
    if not claimed:
        logging.info('Join promo campaign %s already handled',CAMPAIGN)
        return None
    try:
        if not active():
            with db:
                db.execute("UPDATE promo_campaigns SET status='skipped',finished_at=? WHERE campaign=?",
                           (int(time.time()),CAMPAIGN))
            logging.info('Join promo campaign %s skipped: deadline passed',CAMPAIGN)
            return None
        await asyncio.sleep(delay)
        counts=await broadcast_promo(bot,db,username)
        with db:
            db.execute("UPDATE promo_campaigns SET status=?,finished_at=?,result=? WHERE campaign=?",
                       ('done' if counts else 'skipped',int(time.time()),
                        json.dumps(counts,ensure_ascii=False) if counts else None,CAMPAIGN))
        logging.info('Auto join promo finished: %s',counts)
        return counts
    except Exception:
        with db:
            db.execute("UPDATE promo_campaigns SET status='failed',finished_at=? WHERE campaign=?",
                       (int(time.time()),CAMPAIGN))
        logging.exception('Auto join promo failed')
        return None


def clear(db, uid):
    try:
        with db:
            db.execute('DELETE FROM support_pending WHERE uid=?',(uid,))
    except sqlite3.Error:
        pass


def pending(db, uid):
    try:
        row=db.execute('SELECT since FROM support_pending WHERE uid=?',(uid,)).fetchone()
    except sqlite3.Error:
        return False
    if not row:
        return False
    if time.time()-row[0]>PENDING_TTL:
        logging.info('Support pending expired uid=%s',uid)
        clear(db,uid)
        return False
    return True


async def ask(db, m):
    schema(db)
    with db:
        db.execute('INSERT INTO support_pending(uid,since) VALUES (?,?) '
                   'ON CONFLICT(uid) DO UPDATE SET since=excluded.since',(m.from_user.id,int(time.time())))
    logging.info('Support prompt sent uid=%s',m.from_user.id)
    await m.answer(ASK_TEXT,parse_mode='HTML')


async def capture(bot, db, owner, m):
    uid=m.from_user.id
    name=' '.join(filter(None,[m.from_user.first_name,m.from_user.last_name])) or str(uid)
    username='@'+m.from_user.username if m.from_user.username else 'без username'
    when=datetime.datetime.now(ZoneInfo('Europe/Kyiv')).strftime('%d.%m.%Y %H:%M')
    body=(f'🛠 <b>Нове повідомлення про помилку</b>\n\n'
          f'👤 {html.escape(name)} ({html.escape(username)})\n'
          f'🆔 <code>{uid}</code>\n🕒 {when} (Київ)')
    text=m.text or m.caption
    if text:
        body+=f'\n\n<blockquote>{html.escape(text[:3000])}</blockquote>'
    clear(db,uid)
    logging.info('Support report captured uid=%s',uid)
    try:
        await bot.send_message(owner,body,parse_mode='HTML')
        if m.text is None:
            await bot.forward_message(owner,m.chat.id,m.message_id)
    except Exception:
        logging.exception('Support report delivery failed uid=%s',uid)
        with db:
            db.execute('INSERT OR REPLACE INTO support_pending VALUES (?,?)',(uid,int(time.time())))
        return await m.answer('⚠️ Не вдалося передати повідомлення. Спробуй ще раз трохи пізніше.')
    logging.info('Support report delivered uid=%s owner=%s',uid,owner)
    await m.answer('✅ Дякую! Повідомлення про помилку передано власнику Nebulla.')
