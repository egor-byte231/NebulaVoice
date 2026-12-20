import asyncio
import hashlib
import html
import json
import logging
import math
import time
from email.utils import parsedate_to_datetime
import os
import re
import shutil
import signal
import sqlite3
import tempfile
from weakref import WeakValueDictionary
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import FSInputFile, Message

AUDIUS = 'https://api.audius.co/v1'
JAMENDO = 'https://api.jamendo.com/v3.0/tracks/'
OPENVERSE = 'https://api.openverse.org/v1/audio/'
_OPENVERSE_LOCK = asyncio.Lock()
_openverse_retry_at = 0.0
_openverse_failure = ''
SEARCH_SLOTS = asyncio.Semaphore(4)
QUERY_LOCKS = WeakValueDictionary()
BOT_CREDIT = '<a href="https://t.me/Nebulavcbot">via by @Nebulavcbot</a>'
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


class OpenverseBackoff(RuntimeError):
    """Known provider outage: skip repeated requests during its cooldown."""


def openverse_retry_delay(error):
    if isinstance(error,aiohttp.ClientResponseError):
        code=error.status
        default=900 if code in (401,403,429) else 300 if code in (404,410) else 60 if 500<=code<=599 else 0
        if not default:
            return 0
        header=(error.headers or {}).get('Retry-After','')
        if header:
            try:
                delay=float(header)
            except ValueError:
                try: delay=parsedate_to_datetime(header).timestamp()-time.time()
                except (ValueError,TypeError,OverflowError,OSError): delay=0
            if math.isfinite(delay) and delay>0:
                return max(default,delay)
        return default
    if isinstance(error,(aiohttp.ClientConnectionError,asyncio.TimeoutError)):
        return 30
    return 0


async def openverse(session,query):
    global _openverse_retry_at,_openverse_failure
    async with _OPENVERSE_LOCK:
        remaining=_openverse_retry_at-time.monotonic()
        if remaining>0:
            raise OpenverseBackoff(f'Openverse {_openverse_failure}; повтор через {math.ceil(remaining)} с')
        try:
            return await _openverse_search(session,query)
        except (aiohttp.ClientError,asyncio.TimeoutError) as error:
            delay=openverse_retry_delay(error)
            if delay:
                _openverse_retry_at=time.monotonic()+delay
                _openverse_failure=f'HTTP {error.status}' if isinstance(error,aiohttp.ClientResponseError) else type(error).__name__
                logging.warning('Openverse %s; retry paused for %ds',_openverse_failure,math.ceil(delay))
                raise OpenverseBackoff(f'Openverse {_openverse_failure}; повтор через {math.ceil(delay)} с') from None
            raise


async def _openverse_search(session, query):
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
        raise ValueError(f"Jamendo відхилив запит, код API: {data.get('headers', {}).get('code', 'невідомий')}")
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


class YouTubeSignInRequired(RuntimeError):
    pass


def music_tokens(value):
    # Compare Cyrillic and Latin spellings, including common artist aliases.
    aliases = {'мияги': 'miyagi', 'міягі': 'miyagi', 'миягі': 'miyagi', 'бум': 'boom', 'bum': 'boom', 'badaboom': 'badaboom', 'badabum': 'badaboom'}
    mapping = dict(zip('абвгдеёзийклмнопрстуфхцчшщъыьэюяіїєґ',
                       ['a','b','v','g','d','e','e','z','i','y','k','l','m','n','o','p','r','s','t','u','f','kh','ts','ch','sh','shch','','y','','e','yu','ya','i','yi','ye','g']))
    words = [aliases.get(word, ''.join(mapping.get(c,c) for c in word))
             for word in normalize(value).split()]
    return ' '.join(words).replace('bada boom','badaboom').replace('bada bum','badaboom').split()


def music_match_score(song, query):
    from difflib import SequenceMatcher
    q = music_tokens(query)
    title = music_tokens(song.get('title') or '')
    artist = music_tokens(' '.join(a.get('name') or '' for a in song.get('artists') or []))
    if not q or not title:
        return 0
    variants = {'remix','cover','karaoke','instrumental','sped','slowed','live','minus','remiks','kaver','minusovka','bass','boosted'}
    if (set(title) & variants) - set(q):
        return 0

    def similarity(a, b):
        if a == b:
            return 1.0
        if min(len(a), len(b)) < 4:
            return 0.0
        ratio = SequenceMatcher(None, a, b, autojunk=False).ratio()
        return ratio if ratio >= 0.65 else 0.0

    remaining = list(title + artist)
    matches = []
    for word in q:
        if not remaining:
            matches.append(0.0)
            continue
        index = max(range(len(remaining)), key=lambda i: similarity(word, remaining[i]))
        matches.append(similarity(word, remaining.pop(index)))
    title_match = max(similarity(word, candidate) for word in q for candidate in title)
    if title_match < 0.65:
        return 0
    return round(100 * sum(matches) / len(q))


async def find_youtube_song(query):
    fallback = None
    transliterated = ' '.join(music_tokens(query))
    queries = list(dict.fromkeys((query, transliterated, transliterated.replace('badaboom', 'bada boom'), transliterated.replace('badaboom', 'bada bum'))))
    def rank(candidates):
        nonlocal fallback
        ranked = sorted(candidates, key=lambda song: music_match_score(song, query), reverse=True)
        logging.info('Music catalog candidates: %s', [(song.get('title'), music_match_score(song, query)) for song in ranked[:10]])
        if ranked and (fallback is None or music_match_score(ranked[0],query)>music_match_score(fallback,query)):
            fallback=ranked[0]
        return ranked[0] if ranked and music_match_score(ranked[0], query) >= 70 else None

    def search():
        from ytmusicapi import YTMusic
        client = YTMusic()
        for category in ('songs', 'videos'):
            for variant in queries:
                try:
                    songs = client.search(variant, filter=category, limit=20)
                except Exception:
                    logging.warning('YouTube Music %s search failed', category)
                    continue
                valid = [song for song in songs if re.fullmatch(r'[A-Za-z0-9_-]{11}', song.get('videoId') or '')]
                best = rank(valid)
                if best:
                    return best
        return None

    try:
        best = await asyncio.to_thread(search)
        if best:
            return best
    except Exception:
        logging.warning('YouTube Music catalog unavailable; trying YouTube')

    if fallback is not None:
        return fallback
    local = Path(__file__).resolve().parent / '.venv' / 'bin' / 'yt-dlp'
    downloader = str(local) if local.is_file() else 'yt-dlp'
    for variant in queries[:2]:
        process = await asyncio.create_subprocess_exec(
            downloader, '--ignore-config', '--flat-playlist', '--skip-download',
            '--dump-single-json', '--socket-timeout', '10', '--no-warnings',
            '--', 'ytsearch20:' + variant,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=True)
        try:
            output, errors = await asyncio.wait_for(process.communicate(), timeout=35)
        finally:
            if process.returncode is None:
                try: os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError: pass
                await process.wait()
        if process.returncode:
            logging.warning('YouTube fallback search failed: %s', process.returncode)
            continue
        try:
            entries = json.loads(output).get('entries') or []
        except (ValueError, AttributeError):
            continue
        candidates = []
        for entry in entries:
            if not entry or not re.fullmatch(r'[A-Za-z0-9_-]{11}', entry.get('id') or ''):
                continue
            duration = entry.get('duration')
            if duration and not 30 <= duration <= 1800:
                continue
            candidates.append({'videoId': entry['id'], 'title': entry.get('title') or '',
                               'artists': [{'name': entry.get('uploader') or entry.get('channel') or ''}],
                               'source': 'YouTube'})
        best = rank(candidates)
        if best:
            return best
    return fallback


def song_title(title):
    return title[:1].upper() + title[1:]


def youtube_song_labels(song, fallback):
    artists = ', '.join(artist['name'] for artist in (song.get('artists') or []) if artist.get('name'))
    return song_title(song.get('title') or fallback), artists or None


async def update_music_status(status, title, artist):
    try:
        label = f'{artist} — {title}' if artist else title
        await status.edit_text(f'Завантажую аудіо...\n{label[:200]}', parse_mode=None)
    except TelegramAPIError:
        pass


async def save_youtube_cover(song, key):
    path = music_cache_path(key, '.jpg')
    if path.is_file():
        return FSInputFile(path)
    thumbnails = sorted(
        (item for item in (song.get('thumbnails') or [])
         if 0 < (item.get('width') or 0) <= 320 and 0 < (item.get('height') or 0) <= 320),
        key=lambda item: item['width'] * item['height'], reverse=True,
    )
    for item in thumbnails:
        raw_url = item.get('url')
        url = next((url for domain in ('googleusercontent.com', 'ytimg.com', 'ggpht.com')
                    if (url := https_url(raw_url, domain))), '')
        if not url:
            continue
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
                async with session.get(url, allow_redirects=False) as response:
                    if response.status != 200:
                        continue
                    cover = bytearray()
                    async for chunk in response.content.iter_chunked(16384):
                        cover.extend(chunk)
                        if len(cover) >= 200_000:
                            break
            if len(cover) >= 200_000 or not cover.startswith(b'\xff\xd8') or not cover.endswith(b'\xff\xd9'):
                continue
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.incoming-') as temp:
                temp.write(cover)
                temp.flush()
                try:
                    os.link(temp.name, path)
                except FileExistsError:
                    pass
            return FSInputFile(path)
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError):
            continue
    return None


async def send_youtube_mp3(message: Message, query: str, key, status, reply_markup, *, original=False, song=None):
    song = song or await find_youtube_song(query)
    if song is None:
        return False
    title, performer = youtube_song_labels(song, query)
    await update_music_status(status, title, performer)

    track_url = ('https://www.youtube.com/watch?v=' if song.get('source') == 'YouTube' else 'https://music.youtube.com/watch?v=') + song['videoId']
    local_downloader = Path(__file__).resolve().parent / '.venv' / 'bin' / 'yt-dlp'
    downloader = str(local_downloader) if local_downloader.is_file() else 'yt-dlp'
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / ('track.m4a' if original else 'track.mp3')
        cookie_args = []
        cookie_source = os.getenv('YOUTUBE_COOKIES_FILE', '').strip()
        browser_profile = os.getenv('YOUTUBE_FIREFOX_PROFILE', '').strip()
        if browser_profile:
            profile_path = Path(browser_profile).expanduser().resolve()
            if not (profile_path / 'cookies.sqlite').is_file():
                raise FileNotFoundError('Firefox profile cookies.sqlite is missing')
            cookie_args = ['--cookies-from-browser', f'firefox:{profile_path}']
        elif cookie_source:
            cookie_copy = Path(folder) / 'cookies.txt'
            cookie_copy.touch(mode=0o600)
            shutil.copyfile(Path(cookie_source).expanduser(), cookie_copy)
            cookie_args = ['--cookies', str(cookie_copy)]
        process = await asyncio.create_subprocess_exec(
            downloader, *cookie_args, '--ignore-config', '--no-playlist', '--no-progress',
            '--socket-timeout', '15', '--retries', '2', '--max-filesize', '45M',
            '--match-filter', '!is_live & duration <= 1800',
            *(['-f', 'bestaudio[ext=m4a][acodec^=mp4a]'] if original else ['-f', 'bestaudio/best', '-x', '--audio-format', 'mp3', '--audio-quality', '192K']), '--no-simulate',
            '-o', str(path.with_suffix('.%(ext)s')), '--', track_url,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            _, errors = await asyncio.wait_for(process.communicate(), timeout=180)
        finally:
            if process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await process.wait()
        if b'sign in to confirm' in errors.lower():
            raise YouTubeSignInRequired()
        if process.returncode:
            lines = errors.decode(errors='replace').splitlines()
            detail = next((line for line in reversed(lines) if line.startswith('ERROR:')), '')
            detail = re.sub(r'https?://\S+', '[URL]', detail)[:400]
            code = process.returncode
            if code < 0:
                try:
                    signal_name = signal.Signals(-code).name
                except ValueError:
                    signal_name = str(-code)
                reason = f'процес yt-dlp завершено сигналом {signal_name} (код {code})'
                if not detail:
                    detail = 'Процес не залишив повідомлення ERROR. Джерело сигналу невідоме.'
            else:
                reason = f'yt-dlp завершився з кодом {code}'
            raise RuntimeError(f'{reason}: {detail}' if detail else reason)
        if not path.is_file() or not 0 < path.stat().st_size <= 49 * 1024 * 1024:
            return False
        thumbnail = await save_youtube_cover(song, key)
        if original:
            target = music_cache_path(key, '.web.m4a')
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.incoming-') as temp:
                with path.open('rb') as audio:
                    shutil.copyfileobj(audio, temp)
                temp.flush()
                publish_music_file(temp.name, target)
            return await message.reply_audio(FSInputFile(path), title=title[:64], performer=performer[:64] if performer else None)
        sent = await message.reply_audio(
            FSInputFile(path, filename='track.mp3'), title=title[:64],
            performer=performer[:64] if performer else None, thumbnail=thumbnail,
            caption=BOT_CREDIT, parse_mode='HTML', reply_markup=reply_markup,
        )
        await save_music_file(message, key, sent, source=path)
        return sent


def music_cache_folder(bot_id):
    root = Path(os.getenv('MUSIC_CACHE_DIR') or Path.home() / '.local/state/nebulavoice/music')
    return root.expanduser() / str(bot_id)


def music_cache_path(key, extension):
    return music_cache_folder(key[0]) / (key[1] + extension)


MUSIC_CACHE_ALERTS_GB = (1, 5, 10, 15, 20)
BYTES_PER_GB = 1_000_000_000


def music_cache_size(bot_id):
    folder = music_cache_folder(bot_id)
    seen = set()
    total = 0
    for directory in (folder, folder / '.objects'):
        try:
            entries = os.scandir(directory)
        except FileNotFoundError:
            continue
        with entries:
            for entry in entries:
                if not entry.name.endswith(('.mp3', '.m4a')):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                identity = (info.st_dev, info.st_ino)
                if identity not in seen:
                    seen.add(identity)
                    total += info.st_size
    return total


async def send_music_cache_alerts(db, bot, owner_id, size_bytes):
    if size_bytes < MUSIC_CACHE_ALERTS_GB[0] * BYTES_PER_GB:
        return
    db.execute('''CREATE TABLE IF NOT EXISTS music_cache_alerts (
        bot_id INTEGER NOT NULL, threshold_gb INTEGER NOT NULL,
        PRIMARY KEY (bot_id, threshold_gb)
    )''')
    sent = {row[0] for row in db.execute(
        'SELECT threshold_gb FROM music_cache_alerts WHERE bot_id = ?', (bot.id,),
    )}
    for threshold in MUSIC_CACHE_ALERTS_GB:
        if size_bytes < threshold * BYTES_PER_GB:
            break
        if threshold in sent:
            continue
        await bot.send_message(
            owner_id,
            f'💾 Кеш музики на VPS досяг {threshold} ГБ.\n'
            f'Поточний розмір — {size_bytes / BYTES_PER_GB:.2f} ГБ.',
        )
        with db:
            db.execute('INSERT OR IGNORE INTO music_cache_alerts VALUES (?, ?)', (bot.id, threshold))


async def music_cache_alert_monitor(db, bot, owner_id):
    while True:
        try:
            size_bytes = await asyncio.to_thread(music_cache_size, bot.id)
            await send_music_cache_alerts(db, bot, owner_id, size_bytes)
        except (OSError, sqlite3.Error, TelegramAPIError, asyncio.TimeoutError) as error:
            logging.warning('Could not check music cache alerts (%s)', type(error).__name__)
        await asyncio.sleep(60)


def publish_music_file(temporary_path, query_path):
    digest = hashlib.sha256()
    with open(temporary_path, 'rb') as audio:
        for chunk in iter(lambda: audio.read(1024 * 1024), b''):
            digest.update(chunk)

    objects = query_path.parent / '.objects'
    objects.mkdir(mode=0o700, exist_ok=True)
    canonical = objects / (digest.hexdigest() + query_path.suffix)
    try:
        os.link(temporary_path, canonical)
    except FileExistsError:
        pass
    try:
        os.link(canonical, query_path)
    except FileExistsError:
        pass


async def save_music_file(message, key, sent, source=None):
    if key is None or sent.audio is None:
        return
    extension = '.m4a' if sent.audio.mime_type in ('audio/mp4', 'audio/x-m4a') else '.mp3'
    if source is not None:
        extension = '.mp3'
    path = music_cache_path(key, extension)
    if any(music_cache_path(key, ext).is_file() for ext in ('.mp3', '.m4a')):
        return
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.incoming-') as temp:
            if source is None:
                await message.bot.download(sent.audio, destination=temp, seek=False)
            else:
                with source.open('rb') as audio:
                    shutil.copyfileobj(audio, temp)
            temp.flush()
            if temp.tell():
                publish_music_file(temp.name, path)
    except (OSError, TelegramAPIError, aiohttp.ClientError, asyncio.TimeoutError) as error:
        logging.warning('Could not save local music file (%s)', type(error).__name__)


def read_music_metadata(db, key):
    try:
        metadata = json.loads(music_cache_path(key, '.json').read_text(encoding='utf-8'))
        if isinstance(metadata, dict):
            return metadata
        if isinstance(metadata, list) and len(metadata) == 3:
            _, caption, provider = metadata
            return {'caption': caption, 'provider': provider}
    except (OSError, ValueError):
        pass
    if db is not None:
        try:
            row = db.execute(
                'SELECT caption, provider FROM music_file_cache WHERE bot_id = ? AND query_key = ?', key,
            ).fetchone()
            if row:
                return {'caption': row[0], 'provider': row[1]}
        except sqlite3.Error:
            pass
    return None


def write_music_metadata(key, sent, caption, provider):
    if sent.audio is None or not any(
        music_cache_path(key, extension).is_file() for extension in ('.mp3', '.m4a', '.web.m4a')
    ):
        return
    folder = music_cache_folder(key[0])
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=folder, delete=False) as temp:
            metadata_temp = Path(temp.name)
            try:
                json.dump({'caption': caption, 'provider': provider, 'title': sent.audio.title,
                           'performer': sent.audio.performer}, temp, ensure_ascii=False)
                temp.flush()
                metadata_temp.replace(music_cache_path(key, '.json'))
            finally:
                metadata_temp.unlink(missing_ok=True)
    except OSError as error:
        logging.warning('Could not persist music cache metadata (%s)', type(error).__name__)


MUSIC_UNAVAILABLE = 'Функція тимчасово недоступна.'


def music_error_detail(error):
    parts = []
    current = error
    while current is not None and len(parts) < 3:
        kind = type(current).__name__
        if isinstance(current, aiohttp.ClientResponseError):
            detail = f'HTTP {current.status} {current.message}'.strip()
        elif isinstance(current, YouTubeSignInRequired):
            detail = 'YouTube Music заблокував завантаження: потрібен вхід в акаунт'
        elif isinstance(current, asyncio.TimeoutError):
            detail = 'Перевищено час очікування'
        elif isinstance(current, TelegramAPIError):
            detail = current.message
        elif isinstance(current, OSError) and current.strerror:
            detail = f'код {current.errno}: {current.strerror}'
        else:
            detail = str(current)
        detail = re.sub(r'https?://[^\s<>"\x27]+', '[URL приховано]', detail)
        detail = re.sub(
            r'(?i)\b(authorization|bearer|cookie|token|client_id|api[-_ ]?key|password|secret)'
            r'(\s*[:=]\s*|\s+bearer\s+|\s+)([^\s,;]+)',
            r'\1=[приховано]', detail,
        )
        detail = ' '.join(detail.split())[:500]
        parts.append(f'{kind}: {detail}' if detail else kind)
        current = current.__cause__
    return ' → '.join(parts)


async def report_music_error(message, owner_id, details):
    if owner_id is None:
        return
    chat = message.chat
    if chat.type != 'private' and chat.username:
        source = f'https://t.me/{chat.username}/{message.message_id}'
    elif chat.type == 'supergroup' and str(chat.id).startswith('-100'):
        source = f'https://t.me/c/{str(chat.id)[4:]}/{message.message_id}'
    else:
        source = f'Чат {chat.id}, повідомлення {message.message_id}'
    body = '⚠️ Помилка команди «найти»\n' + '\n'.join(details)[:3500] + '\n\nЗапит: ' + source
    try:
        await message.bot.send_message(owner_id, body[:4000], parse_mode=None)
    except (TelegramAPIError, asyncio.TimeoutError) as error:
        logging.warning('Could not notify owner about music error (%s)', type(error).__name__)


def music_identity_schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS music_track_identity (bot_id INTEGER, track_id TEXT, file_id TEXT, caption TEXT, provider TEXT, title TEXT, performer TEXT, PRIMARY KEY(bot_id,track_id))')
    db.execute('CREATE TABLE IF NOT EXISTS music_track_alias (bot_id INTEGER, alias TEXT, track_id TEXT, PRIMARY KEY(bot_id,alias))')
    db.commit()

def identity_alias(query):
    return ' '.join(music_tokens(query))

def phonetic_identity(query):
    # Conservative whole-word pronunciation aliases, not substring matching.
    words=music_tokens(query)
    sounds={'ay':'i','ai':'i','aj':'i','lav':'love','lov':'love','l av':'love',
            'yu':'you','y u':'you','tu':'to','nayt':'night','nait':'night',
            'layt':'light','lait':'light','may':'my','mai':'my','beybi':'baby',
            'beibi':'baby','bebi':'baby','uorld':'world','vorld':'world'}
    return ' '.join(sounds.get(word,word) for word in words)

def identity_key(bot_id, track_id):
    return (bot_id, hashlib.sha256(('music-id-v1:'+track_id).encode()).hexdigest())

def link_music_cache(source, target):
    for ext in ('.mp3','.m4a','.jpg','.json','.web.m4a'):
        src,dst=music_cache_path(source,ext),music_cache_path(target,ext)
        if src.is_file() and not dst.exists():
            try:
                os.link(src,dst)
            except FileExistsError:
                pass

def remember_music(db, key, query, track_id, sent, caption, provider):
    if db is None or not sent.audio:
        return
    canonical=identity_key(key[0],track_id)
    link_music_cache(key,canonical)
    with db:
        db.execute('INSERT OR REPLACE INTO music_track_identity VALUES (?,?,?,?,?,?,?)',
                   (key[0],track_id,sent.audio.file_id,caption,provider,sent.audio.title,sent.audio.performer))
        title=sent.audio.title or ''
        performer=sent.audio.performer or ''
        short_title=re.sub(r'\s*[\[(](?:feat\.?|ft\.?|featuring)\s+[^\])]+[\])]', '', title, flags=re.I).strip()
        for alias in (query,title,short_title,performer+' '+title,title+' '+performer,performer+' '+short_title,short_title+' '+performer):
            if identity_alias(alias):
                db.execute('INSERT OR IGNORE INTO music_track_alias VALUES (?,?,?)',(key[0],identity_alias(alias),track_id))

async def send_identity(message, db, key, query, track_id, reply_markup):
    row=db.execute('SELECT file_id,caption,provider,title,performer FROM music_track_identity WHERE bot_id=? AND track_id=?',(key[0],track_id)).fetchone()
    if not row:
        return None
    canonical=identity_key(key[0],track_id)
    link_music_cache(canonical,key)
    link_music_cache(key,canonical)
    path=next((music_cache_path(canonical,e) for e in ('.mp3','.m4a') if music_cache_path(canonical,e).is_file()),None)
    if path is None:
        if not row[0]: return None
        # Keep the VPS copy as a required part of the cache.
        try:
            sent=await message.reply_audio(row[0],caption=row[1],parse_mode='HTML',reply_markup=reply_markup)
            await save_music_file(message,canonical,sent)
            write_music_metadata(canonical,sent,row[1],row[2])
            link_music_cache(canonical,key)
        except TelegramBadRequest:
            return None
    else:
        try:
            if not row[0]:
                cover=music_cache_path(canonical,'.jpg')
                sent=await message.reply_audio(FSInputFile(path,filename='track'+path.suffix),title=row[3],performer=row[4],thumbnail=FSInputFile(cover) if cover.is_file() else None,caption=row[1],parse_mode='HTML',reply_markup=reply_markup)
            else:
                sent=await message.reply_audio(row[0],caption=row[1],parse_mode='HTML',reply_markup=reply_markup)
        except TelegramBadRequest:
            cover=music_cache_path(canonical,'.jpg')
            sent=await message.reply_audio(FSInputFile(path,filename='track'+path.suffix),title=row[3],performer=row[4],thumbnail=FSInputFile(cover) if cover.is_file() else None,caption=row[1],parse_mode='HTML',reply_markup=reply_markup)
    remember_music(db,key,query,track_id,sent,row[1],row[2])
    logging.info('Music identity cache hit id=%s message=%s',track_id,message.message_id)
    return 'sent',row[2]


ARCHIVE_INDEXED = set()

def archive_match(db, bot_id, query, relaxed=False):
    from difflib import SequenceMatcher
    q=music_tokens(query)
    if not q: return None
    variants={'remix','cover','karaoke','instrumental','sped','slowed','live','minus','remiks','kaver','minusovka','bass','boosted'}
    def score(title, performer):
        short=re.sub(r'\s*[\[(](?:feat\.?|ft\.?|featuring)\s+[^\])]+[\])]', '', title or '', flags=re.I)
        t=music_tokens(short)
        a=music_tokens(performer or '')
        if not t or (set(music_tokens(title or ''))&variants)!=(set(q)&variants): return 0
        forms=[t,a+t]
        if any(sorted(q)==sorted(f) for f in forms): return 100
        def sim(x,y):
            if x==y: return 1.0
            if min(len(x),len(y))<5: return 0.0
            return SequenceMatcher(None,x,y,autojunk=False).ratio()
        # Require every title word, allowing a subset of credited artists.
        remaining=list(q)
        scores=[]
        for word in t:
            if not remaining: return 0
            i=max(range(len(remaining)),key=lambda i:sim(word,remaining[i]))
            n=sim(word,remaining.pop(i))
            if n<0.70: return 0
            scores.append(n)
        if remaining:
            for word in remaining:
                n=max((sim(word,v) for v in a),default=0)
                if n<0.85: return 0
                scores.append(n)
        elif len(t)==1 and scores[0]<1: return 0
        if remaining and all(word in a for word in remaining) and min(scores)>=0.70:
            return max(90,round(100*sum(scores)/len(scores)))
        return round(100*sum(scores)/len(scores))
    ranked=[]
    for ident,title,performer in db.execute('SELECT track_id,title,performer FROM music_track_identity WHERE bot_id=?',(bot_id,)):
        n=score(title,performer)
        if relaxed:
            words=music_tokens((title or '')+' '+(performer or ''))
            if words:
                n=max(n,round(100*sum(max(SequenceMatcher(None,w,v,autojunk=False).ratio() for v in words) for w in q)/len(q)))
        if n>=(1 if relaxed else 80): ranked.append((n,ident))
    ranked.sort(reverse=True)
    if ranked: return ranked[0][1]
    return None

def index_archive(db, bot_id):
    if bot_id in ARCHIVE_INDEXED: return
    folder=music_cache_folder(bot_id)
    known=set()
    for (ident,) in db.execute('SELECT track_id FROM music_track_identity WHERE bot_id=?',(bot_id,)):
        known.add(identity_key(bot_id,ident)[1])
    for meta in folder.glob('*.json'):
        key=(bot_id,meta.stem)
        if key[1] in known: continue
        if not any(music_cache_path(key,e).is_file() for e in ('.mp3','.m4a')): continue
        data=read_music_metadata(db,key)
        if not data or not data.get('title'): continue
        title=data['title']; performer=data.get('performer') or ''
        # Avoid creating a second identity for a known title/performer.
        existing=db.execute('SELECT track_id FROM music_track_identity WHERE bot_id=? AND title=? AND performer=?',(bot_id,title,performer)).fetchall()
        if existing: continue
        ident='archive:'+key[1]
        link_music_cache(key,identity_key(bot_id,ident))
        with db:
            db.execute('INSERT OR IGNORE INTO music_track_identity VALUES (?,?,?,?,?,?,?)',(bot_id,ident,'',data.get('caption') or BOT_CREDIT,data.get('provider') or 'Archive',title,performer))
    ARCHIVE_INDEXED.add(bot_id)
    logging.info('Music archive indexed bot=%s',bot_id)

async def search_music(message: Message, query: str, db=None, owner_id=None, reply_markup=None, queue_status=None):
    if reply_markup is None and isinstance(message, Message):
        from music_playlists import add_to_playlist_keyboard
        reply_markup = add_to_playlist_keyboard()
    query = query.strip()
    if not query or len(query) > 160:
        await message.reply('Напиши «найти назва пісні» або «найти виконавець назва». До 160 символів.')
        return 'invalid', ''
    normalized_query = ' '.join(query.casefold().split())
    key = (message.bot.id, hashlib.sha256(('music-match-v4:' + normalized_query).encode()).hexdigest())
    if db is not None:
        music_identity_schema(db)
        index_archive(db,key[0])
        alias=db.execute('SELECT track_id FROM music_track_alias WHERE bot_id=? AND alias=?',(key[0],identity_alias(query))).fetchone()
        if not alias:
            matches=[]
            for ident,title in db.execute('SELECT track_id,title FROM music_track_identity WHERE bot_id=?',(key[0],)):
                title=title or ''
                short=re.sub(r'\s*[\[(](?:feat\.?|ft\.?|featuring)\s+[^\])]+[\])]', '', title, flags=re.I).strip()
                if identity_alias(query) in (identity_alias(title),identity_alias(short)):
                    matches.append(ident)
            if len(matches)==1:
                alias=(matches[0],)
        if not alias and re.search(r'[а-яіїєґё]',query,re.I):
            phonetic=phonetic_identity(query)
            if phonetic!=identity_alias(query):
                matches=set()
                for ident,title,performer in db.execute('SELECT track_id,title,performer FROM music_track_identity WHERE bot_id=?',(key[0],)):
                    title=title or ''
                    performer=performer or ''
                    short=re.sub(r'\s*[\[(](?:feat\.?|ft\.?|featuring)\s+[^\])]+[\])]', '', title, flags=re.I).strip()
                    if phonetic in {phonetic_identity(v) for v in (title,short,performer+' '+title,performer+' '+short)}:
                        matches.add(ident)
                if len(matches)==1:
                    alias=(next(iter(matches)),)
        if not alias:
            match=archive_match(db,key[0],query)
            if match: alias=(match,)
        if alias:
            async with QUERY_LOCKS.setdefault(identity_key(key[0],alias[0]),asyncio.Lock()):
                result=await send_identity(message,db,key,query,alias[0],reply_markup)
                if result:
                    return result
    lock = QUERY_LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        cache_reason = 'audio file missing'
        for extension in ('.mp3', '.m4a'):
            path = music_cache_path(key, extension)
            if not path.is_file():
                continue
            metadata = read_music_metadata(db, key)
            if metadata is None:
                metadata = {'caption': BOT_CREDIT, 'provider': 'Archive', 'title': query}
            logging.info('Music cache hit (local audio) key=%s message=%s', key[1][:12], message.message_id)
            cover = music_cache_path(key, '.jpg')
            title, performer = metadata.get('title'), metadata.get('performer')
            thumbnail = FSInputFile(cover) if cover.is_file() else None
            if metadata['provider'] == 'YouTube Music' and (not title or not performer):
                try:
                    song = await find_youtube_song(query)
                    if song:
                        title, performer = youtube_song_labels(song, title or query)
                        if thumbnail is None:
                            thumbnail = await save_youtube_cover(song, key)
                except RuntimeError as error:
                    logging.info('Could not restore cached track metadata (%s)', type(error).__name__)
            sent = await message.reply_audio(
                FSInputFile(path, filename='track' + extension),
                title=song_title(title or query)[:64],
                performer=performer[:64] if performer else None, thumbnail=thumbnail,
                caption=metadata['caption'], parse_mode='HTML', reply_markup=reply_markup,
            )
            if title != metadata.get('title') or performer != metadata.get('performer'):
                write_music_metadata(key, sent, metadata['caption'], metadata['provider'])
            if db is not None:
                # Legacy files retain their local bytes and gain a stable content identity.
                track_id='legacy:'+await asyncio.to_thread(lambda: hashlib.sha256(path.read_bytes()).hexdigest())
                remember_music(db,key,query,track_id,sent,metadata['caption'],metadata['provider'])
            return 'sent', metadata['provider']
        if db is not None:
            alias=db.execute('SELECT track_id FROM music_track_alias WHERE bot_id=? AND alias=?',(key[0],identity_alias(query))).fetchone()
            if alias:
                async with QUERY_LOCKS.setdefault(identity_key(key[0],alias[0]),asyncio.Lock()):
                    result=await send_identity(message,db,key,query,alias[0],reply_markup)
                    if result: return result
        logging.info('Music cache miss key=%s message=%s: %s', key[1][:12], message.message_id, cache_reason)
        return await download_music(message, query, key, owner_id, reply_markup, queue_status, db=db)


async def download_music(message: Message, query: str, key, owner_id, reply_markup, queue_status=None, db=None):
    if SEARCH_SLOTS.locked():
        await message.reply(MUSIC_UNAVAILABLE)
        return 'busy', ''

    async with SEARCH_SLOTS:
        status = queue_status or await message.reply('Завантажую...')
        try:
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
                    if not isinstance(result,OpenverseBackoff):
                        reason=f'HTTP {result.status}' if isinstance(result,aiohttp.ClientResponseError) else type(result).__name__
                        logging.warning('Music search failed for %s (%s)',provider,reason)
                    failed.append(f'{provider} · пошук у каталозі: {music_error_detail(result)}')
                else:
                    tracks.extend((provider, track) for track in result if track.page and track.title)

            normalized_query = normalize(query)
            matches = [(provider, track) for provider, track in tracks if exact_match(track, normalized_query)]
            upload_failed = False
            for provider, track in matches:
                if not (track.audio and track.license and track.artist):
                    continue
                try:
                    await update_music_status(status, track.title, track.artist)
                    caption = html.escape(
                        f'{track.artist[:180]} — {track.title[:180]}\n{track.license}\n{track.page[:400]}'
                    ) + '\n' + BOT_CREDIT
                    sent = await message.reply_audio(
                        track.audio, title=song_title(track.title)[:64], performer=track.artist[:64],
                        caption=caption,
                        parse_mode='HTML', reply_markup=reply_markup,
                    )
                    await save_music_file(message, key, sent)
                    write_music_metadata(key, sent, caption, provider)
                    if db is not None:
                        remember_music(db,key,query,provider+':'+track.page,sent,caption,provider)
                    return 'sent', provider
                except TelegramBadRequest as error:
                    upload_failed = True
                    failed.append(f'{provider} · надсилання аудіо в Telegram: {music_error_detail(error)}')

            try:
                song=await find_youtube_song(query)
                if song:
                    track_id='youtube:'+song['videoId']
                    async with QUERY_LOCKS.setdefault(identity_key(key[0],track_id),asyncio.Lock()):
                        if db is not None:
                            result=await send_identity(message,db,key,query,track_id,reply_markup)
                            if result:
                                return result
                        sent=await send_youtube_mp3(message,query,key,status,reply_markup,song=song)
                        if sent:
                            write_music_metadata(key,sent,BOT_CREDIT,'YouTube Music')
                            if db is not None:
                                remember_music(db,key,query,track_id,sent,BOT_CREDIT,'YouTube Music')
                            return 'sent','YouTube Music'
            except TelegramBadRequest as error:
                upload_failed = True
                failed.append(f'YouTube Music · надсилання аудіо в Telegram: {music_error_detail(error)}')
            except YouTubeSignInRequired as error:
                await report_music_error(message, owner_id, failed + [f'YouTube Music · авторизація: {music_error_detail(error)}'])
                await message.reply(MUSIC_UNAVAILABLE)
                return 'sign_in', 'YouTube Music'
            except (OSError, RuntimeError, asyncio.TimeoutError) as error:
                if queue_status is not None and 'SIGTERM' in str(error):
                    raise asyncio.CancelledError() from error
                logging.warning('YouTube music search failed (%s)', type(error).__name__)
                failed.append(f'YouTube Music: {music_error_detail(error)}')

            if db is not None:
                match=archive_match(db,key[0],query,relaxed=True)
                if match:
                    async with QUERY_LOCKS.setdefault(identity_key(key[0],match),asyncio.Lock()):
                        result=await send_identity(message,db,key,'',match,reply_markup)
                        if result: return result
            if upload_failed:
                await report_music_error(message, owner_id, failed)
                await message.reply(MUSIC_UNAVAILABLE)
                return 'upload_error', ''
            if failed:
                await report_music_error(message, owner_id, failed)
                await message.reply(MUSIC_UNAVAILABLE)
                return 'provider_error', ''
            await message.reply('Повного аудіофайлу для цього запиту не знайдено.')
            return 'not_found', ''
        finally:
            if queue_status is None:
                try:
                    await status.delete()
                except TelegramAPIError:
                    logging.warning('Could not delete music search status')
