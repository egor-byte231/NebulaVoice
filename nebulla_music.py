"""Authenticated music web app, sharing the existing HTTPS listener."""
import asyncio
import aiohttp
import tempfile
from music_search import https_url, music_match_score
import logging
import hashlib
from types import SimpleNamespace
import os
import sys
import re
from pathlib import Path
from aiohttp import web
from aiogram.types import InlineKeyboardButton, WebAppInfo
from music_search import music_cache_path, read_music_metadata, write_music_metadata, send_youtube_mp3, QUERY_LOCKS, find_youtube_song, music_error_detail
from music_playlists import clean_track_query

def music_button(message, username):
    if not message.from_user:
        return None
    base = os.getenv('NEBULA_MUSIC_URL', '').rstrip('/')
    if not base.startswith('https://'):
        return None
    return InlineKeyboardButton(text='🎧 Nebulla Music', url=f'https://t.me/{username}?start=nm_home')

def track_music_keyboard(username, query, db, private=False):
    import secrets
    from aiogram.types import InlineKeyboardMarkup
    if not username or not os.getenv('NEBULA_MUSIC_URL','').startswith('https://'):
        return None
    token = secrets.token_hex(16)
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS music_launch (token TEXT PRIMARY KEY, query TEXT NOT NULL)')
        db.execute('INSERT INTO music_launch VALUES (?,?)',(token,query))
    base = os.getenv('NEBULA_MUSIC_URL').rstrip('/')
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label,url=f'https://t.me/{username}?start=nm_{action}_{token}')] for action,label in [('add','➕ Додати в плейлист'),('edit','🎛 Редагувати'),('play','🎧 Nebulla Music')]])

def install_music_routes(app, mini):
    recovery_slots = asyncio.Semaphore(4)
    import json
    import functools
    log = logging.getLogger('nebulla.music')
    log.setLevel(logging.INFO)

    def traced(handler):
        @functools.wraps(handler)
        async def wrapped(request):
            started = time.monotonic()
            rid = secrets.token_hex(4)
            log.info('[MUSIC] request=%s route=%s method=%s start',rid,handler.__name__,request.method)
            try:
                result = await handler(request)
                log.info('[MUSIC] request=%s route=%s status=%s ms=%d',rid,handler.__name__,result.status,(time.monotonic()-started)*1000)
                return result
            except web.HTTPException as exc:
                log.warning('[MUSIC] request=%s route=%s status=%s ms=%d',rid,handler.__name__,exc.status,(time.monotonic()-started)*1000)
                raise
            except Exception as exc:
                log.error('[MUSIC] request=%s route=%s exception=%s ms=%d',rid,handler.__name__,type(exc).__name__,(time.monotonic()-started)*1000)
                raise
        return wrapped

    async def client_debug(request):
        user_id = await authorize(request)
        if request.content_length is not None and request.content_length > 32768:
            raise web.HTTPRequestEntityTooLarge(max_size=32768,actual_size=request.content_length)
        data = await request.json()
        events = data.get('events',[]) if isinstance(data,dict) else []
        if not isinstance(events,list):
            raise web.HTTPBadRequest()
        for event in events[:40]:
            if not isinstance(event,dict):
                continue
            safe = {}
            for key in ('event','role','page','id','action','status','ms','error','position','paused','mode','rate','bass','ready','seq','line','column','count'):
                value=event.get(key)
                if isinstance(value,(bool,int,float)):
                    safe[key]=value
                elif isinstance(value,str):
                    safe[key]=re.sub(r'[^a-zA-Z0-9_ .:+-]','_',value[:100])
            log.info('[MUSIC CLIENT] %s',json.dumps(safe,ensure_ascii=True))
        return web.json_response({'ok':True})


    import secrets
    import time
    handoffs = {}
    async def session_schema():
        await mini.query('CREATE TABLE IF NOT EXISTS music_browser_sessions (digest TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires INTEGER NOT NULL)')
        await mini.query('CREATE TABLE IF NOT EXISTS music_browser_challenges (code TEXT PRIMARY KEY, digest TEXT NOT NULL, expires INTEGER NOT NULL, approved INTEGER NOT NULL DEFAULT 0)')

    async def authorize(request):
        init_data=request.headers.get('X-Telegram-Init-Data')
        if init_data:
            user,_=mini.authenticate(init_data)
            return int(user['id'])
        token = request.cookies.get('nebulla_session','')
        if token:
            await session_schema()
            rows=await mini.query('SELECT user_id FROM music_browser_sessions WHERE digest=? AND expires>?',(hashlib.sha256(token.encode()).hexdigest(),int(time.time())))
            if rows:
                return int(rows[0]['user_id'])
        raise web.HTTPUnauthorized()

    async def issue_session(user_id):
        await session_schema()
        session=secrets.token_urlsafe(32)
        now=int(time.time())
        await mini.query('DELETE FROM music_browser_sessions WHERE expires<=?',(now,))
        await mini.query('INSERT INTO music_browser_sessions VALUES (?,?,?)',(hashlib.sha256(session.encode()).hexdigest(),user_id,now+86400*15))
        response=web.json_response({'ok':True},headers={'Cache-Control':'no-store'})
        response.set_cookie('nebulla_session',session,max_age=86400*15,secure=True,httponly=True,samesite='Strict',path='/music')
        return response

    async def browser_login(request):
        user, _ = mini.authenticate(request.headers.get('X-Telegram-Init-Data'))
        now=time.monotonic()
        for key,value in list(handoffs.items()):
            if value[1]<=now:
                handoffs.pop(key,None)
        if len(handoffs)>=128:
            raise web.HTTPTooManyRequests()
        token=secrets.token_urlsafe(32)
        handoffs[token]=(user['id'],now+90)
        return web.json_response({'token':token},headers={'Cache-Control':'no-store'})

    async def browser_exchange(request):
        data=await request.json()
        token=data.get('token','')
        if not isinstance(token,str):
            raise web.HTTPBadRequest()
        if token.startswith('nm_'):
            await mini.query('CREATE TABLE IF NOT EXISTS music_private_handoffs (digest TEXT PRIMARY KEY,user_id INTEGER NOT NULL,expires INTEGER NOT NULL)')
            rows=await mini.query('DELETE FROM music_private_handoffs WHERE digest=? AND expires>? RETURNING user_id',(hashlib.sha256(token.encode()).hexdigest(),int(time.time())))
            if not rows:
                raise web.HTTPUnauthorized()
            return await issue_session(rows[0]['user_id'])
        entry=handoffs.pop(token,None)
        if not entry or entry[1]<=time.monotonic():
            raise web.HTTPUnauthorized()
        return await issue_session(entry[0])

    async def browser_begin(request):
        await session_schema()
        now=int(time.time())
        await mini.query('DELETE FROM music_browser_challenges WHERE expires<=?',(now,))
        count=await mini.query('SELECT COUNT(*) AS n FROM music_browser_challenges')
        if count[0]['n']>=256:
            raise web.HTTPTooManyRequests()
        code=secrets.token_hex(16)
        secret=secrets.token_urlsafe(32)
        await mini.query('INSERT INTO music_browser_challenges VALUES (?,?,?,0)',(code,hashlib.sha256(secret.encode()).hexdigest(),now+300))
        return web.json_response({'code':code,'secret':secret,'url':f'https://t.me/{mini.username}?start=ml_{code}'},headers={'Cache-Control':'no-store'})

    async def browser_poll(request):
        data=await request.json()
        code,secret=data.get('code',''),data.get('secret','')
        if not isinstance(code,str) or not isinstance(secret,str) or len(secret)>128:
            raise web.HTTPBadRequest()
        digest=hashlib.sha256(secret.encode()).hexdigest()
        rows=await mini.query('SELECT approved FROM music_browser_challenges WHERE code=? AND digest=? AND expires>?',(code,digest,int(time.time())))
        if not rows:
            raise web.HTTPUnauthorized()
        if not rows[0]['approved']:
            return web.json_response({'pending':True},headers={'Cache-Control':'no-store'})
        consumed=await mini.query('DELETE FROM music_browser_challenges WHERE code=? AND digest=? AND approved>1 AND expires>? RETURNING approved',(code,digest,int(time.time())))
        if not consumed:
            raise web.HTTPUnauthorized()
        return await issue_session(int(consumed[0]['approved']))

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
        user_id = await authorize(request)
        digest=request.match_info['digest']
        if not re.fullmatch('[a-f0-9]{64}',digest):
            raise web.HTTPNotFound()
        key=(mini.bot.id,digest)
        hd=music_cache_path(key,'.hd.jpg')
        if hd.is_file():
            return web.FileResponse(hd)
        if request.query.get('hd')=='1':
            rows=await mini.query('SELECT t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE p.user_id=?',(user_id,))
            query=next((clean_track_query(r['query']) for r in rows if cache_key(r['query'])[1]==digest),None) or (search_tracks.get((user_id,'s-'+digest)) or {}).get('query')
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

    async def create_playlist(request):
        user_id = await authorize(request)
        data = await request.json()
        name = ' '.join(str(data.get('name', '')).split())
        if not 1 <= len(name) <= 50:
            raise web.HTTPBadRequest(text='Назва: від 1 до 50 символів')
        await mini.query("""INSERT OR IGNORE INTO music_playlists (name,name_key,user_id)
            SELECT ?,?,? WHERE (SELECT COUNT(*) FROM music_playlists WHERE user_id=?) < 5""",
            (name, f'{user_id}\x00{name.casefold()}', user_id, user_id))
        rows = await mini.query('SELECT id,name FROM music_playlists WHERE user_id=? AND name_key=?', (user_id, f'{user_id}\x00{name.casefold()}'))
        if not rows:
            raise web.HTTPConflict(text='Досягнуто ліміту плейлистів')
        return web.json_response({'id':rows[0]['id'],'name':rows[0]['name'],'tracks':[]})

    async def add_playlist_track(request):
        user_id = await authorize(request)
        data = await request.json()
        rows = await lookup_track(str(data.get('track','')), user_id, True)
        if not rows:
            raise web.HTTPNotFound()
        row = dict(rows[0])
        query = clean_track_query(row['query'])
        await mini.query("""INSERT OR IGNORE INTO music_playlist_tracks (playlist_id,query,query_key,file_id)
            SELECT id,?,?,? FROM music_playlists WHERE id=? AND user_id=?""",
            (query,' '.join(query.casefold().split()),row.get('file_id'),int(data['playlist']),user_id))
        return web.json_response({'ok':True})

    metadata_slots = asyncio.Semaphore(3)
    metadata_locks = {}

    async def resolved_metadata(query, row=None):
        key = cache_key(query)
        def usable(meta):
            return bool(meta.get('title') and meta.get('performer') and
                        meta['performer'].strip().casefold() not in ('nebulla music','nebulla','unknown'))
        async with metadata_locks.setdefault(key, asyncio.Lock()):
            meta = read_music_metadata(None,key) or {}
            if usable(meta):
                return meta
            row = row or {}
            candidate = {'title':row.get('title'),'performer':row.get('artist')}
            try:
                if not usable(candidate):
                    async with metadata_slots:
                        songs = await catalog(query,'songs')
                    ranked = sorted(songs,key=lambda x:music_match_score(x,query),reverse=True)
                    log.info('[MUSIC] metadata candidates=%s',[(x.get('title'),music_match_score(x,query)) for x in ranked[:5]])
                    if ranked and music_match_score(ranked[0],query)>=75:
                        song=ranked[0]
                        candidate={'title':song.get('title'),'performer':' & '.join(a.get('name') or '' for a in song.get('artists') or []).strip(' &')}
                if usable(candidate):
                    import json
                    meta.update(candidate)
                    path=music_cache_path(key,'.json')
                    path.parent.mkdir(parents=True,exist_ok=True)
                    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as temp:
                        tmp=Path(temp.name)
                        try:
                            json.dump(meta,temp,ensure_ascii=False)
                            temp.flush()
                            os.replace(tmp,path)
                        finally:
                            tmp.unlink(missing_ok=True)
                    log.info('[MUSIC] metadata repaired title=%r artist=%r',meta['title'],meta['performer'])
                    return meta
            except Exception:
                log.exception('[MUSIC] metadata repair failed')
            return {'title':query,'performer':''}

    async def library(request):
        user_id = await authorize(request)
        tables = await mini.query("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('music_playlists','music_playlist_tracks')")
        if len(tables) != 2:
            return web.json_response({'playlists': [],'user_id':user_id})
        playlists = await mini.query('SELECT id,name FROM music_playlists WHERE user_id=? ORDER BY id', (user_id,))
        tracks = await mini.query('SELECT t.id,t.playlist_id,t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE p.user_id=? ORDER BY t.id', (user_id,))
        tracks = [dict(t) for t in tracks]
        resolved = await asyncio.gather(*(resolved_metadata(clean_track_query(t['query'])) for t in tracks))
        for t, meta in zip(tracks,resolved):
            t['query'] = clean_track_query(t['query'])
            key = cache_key(t['query'])
            t['cover'] = key[1]
            t['title'] = meta.get('title') or t['query']
            t['artist'] = meta.get('performer') or ''
        return web.json_response({'user_id':user_id,'playlists':[{'id':p['id'],'name':p['name'],'tracks':[dict(t) for t in tracks if t['playlist_id']==p['id']]} for p in playlists]}, headers={'Cache-Control':'no-store'})

    search_slots = asyncio.Semaphore(6)
    search_tracks = {}

    async def launch_track(request):
        user_id = await authorize(request)
        token=request.match_info['token']
        if not re.fullmatch('[a-f0-9]{32}',token):
            raise web.HTTPNotFound()
        rows=await mini.query('SELECT query FROM music_launch WHERE token=?',(token,))
        if not rows:
            raise web.HTTPNotFound()
        query=rows[0]['query']
        key=cache_key(query)
        meta=await resolved_metadata(query)
        item={'id':'s-'+key[1],'query':query,'title':meta.get('title') or query,'artist':meta.get('performer') or '', 'cover':key[1],'file_id':meta.get('file_id')}
        search_tracks[(user_id,item['id'])]=item
        return web.json_response(item)

    async def restore_track(request):
        user_id = await authorize(request)
        data=await request.json()
        query=clean_track_query(str(data.get('query') or ''))
        ident=str(data.get('id') or '')
        if not 2<=len(query)<=160 or ident!='s-'+cache_key(query)[1]:
            raise web.HTTPBadRequest()
        if (user_id,ident) not in search_tracks:
            search_tracks[(user_id,ident)]={'id':ident,'query':query,'title':str(data.get('title') or query)[:200],'artist':str(data.get('artist') or '')[:200],'cover':ident[2:],'file_id':None}
            while len(search_tracks)>1000:
                search_tracks.pop(next(iter(search_tracks)))
        return web.json_response(search_tracks[(user_id,ident)])

    async def lookup_track(raw, user_id, with_file=False):
        if raw.startswith('s-'):
            item=search_tracks.get((user_id,raw))
            return [item] if item else []
        if not re.fullmatch(r'[0-9]{1,18}',raw):
            raise web.HTTPNotFound()
        fields='t.query,t.file_id' if with_file else 't.query'
        return await mini.query('SELECT '+fields+' FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE t.id=? AND p.user_id=?',(int(raw),user_id))

    async def search(request):
        user_id = await authorize(request)
        query=clean_track_query(request.query.get('q',''))
        if not 2<=len(query)<=160:
            raise web.HTTPBadRequest()
        if search_slots.locked():
            raise web.HTTPTooManyRequests()
        async with search_slots:
            try:
                songs=await catalog(query,'songs')
                if not songs:
                    fallback=await asyncio.wait_for(find_youtube_song(query),timeout=25)
                    songs=[fallback] if fallback else []
            except Exception:
                raise web.HTTPBadGateway()
        results=[]
        for song in songs:
            title=song.get('title') or ''
            artist=' & '.join(a.get('name') or '' for a in song.get('artists') or [])
            if not title or not artist:
                continue
            canonical=clean_track_query(artist+' '+title)
            if len(canonical)>160:
                continue
            key=cache_key(canonical)
            ident='s-'+key[1]
            item={'id':ident,'query':canonical,'title':title,'artist':artist,'cover':key[1],'file_id':None}
            thumbnails=[t for t in song.get('thumbnails') or [] if https_url(t.get('url') or '', 'googleusercontent.com') or https_url(t.get('url') or '', 'ggpht.com')]
            if thumbnails:
                thumb=min(thumbnails,key=lambda t:abs((t.get('width') or 150)-150))
                item['thumbnail']=thumb['url']
            search_tracks[(user_id,ident)]=item
            results.append(item)
        while len(search_tracks)>1000:
            search_tracks.pop(next(iter(search_tracks)))
        return web.json_response({'tracks':results},headers={'Cache-Control':'no-store'})

    # Produce a normal, seekable MP3 containing the chosen DSP. A native media
    # element can play it even when the browser suspends Web Audio in the background.
    fx_slots = asyncio.Semaphore(2)

    def effect_filters(request):
        try:
            bass = int(request.query.get('bass', '0'))
            pan = request.query.get('pan', '0')
            reverb = request.query.get('reverb', '0')
            if not 0 <= bass <= 12 or pan not in ('0','1') or reverb not in ('0','1'):
                raise ValueError()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest(text='Invalid audio effects')
        if not (bass or pan == '1' or reverb == '1'):
            return None
        filters = ['aformat=channel_layouts=stereo', 'volume=-3dB' if pan == '1' else 'volume=-6dB']
        if bass:
            filters.append(f'bass=f=120:g={bass}')
        if reverb == '1':
            filters.append('aecho=0.85:0.9:35|70|110|160|230:0.2|0.15|0.1|0.075|0.05')
        filters.append('alimiter=limit=0.95:level=0:latency=1')
        return ','.join(filters), pan == '1'

    async def run_fx_process(*args, timeout=60):
        try:
            proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        except OSError:
            raise web.HTTPServiceUnavailable(text='Audio effects processor unavailable')
        try:
            await asyncio.wait_for(proc.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text='Audio effects timed out')
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        if proc.returncode:
            raise web.HTTPBadGateway(text='Audio effects processing failed')

    async def render_audio_effects(source, spec):
        filters, spatial = spec
        # Only authenticated, existing library/search audio can reach this path.
        # Bound CPU, disk, process duration and memory; no user-supplied FFmpeg syntax.
        if fx_slots.locked():
            raise web.HTTPTooManyRequests(headers={'Retry-After':'2'})
        async with fx_slots:
            with tempfile.TemporaryDirectory(prefix='nebulla-fx-') as directory:
                dest = Path(directory) / 'effect.mp3'
                if isinstance(source, bytes):
                    if len(source) > 40 * 1024 * 1024:
                        raise web.HTTPBadRequest(text='Audio too large for effects')
                    source_path = Path(directory) / 'source.audio'
                    await asyncio.to_thread(source_path.write_bytes, source)
                else:
                    source_path = source
                    if source_path.stat().st_size > 40 * 1024 * 1024:
                        raise web.HTTPBadRequest(text='Audio too large for effects')
                input_args = ['-i',str(source_path)]
                if spatial:
                    pcm = Path(directory) / 'source.f32'
                    positioned = Path(directory) / 'spatial.f32'
                    await run_fx_process('ffmpeg','-nostdin','-hide_banner','-loglevel','error',
                        '-threads','1','-i',str(source_path),'-map','0:a:0','-vn',
                        '-t','1201','-ac','2','-ar','44100','-f','f32le','-y',str(pcm),timeout=30)
                    if not pcm.is_file() or not 0 < pcm.stat().st_size <= 1200*44100*8:
                        raise web.HTTPBadRequest(text='8D supports tracks up to 20 minutes')
                    await run_fx_process(sys.executable,str(Path(__file__).with_name('nebulla_spatial.py')),
                        str(pcm),str(positioned),timeout=55)
                    if not positioned.is_file() or positioned.stat().st_size != pcm.stat().st_size:
                        raise web.HTTPBadGateway(text='Incomplete spatial audio')
                    input_args = ['-f','f32le','-ar','44100','-ac','2','-i',str(positioned)]
                await run_fx_process('ffmpeg','-nostdin','-hide_banner','-loglevel','error',
                    '-threads','1','-filter_threads','1',*input_args,
                    '-map','0:a:0','-vn','-sn','-dn','-af',filters,
                    '-c:a','libmp3lame','-b:a','192k','-ac','2','-ar','44100',
                    '-fs',str(40 * 1024 * 1024),'-y',str(dest),timeout=60)
                if not dest.is_file() or not 0 < dest.stat().st_size < 39 * 1024 * 1024:
                    raise web.HTTPBadGateway(text='Audio effects failed or exceeded size limit')
                data = await asyncio.to_thread(dest.read_bytes)
                return web.Response(body=data,content_type='audio/mpeg',
                                    headers={'Cache-Control':'private, no-store'})

    async def audio(request):
        user_id = await authorize(request)
        raw = request.match_info['id']
        rows = await lookup_track(raw, user_id, True)
        if not rows:
            raise web.HTTPNotFound()
        row = rows[0]
        filters = effect_filters(request)
        key = cache_key(row['query'])
        for ext in ('.mp3','.m4a','.web.m4a'):
            path = music_cache_path(key,ext)
            if path.is_file():
                if filters:
                    return await render_audio_effects(path, filters)
                return web.FileResponse(path,headers={'Cache-Control':'private, no-store', 'Content-Type':'audio/mp4' if ext.endswith('.m4a') else 'audio/mpeg'})
        if row['file_id']:
            import io
            try:
                info = await mini.bot.get_file(row['file_id'])
                if info.file_size and info.file_size > 20*1024*1024:
                    raise web.HTTPNotFound(text='Telegram file unavailable or too large')
                buf = io.BytesIO()
                await mini.bot.download_file(info.file_path,destination=buf,timeout=60)
                data = buf.getvalue()
                if filters:
                    return await render_audio_effects(data, filters)
                return web.Response(body=data,content_type='audio/mpeg',headers={'Cache-Control':'private, no-store'})
            except web.HTTPException:
                raise
            except Exception as error:
                logging.warning('Music web Telegram fallback failed: %s', type(error).__name__)
        raise web.HTTPNotFound(text='Audio not cached; recovery required')

    async def recover(request):
        user_id = await authorize(request)
        raw = request.match_info['id']
        rows = await lookup_track(raw, user_id)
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
        async with QUERY_LOCKS.setdefault(key, asyncio.Lock()):
            if any(music_cache_path(key, ext).is_file() for ext in ('.mp3','.m4a','.web.m4a')):
                return web.json_response({'ok':True})
            async with recovery_slots:
                try:
                    variants = [query]
                    alternate = query.casefold().replace('мияги','Miyagi').replace('ай гот лав','I Got Love').replace('ай гат лав','I Got Love')
                    if alternate.casefold() != query.casefold():
                        variants.insert(0, alternate)
                    sent = None
                    for variant in variants:
                        sent = await send_youtube_mp3(LocalTarget(), variant, key, Status(), None, original=True)
                        if sent:
                            break
                    if sent:
                        write_music_metadata(key, sent, '', 'YouTube Music')
                    if not any(music_cache_path(key, ext).is_file() for ext in ('.mp3','.m4a','.web.m4a')):
                        raise RuntimeError('No matching downloadable audio found')
                except Exception as error:
                    logging.warning('Music web recovery failed: %s', music_error_detail(error))
                    return web.json_response({'error':music_error_detail(error)},status=422)
        return web.json_response({'ok':True})

    video_slots = asyncio.Semaphore(1)
    video_cache = {}

    async def video(request):
        user_id = await authorize(request)
        raw = request.match_info['id']
        rows = await lookup_track(raw, user_id)
        if not rows:
            raise web.HTTPNotFound()
        query = clean_track_query(rows[0]['query'])
        if not query or len(query)>160:
            raise web.HTTPBadRequest()
        # Direct videos must be supplied by the operator from an authorized HTTPS source.
        import json
        from urllib.parse import urlsplit
        try:
            direct = json.loads(os.getenv('NEBULA_MUSIC_VIDEO_MAP','{}')).get(cache_key(query)[1])
            if isinstance(direct,str):
                parsed=urlsplit(direct)
                if parsed.scheme=='https' and parsed.hostname and not parsed.username and not parsed.password:
                    return web.json_response({'directUrl':direct})
        except (ValueError,AttributeError):
            logging.warning('Invalid NEBULA_MUSIC_VIDEO_MAP configuration')
        excluded=set(re.findall(r'[A-Za-z0-9_-]{11}',request.query.get('exclude','')[:200]))
        if query in video_cache and not excluded:
            return web.json_response({'videoId':video_cache[query]})
        async with video_slots:
            if query in video_cache and not excluded:
                return web.json_response({'videoId':video_cache[query]})
            try:
                meta=await resolved_metadata(query,dict(rows[0]))
                canonical=' '.join(filter(None,[meta.get('performer'),meta.get('title')])) or query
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
            log.info('[MUSIC] selected video=%s title=%s excluded=%s',vid,(song or {}).get('title'),len(excluded))
            return web.json_response({'videoId':vid})

    lyric_slots = asyncio.Semaphore(2)

    async def lyrics(request):
        user_id = await authorize(request)
        raw = request.match_info['id']
        rows = await lookup_track(raw, user_id)
        if not rows:
            raise web.HTTPNotFound()
        query = clean_track_query(rows[0]['query'])
        meta = await resolved_metadata(query,dict(rows[0]))
        title, artist = meta.get('title'), meta.get('performer')
        title = title or query
        artist = artist or ''
        try:
            duration = float(request.query.get('duration','0'))
        except ValueError:
            duration = 0
        def norm(value):
            return re.sub(r'[^\w]+', '', str(value or '').casefold().replace('ё','е'))
        def clean(value):
            return re.sub(r'\s*[\[(](?:feat\.?|ft\.?|featuring)\s+[^\])]*[\])]', '', value, flags=re.I).strip()
        def result(data):
            return {'synced':data.get('syncedLyrics'),'plain':data.get('plainLyrics'),'instrumental':data.get('instrumental',False)}
        try:
            async with lyric_slots:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6),headers={'User-Agent':'NebullaMusic/1.0'}) as session:
                    variants = [{'track_name':title,'artist_name':artist}]
                    if 0 < duration < 7200:
                        variants.insert(0,dict(variants[0],duration=round(duration)))
                    variants.append({'track_name':clean(title),'artist_name':artist})
                    fallback = None
                    for params in variants:
                        if not artist:
                            break
                        async with session.get('https://lrclib.net/api/get',params=params) as response:
                            log.info('[MUSIC] lyrics exact status=%s',response.status)
                            if response.status == 200:
                                data = await response.json()
                                if data.get('syncedLyrics'):
                                    return web.json_response(result(data))
                                if data.get('plainLyrics') or data.get('instrumental'):
                                    fallback = data
                    mashup=bool(re.search(r'\bmashup\b|\bremix\b|\s[x×]\s',title,re.I))
                    terms=[artist+' '+clean(title),query]
                    if mashup: terms.append(clean(title))
                    for term in dict.fromkeys(terms):
                        async with session.get('https://lrclib.net/api/search',params={'q':term.strip()}) as response:
                            log.info('[MUSIC] lyrics search status=%s',response.status)
                            if response.status != 200:
                                continue
                            candidates = await response.json()
                            for data in candidates:
                                if norm(clean(data.get('trackName') or '')) != norm(clean(title)):
                                    continue
                                if not artist or (norm(artist) not in norm(data.get('artistName')) and not (mashup and any(norm(a) and norm(a) in norm(data.get('artistName')) for a in artist.split(',')))):
                                    continue
                                if duration > 0 and data.get('duration') and abs(float(data['duration'])-duration)>15:
                                    continue
                                if data.get('syncedLyrics'):
                                    return web.json_response(result(data))
                                if data.get('plainLyrics') and fallback is None:
                                    fallback = data
                    def youtube_lyrics():
                        from ytmusicapi import YTMusic
                        yt = YTMusic()
                        for song in yt.search(artist+' '+clean(title),filter='songs',limit=10):
                            if norm(clean(song.get('title') or '')) != norm(clean(title)):
                                continue
                            names = ' '.join(x.get('name','') for x in song.get('artists',[]))
                            if not artist or (norm(artist) not in norm(names) and not (mashup and any(norm(a) and norm(a) in norm(names) for a in artist.split(',')))):
                                continue
                            seconds = song.get('duration_seconds')
                            if duration > 0 and seconds and abs(seconds-duration)>15:
                                continue
                            vid = song.get('videoId')
                            if not vid:
                                continue
                            browse = yt.get_watch_playlist(videoId=vid,limit=1).get('lyrics')
                            if not browse:
                                continue
                            try:
                                data = yt.get_lyrics(browse,timestamps=True)
                            except TypeError:
                                data = yt.get_lyrics(browse)
                            if not data:
                                continue
                            lines = data.get('lyrics')
                            if isinstance(lines,str) and lines.strip():
                                return {'plain':lines,'source':'YouTube Music'}
                            if isinstance(lines,list):
                                synced = []
                                plain = []
                                for line in lines:
                                    value = line.get('text','') if isinstance(line,dict) else getattr(line,'text','')
                                    ms = line.get('start_time') if isinstance(line,dict) else getattr(line,'start_time',None)
                                    if value:
                                        plain.append(value)
                                        if ms is not None:
                                            sec = max(0,int(ms))/1000
                                            synced.append(f'[{int(sec//60):02d}:{sec%60:05.2f}]{value}')
                                if plain:
                                    return {'plain':'\n'.join(plain),'synced':'\n'.join(synced),'source':'YouTube Music'}
                        return {}
                    try:
                        extra = await asyncio.wait_for(asyncio.to_thread(youtube_lyrics),timeout=15)
                        log.info('[MUSIC] lyrics youtube found=%s synced=%s',bool(extra),bool(extra.get('synced')))
                        if extra.get('synced') or (extra and not fallback):
                            return web.json_response(extra)
                    except Exception:
                        log.exception('[MUSIC] lyrics youtube failed')
                    return web.json_response(result(fallback) if fallback else {})
        except (aiohttp.ClientError,asyncio.TimeoutError,ValueError,TypeError):
            log.exception('[MUSIC] lyrics lookup failed')
            return web.json_response({})

    app.router.add_get('/music/lyrics/{id}',traced(lyrics))
    app.router.add_get('/music/video/{id}',traced(video))
    app.router.add_post('/music/browser-login',traced(browser_login))
    app.router.add_post('/music/browser-exchange',traced(browser_exchange))
    app.router.add_post('/music/browser-begin',traced(browser_begin))
    app.router.add_post('/music/browser-poll',traced(browser_poll))
    app.router.add_post('/music/debug',client_debug)
    app.router.add_get('/music',traced(page))
    app.router.add_get('/music/launch/{token}',traced(launch_track))
    app.router.add_get('/music/library',traced(library))
    app.router.add_post('/music/playlists',traced(create_playlist))
    app.router.add_post('/music/playlists/add',traced(add_playlist_track))
    app.router.add_get('/music/search',traced(search))
    app.router.add_get('/music/cover/{digest}',traced(cover))
    app.router.add_get('/music/audio/{id}',traced(audio))
    app.router.add_post('/music/restore-track',traced(restore_track))
    app.router.add_post('/music/recover/{id}',traced(recover))
