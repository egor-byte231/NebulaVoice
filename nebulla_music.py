"""Owner-only music web app, sharing the existing HTTPS listener."""
import hashlib
import os
import re
from pathlib import Path
from aiohttp import web
from aiogram.types import InlineKeyboardButton, WebAppInfo
from music_search import music_cache_path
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
            t['cover'] = cache_key(t['query'])[1]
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
                if not info.file_size or info.file_size > 20*1024*1024:
                    raise web.HTTPNotFound(text='Telegram file unavailable or too large')
                buf = io.BytesIO()
                await mini.bot.download_file(info.file_path,destination=buf,timeout=60)
                return web.Response(body=buf.getvalue(),content_type='audio/mpeg',headers={'Cache-Control':'private, no-store'})
            except web.HTTPException:
                raise
            except Exception:
                raise web.HTTPNotFound(text='Telegram audio unavailable') from None
        raise web.HTTPNotFound(text='Track is not cached; search for it in the bot first')

    app.router.add_get('/music',page)
    app.router.add_get('/music/library',library)
    app.router.add_get('/music/cover/{digest}',cover)
    app.router.add_get('/music/audio/{id}',audio)
