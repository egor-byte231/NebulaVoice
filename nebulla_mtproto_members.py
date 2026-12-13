"""Shared MTProto participant collection and durable history."""
import asyncio
import logging
import os
import sqlite3
import time
from contextlib import closing

COLLECT_LOCK = asyncio.Lock()

async def collect_members(bot, chat, source, stop=None):
    from telethon import TelegramClient
    from telethon.sessions import MemorySession
    from telethon.errors import FloodWaitError
    from telethon.tl.types import ChannelParticipant, ChannelParticipantSelf, ChatParticipant
    async with COLLECT_LOCK:
        if stop is not None and stop.is_set():
            return None, {}
        client=TelegramClient(MemorySession(),int(os.environ['TELEGRAM_API_ID']),
                              os.environ['TELEGRAM_API_HASH'],receive_updates=False,
                              flood_sleep_threshold=0)
        try:
            for attempt in range(3):
                try:
                    await client.start(bot_token=os.environ['BOT_TOKEN'])
                    users=await client.get_participants(chat)
                    break
                except FloodWaitError as exc:
                    logging.warning('Members MTProto source=%s chat=%s flood_wait=%s',source,chat,exc.seconds)
                    if exc.seconds>30 or attempt==2:
                        raise
                    if stop is None:
                        await asyncio.sleep(exc.seconds+1)
                    else:
                        try:
                            await asyncio.wait_for(stop.wait(),exc.seconds+1)
                            return None, {}
                        except asyncio.TimeoutError:
                            pass
            rows={}
            for user in users:
                if user.bot or user.deleted:
                    continue
                participant=getattr(user,'participant',None)
                date=getattr(participant,'date',None) if isinstance(participant,(ChannelParticipant,ChannelParticipantSelf,ChatParticipant)) else None
                rows[str(user.id)]=dict(id=str(user.id),name=' '.join(filter(None,(user.first_name,user.last_name))) or str(user.id),
                    username=user.username,joined=date.timestamp() if date else None,source='telegram')
        finally:
            await client.disconnect()
        try:
            actual=await asyncio.wait_for(bot.get_chat_member_count(chat),timeout=10)
        except Exception:
            actual=None
        logging.info('Members MTProto source=%s chat=%s raw=%s eligible=%s reported_total=%s bot_api_total=%s known_dates=%s',
                     source,chat,len(users),len(rows),getattr(users,'total',None),actual,
                     sum(row['joined'] is not None for row in rows.values()))
        return users,rows


def persist_telegram_rows(chat, remote):
    now=time.time()
    with closing(sqlite3.connect('state.db',timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS mtproto_join_history (
            chat INTEGER NOT NULL,user_id INTEGER NOT NULL,name TEXT NOT NULL,username TEXT,
            joined REAL,first_seen REAL NOT NULL,last_seen REAL NOT NULL,
            PRIMARY KEY(chat,user_id))""")
        db.executemany("""INSERT INTO mtproto_join_history
            (chat,user_id,name,username,joined,first_seen,last_seen) VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(chat,user_id) DO UPDATE SET
            name=excluded.name,username=excluded.username,
            joined=COALESCE(excluded.joined,mtproto_join_history.joined),
            last_seen=excluded.last_seen""",
            [(chat,int(r['id']),r['name'],r['username'],r['joined'],now,now)
             for r in remote.values()])
        return [dict(id=str(uid),name=name,username=username,joined=joined,source='telegram')
                for uid,name,username,joined in db.execute(
                    'SELECT user_id,name,username,joined FROM mtproto_join_history WHERE chat=?',(chat,))]

