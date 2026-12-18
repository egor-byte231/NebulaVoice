"""Resolve moderation targets without trusting historical usernames."""
import asyncio
import logging
import os
import sqlite3
import time

_client = None
_lock = asyncio.Lock()
_retry_at = 0


def install(db):
    # The roster is also written by the MTProto snapshot worker.
    db.executescript("""
    CREATE INDEX IF NOT EXISTS nebulla_roster_lookup ON group_roster(lower(username));
    CREATE TABLE IF NOT EXISTS nebulla_names(
        username TEXT, user_id INTEGER, first_seen INTEGER, last_seen INTEGER,
        PRIMARY KEY(username,user_id));
    CREATE TABLE IF NOT EXISTS nebulla_ban_events(
        chat INTEGER,user_id INTEGER,username TEXT,banned INTEGER,at INTEGER,
        PRIMARY KEY(chat,user_id,at,banned));
    CREATE INDEX IF NOT EXISTS nebulla_ban_names ON nebulla_ban_events(username,at);
    INSERT OR IGNORE INTO nebulla_names
        SELECT lower(username),user_id,CAST(first_seen AS INTEGER),
            CAST(coalesce(last_seen,first_seen) AS INTEGER)
        FROM group_roster WHERE coalesce(username,'')!='';
    """)
    for event, condition, suffix in (
        ('INSERT', '', 'insert'),
        ('UPDATE OF username', 'AND OLD.username IS NOT NEW.username', 'change'),
    ):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS nebulla_name_{suffix}
            AFTER {event} ON group_roster
            WHEN coalesce(NEW.username,'')!='' {condition}
            BEGIN
                INSERT INTO nebulla_names VALUES(lower(NEW.username),NEW.user_id,CAST(strftime('%s','now') AS INTEGER),CAST(strftime('%s','now') AS INTEGER))
                ON CONFLICT(username,user_id) DO UPDATE SET last_seen=excluded.last_seen;
            END""")
    for table in ('mtproto_join_history','ignore_group_users','ignore_global_users'):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
            db.execute(f'CREATE INDEX IF NOT EXISTS nebulla_lookup_{table} ON {table}(lower(username))')
    db.commit()


def remember(db, user):
    if user.username:
        now = int(time.time())
        db.execute("""INSERT INTO nebulla_names VALUES(?,?,?,?)
            ON CONFLICT(username,user_id) DO UPDATE SET last_seen=excluded.last_seen""",
            (user.username.lower(), user.id, now, now))


def ban_event(db, chat, user, banned, at):
    remember(db, user)
    db.execute("""INSERT OR IGNORE INTO nebulla_ban_events VALUES(?,?,?,?,?)""",
               (chat, user.id, (user.username or '').lower(), int(banned), int(at)))


async def close():
    global _client
    client, _client = _client, None
    if client is not None:
        await client.disconnect()


async def connect():
    global _client, _retry_at
    if not all(os.getenv(k) for k in ('TELEGRAM_API_ID','TELEGRAM_API_HASH','BOT_TOKEN')):
        return None
    async with _lock:
        if time.monotonic() < _retry_at:
            return None
        if _client is not None and _client.is_connected():
            return _client
        try:
            from telethon import TelegramClient
            from telethon.sessions import MemorySession
            await close()
            _client = TelegramClient(MemorySession(), int(os.environ['TELEGRAM_API_ID']),
                os.environ['TELEGRAM_API_HASH'], receive_updates=False,
                flood_sleep_threshold=0, request_retries=0, connection_retries=1)
            await asyncio.wait_for(_client.start(bot_token=os.environ['BOT_TOKEN']), 5)
            return _client
        except Exception as exc:
            _retry_at = time.monotonic() + max(5, getattr(exc,'seconds',0) or 0)
            logging.warning('MTProto connection unavailable: %s',type(exc).__name__)
            await close()
            return None


_slots = asyncio.Semaphore(4)


async def remote(name):
    global _retry_at
    async with _slots:
        client = await connect()
        if client is None:
            return None
        from telethon import functions, types
        try:
            result = await asyncio.wait_for(
                client(functions.contacts.ResolveUsernameRequest(username=name)), 3)
            return result.peer.user_id if isinstance(result.peer, types.PeerUser) else None
        except Exception as exc:
            kind = type(exc).__name__
            if kind not in ('UsernameNotOccupiedError','UsernameInvalidError'):
                delay = getattr(exc,'seconds',0) or 0
                if delay:
                    _retry_at = max(_retry_at,time.monotonic()+delay)
                logging.warning('MTProto username lookup unavailable: %s', kind)
            return None


def candidates(db, name):
    seen = set()
    for sql in (
        'SELECT user_id FROM nebulla_names WHERE username=? ORDER BY last_seen DESC',
        'SELECT user_id FROM nebulla_ban_events WHERE username=? ORDER BY at DESC',
        'SELECT user_id FROM group_roster WHERE lower(username)=?',
        'SELECT user_id FROM mtproto_join_history WHERE lower(username)=?',
        'SELECT user_id FROM ignore_group_users WHERE lower(username)=?',
        'SELECT user_id FROM ignore_global_users WHERE lower(username)=?',
    ):
        try:
            for uid, in db.execute(sql, (name,)):
                if uid and uid not in seen:
                    seen.add(uid)
                    yield uid
        except sqlite3.OperationalError as exc:
            if 'no such table' not in str(exc):
                raise


async def resolve(bot, db, chat, name):
    name = name.lower()
    checked = set()

    async def verify(uid):
        if not uid or uid in checked:
            return None
        checked.add(uid)
        try:
            member = await asyncio.wait_for(bot.get_chat_member(chat, uid), 3)
        except Exception as exc:
            logging.info('Member verification failed: %s', type(exc).__name__)
            return None
        if member.user.id != uid:
            return None
        with db:
            remember(db, member.user)
        if (member.user.username or '').lower() == name:
            return member

    for uid in candidates(db, name):
        member = await verify(uid)
        if member:
            return member
        if len(checked) >= 3:
            break
    uid = await remote(name)
    if uid:
        # Retry even if an earlier Bot API request failed temporarily.
        checked.discard(uid)
        member = await verify(uid)
        if member:
            return member
    try:
        admins = await asyncio.wait_for(bot.get_chat_administrators(chat), 3)
    except Exception:
        admins = ()
    for admin in admins:
        if (admin.user.username or '').lower() == name:
            member = await verify(admin.user.id)
            if member:
                return member
    raise ValueError('Не вдалося підтвердити поточний @username. Перевір нік або відповідай на повідомлення користувача. Для розбану можна вказати числовий ID.')
