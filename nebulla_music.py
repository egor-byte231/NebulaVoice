"""Owner-only music web app, sharing the existing HTTPS listener."""
import asyncio
import aiohttp
import tempfile
from music_search import https_url, music_match_score
import logging
import hashlib
from types import SimpleNamespace
import os
import re
from pathlib import Path
from aiohttp import web
from aiogram.types import InlineKeyboardButton, WebAppInfo
from music_search import music_cache_path, read_music_metadata, write_music_metadata, send_youtube_mp3, QUERY_LOCKS, find_youtube_song, music_error_detail
from music_playlists import clean_track_query

def music_button(message, username):
    if not message.from_user or message.from_user.id != int(os.getenv('OWNER_ID') or '0'):
        return None
    base = os.getenv('NEBULA_MUSIC_URL', '').rstrip('/')
    short = os.getenv('NEBULA_MUSIC_SHORT_NAME', 'music')
    if not base.startswith('https://') or not username:
        return None
    if message.chat.type == 'private':
        return InlineKeyboardButton(text='🎧 Nebulla Music', web_app=WebAppInfo(url=base))
    return InlineKeyboardButton(text='🎧 Nebulla Music', url=f'https://t.me/{username}/{short}')

def install_music_routes(app, mini):
    recovery_slots = asyncio.Semaphore(1)

    def authorize(request):
        try:
            user, _ = mini.authenticate(request.headers.get('X-Telegram-Init-Data'))
        except (ValueError, KeyError, TypeError, OverflowError):
            raise web.HTTPUnauthorized() from None
        if not mini.owner_id or user['id'] != mini.owner_id:
            raise web.HTTPForbidden()

    async def page(request):
        return web.FileResponse(Path(__file__).with_name('nebulla_music.html'), headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

    def cache_key(query):
        return (mini.bot.id, hashlib.sha256(('music-match-v4:'+' '.join(clean_track_query(query).casefold().split())).encode()).hexdigest())

    cover_slots = asyncio.Semaphore(2)

    async def catalog(query, category):
        from ytmusicapi import YTMusic
        def search():
            return YTMusic().search(query, filter=category, limit=15)
        return await asyncio.wait_for(asyncio.to_thread(search), timeout=15)

    async def hd_cover(key, query):
        path = music_cache_path(key,'.hd.jpg')
        if path.is_file():
            return path
        async with cover_slots:
            songs = await catalog(query,'songs')
            ranked = sorted(songs,key=lambda x:music_match_score(x,query),reverse=True)
            if not ranked:
                return None
            song = ranked[0]
            if music_match_score(song,query)<45:
                return None
            urls=[]
            for item in sorted(song.get('thumbnails') or [],key=lambda t:(t.get('width') or 0)*(t.get('height') or 0),reverse=True):
                url=item.get('url') or ''
                if https_url(url,'googleusercontent.com') or https_url(url,'ggpht.com'):
                    urls.append(re.sub(r'=w\d+-h\d+[^&]*$', '=w1000-h1000',url))
                    urls.append(url)
            from PIL import Image
            import io
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
                for url in dict.fromkeys(urls[:6]):
                    try:
                        async with session.get(url,allow_redirects=False) as response:
                            if response.status!=200:
                                continue
                            data=bytearray()
                            async for chunk in response.content.iter_chunked(65536):
                                data.extend(chunk)
                                if len(data)>3000000:
                                    break
                            if len(data)>3000000:
                                continue
                        with Image.open(io.BytesIO(data)) as img:
                            logging.info('Music artwork candidate dimensions: %s',img.size)
                            if min(img.size)<600 or max(img.size)>4096:
                                continue
                            path.parent.mkdir(parents=True,exist_ok=True)
                            with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as temp:
                                tmp=Path(temp.name)
                                try:
                                    img.convert('RGB').save(temp,format='JPEG',quality=92)
                                    temp.flush()
                                    os.replace(tmp,path)
                                finally:
                                    tmp.unlink(missing_ok=True)
                            return path
                    except (OSError,ValueError,aiohttp.ClientError,asyncio.TimeoutError):
                        continue
        return None

    async def cover(request):
        authorize(request)
        digest=request.match_info['digest']
        if not re.fullmatch('[a-f0-9]{64}',digest):
            raise web.HTTPNotFound()
        key=(mini.bot.id,digest)
        hd=music_cache_path(key,'.hd.jpg')
        if hd.is_file():
            return web.FileResponse(hd)
        if request.query.get('hd')=='1':
            rows=await mini.query('SELECT t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE p.user_id=?',(mini.owner_id,))
            query=next((clean_track_query(r['query']) for r in rows if cache_key(r['query'])[1]==digest),None)
            if query:
                meta=read_music_metadata(None,key) or {}
                canonical=' '.join(filter(None,[meta.get('performer'),meta.get('title')])) or query
                try:
                    hd=await hd_cover(key,canonical)
                    if hd:
                        return web.FileResponse(hd)
                    logging.info('Music HD artwork unavailable')
                except Exception as error:
                    logging.warning('Music HD artwork failed: %s',music_error_detail(error))
        path=music_cache_path(key,'.jpg')
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def library(request):
        authorize(request)
        tables = await mini.query("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('music_playlists','music_playlist_tracks')")
        if len(tables) != 2:
            return web.json_response({'playlists': []})
        playlists = await mini.query('SELECT id,name FROM music_playlists WHERE user_id=? ORDER BY id', (mini.owner_id,))
        tracks = await mini.query('SELECT t.id,t.playlist_id,t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE p.user_id=? ORDER BY t.id', (mini.owner_id,))
        tracks = [dict(t) for t in tracks]
        for t in tracks:
            t['query'] = clean_track_query(t['query'])
            key = cache_key(t['query'])
            t['cover'] = key[1]
            meta = read_music_metadata(None, key) or {}
            t['title'] = meta.get('title') or t['query']
            t['artist'] = meta.get('performer') or ''
        return web.json_response({'playlists':[{'id':p['id'],'name':p['name'],'tracks':[dict(t) for t in tracks if t['playlist_id']==p['id']]} for p in playlists]}, headers={'Cache-Control':'no-store'})

    async def audio(request):
        authorize(request)
        raw = request.match_info['id']
        if not re.fullmatch(r'[0-9]{1,18}',raw):
            raise web.HTTPNotFound()
        rows = await mini.query('SELECT t.query,t.file_id FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE t.id=? AND p.user_id=?', (int(raw),mini.owner_id))
        if not rows:
            raise web.HTTPNotFound()
        row = rows[0]
        key = cache_key(row['query'])
        for ext in ('.mp3','.m4a'):
            path = music_cache_path(key,ext)
            if path.is_file():
                return web.FileResponse(path,headers={'Cache-Control':'private, no-store'})
        if row['file_id']:
            import io
            try:
                info = await mini.bot.get_file(row['file_id'])
                if info.file_size and info.file_size > 20*1024*1024:
                    raise web.HTTPNotFound(text='Telegram file unavailable or too large')
                buf = io.BytesIO()
                await mini.bot.download_file(info.file_path,destination=buf,timeout=60)
                return web.Response(body=buf.getvalue(),content_type='audio/mpeg',headers={'Cache-Control':'private, no-store'})
            except Exception as error:
                logging.warning('Music web Telegram fallback failed: %s', type(error).__name__)
        raise web.HTTPNotFound(text='Audio not cached; recovery required')

    async def recover(request):
        authorize(request)
        raw = request.match_info['id']
        if not re.fullmatch(r'[0-9]{1,18}',raw):
            raise web.HTTPNotFound()
        rows = await mini.query('SELECT t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE t.id=? AND p.user_id=?', (int(raw),mini.owner_id))
        if not rows:
            raise web.HTTPNotFound()
        query = clean_track_query(rows[0]['query'])
        if not query or len(query)>160:
            raise web.HTTPBadRequest()
        key = cache_key(query)
        class LocalTarget:
            bot = mini.bot
            async def reply_audio(self, file, **kwargs):
                return SimpleNamespace(audio=SimpleNamespace(title=kwargs.get('title'), performer=kwargs.get('performer'), mime_type='audio/mpeg'))
        class Status:
            async def edit_text(self, *args, **kwargs):
                return None
        if recovery_slots.locked():
            raise web.HTTPTooManyRequests(text='Another track is being recovered')
        async with recovery_slots:
            async with QUERY_LOCKS.setdefault(key, asyncio.Lock()):
                if any(music_cache_path(key, ext).is_file() for ext in ('.mp3','.m4a')):
                    return web.json_response({'ok':True})
                try:
                    variants = [query]
                    alternate = query.casefold().replace('мияги','Miyagi').replace('ай гот лав','I Got Love').replace('ай гат лав','I Got Love')
                    if alternate.casefold() != query.casefold():
                        variants.insert(0, alternate)
                    sent = None
                    for variant in variants:
                        sent = await send_youtube_mp3(LocalTarget(), variant, key, Status(), None)
                        if sent:
                            break
                    if sent:
                        write_music_metadata(key, sent, '', 'YouTube Music')
                    if not any(music_cache_path(key, ext).is_file() for ext in ('.mp3','.m4a')):
                        raise RuntimeError('No matching downloadable audio found')
                except Exception as error:
                    logging.warning('Music web recovery failed: %s', music_error_detail(error))
                    return web.json_response({'error':music_error_detail(error)},status=422)
        return web.json_response({'ok':True})

    video_slots = asyncio.Semaphore(1)
    video_cache = {}

    async def video(request):
        authorize(request)
        raw = request.match_info['id']
        if not re.fullmatch(r'[0-9]{1,18}',raw):
            raise web.HTTPNotFound()
        rows = await mini.query('SELECT t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE t.id=? AND p.user_id=?', (int(raw),mini.owner_id))
        if not rows:
            raise web.HTTPNotFound()
        query = clean_track_query(rows[0]['query'])
        if not query or len(query)>160:
            raise web.HTTPBadRequest()
        if query in video_cache:
            return web.json_response({'videoId':video_cache[query]})
        if video_slots.locked():
            raise web.HTTPTooManyRequests()
        async with video_slots:
            try:
                meta=read_music_metadata(None,cache_key(query)) or {}
                canonical=' '.join(filter(None,[meta.get('performer'),meta.get('title')])) or query
                def search_video():
                    from ytmusicapi import YTMusic
                    candidates=YTMusic().search(canonical+' official music video',filter='videos',limit=20)
                    valid=[x for x in candidates if re.fullmatch(r'[A-Za-z0-9_-]{11}',x.get('videoId') or '') and music_match_score(x,canonical)>=55]
                    return max(valid,key=lambda x:music_match_score(x,canonical)+ (25 if re.search(r'official|клип|кліп',x.get('title',''),re.I) else 0),default=None)
                song = await asyncio.wait_for(asyncio.to_thread(search_video),timeout=20)
                if not song:
                    song=await asyncio.wait_for(find_youtube_song(canonical),timeout=25)
                vid = (song or {}).get('videoId','')
                if not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid):
                    raise web.HTTPNotFound()
            except web.HTTPException:
                raise
            except Exception as error:
                logging.warning('Music video lookup failed: %s',type(error).__name__)
                raise web.HTTPBadGateway() from None
            if len(video_cache)>=256:
                video_cache.clear()
            video_cache[query]=vid
            return web.json_response({'videoId':vid})

    app.router.add_get('/music/video/{id}',video)
    app.router.add_get('/music',page)
    app.router.add_get('/music/library',library)
    app.router.add_get('/music/cover/{digest}',cover)
    app.router.add_get('/music/audio/{id}',audio)
    app.router.add_post('/music/recover/{id}',recover)
, '=w1000-h1000',url))
            vid = song.get('videoId','')
            if re.fullmatch(r'[A-Za-z0-9_-]{11}',vid):
                urls.append('https://i.ytimg.com/vi/'+vid+'/maxresdefault.jpg')
            from PIL import Image
            import io
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
                for url in urls[:5]:
                    try:
                        async with session.get(url,allow_redirects=False) as response:
                            if response.status!=200:
                                continue
                            data=await response.content.read(3000001)
                            if len(data)>3000000:
                                continue
                        with Image.open(io.BytesIO(data)) as img:
                            if min(img.size)<600 or max(img.size)>4096:
                                continue
                            path.parent.mkdir(parents=True,exist_ok=True)
                            with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as temp:
                                img.convert('RGB').save(temp,format='JPEG',quality=92)
                                temp.flush()
                                os.replace(temp.name,path)
                            return path
                    except (OSError,ValueError,aiohttp.ClientError,asyncio.TimeoutError):
                        continue
        return None

    async def cover(request):
        authorize(request)
        digest = request.match_info['digest']
        if not re.fullmatch('[a-f0-9]{64}', digest):
            raise web.HTTPNotFound()
        path = music_cache_path((mini.bot.id,digest),'.jpg')
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def library(request):
        authorize(request)
        tables = await mini.query("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('music_playlists','music_playlist_tracks')")
        if len(tables) != 2:
            return web.json_response({'playlists': []})
        playlists = await mini.query('SELECT id,name FROM music_playlists WHERE user_id=? ORDER BY id', (mini.owner_id,))
        tracks = await mini.query('SELECT t.id,t.playlist_id,t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE p.user_id=? ORDER BY t.id', (mini.owner_id,))
        tracks = [dict(t) for t in tracks]
        for t in tracks:
            t['query'] = clean_track_query(t['query'])
            key = cache_key(t['query'])
            t['cover'] = key[1]
            meta = read_music_metadata(None, key) or {}
            t['title'] = meta.get('title') or t['query']
            t['artist'] = meta.get('performer') or ''
        return web.json_response({'playlists':[{'id':p['id'],'name':p['name'],'tracks':[dict(t) for t in tracks if t['playlist_id']==p['id']]} for p in playlists]}, headers={'Cache-Control':'no-store'})

    async def audio(request):
        authorize(request)
        raw = request.match_info['id']
        if not re.fullmatch(r'[0-9]{1,18}',raw):
            raise web.HTTPNotFound()
        rows = await mini.query('SELECT t.query,t.file_id FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE t.id=? AND p.user_id=?', (int(raw),mini.owner_id))
        if not rows:
            raise web.HTTPNotFound()
        row = rows[0]
        key = cache_key(row['query'])
        for ext in ('.mp3','.m4a'):
            path = music_cache_path(key,ext)
            if path.is_file():
                return web.FileResponse(path,headers={'Cache-Control':'private, no-store'})
        if row['file_id']:
            import io
            try:
                info = await mini.bot.get_file(row['file_id'])
                if info.file_size and info.file_size > 20*1024*1024:
                    raise web.HTTPNotFound(text='Telegram file unavailable or too large')
                buf = io.BytesIO()
                await mini.bot.download_file(info.file_path,destination=buf,timeout=60)
                return web.Response(body=buf.getvalue(),content_type='audio/mpeg',headers={'Cache-Control':'private, no-store'})
            except Exception as error:
                logging.warning('Music web Telegram fallback failed: %s', type(error).__name__)
        raise web.HTTPNotFound(text='Audio not cached; recovery required')

    async def recover(request):
        authorize(request)
        raw = request.match_info['id']
        if not re.fullmatch(r'[0-9]{1,18}',raw):
            raise web.HTTPNotFound()
        rows = await mini.query('SELECT t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE t.id=? AND p.user_id=?', (int(raw),mini.owner_id))
        if not rows:
            raise web.HTTPNotFound()
        query = clean_track_query(rows[0]['query'])
        if not query or len(query)>160:
            raise web.HTTPBadRequest()
        key = cache_key(query)
        class LocalTarget:
            bot = mini.bot
            async def reply_audio(self, file, **kwargs):
                return SimpleNamespace(audio=SimpleNamespace(title=kwargs.get('title'), performer=kwargs.get('performer'), mime_type='audio/mpeg'))
        class Status:
            async def edit_text(self, *args, **kwargs):
                return None
        if recovery_slots.locked():
            raise web.HTTPTooManyRequests(text='Another track is being recovered')
        async with recovery_slots:
            async with QUERY_LOCKS.setdefault(key, asyncio.Lock()):
                if any(music_cache_path(key, ext).is_file() for ext in ('.mp3','.m4a')):
                    return web.json_response({'ok':True})
                try:
                    variants = [query]
                    alternate = query.casefold().replace('мияги','Miyagi').replace('ай гот лав','I Got Love').replace('ай гат лав','I Got Love')
                    if alternate.casefold() != query.casefold():
                        variants.insert(0, alternate)
                    sent = None
                    for variant in variants:
                        sent = await send_youtube_mp3(LocalTarget(), variant, key, Status(), None)
                        if sent:
                            break
                    if sent:
                        write_music_metadata(key, sent, '', 'YouTube Music')
                    if not any(music_cache_path(key, ext).is_file() for ext in ('.mp3','.m4a')):
                        raise RuntimeError('No matching downloadable audio found')
                except Exception as error:
                    logging.warning('Music web recovery failed: %s', music_error_detail(error))
                    return web.json_response({'error':music_error_detail(error)},status=422)
        return web.json_response({'ok':True})

    video_slots = asyncio.Semaphore(1)
    video_cache = {}

    async def video(request):
        authorize(request)
        raw = request.match_info['id']
        if not re.fullmatch(r'[0-9]{1,18}',raw):
            raise web.HTTPNotFound()
        rows = await mini.query('SELECT t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE t.id=? AND p.user_id=?', (int(raw),mini.owner_id))
        if not rows:
            raise web.HTTPNotFound()
        query = clean_track_query(rows[0]['query'])
        if not query or len(query)>160:
            raise web.HTTPBadRequest()
        if query in video_cache:
            return web.json_response({'videoId':video_cache[query]})
        if video_slots.locked():
            raise web.HTTPTooManyRequests()
        async with video_slots:
            try:
                meta=read_music_metadata(None,cache_key(query)) or {}
                canonical=' '.join(filter(None,[meta.get('performer'),meta.get('title')])) or query
                candidates=await catalog(canonical+' official music video','videos')
                valid=[x for x in candidates if re.fullmatch(r'[A-Za-z0-9_-]{11}',x.get('videoId') or '') and music_match_score(x,canonical)>=45]
                song=max(valid,key=lambda x:music_match_score(x,canonical)+(20 if 'official' in x.get('title','').lower() else 0),default=None)
                if not song:
                    logging.info('Music video catalog returned no matching candidate')
                    song=await asyncio.wait_for(find_youtube_song(canonical),timeout=25)
                vid = (song or {}).get('videoId','')
                if not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid):
                    raise web.HTTPNotFound()
            except web.HTTPException:
                raise
            except Exception as error:
                logging.warning('Music video lookup failed: %s',type(error).__name__)
                raise web.HTTPBadGateway() from None
            if len(video_cache)>=256:
                video_cache.clear()
            video_cache[query]=vid
            return web.json_response({'videoId':vid})

    app.router.add_get('/music/video/{id}',video)
    app.router.add_get('/music',page)
    app.router.add_get('/music/library',library)
    app.router.add_get('/music/cover/{digest}',cover)
    app.router.add_get('/music/audio/{id}',audio)
    app.router.add_post('/music/recover/{id}',recover)
