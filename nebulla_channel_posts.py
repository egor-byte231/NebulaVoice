"""Owner-only channel publishing. The destination is fixed server-side."""
import asyncio
import json
import logging
import sqlite3
from contextlib import closing
from aiogram.exceptions import TelegramRetryAfter
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit
from aiohttp import web
from nebulla_post_upload import handle_upload, references, file_kind
from aiogram.types import (BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
    InputMediaPhoto, InputMediaVideo, InputMediaDocument, MessageEntity)

CHANNEL=-1006069307071
MAX_FILE=20*1024*1024
MAX_TOTAL=60*1024*1024
DRAFTS={}
LOCK=asyncio.Lock()
REPLY_PENDING={}
REPLY_DRAFTS={}

def err(message,status=400):
    return web.json_response({'error':message},status=status)

def units(s):
    return len(s.encode('utf-16-le'))//2

def valid_url(value):
    try:
        u=urlsplit(value)
        return u.scheme in ('http','https') and bool(u.hostname) and not any(c.isspace() for c in value) and len(value)<=2048
    except ValueError:
        return False

def parse_body(raw):
    # Quote markers are editor syntax; Telegram receives real UTF-16 entities.
    pattern=re.compile(r'\[(/?quote|/?collapse)\]|\[link=([^\]\r\n]+?),\s*tekst=([^\]\r\n]+)\]')
    parts=[]; entities=[]; pos=0; offset=0; quote=None
    for m in pattern.finditer(raw):
        prefix=raw[pos:m.start()]
        parts.append(prefix); offset+=units(prefix)
        tag=m[1]
        if tag:
            if tag.startswith('/'):
                if not quote or quote[0]!=tag[1:] or offset==quote[1]:
                    raise ValueError('Некоректна або порожня цитата.')
                entities.append(MessageEntity(type='expandable_blockquote' if quote[0]=='collapse' else 'blockquote',offset=quote[1],length=offset-quote[1]))
                quote=None
            else:
                if quote: raise ValueError('Цитати не можуть вкладатися одна в одну.')
                quote=(tag,offset)
        else:
            url,label=(v.strip() for v in m.groups()[1:])
            if not valid_url(url) or not label: raise ValueError('Некоректне посилання.')
            parts.append(label)
            entities.append(MessageEntity(type='text_link',offset=offset,length=units(label),url=url))
            offset+=units(label)
        pos=m.end()
    parts.append(raw[pos:])
    body=''.join(parts)
    if quote: raise ValueError('Цитату не закрито.')
    if '[link=' in body: raise ValueError('Перевір формат посилання.')
    # Quotes must occupy full lines. Reject malformed manually entered markup.
    encoded=body.encode('utf-16-le')
    for e in entities:
        if e.type in ('blockquote','expandable_blockquote'):
            before=encoded[:e.offset*2].decode('utf-16-le')
            after=encoded[(e.offset+e.length)*2:].decode('utf-16-le')
            if (before and not before.endswith('\n')) or (after and not after.startswith('\n')):
                raise ValueError('Цитата має починатися та закінчуватися на окремому рядку.')
    entities.sort(key=lambda e:(e.offset,-e.length))
    return body,entities

def source_message(value, owner):
    u=urlsplit(value.strip())
    if u.scheme!='https' or u.netloc.lower()!='t.me' or u.query or u.fragment:
        raise ValueError('Встав посилання на повідомлення Telegram.')
    parts=u.path.strip('/').split('/')
    if len(parts)==3 and parts[0]=='c' and parts[1].isdigit() and parts[2].isdigit():
        chat=int('-100'+parts[1])
    elif len(parts)==2 and re.fullmatch(r'[A-Za-z0-9_]{5,32}',parts[0]) and parts[1].isdigit():
        chat='@'+parts[0]
    elif len(parts)==2 and parts[0]=='private' and parts[1].isdigit():
        chat=owner
    else:
        raise ValueError('Формат: https://t.me/c/ID/номер або https://t.me/username/номер.')
    mid=int(parts[-1])
    if mid<=0: raise ValueError('Некоректний номер повідомлення.')
    return chat,mid

def keyboard(button):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=button[0],url=button[1])]]) if button else None

def pin_minutes(payload):
    if payload.get('pin_enabled') is not True: return 0
    value=payload.get('pin_minutes')
    if type(value) is not int or not 1<=value<=43200:
        raise ValueError('Тривалість закріплення: від 1 хвилини до 30 днів.')
    return value

def pin_footer(body,entities,expires):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    date=datetime.fromtimestamp(expires,ZoneInfo('Europe/Kyiv')).strftime('%d.%m.%Y о %H:%M')
    footer=f'📌 Бот автоматично відкріпить це повідомлення {date} (за Києвом).'
    prefix=body+'\n\n' if body else ''
    return prefix+footer,list(entities)+[MessageEntity(type='blockquote',offset=units(prefix),length=units(footer))]

async def can_pin(bot,chat):
    if chat>0: return True
    try:
        info=await bot.get_chat(chat)
        member=await bot.get_chat_member(chat,bot.id)
        return member.status=='creator' or (member.status=='administrator' and bool(getattr(member,'can_edit_messages' if info.type=='channel' else 'can_pin_messages',False)))
    except Exception:
        return False

async def schedule_pin(bot,chat,mid,expires):
    # Reuse the persistent scheduler used by ordinary broadcasts.
    with closing(sqlite3.connect('state.db',timeout=5)) as db:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS broadcast_pins (chat INTEGER,message_id INTEGER,expires REAL,PRIMARY KEY(chat,message_id))')
            db.execute('INSERT OR REPLACE INTO broadcast_pins VALUES (?,?,?)',(chat,mid,expires))
    try:
        await bot.pin_chat_message(chat,mid,disable_notification=True)
    except Exception:
        with closing(sqlite3.connect('state.db',timeout=5)) as db:
            with db: db.execute('DELETE FROM broadcast_pins WHERE chat=? AND message_id=?',(chat,mid))
        raise

async def send_post(bot,chat,draft):
    body,entities,files,button=draft[:4]
    minutes=draft[4] if len(draft)>4 else 0
    kb=keyboard(button)
    expires=time.time()+minutes*60 if minutes and chat!=CHANNEL and await can_pin(bot,chat) else None
    sent=0
    target=None
    media_caption=False
    copied=False
    if isinstance(files,dict):
        target=await bot.copy_message(chat_id=chat,from_chat_id=files['chat'],message_id=files['mid'],reply_markup=kb)
        copied=True
        sent=1
    elif not files:
        target=await bot.send_message(chat,body,entities=entities,parse_mode=None,reply_markup=kb)
        sent=1
    elif len(files)==1 and units(pin_footer(body,entities,expires)[0] if expires else body)<=1024:
        kind,name,data=files[0]
        if isinstance(data,dict):
            target=await bot.copy_message(chat_id=chat,from_chat_id=data['chat'],message_id=data['mid'],caption=body or '',caption_entities=entities or None,parse_mode=None,reply_markup=kb)
        else:
            target=await getattr(bot,'send_'+kind)(chat,BufferedInputFile(data,filename=name),caption=body or None,
                caption_entities=entities or None,parse_mode=None,reply_markup=kb)
        media_caption=True
        sent=1
    else:
        index=0
        while index<len(files):
            if isinstance(files[index][2],dict):
                _,_,ref=files[index]; index+=1
                target=await bot.copy_message(chat_id=chat,from_chat_id=ref['chat'],message_id=ref['mid'])
                sent+=1
                continue
            group=[]
            is_doc=files[index][0]=='document'
            while index<len(files) and not isinstance(files[index][2],dict) and (files[index][0]=='document')==is_doc and len(group)<10:
                group.append(files[index]);index+=1
            if len(group)==1:
                kind,name,data=group[0]
                target=await getattr(bot,'send_'+kind)(chat,BufferedInputFile(data,filename=name))
            else:
                classes={'photo':InputMediaPhoto,'video':InputMediaVideo,'document':InputMediaDocument}
                messages=await bot.send_media_group(chat,[classes[k](media=BufferedInputFile(data,filename=n)) for k,n,data in group])
                target=messages[0]
            sent+=len(group)
        if body or button or expires:
            body=body or '📎 Матеріали публікації'
            target=await bot.send_message(chat,body,entities=entities,parse_mode=None,reply_markup=kb)
            sent+=1
    pinned=False
    if expires and target:
        expires=time.time()+minutes*60
        try:
            await schedule_pin(bot,chat,target.message_id,expires)
            pinned=True
            full,formatted=pin_footer(body,entities,expires)
            if copied:
                # A copied message may be an uneditable service/media type; preserve it.
                await bot.send_message(chat,full,entities=formatted,parse_mode=None,reply_parameters={'message_id':target.message_id})
            elif media_caption:
                await bot.edit_message_caption(chat_id=chat,message_id=target.message_id,caption=full,caption_entities=formatted,parse_mode=None,reply_markup=kb)
            else:
                await bot.edit_message_text(full,chat_id=chat,message_id=target.message_id,entities=formatted,parse_mode=None,reply_markup=kb)
        except Exception:
            logging.warning('Channel post pin/footer failed chat=%s',chat,exc_info=True)
    return sent,pinned

def broadcast_targets():
    with closing(sqlite3.connect('state.db',timeout=5)) as db:
        chats={r[0] for r in db.execute('SELECT chat FROM broadcast_chats')}
        chats.update(r[0] for r in db.execute("SELECT DISTINCT user_id FROM overview_users WHERE scope='private'"))
        chats.update(r[0] for r in db.execute('SELECT chat FROM text_groups WHERE chat<0'))
        chats.update(r[0] for r in db.execute('SELECT DISTINCT chat FROM group_overview_daily'))
        membership=dict(db.execute('SELECT chat,present FROM publication_membership'))
        chats.update(chat for chat,present in membership.items() if present)
        chats.difference_update(chat for chat,present in membership.items() if not present)
    return sorted(chats-{0,CHANNEL})

async def distribute_post(bot,draft,owner,targets):
    counts={'groups':[0,0],'private':[0,0]}
    pinned=pin_failed=0
    for chat in targets:
        scope='groups' if chat<0 else 'private'
        try:
            if chat<0 and (await bot.get_chat(chat)).type not in ('group','supergroup'):
                continue
            try:
                _,did_pin=await send_post(bot,chat,draft)
                if len(draft)>4 and draft[4]:
                    if did_pin: pinned+=1
                    else: pin_failed+=1
            except TelegramRetryAfter as exc:
                # A multi-message post may have partially arrived; never replay it.
                counts[scope][1]+=1
                await asyncio.sleep(exc.retry_after+1)
                continue
            counts[scope][0]+=1
        except Exception:
            counts[scope][1]+=1
        await asyncio.sleep(0.1)
    report='📢 Розсилка публікації завершена.\nГрупи: '+str(counts['groups'][0])+' успішно, '+str(counts['groups'][1])+' помилок.\nЛС: '+str(counts['private'][0])+' успішно, '+str(counts['private'][1])+' помилок.'
    if len(draft)>4 and draft[4]: report+=f'\n📌 Закріплено: {pinned}; без закріплення: {pin_failed}.'
    try:
        await bot.send_message(owner,report,parse_mode=None)
    except Exception:
        logging.exception('Channel broadcast report failed')

BROADCAST_TASK=None

def start_distribution(bot,draft,owner,targets):
    global BROADCAST_TASK
    BROADCAST_TASK=asyncio.create_task(distribute_post(bot,draft,owner,targets))

async def reply_select(message):
    uid=message.from_user.id
    async with LOCK:
        pending=REPLY_PENDING.get(uid)
        if not pending or pending[0]<=time.monotonic():
            REPLY_PENDING.pop(uid,None)
            return await message.answer('Спочатку обери «Надіслати старе повідомлення» в редакторі каналу.')
        original=message.reply_to_message
        if original is None:
            return await message.answer('Виберіть старе повідомлення в цьому чаті та дайте відповідь на нього командою /reply.')
        try:
            preview=await message.bot.copy_message(chat_id=uid,from_chat_id=uid,message_id=original.message_id,reply_markup=keyboard(pending[1]))
        except Exception:
            return await message.answer('Telegram не дозволив скопіювати це повідомлення. Обери інше.')
        REPLY_PENDING.pop(uid,None)
        nonce=secrets.token_hex(12)
        REPLY_DRAFTS[uid]=(time.monotonic()+900,nonce,preview.message_id,pending[1])
        markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text='✅ Лише в канал',callback_data='channelreply:send:'+nonce)],
            [InlineKeyboardButton(text='📢 Канал + групи + ЛС',callback_data='channelreply:all:'+nonce)],
            [InlineKeyboardButton(text='❌ Скасувати',callback_data='channelreply:cancel:'+nonce)]])
        await message.answer('🌌 Попередній перегляд вище. Опублікувати це повідомлення в каналі Nebulla?',reply_markup=markup)

async def reply_confirm(callback):
    uid=callback.from_user.id
    _,action,nonce=callback.data.split(':',2)
    async with LOCK:
        draft=REPLY_DRAFTS.get(uid)
        if not draft or draft[0]<=time.monotonic() or draft[1]!=nonce:
            return await callback.answer('Чернетка недоступна.',show_alert=True)
        if action not in ('send','all','cancel'): return await callback.answer()
        if action=='all' and BROADCAST_TASK and not BROADCAST_TASK.done():
            return await callback.answer('Попередня розсилка ще триває.',show_alert=True)
        REPLY_DRAFTS.pop(uid,None)
        await callback.answer()
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        if action=='cancel': return await callback.message.answer('Публікацію скасовано.')
        try:
            bot=callback.bot
            channel=await bot.get_chat(CHANNEL)
            member=await bot.get_chat_member(CHANNEL,bot.id)
            if channel.type!='channel' or not (member.status=='creator' or member.status=='administrator' and getattr(member,'can_post_messages',False)):
                return await callback.message.answer('Бот не має права публікувати в каналі.')
            targets=broadcast_targets() if action=='all' else []
            await bot.copy_message(chat_id=CHANNEL,from_chat_id=uid,message_id=draft[2],reply_markup=keyboard(draft[3]))
            if action=='all': start_distribution(bot,('',[],{'chat':uid,'mid':draft[2]},draft[3]),uid,targets)
        except Exception:
            logging.exception('Channel reply publication failed')
            return await callback.message.answer('Помилка публікації. Перевір канал перед повтором.')
        await callback.message.answer('✅ Повідомлення опубліковано в каналі Nebulla!'+(' Розсилку розпочато; звіт надійде в ЛС.' if action=='all' else ''))

async def handle(app,request):
    try:
        files=[]
        if request.content_type=='multipart/form-data':
            reader=await request.multipart()
            part=await reader.next()
            if not part or part.name!='payload': return err('Некоректний запит.')
            raw=await part.read_chunk(32768)
            if len(raw)>=32768 or await part.read_chunk(): return err('Завеликий запит.')
            payload=json.loads(raw)
        else:
            payload=await request.json()
        user,_=app.authenticate(payload['initData'])
    except Exception:
        return err('Не вдалося підтвердити особу.',401)
    if user['id']!=app.owner_id: return err('Лише для власника бота.',403)
    action=payload.get('action')
    if isinstance(action,str) and action.startswith('upload:'):
        return await handle_upload(app,user['id'],payload,reader if request.content_type=='multipart/form-data' else None)
    if action=='reply:start':
        enabled=payload.get('button_enabled') is True
        label=payload.get('button_text','')
        url=payload.get('button_url','')
        if enabled and (not isinstance(label,str) or not isinstance(url,str) or not label.strip() or len(label.strip())>64 or not valid_url(url.strip())):
            return err('Вкажи назву кнопки та коректне посилання.')
        button=(label.strip(),url.strip()) if enabled else None
        async with LOCK:
            try:
                await app.bot.send_message(user['id'],'📨 Виберіть повідомлення в нашому особистому чаті та дайте відповідь на нього командою /reply.\n\nПісля цього я покажу попередній перегляд і запропоную опублікувати його в каналі. Дія доступна 15 хвилин.')
            except Exception:
                return err('Не вдалося надіслати інструкцію в ЛС.',502)
            REPLY_DRAFTS.pop(user['id'],None)
            REPLY_PENDING[user['id']]=(time.monotonic()+900,button)
        return web.json_response({'ok':True})
    if action=='preview':
        if request.content_type!='multipart/form-data' and not payload.get('uploads'): return err('Некоректний формат.')
        try:
            minutes=pin_minutes(payload)
            raw=payload.get('body','')
            if not isinstance(raw,str) or units(raw)>3700: raise ValueError('Текст: до 3700 символів.')
            body,entities=parse_body(raw)
            enabled=payload.get('button_enabled') is True
            label=payload.get('button_text','').strip() if enabled else ''; url=payload.get('button_url','').strip() if enabled else ''
            if (label or url) and (not label or len(label)>64 or not valid_url(url)): raise ValueError('Вкажи назву кнопки до 64 символів та правильне HTTPS/HTTP посилання.')
            button=(label,url) if label else None
            if payload.get('uploads'):
                files=references(user['id'],payload['uploads'])
            total=0
            while request.content_type=='multipart/form-data' and not payload.get('uploads'):
                part=await reader.next()
                if part is None: break
                if part.name!='media' or len(files)>=10: raise ValueError('До 10 файлів.')
                data=bytearray()
                while True:
                    chunk=await part.read_chunk(65536)
                    if not chunk: break
                    data.extend(chunk);total+=len(chunk)
                    if len(data)>MAX_FILE or total>MAX_TOTAL: raise ValueError('До 20 МБ на файл та 60 МБ загалом.')
                if not data: raise ValueError('Порожній файл.')
                name=Path(part.filename or 'file').name[:120]
                kind=file_kind(name,len(data))
                files.append((kind,name,bytes(data)))
            source=payload.get('source','').strip()
            if source:
                if body.strip() or files: raise ValueError('Для копіювання повідомлення прибери власний текст і файли.')
                source_chat,mid=source_message(source,user['id'])
                # Copy to the owner first to verify access and provide an exact Telegram preview.
                try:
                    await app.bot.copy_message(chat_id=user['id'],from_chat_id=source_chat,message_id=mid,reply_markup=keyboard(button))
                except Exception:
                    return err('Не вдалося скопіювати повідомлення. Бот повинен мати доступ до джерела.',409)
                files={'chat':source_chat,'mid':mid}
            if not body.strip() and not files: raise ValueError('Додай текст або файли.')
        except (ValueError,TypeError,AttributeError) as e:
            return err(str(e))
        async with LOCK:
            now=time.monotonic()
            for key,entry in list(DRAFTS.items()):
                if entry[0]<=now or entry[1]==user['id']: DRAFTS.pop(key,None)
            token=secrets.token_urlsafe(24)
            draft=(body,entities,files,button,minutes)
            DRAFTS[token]=(now+900,user['id'],draft)
        if minutes: body,entities=pin_footer(body,entities,time.time()+minutes*60)
        return web.json_response({'token':token,'pin_minutes':minutes,'body':body,'links':[{'offset':e.offset,'length':e.length,'url':e.url} for e in entities if e.type=='text_link'],'quotes':[{'offset':e.offset,'length':e.length,'collapsed':e.type=='expandable_blockquote'} for e in entities if e.type in ('blockquote','expandable_blockquote')],
            'files':[] if isinstance(files,dict) else [{'name':n,'kind':k} for k,n,_ in files],'source':source,'button_text':label,'button_url':url})
    if action=='discard':
        async with LOCK:
            token=payload.get('token')
            if isinstance(token,str) and token in DRAFTS and DRAFTS[token][1]==user['id']: DRAFTS.pop(token,None)
        return web.json_response({'ok':True})
    if action!='publish': return err('Невідома дія.')
    audience=payload.get('audience','channel')
    if audience not in ('channel','groups','private','all'): return err('Некоректна аудиторія.')
    async with LOCK:
        if audience!='channel' and BROADCAST_TASK and not BROADCAST_TASK.done(): return err('Попередня розсилка ще триває.',409)
        token=payload.get('token')
        entry=DRAFTS.get(token) if isinstance(token,str) else None
        if not entry or entry[0]<=time.monotonic() or entry[1]!=user['id']: return err('Чернетка застаріла. Зроби попередній перегляд знову.',409)
        # Consume before sending; do not retry an uncertain partial publication.
        DRAFTS.pop(token,None)
        try:
            targets=broadcast_targets() if audience!='channel' else []
            if audience=='groups': targets=[c for c in targets if c<0]
            if audience=='private': targets=[c for c in targets if c>0]
            count=0
            channel_pinned=False
            if audience in ('channel','all'):
                channel=await app.bot.get_chat(CHANNEL)
                member=await app.bot.get_chat_member(CHANNEL,app.bot.id)
                if channel.type!='channel' or not (member.status=='creator' or member.status=='administrator' and getattr(member,'can_post_messages',False)):
                    return err('Бот не має права публікувати в каналі.',403)
                count,channel_pinned=await send_post(app.bot,CHANNEL,entry[2])
            if audience!='channel': start_distribution(app.bot,entry[2],user['id'],targets)
        except Exception:
            logging.exception('Channel publication failed')
            return err('Помилка публікації. Частина поста могла надіслатися — перевір канал перед повтором.',502)
        return web.json_response({'ok':True,'count':count,'broadcast':audience!='channel','channel':audience in ('channel','all'),'recipients':len(targets),'pin_requested':bool(entry[2][4]) and audience!='channel','channel_pinned':channel_pinned})
