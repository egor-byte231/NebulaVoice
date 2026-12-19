"""Owner-only, disk-backed chunk uploads for large channel-post attachments."""
import asyncio
import logging
import os
import secrets
import shutil
import tempfile
import time
from pathlib import Path

from aiohttp import web
from aiogram.types import FSInputFile
from nebulla_post_video import prepare_video
import math

MAX_SIZE = 2000 * 1024 * 1024
CHUNK = 4 * 1024 * 1024
TTL = 3600
UPLOADS = {}


def response(data, status=200):
    return web.json_response(data, status=status)


def failure(message, status=400):
    return response({'error': message}, status)


def file_kind(name, size):
    suffix = Path(name).suffix.lower()
    if suffix in ('.jpg', '.jpeg', '.png', '.webp') and size <= 10 * 1024 * 1024:
        return 'photo'
    if suffix in ('.mp4', '.mov', '.m4v'):
        return 'video'
    return 'document'


def cleanup(token):
    entry = UPLOADS.get(token)
    if entry is None:
        return
    if entry['busy'] or time.monotonic() - entry['touched'] < TTL:
        asyncio.get_running_loop().call_later(60, cleanup, token)
        return
    UPLOADS.pop(token, None)
    shutil.rmtree(entry['directory'], ignore_errors=True)


async def stage(app, entry):
    try:
        path, owner, kind = entry['path'], entry['owner'], entry['kind']
        meta = None
        if kind == 'video':
            entry['phase'] = 'processing'
            path, meta = await prepare_video(path, entry.get('optimize', True))
        size = path.stat().st_size
        if size > MAX_SIZE:
            raise ValueError('Prepared file exceeds Telegram limit')
        entry.update(phase='sending', send_size=size, progress=0)
        if size <= 50 * 1024 * 1024:
            message = await getattr(app.bot, 'send_' + kind)(
                owner, FSInputFile(path, filename=path.name),
                **({'supports_streaming': True, 'width': meta['width'], 'height': meta['height'], 'duration': max(1, math.ceil(meta['duration']))} if meta else {}))
            mid = message.message_id
        else:
            from telethon import TelegramClient
            from telethon.sessions import MemorySession
            api_id = os.getenv('TELEGRAM_API_ID') or os.getenv('NEBULA_ADMIN_API_ID')
            api_hash = os.getenv('TELEGRAM_API_HASH') or os.getenv('NEBULA_ADMIN_API_HASH')
            if not api_id or not api_hash:
                raise RuntimeError('MTProto API credentials unavailable')
            client = TelegramClient(MemorySession(), int(api_id), api_hash,
                                    receive_updates=False, flood_sleep_threshold=0)
            try:
                await client.start(bot_token=app.bot.token)
                peer = await client.get_input_entity(owner)
                extra = {}
                if meta:
                    from telethon.tl.types import DocumentAttributeVideo
                    extra = dict(attributes=[DocumentAttributeVideo(duration=meta['duration'], w=meta['width'], h=meta['height'], supports_streaming=True)])
                message = await client.send_file(peer, str(path),
                    force_document=kind == 'document', supports_streaming=kind == 'video', **extra,
                    progress_callback=lambda sent, total: entry.update(progress=int(sent), touched=time.monotonic()))
                mid = message.id
            finally:
                await client.disconnect()
        entry['mid'] = mid
        entry['state'] = 'ready'
    except Exception:
        logging.exception('Channel attachment staging failed')
        entry['state'] = 'failed'
    finally:
        entry['busy'] = False
        entry['touched'] = time.monotonic()
        shutil.rmtree(entry['directory'], ignore_errors=True)


async def handle_upload(app, owner, payload, reader=None):
    action = payload.get('action')
    if action == 'upload:start':
        name = payload.get('name')
        size = payload.get('size')
        if not isinstance(name, str) or type(size) is not int or not 0 < size <= MAX_SIZE:
            return failure('Файл має бути непорожнім і не більшим за 2000 МБ.')
        name = Path(name.replace(chr(92), '/')).name
        if len(name) > 120:
            suffix = Path(name).suffix[:20]
            name = name[:120-len(suffix)] + suffix
        if name in ('', '.', '..') or '\x00' in name:
            return failure('Некоректна назва файлу.')
        for token in list(UPLOADS):
            entry = UPLOADS[token]
            if not entry['busy'] and time.monotonic() - entry['touched'] >= TTL:
                cleanup(token)
        active = [e for e in UPLOADS.values() if e['owner'] == owner and e['state'] not in ('ready', 'failed')]
        if len(active) >= 10:
            return failure('Забагато активних завантажень.', 429)
        pending = sum(e['size'] - e['offset'] for e in UPLOADS.values() if e['state'] == 'uploading')
        if shutil.disk_usage(tempfile.gettempdir()).free < pending + size + 128 * 1024 * 1024:
            return failure('На сервері недостатньо місця для цього файлу.', 507)
        directory = Path(tempfile.mkdtemp(prefix='nebulla-post-'))
        path = directory / name
        path.touch()
        token = secrets.token_urlsafe(24)
        UPLOADS[token] = dict(owner=owner, path=path, directory=directory, name=name,
            size=size, kind=file_kind(name, size), offset=0, progress=0,
            optimize=payload.get('optimize_video') is not False, phase='uploading', send_size=size,
            touched=time.monotonic(), busy=False, state='uploading')
        asyncio.get_running_loop().call_later(TTL, cleanup, token)
        return response({'upload': token, 'chunk': CHUNK})
    token = payload.get('upload')
    entry = UPLOADS.get(token) if isinstance(token, str) else None
    if not entry or entry['owner'] != owner:
        return failure('Завантаження не знайдено або термін минув.', 404)
    entry['touched'] = time.monotonic()
    if action == 'upload:status':
        return response({'state': entry['state'], 'offset': entry['offset'], 'progress': entry['progress'], 'phase': entry.get('phase'), 'send_size': entry.get('send_size', entry['size'])})
    if action == 'upload:cancel':
        if entry['busy']:
            return failure('Завантаження зараз обробляється.', 409)
        UPLOADS.pop(token, None)
        shutil.rmtree(entry['directory'], ignore_errors=True)
        return response({'ok': True})
    if action == 'upload:finish':
        if entry['state'] == 'uploading' and not entry['busy'] and entry['offset'] == entry['size']:
            entry['state'] = 'staging'
            entry['busy'] = True
            entry['task'] = asyncio.create_task(stage(app, entry))
            return response({'state': 'staging'})
        if entry['state'] in ('staging', 'ready'):
            return response({'state': entry['state']})
        return failure('Файл не завантажено повністю.', 409)
    if action != 'upload:chunk' or reader is None:
        return failure('Некоректний запит.')
    if entry['state'] != 'uploading' or entry['busy']:
        return failure('Завантаження зайняте.', 409)
    offset = payload.get('offset')
    if type(offset) is not int or offset != entry['offset']:
        return failure('Невірна позиція фрагмента.', 409)
    entry['busy'] = True
    try:
        part = await reader.next()
        if part is None or part.name != 'chunk':
            return failure('Відсутній фрагмент.')
        expected = min(CHUNK, entry['size'] - offset)
        data = bytearray()
        while True:
            block = await part.read_chunk(65536)
            if not block:
                break
            data.extend(block)
            if len(data) > expected:
                return failure('Завеликий фрагмент.')
        if len(data) != expected or await reader.next() is not None:
            return failure('Неповний або некоректний фрагмент.')
        with entry['path'].open('r+b') as out:
            out.seek(offset)
            out.write(data)
        entry['offset'] += len(data)
        return response({'offset': entry['offset']})
    finally:
        entry['busy'] = False


def references(owner, tokens):
    if not isinstance(tokens, list) or not 1 <= len(tokens) <= 10 or any(not isinstance(t, str) for t in tokens) or len(set(tokens)) != len(tokens):
        raise ValueError('Оберіть від 1 до 10 файлів.')
    files = []
    for token in tokens:
        entry = UPLOADS.get(token)
        if not entry or entry['owner'] != owner or entry['state'] != 'ready':
            raise ValueError('Файл ще не готовий або термін завантаження минув.')
        files.append((entry['kind'], entry['name'], {'chat': owner, 'mid': entry['mid']}))
    return files
