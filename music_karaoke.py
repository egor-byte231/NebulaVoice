"""Owner-only karaoke that edits one Telegram message."""
import asyncio
import logging
import math
import re
import time
from dataclasses import dataclass, field

import aiohttp
from aiogram import F
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

EDIT_INTERVAL = 0.7
MAX_DURATION = 900
MAX_TEXT = 2500
PENDING_SECONDS = 600


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


@dataclass
class Session:
    cues: tuple[Cue, ...]
    expires: float
    stopped: asyncio.Event = field(default_factory=asyncio.Event)
    running: bool = False


def parse_cues(value):
    cues = []
    for row in value.splitlines():
        if not row.strip():
            continue
        interval, separator, text = row.partition('|')
        start_text, dash, end_text = interval.partition('-')
        if not separator or not dash or not text.strip():
            raise ValueError('Формат рядка: 0-4 | текст фрагмента.')
        try:
            start, end = float(start_text), float(end_text)
        except ValueError:
            raise ValueError('Час має бути в секундах, наприклад 2.5-6.') from None
        previous_end = cues[-1].end if cues else 0
        if not (math.isfinite(start) and math.isfinite(end) and previous_end <= start < end <= MAX_DURATION):
            raise ValueError('Фрагменти мають іти за часом, без перекриття, від 0 до 900 секунд.')
        cues.append(Cue(start, end, text.strip()))
    if not cues or sum(len(cue.text) for cue in cues) + len(cues) > MAX_TEXT:
        raise ValueError('Додай від 1 до 2500 символів тексту з часовими позначками.')
    return tuple(cues)


LRC_TIMESTAMP = re.compile(r'\[(\d{1,3}):([0-5]\d(?:\.\d{1,3})?)\]')


def parse_lrc(value, duration):
    timestamps = {}
    for line in value.splitlines():
        matches = list(LRC_TIMESTAMP.finditer(line))
        if not matches:
            continue
        text = line[matches[-1].end():].strip()
        for match in matches:
            start = int(match[1]) * 60 + float(match[2])
            if 0 <= start < duration:
                timestamps[start] = text
    points = sorted(timestamps)
    return tuple(
        Cue(start, points[index + 1] if index + 1 < len(points) else duration, timestamps[start])
        for index, start in enumerate(points) if timestamps[start]
    )


async def find_synced_lyrics(audio):
    duration = audio.duration.total_seconds() if hasattr(audio.duration, 'total_seconds') else audio.duration
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        async with session.get(
            'https://lrclib.net/api/get-cached',
            params={'track_name': audio.title, 'artist_name': audio.performer, 'duration': round(duration)},
            headers={'User-Agent': 'NebulaVoice karaoke (https://github.com/egor-byte231/NebulaVoice)'},
            allow_redirects=False,
        ) as response:
            if response.status != 404:
                response.raise_for_status()
                result = await response.json()
                if result.get('syncedLyrics'):
                    return parse_lrc(result['syncedLyrics'], duration)
        async with session.get(
            'https://lrclib.net/api/search',
            params={'track_name': audio.title, 'artist_name': audio.performer},
            headers={'User-Agent': 'NebulaVoice karaoke (https://github.com/egor-byte231/NebulaVoice)'},
            allow_redirects=False,
        ) as response:
            response.raise_for_status()
            results = await response.json()
    identity = lambda text: ' '.join((text or '').casefold().split())
    for result in results:
        match_duration = result.get('duration')
        if (identity(result.get('trackName')) == identity(audio.title)
                and identity(result.get('artistName')) == identity(audio.performer)
                and isinstance(match_duration, (int, float)) and abs(match_duration - duration) <= 3
                and result.get('syncedLyrics')):
            return parse_lrc(result['syncedLyrics'], duration)
    return ()


def render_cues(cues, elapsed):
    lines = []
    for cue in cues:
        if elapsed < cue.start:
            break
        if elapsed >= cue.end:
            lines.append(cue.text)
            continue
        progress = (elapsed - cue.start) / (cue.end - cue.start)
        lines.append(cue.text[:max(1, int(len(cue.text) * progress))])
        break
    return '\n'.join(lines)[-1800:]


def keyboard(text, action):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=text, callback_data=f'karaoke:{action}'),
    ]])


def install_karaoke(dp, owner_id):
    sessions = {}
    active = set()

    @dp.message(Command('karaoke'), F.from_user.id == owner_id,
                F.chat.type.in_({'private', 'group', 'supergroup'}))
    async def karaoke_command(message):
        source = message.reply_to_message
        parts = (message.text or '').split(maxsplit=1)
        if not source or not (source.audio or source.voice):
            return await message.reply('Надішли /karaoke у відповідь на аудіофайл із піснею.', parse_mode=None)
        if len(parts) == 2:
            try:
                cues = parse_cues(parts[1])
            except ValueError as error:
                return await message.reply(str(error), parse_mode=None)
        else:
            audio = source.audio
            if not audio or not audio.title or not audio.performer:
                return await message.reply(
                    'Для автоматичного пошуку потрібні назва й виконавець в аудіо. Спробуй файл від «найти».',
                    parse_mode=None,
                )
            duration = audio.duration.total_seconds() if hasattr(audio.duration, 'total_seconds') else audio.duration
            if not 0 < duration <= MAX_DURATION:
                return await message.reply('Караоке підтримує аудіо до 15 хвилин.', parse_mode=None)
            try:
                cues = await find_synced_lyrics(audio)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
                logging.warning('Karaoke lyrics lookup failed (%s)', type(error).__name__)
                return await message.reply('Пошук тексту тимчасово недоступний.', parse_mode=None)
            if not cues:
                return await message.reply(
                    'Текст із таймінгами для цієї версії пісні не знайдено. Можна додати свої рядки після /karaoke.',
                    parse_mode=None,
                )
        now = time.monotonic()
        for key, session in list(sessions.items()):
            if not session.running and session.expires <= now:
                sessions.pop(key, None)
        card = await source.reply(
            '🎤 Караоке\nЗапусти аудіо від початку й одразу натисни «Почати».',
            reply_markup=keyboard('Почати', 'start'), parse_mode=None,
        )
        sessions[(card.chat.id, card.message_id)] = Session(cues, now + PENDING_SECONDS)

    @dp.callback_query(F.data.in_({'karaoke:start', 'karaoke:stop'}))
    async def karaoke_action(callback):
        if callback.from_user.id != owner_id:
            return await callback.answer('Керує лише власник бота.', show_alert=True)
        card = callback.message
        if card is None:
            return await callback.answer()
        key = (card.chat.id, card.message_id)
        session = sessions.get(key)
        if session is None or (not session.running and session.expires <= time.monotonic()):
            return await callback.answer('Цей сеанс завершився. Відкрий /karaoke ще раз.', show_alert=True)
        if callback.data == 'karaoke:stop':
            session.stopped.set()
            return await callback.answer('Зупиняю.')
        if active or session.running:
            return await callback.answer('Караоке вже запущено.', show_alert=True)
        active.add(key)
        session.running = True
        started = time.monotonic()
        shown = None
        try:
            await callback.answer()
            while not session.stopped.is_set():
                elapsed = time.monotonic() - started
                text = render_cues(session.cues, elapsed)
                done = elapsed >= session.cues[-1].end
                if done:
                    break
                body = '🎤 Караоке\n\n' + (text or '…')
                if body != shown:
                    await card.edit_text(body, reply_markup=keyboard('Зупинити', 'stop'), parse_mode=None)
                    shown = body
                try:
                    await asyncio.wait_for(session.stopped.wait(), timeout=EDIT_INTERVAL)
                except asyncio.TimeoutError:
                    pass
            text = render_cues(session.cues, time.monotonic() - started)
            title = 'Караоке зупинено' if session.stopped.is_set() else 'Караоке завершено'
            await card.edit_text(f'🎤 {title}\n\n{text}', parse_mode=None)
        except TelegramBadRequest as error:
            if 'message is not modified' not in str(error).lower():
                logging.warning('Could not update karaoke message (%s)', type(error).__name__)
        except TelegramAPIError as error:
            logging.warning('Could not update karaoke message (%s)', type(error).__name__)
        finally:
            active.discard(key)
            sessions.pop(key, None)
