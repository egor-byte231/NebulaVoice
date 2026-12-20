"""Music clip search and delivery for Telegram users."""
import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, ReplyParameters
from music_search import music_match_score, read_music_metadata, find_youtube_song, youtube_song_labels
from nebulla_post_upload import MAX_SIZE
from nebulla_link_video import download_link_video, send_link_video, VideoProgress

log = logging.getLogger('nebulla.music.clips')
CLIP_SLOT = asyncio.Semaphore(2)
ACTIVE_CLIP_USERS = set()


def query_hash(query):
    return hashlib.sha256(('music-match-v4:'+' '.join(query.casefold().split())).encode()).hexdigest()


def authorized_video(query, canonical=''):
    try:
        sources = json.loads(os.getenv('NEBULA_MUSIC_VIDEO_MAP', '{}'))
        for key in dict.fromkeys((query_hash(query), query_hash(canonical))):
            url = sources.get(key)
            if isinstance(url, str):
                parsed = urlsplit(url)
                if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password:
                    return url
    except (ValueError, AttributeError):
        log.warning('Invalid authorized video configuration')
    return None


async def find_official_video(query, meta, excluded=None):
    excluded = set(excluded or ())
    canonical = ' '.join(filter(None,[meta.get('performer'),meta.get('title')])) or query
    banned=re.compile(r'cover|remix|chipmunk|бурундук|элвин|alvin|parody|пароди|meme|nightcore|karaoke|караоке|fan.made|unofficial',re.I)
    def normalize(value):
        value=(value or '').casefold().replace('ё','е')
        return ' '.join(re.findall(r'\w+',value))
    performer=meta.get('performer') or ''
    title=meta.get('title') or ''
    main_artist=re.split(r'\s*(?:&|,| feat\.? | ft\.? | featuring )\s*',performer, maxsplit=1,flags=re.I)[0]
    core_title=re.split(r'\s*[\[(]?\s*(?:feat\.?|ft\.?|featuring)\s+',title,maxsplit=1,flags=re.I)[0]
    artist_key=normalize(main_artist)
    title_key=normalize(core_title)
    def contains_phrase(haystack,needle):
        return bool(needle and (' '+needle+' ') in (' '+haystack+' '))
    mashup=bool(re.search(r'\bmashup\b|\bremix\b|\s[x×]\s',title,re.I))
    non_clip=re.compile(r'\b(?:audio|lyrics?|lyric\s*video|visuali[sz]er|static\s+image|topic|instrumental|slideshow|art\s*track)\b|аудио|аудіо|текст песни|текст пісні',re.I)
    official_clip=re.compile(r'\b(?:official\s+(?:music\s+)?video|music\s+video|official\s+clip)\b|официальный\s+клип|офіційний\s+кліп',re.I)
    concert=re.compile(r'\b(?:concert|festival|tour|fancam|on\s+stage|fan\s*edit|live\s+(?:at|from|in)\b)\b|концерт|выступление|виступ',re.I)
    live=re.compile(r'\b(?:live|performance|session)\b',re.I)
    studio=re.compile(r'\b(?:studio|session|acoustic)\b',re.I)
    def trusted_channel(x):
        channel=normalize(x.get('channel') or '')
        return bool(x.get('verified') or channel and channel in {artist_key,artist_key+' official',artist_key+' music'})
    def explicit_clip(x):
        name=x.get('title') or ''
        omv=x.get('videoType')=='MUSIC_VIDEO_TYPE_OMV'
        if live.search(name):
            return bool((omv or trusted_channel(x)) and (studio.search(name) or omv))
        return bool(omv or (official_clip.search(name) and trusted_channel(x)))
    def allowed(x):
        if not x or not re.fullmatch(r'[A-Za-z0-9_-]{11}',x.get('videoId') or ''):
            return False
        if x.get('videoId') in excluded:
            return False
        name=x.get('title') or ''
        artists=' '.join(a.get('name') or '' for a in x.get('artists') or [])
        if concert.search(name) or non_clip.search(name) or re.search(r'\s-\sTopic\b',artists,re.I) or x.get('videoType')=='MUSIC_VIDEO_TYPE_ATV':
            return False
        if banned.search(re.sub(r'\bremix\b','',name+' '+artists,flags=re.I) if mashup else name+' '+artists):
            return False
        return contains_phrase(normalize(name),title_key) and ((contains_phrase(normalize(artists),artist_key) or contains_phrase(normalize(name),artist_key)) or (mashup and normalize(name)==title_key))
    def search_video():
        from ytmusicapi import YTMusic
        if not artist_key or not title_key:
            return None
        yt=YTMusic()
        candidates=[]
        variants=list(dict.fromkeys([query,canonical,canonical+' official music video',canonical+' official video',canonical+' live studio']))
        for variant in variants:
            candidates.extend(yt.search(variant,filter='videos',limit=20))
        log.info('[MUSIC] video candidates=%d',len(candidates))
        valid=[x for x in candidates if allowed(x) and explicit_clip(x) and x.get('videoType')=='MUSIC_VIDEO_TYPE_OMV' and not re.search(r'official audio|lyric[s]? video|visualizer|static image',x.get('title',''),re.I)]
        log.info('[MUSIC] video accepted=%d',len(valid))
        if not valid:
            valid=[x for x in candidates if allowed(x) and explicit_clip(x) and trusted_channel(x)]
            log.info('[MUSIC] video matching fallback=%d',len(valid))
        log.info('[MUSIC] video ranking=%s',[(x.get('title'),allowed(x),x.get('videoType')) for x in candidates[:20]])
        return max(valid,key=lambda x:music_match_score(x,canonical)+(60 if re.search(r'official\s+(?:music\s+)?video|официальный клип|офіційний кліп',x.get('title',''),re.I) else 0),default=None)
    try:
        song=None if excluded else await asyncio.wait_for(asyncio.to_thread(search_video),timeout=20)
    except Exception as error:
        log.warning('[MUSIC] YouTube Music video search failed: %s; trying YouTube',type(error).__name__)
        song=None
    if not song:
        # Search ordinary YouTube without downloading video.
        import json
        local=Path(__file__).resolve().parent/'.venv/bin/yt-dlp'
        proc=await asyncio.create_subprocess_exec(str(local) if local.is_file() else 'yt-dlp','--ignore-config','--flat-playlist','--skip-download','--dump-single-json','--socket-timeout','8','--','ytsearch40:'+canonical+' video',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        try:
            output,_=await asyncio.wait_for(proc.communicate(),20)
            if proc.returncode==0:
                entries=json.loads(output).get('entries') or []
                candidates=[{'videoId':e.get('id'),'title':e.get('title'),'channel':e.get('channel') or e.get('uploader') or '', 'verified':e.get('channel_is_verified') is True, 'artists':[{'name':e.get('uploader') or e.get('channel') or ''}]} for e in entries if e]
                valid=[x for x in candidates if allowed(x) and explicit_clip(x)]
                if not valid:
                    shortlist=[x for x in candidates if allowed(x) and not re.search(r'\b(?:reaction|translation|subtitles?|slowed|reverb|mix)\b|реакция|перевод|кавер',x.get('title') or '',re.I)]
                    async def inspect_candidate(x):
                        p=await asyncio.create_subprocess_exec(str(local) if local.is_file() else 'yt-dlp','--ignore-config','--skip-download','--dump-single-json','--socket-timeout','8','--','https://www.youtube.com/watch?v='+x['videoId'],stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                        try:
                            raw,err=await asyncio.wait_for(p.communicate(),12)
                            if p.returncode!=0:
                                log.warning('[MUSIC] full metadata extraction failed title=%s rc=%s reason=%s',x.get('title'),p.returncode,err.decode(errors='replace')[-700:])
                                return None
                            d=json.loads(raw)
                            x=dict(x,channel=d.get('channel') or d.get('uploader') or '',verified=d.get('channel_is_verified') is True)
                            name=x.get('title') or ''
                            desc=(d.get('description') or '')[:4000]
                            official=trusted_channel(x)
                            studio_evidence=bool(re.search(r'\b(?:studio|recording session|music video|directed by)\b|студия|студії|режиссер|режисер',desc,re.I))
                            if concert.search(name) or re.search(r'\b(?:concert|festival|fancam|live at|live from)\b|концерт',desc,re.I):
                                return None
                            log.info('[MUSIC] full metadata title=%s channel=%s trusted=%s studio=%s categories=%s',name,x.get('channel'),official,studio_evidence,d.get('categories'))
                            if official and (explicit_clip(x) or studio_evidence or (live.search(name) and 'Music' in (d.get('categories') or []))):
                                return x
                            return None
                        except Exception as error:
                            log.warning('[MUSIC] full metadata error title=%s type=%s',x.get('title'),type(error).__name__)
                            return None
                        finally:
                            if p.returncode is None:
                                p.kill()
                                await p.wait()
                    checked=await asyncio.gather(*(inspect_candidate(x) for x in shortlist[:4]))
                    valid=[x for x in checked if x]
                    log.info('[MUSIC] full video metadata accepted=%s',[(x.get('title'),x.get('channel')) for x in valid])
                log.info('[MUSIC] YouTube fallback ranking=%s',[(x.get('title'),allowed(x),explicit_clip(x)) for x in candidates])
                song=max(valid,key=lambda x:music_match_score(x,canonical)+(60 if official_clip.search(x.get('title') or '') else 0),default=None)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    vid = (song or {}).get('videoId','')
    return vid if re.fullmatch(r'[A-Za-z0-9_-]{11}',vid) else None


async def download_authorized(url, path):
    # This URL comes exclusively from operator configuration, never callback/user input.
    timeout = aiohttp.ClientTimeout(total=600, sock_connect=15, sock_read=30)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url, allow_redirects=False) as response:
            if response.status != 200:
                raise RuntimeError('Authorized video HTTP error')
            if response.content_length and response.content_length > MAX_SIZE:
                raise ValueError('Video exceeds Telegram upload limit')
            capacity = max(0, shutil.disk_usage(path.parent).free - 256 * 1024 * 1024)
            if response.content_length and response.content_length > capacity:
                raise ValueError('Insufficient disk space')
            size = 0
            with path.open('wb') as out:
                async for chunk in response.content.iter_chunked(256*1024):
                    size += len(chunk)
                    if size > min(MAX_SIZE, capacity):
                        raise ValueError('Video exceeds Telegram or disk limit')
                    out.write(chunk)
            if not size:
                raise ValueError('Empty video')
            return size


async def clip_callback(callback, db):
    user_id = callback.from_user.id
    token = (callback.data or '').removeprefix('musicclip:')
    if not re.fullmatch(r'[a-f0-9]{32}', token):
        await callback.answer('Некоректний запит.', show_alert=True)
        return
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS music_clip_requests (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL)')
        row=db.execute('SELECT l.query,r.user_id FROM music_launch l LEFT JOIN music_clip_requests r ON r.token=l.token WHERE l.token=?',(token,)).fetchone()
    if not row or row[1] is None:
        await callback.answer('Запит застарів. Знайди пісню знову.', show_alert=True)
        return
    if row[1] != user_id:
        await callback.answer('Завантажити кліп може лише той, хто замовив цю пісню.',show_alert=True)
        return
    if user_id in ACTIVE_CLIP_USERS:
        await callback.answer('Твій попередній кліп ще обробляється.',show_alert=True)
        return
    if CLIP_SLOT.locked():
        await callback.answer('Зараз обробляємо інші кліпи. Спробуй трохи пізніше.',show_alert=True)
        return
    ACTIVE_CLIP_USERS.add(user_id)
    try:
        async with CLIP_SLOT:
            message = callback.message
            # Inline callbacks expose no chat ID. Keep the existing inline audio unchanged.
            chat = message.chat.id if message and getattr(message, 'date', None) else user_id
            options = {}
            if message and getattr(message, 'date', None):
                options['reply_parameters'] = ReplyParameters(message_id=message.message_id, allow_sending_without_reply=True)
                if getattr(message, 'is_topic_message', False) and message.message_thread_id is not None:
                    options['message_thread_id'] = message.message_thread_id
            bot = callback.bot
            if options.get('reply_parameters'):
                # Respond before downloading, even when Telegram refuses a
                # normal send because the bot is restricted in this group.
                try:
                    status = await asyncio.wait_for(bot.send_message(chat, '🎬 Шукаю кліп…', **options),timeout=5)
                except Exception as exc:
                    log.warning('Clip status delivery failed chat=%s type=%s',chat,type(exc).__name__)
                    await callback.answer('Не можу надіслати повідомлення в цей чат. Перевір дозволи надсилання повідомлень.',show_alert=True)
                    return
                await callback.answer('Шукаю кліп…')
            else:
                try:
                    status=await asyncio.wait_for(bot.send_message(user_id,'🎬 Шукаю кліп…'),timeout=5)
                except Exception:
                    await callback.answer('Відкрий особистий чат із Nebulla та натисни /start, щоб отримати кліп.',show_alert=True)
                    return
                await callback.answer('Результат надійде в твій особистий чат із ботом.')
            try:
                query = row[0]
                audio = getattr(message, 'audio', None)
                meta = read_music_metadata(db,(bot.id,query_hash(query))) or {}
                if audio and audio.title and audio.performer:
                    meta = {'title':audio.title,'performer':audio.performer}
                if not meta.get('title') or not meta.get('performer'):
                    song = await asyncio.wait_for(find_youtube_song(query),timeout=30)
                    if song:
                        title, performer = youtube_song_labels(song, query)
                        meta = {'title':title,'performer':performer}
                canonical = ' '.join(filter(None,[meta.get('performer'),meta.get('title')])) or query
                direct = authorized_video(query, canonical)
                vid = None if direct else await find_official_video(query,meta)
                if not direct and not vid:
                    await status.edit_text('Не вдалося знайти відповідний офіційний кліп.')
                    return
                url = direct or ('https://www.youtube.com/watch?v='+vid)
                keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                    text='▶️ Відкрити кліп',url=url)]])
                try:
                    progress=VideoProgress(status,'кліп')
                    await progress('download')
                    with tempfile.TemporaryDirectory(prefix='nebulla-clip-') as folder:
                        if direct:
                            path = Path(folder)/'clip.mp4'
                            await download_authorized(direct,path)
                        else:
                            path = await download_link_video(url,Path(folder),progress=progress)
                        await send_link_video(bot,path,chat,caption=canonical[:1024],progress=progress,**options)
                    try: await status.delete()
                    except Exception: pass
                except Exception:
                    log.exception('Clip download or delivery failed')
                    await status.edit_text('🎬 '+canonical+'\nНе вдалося завантажити або надіслати кліп. Можна відкрити оригінал.',
                                           parse_mode=None,reply_markup=keyboard)
            except Exception:
                log.exception('Music clip action failed')
                try:
                    await status.edit_text('Не вдалося отримати кліп. Спробуй пізніше.')
                except Exception:
                    pass

    finally:
        ACTIVE_CLIP_USERS.discard(user_id)
