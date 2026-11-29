import asyncio
import logging
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import aiohttp
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

AUDIUS = 'https://api.audius.co/v1'
JAMENDO = 'https://api.jamendo.com/v3.0/tracks/'
OPENVERSE = 'https://api.openverse.org/v1/audio/'
SEARCH_SLOTS = asyncio.Semaphore(4)
LICENSES = {
    'cc0': 'https://creativecommons.org/publicdomain/zero/1.0/',
    'pdm': 'https://creativecommons.org/publicdomain/mark/1.0/',
    'by': 'https://creativecommons.org/licenses/by/4.0/',
    'by-sa': 'https://creativecommons.org/licenses/by-sa/4.0/',
    'by-nd': 'https://creativecommons.org/licenses/by-nd/4.0/',
}


@dataclass(frozen=True)
class Track:
    title: str
    artist: str
    page: str
    license: str = ''
    audio: str = ''


def https_url(value, domain=None):
    if not isinstance(value, str) or not value.startswith('https://'):
        return ''
    try:
        parts = urlsplit(value)
        host = parts.hostname or ''
        if not host or parts.username or parts.password or parts.port not in (None, 443):
            return ''
        if domain and host != domain and not host.endswith('.' + domain):
            return ''
        if any(character.isspace() for character in value):
            return ''
    except ValueError:
        return ''
    return value


def reuse_license(value):
    if not isinstance(value, str):
        return ''
    key = value.strip().lower().replace('_', '-').replace(' ', '-')
    key = key.removeprefix('cc-')
    if key in LICENSES:
        return LICENSES[key]
    match = re.fullmatch(
        r'https?://(?:www\.)?creativecommons\.org/((?:licenses/(?:by|by-sa|by-nd)/[1-4]\.0|publicdomain/(?:zero|mark)/1\.0))/?',
        key,
    )
    return 'https://creativecommons.org/' + match[1] + '/' if match else ''


async def get_json(session, url, params, headers=None):
    async with session.get(url, params=params, headers=headers, allow_redirects=False) as response:
        response.raise_for_status()
        return await response.json()


async def openverse(session, query):
    token = os.getenv('OPENVERSE_ACCESS_TOKEN', '').strip()
    headers = {'Authorization': 'Bearer ' + token} if token else None
    data = await get_json(session, OPENVERSE, {'q': query, 'category': 'music', 'page_size': 8}, headers)
    tracks = []
    for row in data.get('results', []):
        source = row.get('source')
        page = https_url(row.get('foreign_landing_url'), {
            'jamendo': 'jamendo.com', 'wikimedia': 'wikimedia.org',
        }.get(source, 'openverse.org'))
        license_url = reuse_license(row.get('license_url'))
        # Jamendo files use the direct integration to check the current download flag.
        audio = https_url(row.get('url'), 'wikimedia.org') if source == 'wikimedia' else ''
        tracks.append(Track(row.get('title') or '', row.get('creator') or '', page, license_url, audio))
    return tracks


async def jamendo(session, query, client_id):
    data = await get_json(session, JAMENDO, {
        'client_id': client_id, 'search': query, 'limit': 8, 'format': 'json',
        'track_type': 'all', 'audiodlformat': 'mp32',
    })
    if data.get('headers', {}).get('status') != 'success':
        raise ValueError('Jamendo rejected the request')
    return [
        Track(row.get('name') or '', row.get('artist_name') or '',
              https_url(row.get('shareurl'), 'jamendo.com'),
              reuse_license(row.get('license_ccurl')),
              https_url(row.get('audiodownload'), 'jamendo.com')
              if row.get('audiodownload_allowed') is True else '')
        for row in data.get('results', [])
    ]


async def audius(session, query):
    key = os.getenv('AUDIUS_API_KEY', '').strip()
    headers = {'x-api-key': key} if key else None
    data = await get_json(session, AUDIUS + '/tracks/search', {'query': query, 'limit': 8}, headers)
    tracks = []
    for row in (data.get('data') or [])[:8]:
        permalink = row.get('permalink') or ''
        page = https_url('https://audius.co' + permalink, 'audius.co') if permalink.startswith('/') else ''
        download = row.get('download')
        audio = ''
        if isinstance(download, dict) and row.get('is_download_gated') is not True:
            audio = https_url(download.get('url'))
        license_url = reuse_license(row.get('license'))
        tracks.append(Track(row.get('title') or '', (row.get('user') or {}).get('name') or '',
                            page, license_url, audio))
    return tracks


def normalize(value):
    return ' '.join(re.findall(r'[^\W_]+', value.casefold()))


def exact_match(track, query):
    title, artist = normalize(track.title), normalize(track.artist)
    return bool(title and query in {title, f'{title} {artist}'.strip(), f'{artist} {title}'.strip()})


async def search_music(message: Message, query: str):
    query = query.strip()
    if not query or len(query) > 160:
        return await message.reply('Напиши «найти назва пісні» або «найти виконавець назва». До 160 символів.')
    if SEARCH_SLOTS.locked():
        return await message.reply('Зараз багато пошуків. Спробуй за кілька секунд.')

    async with SEARCH_SLOTS:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
            searches = {'Audius': audius(session, query), 'Openverse': openverse(session, query)}
            client_id = os.getenv('JAMENDO_CLIENT_ID', '').strip()
            if client_id:
                searches['Jamendo'] = jamendo(session, query, client_id)
            results = await asyncio.gather(*searches.values(), return_exceptions=True)

        tracks = []
        failed = []
        for provider, result in zip(searches, results):
            if isinstance(result, Exception):
                logging.warning('Music search failed for %s (%s)', provider, type(result).__name__)
                failed.append(provider)
            else:
                tracks.extend(track for track in result if track.page and track.title)

        normalized_query = normalize(query)
        matches = [track for track in tracks if exact_match(track, normalized_query)]
        for track in matches:
            if not (track.audio and track.license and track.artist):
                continue
            try:
                return await message.reply_audio(
                    track.audio, title=track.title[:64], performer=track.artist[:64],
                    caption=f'{track.artist[:180]} — {track.title[:180]}\n{track.license}\n{track.page[:400]}',
                    parse_mode=None,
                )
            except TelegramBadRequest:
                continue

        if not tracks:
            if failed:
                return await message.reply('Збігів немає. Частина каталогів зараз недоступна: ' + ', '.join(failed) + '.')
            return await message.reply('Пісню не знайдено. Спробуй додати виконавця.')
        buttons = []
        seen = set()
        for track in matches + tracks:
            if track.page in seen:
                continue
            seen.add(track.page)
            label = f'{track.artist} — {track.title}' if track.artist else track.title
            buttons.append([InlineKeyboardButton(text=label[:64], url=track.page)])
            if len(buttons) == 5:
                break
        return await message.reply(
            'Знайшов ці треки. Повний аудіофайл поки недоступний для надсилання.',
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
