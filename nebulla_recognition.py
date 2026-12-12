"""Owner-only experimental music recognition; no paid API credentials."""
import asyncio
import logging
import re
import tempfile
import time
from pathlib import Path
from difflib import SequenceMatcher
from collections import OrderedDict

import aiohttp
from aiogram import F
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from nebulla_music import track_music_keyboard

COMMAND = re.compile(r'^(?:!(?:шазам|shazam)|/shazam(?:@\w+)?)(?:\s+([\s\S]*))?$', re.I)
MAX_BYTES = 20 * 1024 * 1024
log = logging.getLogger(__name__)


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


async def lyric_search(query):
    candidates = {}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12),
                                     headers={'User-Agent':'NebullaMusic/1.0'}) as session:
        try:
            rows = await json_get(session, 'https://lrclib.net/api/search', {'q':query})
            for row in rows[:20]:
                title, artist = row.get('trackName'), row.get('artistName')
                if title and artist:
                    quality = score(query, row.get('plainLyrics') or row.get('syncedLyrics'))
                    if quality >= .68:
                        candidates[(artist,title)] = (quality,'LRCLIB')
        except Exception as exc:
            log.info('Recognition LRCLIB unavailable: %s',type(exc).__name__)
        # Genius web search is unofficial; its snippets may match lyric fragments.
        try:
            data = await json_get(session, 'https://genius.com/api/search/lyric',
                                  {'q':query,'per_page':8})
            for section in data.get('response',{}).get('sections',[]):
                for hit in section.get('hits',[])[:8]:
                    row = hit.get('result',{})
                    title,artist = row.get('title'),row.get('artist_names') or row.get('primary_artist',{}).get('name')
                    if not title or not artist:
                        continue
                    snippet = str(hit.get('highlights',[]))
                    quality = score(query,snippet) if snippet else 0
                    if quality < .68:
                        # Search ranking alone is not proof of a lyric match.
                        quality = .45
                    key=(artist,title)
                    if quality>candidates.get(key,(0,''))[0]:
                        candidates[key]=(quality,'Genius')
        except Exception as exc:
            log.info('Recognition Genius unavailable: %s',type(exc).__name__)
    return [(artist,title,quality,provider) for (artist,title),(quality,provider) in
            sorted(candidates.items(),key=lambda item:item[1][0],reverse=True)[:5]]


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
    slot=asyncio.Lock()
    cache=OrderedDict()
    last=0.
    @dp.message(F.text.regexp(COMMAND),F.from_user.id==owner,F.chat.type.in_({'private','group','supergroup'}))
    async def recognition(m):
        nonlocal last
        if not m.from_user or m.from_user.id!=owner or m.sender_chat:
            return
        query=(COMMAND.fullmatch(m.text).group(1) or '').strip()
        reply=m.reply_to_message
        media=None
        if reply:
            media=reply.audio or reply.voice or reply.video or reply.video_note
            if not media and reply.document and (reply.document.mime_type or '').startswith(('audio/','video/')):
                media=reply.document
        if not query and not media:
            await m.reply('🎵 !шазам слова пісні\nАбо відповідай !шазам на аудіо, голосове чи відео.')
            return
        if query and not 3<=len(query)<=200:
            await m.reply('Введи від 3 до 200 символів.')
            return
        if slot.locked() or time.monotonic()-last<3:
            await m.reply('Зачекай завершення попереднього пошуку.')
            return
        async with slot:
            last=time.monotonic()
            status=await m.reply('🔎 Розпізнаю музику…')
            try:
                key=('text',normalized(query)) if query else ('media',media.file_unique_id)
                cached=cache.get(key)
                if cached and time.monotonic()-cached[0]<3600:
                    results=cached[1]
                else:
                    results=await lyric_search(query) if query else await audio_search(m.bot,media)
                    if results:
                        cache[key]=(time.monotonic(),results)
                        while len(cache)>100:
                            cache.popitem(last=False)
                if not results:
                    await status.edit_text('Не вдалося знайти композицію. Спробуй інший фрагмент.')
                    return
                artist,title,quality,provider=results[0]
                text='🎵 Nebulla Music Recognition\n\n'+title+' — '+artist+'\nДжерело: '+provider
                if query:
                    text+='\n'+('Збіг тексту знайдено' if quality>=.68 else 'Можливий збіг — не підтверджено')
                if len(results)>1:
                    text+='\n\nІнші можливі збіги:\n'+'\n'.join(f'{i}. {t} — {a}' for i,(a,t,_,_) in enumerate(results[1:],2))
                keyboard=track_music_keyboard(username(),(artist+' '+title)[:160],db,private=m.chat.type=='private')
                await status.edit_text(text,parse_mode=None,reply_markup=keyboard)
                # Send audio only when recognition is confirmed; reuse normal music flow.
                if quality>=.68:
                    from music_search import search_music
                    await asyncio.wait_for(search_music(m,(artist+' '+title)[:160],db,owner,keyboard),90)
            except ValueError as exc:
                await status.edit_text(str(exc),parse_mode=None)
            except ImportError:
                await status.edit_text('ShazamIO не встановлено на VPS.')
            except Exception as exc:
                log.warning('Recognition failed: %s',type(exc).__name__)
                await status.edit_text('Розпізнавання тимчасово недоступне. Спробуй ще раз.')
