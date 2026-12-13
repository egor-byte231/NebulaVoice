"""Owner-only recorded join history and confirmed bulk moderation."""
import asyncio
import base64
import datetime
import io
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

async def handle(bot, chat, payload, owner):
    action = payload['action']
    if action == 'join_history':
        rows = query_rows(chat)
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
        with closing(sqlite3.connect('state.db',timeout=5)) as db:
            if not db.execute('SELECT 1 FROM member_join_info WHERE chat=? AND user_id=?',(chat,uid)).fetchone():
                return error('Учасника не знайдено.',404)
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
        candidates=[r for r in query_rows(chat,cutoff) if int(r['id']) not in admins|exceptions|{owner,bot.id}]
        # Resolve username exceptions against live membership; never silently ignore an unknown exception.
        if names:
            found=set()
            for row in candidates:
                try:
                    member=await bot.get_chat_member(chat,int(row['id']))
                except TelegramAPIError:
                    return error('Не вдалося перевірити username винятків. Використайте ID або повторіть спробу.',409)
                username=(member.user.username or '').casefold()
                if username in names:
                    found.add(username)
                    exceptions.add(int(row['id']))
            if names-found:
                return error('Не знайдено серед кандидатів: '+', '.join('@'+x for x in sorted(names-found))+'. Використайте ID або видаліть зайві username.',409)
        rows=[r for r in candidates if int(r['id']) not in exceptions]
        now=time.monotonic()
        for key,value in list(PREVIEWS.items()):
            if value[0]<now: PREVIEWS.pop(key,None)
        if len(PREVIEWS)>=100: return error('Забагато запитів. Спробуйте пізніше.',409)
        token=secrets.token_urlsafe(24)
        PREVIEWS[token]=(now+300,chat,owner,rows)
        return web.json_response(dict(token=token,total=len(rows),rows=rows[:100]))
    if action=='join_ban':
        token=payload.get('token')
        if not isinstance(token,str): return error('Некоректне підтвердження.')
        preview=PREVIEWS.get(token)
        if not preview or preview[0]<time.monotonic() or preview[1:3]!=(chat,owner):
            return error('Підтвердження застаріло. Оновіть список.',409)
        if BULK_LOCK.locked(): return error('Інша операція блокування вже триває.',409)
        PREVIEWS.pop(token,None)
        counts=dict(done=0,skipped=0,failed=0)
        async with BULK_LOCK:
            for row in preview[3]:
                uid=int(row['id'])
                try:
                    current=await bot.get_chat_member(chat,uid)
                    if current.status not in ('member','restricted') or (current.status=='restricted' and not current.is_member):
                        counts['skipped']+=1
                        continue
                    try:
                        ok=await bot.ban_chat_member(chat,uid)
                    except TelegramRetryAfter as e:
                        await asyncio.sleep(e.retry_after+0.25)
                        ok=await bot.ban_chat_member(chat,uid)
                    counts['done' if ok else 'failed']+=1
                except TelegramAPIError:
                    counts['failed']+=1
                await asyncio.sleep(.1)
            try:
                await bot.send_message(chat, '🛡 Масове блокування нових учасників завершено.\n'
                    f"Заблоковано назавжди: {counts['done']}\nПропущено: {counts['skipped']}\nПомилок: {counts['failed']}")
            except TelegramAPIError:
                pass
        return web.json_response(counts)
    return error('Невідома дія.')
