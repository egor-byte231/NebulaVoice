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



def merge_roster(chat, remote, started):
    """Merge snapshot without inventing activity or deleting existing identities."""
    now=time.time()
    with closing(sqlite3.connect('state.db',timeout=10)) as db, db:
        for row in remote.values():
            uid=int(row['id'])
            name=row['name'][:120]
            username=row['username']
            db.execute("""INSERT INTO group_roster
                (chat,user_id,name,username,first_seen,joined,present)
                VALUES (?,?,?,?,?,?,1)
                ON CONFLICT(chat,user_id) DO UPDATE SET
                name=excluded.name,username=excluded.username,
                joined=COALESCE(group_roster.joined,excluded.joined),
                present=1,left_at=NULL
                WHERE COALESCE(group_roster.last_seen,0)<=?
                  AND COALESCE(group_roster.left_at,0)<=?
                  AND COALESCE(group_roster.joined,0)<=?""",
                (chat,uid,name,username,now,row['joined'],started,started,started))
            # Do not overwrite profiles observed by live updates after the scan began.
            if not db.execute("""SELECT 1 FROM group_roster WHERE user_id=?
                    AND MAX(COALESCE(last_seen,0),COALESCE(joined,0),COALESCE(left_at,0))>?
                    LIMIT 1""",(uid,started)).fetchone():
                db.execute("""INSERT INTO ignore_group_users
                    (chat,user_id,username,display_name) VALUES (?,?,?,?)
                    ON CONFLICT(chat,user_id) DO UPDATE SET
                    username=excluded.username,display_name=excluded.display_name""",
                    (chat,uid,username,name))
                db.execute("""INSERT INTO ignore_global_users
                    (user_id,username,display_name) VALUES (?,?,?)
                    ON CONFLICT(user_id) DO UPDATE SET
                    username=excluded.username,display_name=excluded.display_name""",
                    (uid,username,name))


SYNC_LOCK=asyncio.Lock()

async def initial_roster_sync(bot, owner, only_chat=None):
    async with SYNC_LOCK:
        await _initial_roster_sync(bot,owner,only_chat)

async def _initial_roster_sync(bot, owner, only_chat=None):
    """One successful initial snapshot per known group; retry incomplete runs on restart."""
    if not all(os.getenv(k) for k in ('TELEGRAM_API_ID','TELEGRAM_API_HASH','BOT_TOKEN')):
        logging.warning('Initial roster sync unavailable: missing MTProto configuration')
        return
    from telethon.errors import FloodWaitError
    with closing(sqlite3.connect('state.db',timeout=10)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS mtproto_roster_sync_v1 (chat INTEGER PRIMARY KEY, completed REAL NOT NULL, members INTEGER NOT NULL)')
        chats=set()
        for table in ('broadcast_chats','text_groups','group_overview_daily','publication_membership','group_roster'):
            try: chats.update(r[0] for r in db.execute(f'SELECT DISTINCT chat FROM {table} WHERE chat<0'))
            except sqlite3.OperationalError: continue
        done={r[0] for r in db.execute('SELECT chat FROM mtproto_roster_sync_v1')}
    from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramServerError, TelegramNetworkError, TelegramRetryAfter
    async def retry_read(fn, *args):
        for attempt in range(4):
            try:
                return await fn(*args)
            except (TelegramServerError, TelegramNetworkError, TelegramRetryAfter) as exc:
                delay=max(2**(attempt+1),getattr(exc,'retry_after',0))
                if attempt==3 or delay>60:
                    raise
                logging.warning('Initial roster temporary Telegram error; retry in %s seconds (%s)',delay,type(exc).__name__)
                await asyncio.sleep(delay)
    me=await retry_read(bot.get_me)
    counts=dict(ok=0,skipped=0,unavailable=0,incomplete=0,failed=0,members=0)
    pending={only_chat} if only_chat is not None else chats-done
    for chat in sorted(pending):
        try:
            member=await retry_read(bot.get_chat_member,chat,me.id)
            if member.status not in ('administrator','creator'):
                counts['skipped']+=1
                continue
            started=time.time()
            users,rows=await collect_members(bot,chat,'initial-roster')
            if users is None: continue
            member=await retry_read(bot.get_chat_member,chat,me.id)
            if member.status not in ('administrator','creator'):
                counts['skipped']+=1
                continue
            merge_roster(chat,rows,started)
            persist_telegram_rows(chat,rows)
            total=getattr(users,'total',None)
            actual=await retry_read(bot.get_chat_member_count,chat)
            if (total is not None and len(users)<total) or len(users)<actual:
                counts['incomplete']+=1
                logging.warning('Initial roster snapshot incomplete chat=%s raw=%s total=%s actual=%s',chat,len(users),total,actual)
            else:
                with closing(sqlite3.connect('state.db',timeout=10)) as db, db:
                    db.execute('INSERT OR REPLACE INTO mtproto_roster_sync_v1 VALUES (?,?,?)',(chat,time.time(),len(rows)))
                counts['ok']+=1
            counts['members']+=len(rows)
        except FloodWaitError as exc:
            counts['failed']+=1
            logging.warning('Initial roster sync paused by Telegram for %s seconds',exc.seconds)
            break
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            detail=str(exc).casefold()
            if any(reason in detail for reason in ('chat not found','bot was kicked','bot is not a member','group chat was deactivated','bot was blocked')):
                counts['unavailable']+=1
                logging.info('Initial roster skipped inaccessible chat=%s',chat)
            else:
                counts['failed']+=1
                logging.exception('Initial roster sync failed chat=%s',chat)
        except Exception:
            counts['failed']+=1
            logging.exception('Initial roster sync failed chat=%s',chat)
        finally:
            await asyncio.sleep(2)
    if pending:
        try:
            await bot.send_message(owner, 'MTProto: оновлення бази учасників\n'
                f"Групи: {counts['ok']} успішно, {counts['skipped']} без адмінки, {counts['unavailable']} недоступні, {counts['incomplete']} неповні, {counts['failed']} помилки.\n"
                f"Оброблено записів: {counts['members']}. Старі записи збережено.")
        except Exception:
            logging.exception('Initial roster sync report failed')
