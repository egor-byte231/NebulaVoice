"""Public music recognition; private owner diagnostics and on-demand audio."""
import asyncio
import logging
import hashlib
import secrets
import re
import tempfile
import time
from pathlib import Path
from difflib import SequenceMatcher
from collections import OrderedDict

import aiohttp
from aiogram import F
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, Message
from nebulla_music import track_music_keyboard

COMMAND = re.compile(r'^(?:!(?:трек|track)|/track(?:@\w+)?)(?:\s+([\s\S]*))?$', re.I)
MAX_BYTES = 20 * 1024 * 1024
log = logging.getLogger(__name__)


def recognition_input(explicit_query, reply):
    """Explicit words win; otherwise prefer replied media, then message text."""
    query=(explicit_query or '').strip()
    if query or not reply:
        return query, None
    media=reply.audio or reply.voice or reply.video or reply.video_note
    if not media and reply.document and (reply.document.mime_type or '').startswith(('audio/','video/')):
        media=reply.document
    if media:
        return '', media
    return (reply.text or reply.caption or '').strip(), None


def normalized(text):
    return ' '.join(re.findall(r'\w+', str(text or '').casefold()))


def score(query, lyrics):
    q = normalized(query)
    if not q:
        return 0.
    words = q.split()
    text = normalized(lyrics)
    if ' '+q+' ' in ' '+text+' ':
        return 1.
    tokens = text.split()
    if not tokens:
        return 0.
    n = len(words)
    return max((SequenceMatcher(None, q, ' '.join(tokens[i:i+n]), autojunk=False).ratio()
                for i in range(len(tokens))), default=0.)


async def json_get(session, url, params):
    async with session.get(url, params=params) as response:
        response.raise_for_status()
        return await response.json(content_type=None)


def failure_label(exc):
    if isinstance(exc, aiohttp.ClientResponseError):
        return f'HTTP {exc.status}'
    return type(exc).__name__


async def lyric_search(query):
    candidates = {}
    diagnostics = []
    def add(artist, title, quality, provider):
        if not artist or not title:
            return
        key = (normalized(artist), normalized(title))
        if quality > candidates.get(key, ('','',0,''))[2]:
            candidates[key] = (artist,title,quality,provider)

    async def lrclib(session):
        try:
            rows = await json_get(session, 'https://lrclib.net/api/search', {'q':query})
            if not isinstance(rows,list):
                raise ValueError('unexpected response')
            for row in rows[:20]:
                quality = score(query, row.get('plainLyrics') or row.get('syncedLyrics'))
                if quality >= .68:
                    add(row.get('artistName'),row.get('trackName'),quality,'LRCLIB')
            return f'LRCLIB: HTTP 200, {len(rows)} результатів'
        except Exception as exc:
            return 'LRCLIB: '+failure_label(exc)

    async def genius(session):
        try:
            data = await json_get(session, 'https://genius.com/api/search/lyric',
                                  {'q':query,'per_page':10})
            sections = data['response']['sections']
            count = 0
            for section in sections:
                for hit in section.get('hits',[])[:10]:
                    row = hit.get('result',{})
                    title,artist = row.get('title'),row.get('artist_names') or row.get('primary_artist',{}).get('name')
                    if not title or not artist:
                        continue
                    count += 1
                    highlights = hit.get('highlights',[])
                    snippets = [x.get('value','') for x in highlights if isinstance(x,dict)]
                    quality = max((score(query,x) for x in snippets),default=0.)
                    add(artist,title,quality if quality>=.68 else .45,'Genius')
            return f'Genius: HTTP 200, {count} результатів'
        except Exception as exc:
            return 'Genius: '+failure_label(exc)

    async def youtube():
        def search():
            from ytmusicapi import YTMusic
            client = YTMusic()
            return client.search(query,filter='songs',limit=10)
        try:
            rows = await asyncio.wait_for(asyncio.to_thread(search),18)
            for row in rows[:10]:
                title = row.get('title')
                artist = ' & '.join(x.get('name','') for x in row.get('artists',[]) if x.get('name'))
                if row.get('videoId'):
                    add(artist,title,.35,'YouTube Music')
            return f'YouTube Music: {len(rows)} результатів'
        except Exception as exc:
            return 'YouTube Music: '+failure_label(exc)

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15),
                                     headers={'User-Agent':'Mozilla/5.0 (compatible; NebullaMusic/1.1)','Accept':'application/json'}) as session:
        diagnostics = await asyncio.gather(lrclib(session),genius(session))
    if not any(row[2]>=.68 for row in candidates.values()):
        diagnostics.append(await youtube())
    log.info('Recognition text sources: %s', '; '.join(diagnostics))
    return sorted(candidates.values(),key=lambda row:row[2],reverse=True)[:5], diagnostics


async def verify_archive(message, db, query):
    from music_search import (music_cache_path, identity_alias, identity_key,
                              link_music_cache, save_music_file)
    bot_id=message.bot.id
    key=(bot_id,hashlib.sha256(('music-match-v4:'+' '.join(query.casefold().split())).encode()).hexdigest())
    row=db.execute('SELECT i.track_id,i.file_id,i.caption,i.provider FROM music_track_alias a JOIN music_track_identity i ON i.bot_id=a.bot_id AND i.track_id=a.track_id WHERE a.bot_id=? AND a.alias=?',
                   (bot_id,identity_alias(query))).fetchone()
    canonical=identity_key(bot_id,row[0]) if row else key
    def physical(k):
        for ext in ('.mp3','.m4a'):
            p=music_cache_path(k,ext)
            try:
                if p.is_file() and p.stat().st_size>0:
                    return p
            except OSError:
                continue
        return None
    if not physical(canonical) and physical(key):
        link_music_cache(key,canonical)
    if not physical(canonical) and row and row[1]:
        from types import SimpleNamespace
        info=await message.bot.get_file(row[1])
        ext='.m4a' if (info.file_path or '').lower().endswith(('.m4a','.mp4')) else '.mp3'
        mime='audio/mp4' if ext=='.m4a' else 'audio/mpeg'
        sent=SimpleNamespace(audio=SimpleNamespace(file_id=row[1],mime_type=mime))
        await asyncio.wait_for(save_music_file(message,canonical,sent),30)
    path=physical(canonical)
    if path:
        link_music_cache(canonical,key)
        return 'Архів VPS: збережено ('+str(path.stat().st_size)+' байт)'
    return 'Архів VPS: фізичний файл не підтверджено'


async def audio_search(bot, media):
    if (getattr(media,'file_size',0) or 0)>MAX_BYTES:
        raise ValueError('Файл перевищує 20 МБ.')
    from shazamio import Shazam
    with tempfile.TemporaryDirectory(prefix='nebulla-recognition-') as tmp:
        src=Path(tmp)/'input'
        wav=Path(tmp)/'sample.wav'
        await asyncio.wait_for(bot.download(media,destination=src),30)
        if src.stat().st_size>MAX_BYTES:
            raise ValueError('Файл перевищує 20 МБ.')
        proc=await asyncio.create_subprocess_exec('ffmpeg','-nostdin','-v','error',
            '-i',str(src),'-t','20','-vn','-ac','1','-ar','44100','-y',str(wav),
            stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
        try:
            await asyncio.wait_for(proc.wait(),25)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if proc.returncode or not wav.is_file():
            raise ValueError('Не вдалося прочитати аудіодоріжку.')
        async with Shazam() as shazam:
            result=await asyncio.wait_for(shazam.recognize(str(wav)),35)
        track=result.get('track') or {}
        title,artist=track.get('title'),track.get('subtitle')
        return [(artist,title,1.,'ShazamIO')] if artist and title else []


def install_recognition(dp, db, owner, username):
    slots=asyncio.Semaphore(3)
    download_slots=asyncio.Semaphore(2)
    cache=OrderedDict()
    cooldown=OrderedDict()
    active=set()
    downloading=set()
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS recognition_downloads (
            token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, chat_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL, query TEXT NOT NULL, created INTEGER NOT NULL)""")

    async def report(bot, lines):
        try:
            await asyncio.wait_for(bot.send_message(owner, '🔧 Nebulla Recognition · діагностика\n'+'\n'.join(lines),parse_mode=None),5)
        except Exception as exc:
            log.warning('Recognition diagnostic delivery failed: %s',type(exc).__name__)

    @dp.message(F.text.regexp(COMMAND),F.chat.type.in_({'private','group','supergroup'}))
    async def recognition(m):
        if not m.from_user or m.from_user.is_bot or m.sender_chat:
            return
        match=COMMAND.fullmatch(m.text or '')
        if not match:
            return
        uid=m.from_user.id
        query,media=recognition_input(match.group(1),m.reply_to_message)
        if not query and not media:
            await m.reply('🎵 !трек слова пісні\nАбо відповідай !трек на текстове повідомлення, аудіо, голосове чи відео.')
            return
        if query and not 3<=len(query)<=200:
            await m.reply('Використай фрагмент від 3 до 200 символів: !трек слова пісні або відповідь на повідомлення з таким фрагментом.')
            return
        if uid in active or time.monotonic()-cooldown.get(uid,-100)<5 or slots.locked():
            await m.reply('Розпізнавання зайняте. Спробуй трохи пізніше.')
            return
        active.add(uid)
        cooldown[uid]=time.monotonic()
        cooldown.move_to_end(uid)
        while len(cooldown)>2000:
            cooldown.popitem(last=False)
        diagnostics=[]
        status=None
        started=time.monotonic()
        try:
            async with slots:
                status=await m.reply('🔎 Розпізнаю музику…')
                key=('text',normalized(query)) if query else ('media',media.file_unique_id)
                cached=cache.get(key)
                if cached and time.monotonic()-cached[0]<3600:
                    results=cached[1]
                    diagnostics=['Кеш: підтверджений результат']
                else:
                    if query:
                        results,diagnostics=await lyric_search(query)
                    else:
                        results=await audio_search(m.bot,media)
                        diagnostics=['ShazamIO: '+('збіг знайдено' if results else 'без збігу')]
                    if results and results[0][2]>=.68:
                        cache[key]=(time.monotonic(),results)
                        while len(cache)>100:
                            cache.popitem(last=False)
                if not results:
                    await status.edit_text('Не вдалося знайти композицію. Спробуй інший фрагмент.',parse_mode=None)
                    return
                artist,title,quality,provider=results[0]
                text='🎵 Nebulla Track\n\n'+title+' — '+artist
                if query:
                    text+='\n'+('Збіг тексту знайдено' if quality>=.68 else 'Можливий збіг — не підтверджено')
                if len(results)>1:
                    text+='\n\nІнші можливі збіги:\n'+'\n'.join(f'{i}. {t} — {a}' for i,(a,t,_,_) in enumerate(results[1:],2))
                track_query=(artist+' '+title)[:160]
                token=secrets.token_hex(12)
                with db:
                    db.execute('DELETE FROM recognition_downloads WHERE created<?',(int(time.time())-86400,))
                    db.execute('INSERT INTO recognition_downloads VALUES (?,?,?,?,?,?)',
                               (token,uid,m.chat.id,status.message_id,track_query,int(time.time())))
                keyboard=track_music_keyboard(username(),track_query,db,private=m.chat.type=='private')
                rows=[[InlineKeyboardButton(text='⬇️ Скачати аудіо',callback_data='rec_dl:'+token)]]
                if keyboard:
                    rows.extend(keyboard.inline_keyboard)
                await status.edit_text(text,parse_mode=None,reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
                log.info('Track button published chat=%s message=%s',m.chat.id,status.message_id)
                diagnostics.append('Джерело: '+provider)
        except ValueError as exc:
            diagnostics.append('ValueError')
            if status:
                await status.edit_text('Не вдалося прочитати фрагмент. Перевір файл та його розмір.',parse_mode=None)
        except Exception as exc:
            diagnostics.append(failure_label(exc))
            log.warning('Recognition failed: %s',type(exc).__name__)
            if status:
                await status.edit_text('Розпізнавання тимчасово недоступне. Спробуй ще раз.')
        finally:
            active.discard(uid)
            if diagnostics:
                await report(m.bot,['Тип: '+('текст' if query else 'аудіо'),*diagnostics,
                                     f'Час: {time.monotonic()-started:.2f} с'])

    @dp.update.outer_middleware()
    async def recognition_raw_trace(handler,event,data):
        cb=getattr(event,'callback_query',None)
        if cb and (cb.data or '').startswith('rec_dl:'):
            log.info('Track raw Telegram callback chat=%s message=%s',getattr(getattr(cb.message,'chat',None),'id',None),getattr(cb.message,'message_id',None))
        return await handler(event,data)

    @dp.callback_query.outer_middleware()
    async def recognition_callback_trace(handler,event,data):
        if (event.data or '').startswith('rec_dl:'):
            log.info('Recognition callback received chat=%s user=%s',getattr(getattr(event.message,'chat',None),'id',None),event.from_user.id)
        return await handler(event,data)

    @dp.callback_query(F.data.startswith('rec_dl:'))
    async def recognition_download(callback):
        log.info('Recognition download handler entered')
        token=(callback.data or '').removeprefix('rec_dl:')
        if not re.fullmatch(r'[0-9a-f]{24}',token) or not isinstance(callback.message,Message):
            log.warning('Recognition callback invalid or inaccessible message')
            await callback.answer('Результат недоступний.',show_alert=True)
            return
        row=db.execute('SELECT user_id,chat_id,message_id,query,created FROM recognition_downloads WHERE token=?',(token,)).fetchone()
        if not row or row[4]<int(time.time())-86400 or row[1]!=callback.message.chat.id or row[2]!=callback.message.message_id:
            log.warning('Recognition callback expired or chat/message mismatch')
            await callback.answer('Результат застарів. Повтори пошук.',show_alert=True)
            return
        if callback.message.chat.type=='private' and callback.from_user.id!=row[0]:
            await callback.answer('Ця кнопка належить автору запиту.',show_alert=True)
            return
        if token in downloading or download_slots.locked():
            await callback.answer('Завантаження зайняте. Спробуй пізніше.',show_alert=True)
            return
        downloading.add(token)
        try:
            try:
                await callback.answer('Завантажую аудіо…')
            except Exception:
                log.warning('Recognition callback acknowledgement failed',exc_info=True)
            log.info('Recognition download accepted chat=%s',row[1])
            async with download_slots:
                from music_search import search_music
                keyboard=track_music_keyboard(username(),row[3],db,private=callback.message.chat.type=='private')
                target=callback.message
                if target.chat.type in ('group','supergroup'):
                    # Explicit destination and forum topic; no reliance on implicit
                    # reply context of the bot's own callback message.
                    group_message=target
                    class GroupMusicTarget:
                        bot=callback.bot
                        chat=group_message.chat
                        message_id=group_message.message_id
                        def destination(self):
                            args={'chat_id':row[1]}
                            if group_message.is_topic_message and group_message.message_thread_id:
                                args['message_thread_id']=group_message.message_thread_id
                            return args
                        async def reply(self,text,**kwargs):
                            return await self.bot.send_message(text=text,**self.destination(),**kwargs)
                        async def reply_audio(self,audio,**kwargs):
                            sent=await self.bot.send_audio(audio=audio,**self.destination(),**kwargs)
                            log.info('Track group audio sent chat=%s message=%s',row[1],sent.message_id)
                            return sent
                    target=GroupMusicTarget()
                outcome,provider=await asyncio.wait_for(search_music(target,row[3],db,owner,keyboard),90)
                log.info('Track download outcome chat=%s outcome=%s provider=%s',row[1],outcome,provider)
                if outcome=='sent':
                    try:
                        archive_status=await verify_archive(callback.message,db,row[3])
                    except Exception as exc:
                        archive_status='Архів VPS: '+failure_label(exc)
                        log.warning('Recognition archive verification failed: %s',type(exc).__name__)
                    await report(callback.bot,[archive_status])
                    with db:
                        db.execute('DELETE FROM recognition_downloads WHERE token=?',(token,))
                    if keyboard:
                        await callback.message.edit_reply_markup(reply_markup=keyboard)
                    else:
                        await callback.message.edit_reply_markup(reply_markup=None)
                await report(callback.bot,['Завантаження: '+str(outcome),'Джерело: '+str(provider)])
        except Exception as exc:
            log.exception('Recognition download failed')
            try:
                await callback.message.reply('Не вдалося завантажити аудіо. Перевір права бота на надсилання аудіо в групі.')
            except Exception:
                log.exception('Recognition error notification failed')
            await report(callback.bot,['Завантаження: '+failure_label(exc)])
        finally:
            downloading.discard(token)

    return recognition_download
