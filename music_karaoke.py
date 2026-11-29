"""Owner-only karaoke that edits one Telegram message."""
import asyncio
import logging
import math
import time
from dataclasses import dataclass, field

from aiogram import F
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

EDIT_INTERVAL = 1.2
MAX_DURATION = 180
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
            raise ValueError('Фрагменти мають іти за часом, без перекриття, від 0 до 180 секунд.')
        cues.append(Cue(start, end, text.strip()))
    if not cues or sum(len(cue.text) for cue in cues) + len(cues) > MAX_TEXT:
        raise ValueError('Додай від 1 до 2500 символів тексту з часовими позначками.')
    return tuple(cues)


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
    return '\n'.join(lines)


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
        if not source or not (source.audio or source.voice) or len(parts) < 2:
            return await message.reply(
                'Відповідай на аудіо командою /karaoke і додай часові фрагменти.\n\n'
                '/karaoke\n0-3 | Спочатку\n3-7 | Так до-о-овго',
                parse_mode=None,
            )
        try:
            cues = parse_cues(parts[1])
        except ValueError as error:
            return await message.reply(str(error), parse_mode=None)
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
