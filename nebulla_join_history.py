"""Owner-only recorded join history and confirmed bulk moderation."""
import asyncio
import base64
import datetime
import io
import os
import logging
import re
import secrets
import sqlite3
import time
from zoneinfo import ZoneInfo
from contextlib import closing
from aiohttp import web
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter

PREVIEWS = {}
PHOTO_LIMIT = asyncio.Semaphore(3)
BULK_LOCK = asyncio.Lock()
SYNC_LOCK = asyncio.Lock()
SNAPSHOTS = {}
SNAPSHOT_TTL = 1800

def query_rows(chat, cutoff=None):
    with closing(sqlite3.connect('state.db', timeout=5)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS group_roster (
            chat INTEGER NOT NULL,user_id INTEGER NOT NULL,name TEXT NOT NULL,username TEXT,
            first_seen REAL NOT NULL,last_seen REAL,joined REAL,left_at REAL,
            present INTEGER NOT NULL DEFAULT 1,messages INTEGER NOT NULL DEFAULT 0,
            voices INTEGER NOT NULL DEFAULT 0,circles INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(chat,user_id))""")
        sql = """SELECT j.user_id,COALESCE(r.name,CAST(j.user_id AS TEXT)),r.username,j.joined
                 FROM member_join_info j LEFT JOIN group_roster r ON r.chat=j.chat AND r.user_id=j.user_id
                 WHERE j.chat=?"""
        args = [chat]
        if cutoff is not None:
            sql += ' AND j.joined>=? AND r.present=1'
            args.append(cutoff)
        return [dict(id=str(uid),name=name,username=username,joined=joined) for uid,name,username,joined in
                db.execute(sql+' ORDER BY j.joined DESC,j.user_id',args)]

def error(message, status=400):
    return web.json_response({'error':message},status=status)

async def fetch_telegram_rows(chat):
    from telethon import TelegramClient
    from telethon.sessions import MemorySession
    from telethon.errors import FloodWaitError
    from telethon.tl.types import ChannelParticipant, ChannelParticipantSelf, ChatParticipant
    client = TelegramClient(MemorySession(), int(os.environ['TELEGRAM_API_ID']),
                            os.environ['TELEGRAM_API_HASH'], receive_updates=False,
                            flood_sleep_threshold=0)
    rows = {}
    try:
        # Same collection method and short FloodWait handling as nebulla_call.py.
        for attempt in range(3):
            try:
                await client.start(bot_token=os.environ['BOT_TOKEN'])
                users = await client.get_participants(chat)
                break
            except FloodWaitError as exc:
                if exc.seconds > 30 or attempt == 2:
                    raise
                await asyncio.sleep(exc.seconds + 1)
        for user in users:
            if getattr(user, 'bot', False) or getattr(user, 'deleted', False):
                continue
            participant = getattr(user, 'participant', None)
            # Admin dates may refer to promotion rather than joining.
            date = getattr(participant, 'date', None) if isinstance(participant, (ChannelParticipant, ChannelParticipantSelf, ChatParticipant)) else None
            rows[str(user.id)] = dict(id=str(user.id),
                name=' '.join(filter(None, (user.first_name, user.last_name))) or str(user.id),
                username=user.username, joined=date.timestamp() if date else None, source='telegram')
        logging.info('Join MTProto chat=%s raw=%s eligible=%s reported_total=%s known_dates=%s',
                     chat,len(users),len(rows),getattr(users,'total',None),
                     sum(row['joined'] is not None for row in rows.values()))
    finally:
        await client.disconnect()
    return rows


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


def merged_rows(remote, local, stored):
    result = {r['id']: dict(r) for r in stored}
    for r in local:
        previous=result.get(r['id'])
        if previous is None or previous['joined'] is None or (r['joined'] is not None and r['joined']>=previous['joined']):
            result[r['id']]=dict(r,source='nebulla')
    for uid, row in remote.items():
        previous = result.get(uid)
        result[uid] = dict(row)
        if row['joined'] is None and previous:
            result[uid]['joined'] = previous['joined']
            result[uid]['source'] = 'nebulla'
    return sorted(result.values(), key=lambda r: (r['joined'] is not None, r['joined'] or 0, r['id']), reverse=True)


def snapshot_for(chat, owner, token):
    if not isinstance(token, str):
        return None
    item = SNAPSHOTS.get(token)
    if not item or item[0] < time.monotonic() or item[1:3] != (chat, owner):
        return None
    return item[3]


def failure_reason(exc):
    if isinstance(exc, TelegramRetryAfter):
        return 'Telegram тимчасово обмежив запити.'
    msg=str(getattr(exc,'message','')).casefold()
    if any(x in msg for x in ('user not found','user_id_invalid','user id invalid','participant_id_invalid','peer_id_invalid','peer id invalid','member not found','participant not found')):
        return 'Користувача не знайдено або Telegram не розпізнає його ID.'
    if any(x in msg for x in ('user_not_participant','not a member','not a participant')):
        return 'Користувач уже не перебуває у групі.'
    if any(x in msg for x in ('user_deactivated','user is deactivated','input_user_deactivated')):
        return 'Акаунт видалено або деактивовано.'
    if any(x in msg for x in ('not enough rights','chat_admin_required','administrator','not enough permissions','forbidden')):
        return 'Недостатньо прав або користувач захищений правами адміністратора.'
    return 'Telegram не дозволив виконати дію.' if isinstance(exc,TelegramAPIError) else 'Технічна помилка перевірки або блокування.'


def current_member_reason(member):
    if member.status in ('creator','administrator'):
        return 'Власник або адміністратор групи.'
    if member.status == 'kicked':
        return 'Користувач уже заблокований.'
    if member.status == 'left' or (member.status=='restricted' and not member.is_member):
        return 'Користувач уже не перебуває у групі.'
    if member.status not in ('member','restricted'):
        return 'Користувач не є активним учасником групи.'
    return None


async def handle(bot, chat, payload, owner):
    action = payload['action']
    if action == 'join_sync':
        if SYNC_LOCK.locked(): return error('Завантаження іншого списку вже триває. Повторіть спробу.',409)
        async with SYNC_LOCK:
            try:
                remote = await asyncio.wait_for(fetch_telegram_rows(chat), timeout=90)
            except Exception:
                logging.exception('MTProto join sync failed for chat %s',chat)
                return error('Не вдалося завантажити вступи з Telegram. Повторіть спробу.',503)
        try:
            stored=persist_telegram_rows(chat,remote)
        except sqlite3.Error:
            logging.exception('Could not persist MTProto history for chat %s',chat)
            return error('Не вдалося зберегти список у базі. Повторіть спробу.',503)
        local = query_rows(chat)
        rows = merged_rows(remote, local, stored)
        now=time.monotonic()
        for key,item in list(SNAPSHOTS.items()):
            if item[0]<now or item[1:3]==(chat,owner): SNAPSHOTS.pop(key,None)
        if len(SNAPSHOTS)>=50: SNAPSHOTS.pop(next(iter(SNAPSHOTS)))
        token=secrets.token_urlsafe(24)
        SNAPSHOTS[token]=(now+SNAPSHOT_TTL,chat,owner,rows)
        return web.json_response(dict(token=token,total=len(rows),telegram=len(remote),local_only=sum(r['id'] not in remote for r in rows),stored_total=len(stored),unknown=sum(r['joined'] is None for r in rows)))
    if action == 'join_history':
        rows = snapshot_for(chat,owner,payload.get('snapshot'))
        if rows is None: return error('Спочатку завантажте вступи з Telegram.',409)
        search = str(payload.get('search','')).strip().casefold().lstrip('@')[:120]
        if search:
            rows = [r for r in rows if any(search in str(r[k] or '').casefold() for k in ('id','name','username'))]
        pages = max(1,(len(rows)+19)//20)
        try: page = max(0,min(pages-1,int(payload.get('page',0))))
        except (ValueError,TypeError): return error('Некоректна сторінка.')
        return web.json_response(dict(total=len(rows),pages=pages,page=page,rows=rows[page*20:page*20+20]))
    if action == 'join_photo':
        try: uid=int(payload['user_id'])
        except (KeyError,ValueError,TypeError): return error('Некоректний ID.')
        rows=snapshot_for(chat,owner,payload.get('snapshot'))
        if rows is None or not any(r['id']==str(uid) for r in rows):
            return error('Учасника не знайдено в завантаженому списку.',404)
        async with PHOTO_LIMIT:
            try:
                photos=await bot.get_user_profile_photos(uid,limit=1)
                if photos.total_count and photos.photos:
                    photo=min(photos.photos[0],key=lambda p:p.width*p.height)
                    if photo.file_size and photo.file_size>300000: return web.json_response({'data':None})
                    buf=io.BytesIO()
                    await bot.download(photo.file_id,destination=buf)
                    if buf.tell()<=300000:
                        return web.json_response({'data':'data:image/jpeg;base64,'+base64.b64encode(buf.getvalue()).decode()},headers={'Cache-Control':'no-store'})
            except TelegramAPIError:
                pass
        return web.json_response({'data':None})
    member=await bot.get_chat_member(chat,bot.id)
    if member.status!='creator' and not (member.status=='administrator' and member.can_restrict_members):
        return error('Надайте боту право обмежувати учасників.',409)
    if action=='join_preview':
        try:
            cutoff=datetime.datetime.strptime(payload['cutoff'],'%Y-%m-%dT%H:%M').replace(tzinfo=ZoneInfo('Europe/Kyiv')).timestamp()
            raw=str(payload.get('exceptions',''))
            if len(raw)>20000: raise ValueError()
            exceptions={int(x) for x in re.split(r'[,\s]+',raw.strip()) if x}
            raw_names=str(payload.get('exception_usernames',''))
            if len(raw_names)>20000: raise ValueError()
            names={x.lstrip('@').casefold() for x in re.split(r'[,\s]+',raw_names.strip()) if x}
            if any(not re.fullmatch(r'[a-z0-9_]{1,32}',x) for x in names): raise ValueError()
        except (KeyError,ValueError,TypeError): return error('Вкажіть дату, час і коректні ID винятків.')
        admins={a.user.id for a in await bot.get_chat_administrators(chat)}
        snapshot=snapshot_for(chat,owner,payload.get('snapshot'))
        if snapshot is None: return error('Спочатку завантажте вступи з Telegram.',409)
        candidates=[r for r in snapshot if r['joined'] is not None and r['joined']>=cutoff and int(r['id']) not in admins|exceptions|{owner,bot.id}]
        # Resolve username exceptions against live membership; never silently ignore an unknown exception.
        pre_skips=[]
        if names:
            found=set()
            checked=[]
            for row in candidates:
                try:
                    member=await bot.get_chat_member(chat,int(row['id']))
                except Exception as exc:
                    pre_skips.append(dict(id=row['id'],name=row['name'],reason=failure_reason(exc)))
                    logging.warning('Bulk preview skipped chat=%s user=%s: %s',chat,row['id'],type(exc).__name__)
                    continue
                reason=current_member_reason(member)
                if reason:
                    pre_skips.append(dict(id=row['id'],name=row['name'],reason=reason))
                    continue
                checked.append(row)
                username=(member.user.username or '').casefold()
                if username in names:
                    found.add(username)
                    exceptions.add(int(row['id']))
            # Unverified accounts were excluded; all remaining candidates were checked live.
            candidates=checked
        rows=[r for r in candidates if int(r['id']) not in exceptions]
        now=time.monotonic()
        for key,value in list(PREVIEWS.items()):
            if value[0]<now: PREVIEWS.pop(key,None)
        if len(PREVIEWS)>=100: return error('Забагато запитів. Спробуйте пізніше.',409)
        token=secrets.token_urlsafe(24)
        PREVIEWS[token]=(now+300,chat,owner,rows,pre_skips)
        return web.json_response(dict(token=token,total=len(rows),rows=rows[:100],details=pre_skips))
    if action=='join_ban':
        token=payload.get('token')
        if not isinstance(token,str): return error('Некоректне підтвердження.')
        preview=PREVIEWS.get(token)
        if not preview or preview[0]<time.monotonic() or preview[1:3]!=(chat,owner):
            return error('Підтвердження застаріло. Оновіть список.',409)
        if BULK_LOCK.locked(): return error('Інша операція блокування вже триває.',409)
        PREVIEWS.pop(token,None)
        details=list(preview[4])
        counts=dict(done=0,skipped=len(details),failed=0)
        async with BULK_LOCK:
            for row in preview[3]:
                try:
                    uid=int(row['id'])
                    current=await bot.get_chat_member(chat,uid)
                    reason=current_member_reason(current)
                    if reason:
                        counts['skipped']+=1
                        details.append(dict(id=row['id'],name=row['name'],reason=reason))
                        continue
                    try:
                        ok=await bot.ban_chat_member(chat,uid)
                    except TelegramRetryAfter as e:
                        if e.retry_after>30:
                            raise
                        await asyncio.sleep(e.retry_after+0.25)
                        ok=await bot.ban_chat_member(chat,uid)
                    if ok:
                        counts['done']+=1
                    else:
                        counts['failed']+=1
                        details.append(dict(id=row['id'],name=row['name'],reason='Telegram не підтвердив блокування.'))
                except Exception as exc:
                    reason=failure_reason(exc)
                    if reason.startswith(('Користувача не знайдено','Користувач уже','Акаунт видалено')):
                        counts['skipped']+=1
                    else:
                        counts['failed']+=1
                    details.append(dict(id=row['id'],name=row['name'],reason=reason))
                    logging.warning('Bulk ban skipped chat=%s user=%s: %s',chat,row['id'],type(exc).__name__)
                finally:
                    await asyncio.sleep(.1)
            try:
                await bot.send_message(chat, '🛡 Масове блокування нових учасників завершено.\n'
                    f"Заблоковано назавжди: {counts['done']}\nПропущено: {counts['skipped']}\nПомилок: {counts['failed']}")
                for offset in range(0,len(details),15):
                    lines=['Не вдалося заблокувати:']
                    for item in details[offset:offset+15]:
                        lines.append(f"{item['name'][:120]} (ID {item['id']}) — {item['reason']}")
                    await bot.send_message(chat,'\n'.join(lines),parse_mode=None)
            except TelegramAPIError:
                logging.exception('Could not send bulk ban report in %s',chat)
        counts['details']=details
        return web.json_response(counts)
    return error('Невідома дія.')
