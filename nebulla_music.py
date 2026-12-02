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

def track_music_keyboard(username, query, db, private=False):
    import secrets
    from aiogram.types import InlineKeyboardMarkup
    if not username or not os.getenv('NEBULA_MUSIC_URL','').startswith('https://'):
        return None
    token = secrets.token_hex(16)
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS music_launch (token TEXT PRIMARY KEY, query TEXT NOT NULL)')
        db.execute('INSERT INTO music_launch VALUES (?,?)',(token,query))
    short = os.getenv('NEBULA_MUSIC_SHORT_NAME','music')
    return InlineKeyboardMarkup(inline_keyboard=[[(InlineKeyboardButton(text=label,web_app=WebAppInfo(url=os.getenv('NEBULA_MUSIC_URL').rstrip('/')+'?launch='+action+'_'+token)) if private else InlineKeyboardButton(text=label,url=f'https://t.me/{username}/{short}?startapp={action}_{token}'))] for action,label in [('add','➕ Додати в плейлист'),('edit','🎛 Редагувати'),('play','🎧 Nebulla Music')]])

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
        await authorize(request)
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
        token = request.cookies.get('nebulla_session','')
        if token:
            await session_schema()
            rows=await mini.query('SELECT user_id FROM music_browser_sessions WHERE digest=? AND expires>?',(hashlib.sha256(token.encode()).hexdigest(),int(time.time())))
            if rows and rows[0]['user_id']==mini.owner_id:
                return
        user, _ = mini.authenticate(request.headers.get('X-Telegram-Init-Data'))
        if not mini.owner_id or user['id'] != mini.owner_id:
            raise web.HTTPForbidden()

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
        if not mini.owner_id or user['id'] != mini.owner_id:
            raise web.HTTPForbidden()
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
        entry=handoffs.pop(token,None)
        if not entry or entry[1]<=time.monotonic() or entry[0]!=mini.owner_id:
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
        consumed=await mini.query('DELETE FROM music_browser_challenges WHERE code=? AND digest=? AND approved=1 RETURNING code',(code,digest))
        if not consumed:
            raise web.HTTPUnauthorized()
        return await issue_session(mini.owner_id)

    sync_rooms = {}

    async def sync_socket(request):
        if request.cookies.get('nebulla_session'):
            await authorize(request)
        else:
            user,_=mini.authenticate(request.query.get('init',''))
            if user['id']!=mini.owner_id:
                raise web.HTTPForbidden()
        pair=request.query.get('pair','')
        role=request.query.get('role','')
        if not re.fullmatch(r'[a-f0-9]{64}',pair) or role not in ('browser','mini'):
            raise web.HTTPBadRequest()
        ws=web.WebSocketResponse(heartbeat=45,max_msg_size=65536)
        await ws.prepare(request)
        room=sync_rooms.setdefault(pair,{})
        old=room.get(role)
        room[role]=ws
        log.info('[MUSIC SYNC] connected role=%s replacement=%s',role,old is not None)
        if old is not None:
            await old.close(code=1000,message=b'replaced')
        async def presence():
            for peer in list(room.values()):
                if not peer.closed:
                    try:
                        await peer.send_json({'type':'presence','browser':'browser' in room and not room['browser'].closed,'mini':'mini' in room and not room['mini'].closed})
                    except (ConnectionError, RuntimeError):
                        log.warning('[MUSIC SYNC] presence delivery failed')
        try:
            await presence()
            async for msg in ws:
                if msg.type==aiohttp.WSMsgType.TEXT:
                    try:
                        data=msg.json()
                        if not isinstance(data,dict) or data.get('type') not in ('command','state'):
                            continue
                        if (role=='mini') != (data['type']=='command'):
                            continue
                        peer=room.get('browser' if role=='mini' else 'mini')
                        if peer and not peer.closed:
                            try:
                                await peer.send_json(data)
                                if data.get('type')=='command' or data.get('ack'):
                                    log.info('[MUSIC SYNC] forwarded role=%s action=%s',role,str(data.get('action',''))[:32])
                            except (ConnectionError, RuntimeError):
                                log.warning('[MUSIC SYNC] peer delivery failed role=%s',role)
                        elif data.get('cid'):
                            await ws.send_json({'type':'state','ack':data['cid'],'action':data.get('action'),'ok':False})
                    except (ValueError,TypeError):
                        continue
        finally:
            log.info('[MUSIC SYNC] disconnected role=%s code=%s exception=%s',role,ws.close_code,type(ws.exception()).__name__ if ws.exception() else 'none')
            if room.get(role) is ws:
                room.pop(role,None)
            if not room:
                sync_rooms.pop(pair,None)
            else:
                await presence()
        return ws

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
        await authorize(request)
        digest=request.match_info['digest']
        if not re.fullmatch('[a-f0-9]{64}',digest):
            raise web.HTTPNotFound()
        key=(mini.bot.id,digest)
        hd=music_cache_path(key,'.hd.jpg')
        if hd.is_file():
            return web.FileResponse(hd)
        if request.query.get('hd')=='1':
            rows=await mini.query('SELECT t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE p.user_id=?',(mini.owner_id,))
            query=next((clean_track_query(r['query']) for r in rows if cache_key(r['query'])[1]==digest),None) or (search_tracks.get('s-'+digest) or {}).get('query')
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
        await authorize(request)
        data = await request.json()
        name = ' '.join(str(data.get('name', '')).split())
        if not 1 <= len(name) <= 50:
            raise web.HTTPBadRequest(text='Назва: від 1 до 50 символів')
        await mini.query("""INSERT OR IGNORE INTO music_playlists (name,name_key,user_id)
            SELECT ?,?,? WHERE (SELECT COUNT(*) FROM music_playlists WHERE user_id=?) < 5""",
            (name, f'{mini.owner_id}\x00{name.casefold()}', mini.owner_id, mini.owner_id))
        rows = await mini.query('SELECT id,name FROM music_playlists WHERE user_id=? AND name_key=?', (mini.owner_id, f'{mini.owner_id}\x00{name.casefold()}'))
        if not rows:
            raise web.HTTPConflict(text='Досягнуто ліміту плейлистів')
        return web.json_response({'id':rows[0]['id'],'name':rows[0]['name'],'tracks':[]})

    async def add_playlist_track(request):
        await authorize(request)
        data = await request.json()
        rows = await lookup_track(str(data.get('track','')), True)
        if not rows:
            raise web.HTTPNotFound()
        row = dict(rows[0])
        query = clean_track_query(row['query'])
        await mini.query("""INSERT OR IGNORE INTO music_playlist_tracks (playlist_id,query,query_key,file_id)
            SELECT id,?,?,? FROM music_playlists WHERE id=? AND user_id=?""",
            (query,' '.join(query.casefold().split()),row.get('file_id'),int(data['playlist']),mini.owner_id))
        return web.json_response({'ok':True})

    async def library(request):
        await authorize(request)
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

    search_slots = asyncio.Semaphore(6)
    search_tracks = {}

    async def launch_track(request):
        await authorize(request)
        token=request.match_info['token']
        if not re.fullmatch('[a-f0-9]{32}',token):
            raise web.HTTPNotFound()
        rows=await mini.query('SELECT query FROM music_launch WHERE token=?',(token,))
        if not rows:
            raise web.HTTPNotFound()
        query=rows[0]['query']
        key=cache_key(query)
        meta=read_music_metadata(None,key) or {}
        item={'id':'s-'+key[1],'query':query,'title':meta.get('title') or query,'artist':meta.get('performer') or '', 'cover':key[1],'file_id':meta.get('file_id')}
        search_tracks[item['id']]=item
        return web.json_response(item)

    async def lookup_track(raw, with_file=False):
        if raw.startswith('s-'):
            item=search_tracks.get(raw)
            return [item] if item else []
        if not re.fullmatch(r'[0-9]{1,18}',raw):
            raise web.HTTPNotFound()
        fields='t.query,t.file_id' if with_file else 't.query'
        return await mini.query('SELECT '+fields+' FROM music_playlist_tracks t JOIN music_playlists p ON p.id=t.playlist_id WHERE t.id=? AND p.user_id=?',(int(raw),mini.owner_id))

    async def search(request):
        await authorize(request)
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
            search_tracks[ident]=item
            results.append(item)
        while len(search_tracks)>1000:
            search_tracks.pop(next(iter(search_tracks)))
        return web.json_response({'tracks':results},headers={'Cache-Control':'no-store'})

    async def audio(request):
        await authorize(request)
        raw = request.match_info['id']
        rows = await lookup_track(raw, True)
        if not rows:
            raise web.HTTPNotFound()
        row = rows[0]
        key = cache_key(row['query'])
        for ext in ('.mp3','.m4a','.web.m4a'):
            path = music_cache_path(key,ext)
            if path.is_file():
                return web.FileResponse(path,headers={'Cache-Control':'private, no-store', 'Content-Type':'audio/mp4' if ext.endswith('.m4a') else 'audio/mpeg'})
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
        await authorize(request)
        raw = request.match_info['id']
        rows = await lookup_track(raw)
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
        await authorize(request)
        raw = request.match_info['id']
        rows = await lookup_track(raw)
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
        if query in video_cache:
            return web.json_response({'videoId':video_cache[query]})
        if video_slots.locked():
            raise web.HTTPTooManyRequests()
        async with video_slots:
            try:
                meta=read_music_metadata(None,cache_key(query)) or ({'title':rows[0].get('title'),'performer':rows[0].get('artist')} if raw.startswith('s-') else {})
                canonical=' '.join(filter(None,[meta.get('performer'),meta.get('title')])) or query
                banned=re.compile(r'cover|remix|chipmunk|бурундук|элвин|alvin|parody|пароди|meme|nightcore|karaoke|караоке|fan.made|unofficial',re.I)
                def normalize(value):
                    value=(value or '').casefold().replace('ё','е')
                    value=re.sub(r'\bминор\b','minor',value)
                    value=re.sub(r'мияги|мияґи', 'miyagi', value)
                    value=re.sub(r'эндшпиль|ендшпиль|endshpil|endspiel', 'endshpil', value)
                    return ' '.join(re.findall(r'\w+',value))
                performer=meta.get('performer') or ''
                title=meta.get('title') or ''
                main_artist=re.split(r'\s*(?:&|,| feat\.? | ft\.? | featuring )\s*',performer, maxsplit=1,flags=re.I)[0]
                core_title=re.split(r'\s*[\[(]?\s*(?:feat\.?|ft\.?|featuring)\s+',title,maxsplit=1,flags=re.I)[0]
                artist_key=normalize(main_artist)
                title_key=normalize(core_title)
                def contains_phrase(haystack,needle):
                    return bool(needle and (' '+needle+' ') in (' '+haystack+' '))
                def allowed(x):
                    if not x or not re.fullmatch(r'[A-Za-z0-9_-]{11}',x.get('videoId') or ''):
                        return False
                    name=x.get('title') or ''
                    artists=' '.join(a.get('name') or '' for a in x.get('artists') or [])
                    if banned.search(name+' '+artists):
                        return False
                    return (contains_phrase(normalize(artists),artist_key) or contains_phrase(normalize(name),artist_key)) and contains_phrase(normalize(name),title_key)
                def search_video():
                    from ytmusicapi import YTMusic
                    if not artist_key or not title_key:
                        return None
                    yt=YTMusic()
                    candidates=[]
                    variants=list(dict.fromkeys([query,canonical,canonical+' official music video']))
                    for variant in variants:
                        candidates.extend(yt.search(variant,filter='videos',limit=20))
                    log.info('[MUSIC] video candidates=%d',len(candidates))
                    valid=[x for x in candidates if allowed(x) and x.get('videoType')=='MUSIC_VIDEO_TYPE_OMV' and not re.search(r'official audio|lyric[s]? video|visualizer|static image',x.get('title',''),re.I)]
                    log.info('[MUSIC] video accepted=%d',len(valid))
                    ranked=sorted(valid,key=lambda x:music_match_score(x,canonical)+(60 if re.search(r'official\s+(?:music\s+)?video|официальный клип|офіційний кліп',x.get('title',''),re.I) else 0),reverse=True)
                    checked=set()
                    for candidate in ranked[:8]:
                        vid=candidate['videoId']
                        if vid in checked:
                            continue
                        checked.add(vid)
                        try:
                            details=(yt.get_song(vid) or {}).get('videoDetails') or {}
                            actual=details.get('title') or ''
                            if not actual or re.search(r'official[\s_-]*audio|\baudio\b|lyric|visuali[sz]er|static image|аудио|текст песни',actual,re.I):
                                log.info('[MUSIC] video rejected metadata id=%s',vid)
                                continue
                            if not contains_phrase(normalize(actual),title_key):
                                continue
                            log.info('[MUSIC] video verified id=%s',vid)
                            return candidate
                        except Exception as exc:
                            log.warning('[MUSIC] video metadata failed type=%s',type(exc).__name__)
                    return None
                song=await asyncio.wait_for(asyncio.to_thread(search_video),timeout=30)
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

    lyric_slots = asyncio.Semaphore(2)

    async def lyrics(request):
        await authorize(request)
        raw = request.match_info['id']
        rows = await lookup_track(raw)
        if not rows:
            raise web.HTTPNotFound()
        query = clean_track_query(rows[0]['query'])
        meta = read_music_metadata(None,cache_key(query)) or {}
        title, artist = meta.get('title'), meta.get('performer')
        if not title or not artist:
            return web.json_response({})
        params = {'track_name':title,'artist_name':artist}
        try:
            duration = float(request.query.get('duration','0'))
            if 0 < duration < 7200:
                params['duration'] = round(duration)
        except ValueError:
            pass
        try:
            async with lyric_slots:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),headers={'User-Agent':'NebullaMusic/1.0'}) as session:
                    async with session.get('https://lrclib.net/api/get',params=params) as response:
                        log.info('[MUSIC] lyrics provider status=%s',response.status)
                        if response.status != 200:
                            return web.json_response({})
                        data = await response.json()
            return web.json_response({'synced':data.get('syncedLyrics'),'plain':data.get('plainLyrics'),'instrumental':data.get('instrumental',False)})
        except (aiohttp.ClientError,asyncio.TimeoutError,ValueError):
            return web.json_response({})

    app.router.add_get('/music/lyrics/{id}',traced(lyrics))
    app.router.add_get('/music/video/{id}',traced(video))
    app.router.add_post('/music/browser-login',traced(browser_login))
    app.router.add_post('/music/browser-exchange',traced(browser_exchange))
    app.router.add_post('/music/browser-begin',traced(browser_begin))
    app.router.add_post('/music/browser-poll',traced(browser_poll))
    app.router.add_get('/music/sync',traced(sync_socket))
    app.router.add_post('/music/debug',client_debug)
    app.router.add_get('/music',traced(page))
    app.router.add_get('/music/launch/{token}',traced(launch_track))
    app.router.add_get('/music/library',traced(library))
    app.router.add_post('/music/playlists',traced(create_playlist))
    app.router.add_post('/music/playlists/add',traced(add_playlist_track))
    app.router.add_get('/music/search',traced(search))
    app.router.add_get('/music/cover/{digest}',traced(cover))
    app.router.add_get('/music/audio/{id}',traced(audio))
    app.router.add_post('/music/recover/{id}',traced(recover))
