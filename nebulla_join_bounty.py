"""N-Coin bounty for adding Nebulla to a group and a penalty for a quick removal."""
import asyncio
import datetime
import html
import logging
import time
from zoneinfo import ZoneInfo

REWARD = 500
FINE = 500
WINDOW = 6 * 60 * 60
MIN_MEMBERS = 10
OPEN_TO_EVERYONE = True
DEADLINE = datetime.datetime(2026, 12, 26, 23, 59, tzinfo=ZoneInfo('Europe/Kyiv'))
DEADLINE_TS = int(DEADLINE.timestamp())
ENDED_TEXT = ('🎄 <b>Новорічна акція завершилася</b>\n\n'
              'Бонус +500 N-Coins за додавання Nebulla в групу діяв до 26.12.2026 23:59.\n'
              'Дякую, що користуєшся ботом! ❄️')


def active(now=None):
    return (now or time.time()) <= DEADLINE_TS


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS join_bounty (
        chat INTEGER PRIMARY KEY,
        inviter INTEGER NOT NULL,
        joined_at INTEGER NOT NULL,
        members INTEGER,
        rewarded INTEGER NOT NULL DEFAULT 0,
        left_at INTEGER,
        fined INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS social_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,
        ref TEXT, item TEXT, delta INTEGER NOT NULL, UNIQUE(uid, ref))""")
    db.commit()


def balance(db, uid):
    return db.execute('SELECT COALESCE(SUM(delta),0) FROM social_ledger WHERE uid=?', (uid,)).fetchone()[0]


def _credit(db, uid, ref, item, delta):
    with db:
        changed = db.execute('INSERT OR IGNORE INTO social_ledger(uid,ref,item,delta) VALUES (?,?,?,?)',
                             (uid, ref, item, delta)).rowcount
    return changed == 1


async def _member_count(bot, chat):
    getter = getattr(bot, 'get_chat_member_count', None)
    if getter is None:
        return None
    try:
        return int(await asyncio.wait_for(getter(chat), 5))
    except Exception:
        logging.warning('Join bounty member count failed chat=%s', chat, exc_info=True)
        return None


async def _notify(bot, uid, text):
    try:
        await bot.send_message(uid, text, parse_mode='HTML')
    except Exception:
        logging.warning('Join bounty notice failed uid=%s', uid, exc_info=True)


def _title(event):
    return html.escape(getattr(event.chat, 'title', None) or 'групу')


def _elapsed(seconds):
    if seconds < 3600:
        return f'{max(1, seconds // 60)} хв'
    return f'{seconds // 3600} год {seconds % 3600 // 60} хв'


async def bot_joined(bot, db, event, owner=None):
    """Pay the inviter once per group when they add the bot to a chat with MIN_MEMBERS+ members."""
    inviter = getattr(getattr(event, 'from_user', None), 'id', None)
    if not inviter or getattr(event.from_user, 'is_bot', False) or db is None:
        return None
    if not OPEN_TO_EVERYONE and inviter != owner:
        return None
    schema(db)
    chat = event.chat.id
    joined_at = int(event.date.timestamp()) if getattr(event, 'date', None) else int(time.time())
    if joined_at > DEADLINE_TS:
        await _notify(bot, inviter, ENDED_TEXT)
        return None
    members = await _member_count(bot, chat)
    if members is None:
        return None
    row = db.execute('SELECT rewarded FROM join_bounty WHERE chat=?', (chat,)).fetchone()
    if row and row[0]:
        return None
    with db:
        if row:
            db.execute('UPDATE join_bounty SET inviter=?,members=?,joined_at=?,rewarded=?,left_at=NULL,fined=0 WHERE chat=?',
                       (inviter, members, joined_at, int(members >= MIN_MEMBERS), chat))
        else:
            db.execute('INSERT INTO join_bounty(chat,inviter,joined_at,members,rewarded) VALUES (?,?,?,?,?)',
                       (chat, inviter, joined_at, members, int(members >= MIN_MEMBERS)))
    if members < MIN_MEMBERS:
        await _notify(bot, inviter,
                      f'🎁 <b>Бонус за групу</b>\n\nNebulla додано до «{_title(event)}», але там лише '
                      f'{members} учасників. Для бонусу +{REWARD} N-Coins потрібно щонайменше {MIN_MEMBERS}.\n'
                      f'Додай бота повторно, коли група досягне порогу.')
        return None
    if not _credit(db, inviter, f'join-bounty:{chat}:{joined_at}', 'join-bounty', REWARD):
        return None
    await _notify(bot, inviter,
                  f'🎁 <b>Бонус за групу</b>\n\nNebulla додано до «{_title(event)}» — {members} учасників.\n'
                  f'Нараховано <b>+{REWARD} N-Coins</b>.\nБаланс: <b>{balance(db, inviter)} N-Coins</b>.\n\n'
                  f'Якщо бота приберуть із групи протягом 6 годин, спишеться {FINE} N-Coins. '
                  f'Баланс може піти в мінус.')
    return REWARD


async def bot_left(bot, db, event, owner=None):
    """Charge the inviter when the bot is removed from a rewarded group inside the 6-hour window."""
    if db is None:
        return None
    schema(db)
    chat = event.chat.id
    row = db.execute('SELECT inviter,joined_at,rewarded,fined FROM join_bounty WHERE chat=?', (chat,)).fetchone()
    if not row:
        return None
    inviter, joined_at, rewarded, fined = row
    now = int(event.date.timestamp()) if getattr(event, 'date', None) else int(time.time())
    if not rewarded or fined:
        with db:
            db.execute('UPDATE join_bounty SET left_at=COALESCE(left_at,?) WHERE chat=?', (now, chat))
        return None
    elapsed = max(0, now - joined_at)
    with db:
        db.execute('UPDATE join_bounty SET left_at=?,fined=1 WHERE chat=?', (now, chat))
    if elapsed >= WINDOW:
        return None
    if not _credit(db, inviter, f'join-bounty-fine:{chat}:{joined_at}', 'join-bounty-fine', -FINE):
        return None
    await _notify(bot, inviter,
                  f'⚠️ <b>Штраф за видалення</b>\n\nNebulla прибрали з «{_title(event)}» через '
                  f'{_elapsed(elapsed)} після додавання (ліміт 6 годин).\n'
                  f'Списано <b>−{FINE} N-Coins</b>.\nБаланс: <b>{balance(db, inviter)} N-Coins</b>.')
    return -FINE
