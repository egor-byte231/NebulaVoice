"""Per-group join protection for Chat Manager."""
import asyncio
from collections import deque
from contextlib import closing, contextmanager, suppress
from functools import lru_cache
from weakref import WeakValueDictionary
import html
import logging
import random
import secrets
import sqlite3

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup

from nebulla_chat_flags import option

PILOT_CHAT = -1003926014033
RANGES = {
    'antiraid': (0, 1),
    'raid_count': (2, 100),
    'raid_seconds': (1, 600),
    'raid_ban': (0, 1),
    'captcha': (0, 1),
    'quarantine': (0, 1),
    'restrict_approvals': (0, 1),
}
DEFAULTS = dict.fromkeys(RANGES, 0) | {
    'raid_count': 5, 'raid_seconds': 10, 'approval_admins': '',
}
log = logging.getLogger(__name__)
raid_activity = {}
member_locks = WeakValueDictionary()
bulk_locks = WeakValueDictionary()


@lru_cache(maxsize=1)
def initialize_database(path):
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        db.execute('''CREATE TABLE IF NOT EXISTS join_protection_requests_by_chat
            (chat INTEGER NOT NULL, uid INTEGER NOT NULL, requested_at INTEGER NOT NULL,
             PRIMARY KEY(chat,uid))''')
        db.execute('''CREATE TABLE IF NOT EXISTS join_protection_challenges_by_chat
            (chat INTEGER NOT NULL, uid INTEGER NOT NULL, token TEXT NOT NULL, answer INTEGER NOT NULL,
             restricted INTEGER NOT NULL, PRIMARY KEY(chat,uid))''')
        for old in ('join_protection_requests', 'join_protection_challenges'):
            new = old + '_by_chat'
            if old in tables and new not in tables:
                db.execute(f'INSERT INTO {new} SELECT ?, * FROM {old}', (PILOT_CHAT,))


@contextmanager
def database():
    path = 'state.db'
    initialize_database(path)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        yield db


def pending_count(chat):
    with database() as db:
        return db.execute('SELECT COUNT(*) FROM join_protection_requests_by_chat WHERE chat=?',
                          (chat,)).fetchone()[0]


def clear_request(chat, uid, timestamp):
    with database() as db:
        db.execute('DELETE FROM join_protection_requests_by_chat WHERE chat=? AND uid=? AND requested_at<=?',
                   (chat, uid, timestamp))


def permitted(member, right):
    return member.status == 'creator' or (
        member.status == 'administrator' and bool(getattr(member, right, False))
    )


async def keep_request(event):
    with database() as db:
        db.execute('''INSERT INTO join_protection_requests_by_chat VALUES (?,?,?)
            ON CONFLICT(chat,uid) DO UPDATE SET requested_at=MAX(requested_at,excluded.requested_at)''',
                   (event.chat.id, event.from_user.id, int(event.date.timestamp())))


async def process_requests(bot, chat, approve):
    async with bulk_locks.setdefault(chat, asyncio.Lock()):
        member = await bot.get_chat_member(chat, bot.id)
        if not permitted(member, 'can_invite_users'):
            raise PermissionError
        with database() as db:
            requests = db.execute(
                'SELECT uid,requested_at FROM join_protection_requests_by_chat WHERE chat=? ORDER BY requested_at',
                (chat,),
            ).fetchall()
        counts = dict(done=0, stale=0, failed=0)
        method = bot.approve_chat_join_request if approve else bot.decline_chat_join_request
        for uid, timestamp in requests:
            try:
                await method(chat, uid)
            except TelegramBadRequest as exc:
                message = exc.message.upper()
                if not any(reason in message for reason in ('HIDE_REQUESTER_MISSING', 'USER_ALREADY_PARTICIPANT')):
                    counts['failed'] += 1
                    continue
                counts['stale'] += 1
            except TelegramAPIError:
                counts['failed'] += 1
                continue
            else:
                counts['done'] += 1
            clear_request(chat, uid, timestamp)
        return counts


def normalize_modes(settings):
    # Existing configurations could enable both. Keep antiraid in that case.
    if settings['antiraid']:
        settings['captcha'] = 0
    if not settings['captcha']:
        settings['quarantine'] = 0


async def handle_entry(event):
    chat = event.chat.id
    uid = event.new_chat_member.user.id
    date = int(event.date.timestamp())
    clear_request(chat, uid, date)
    bot = event.bot
    actor = event.from_user
    if actor.id == bot.id:
        return
    enabled = {key: option(chat, key, 0) for key in
               ('antiraid', 'captcha', 'quarantine', 'restrict_approvals')}
    normalize_modes(enabled)
    if not any(enabled.values()):
        raid_activity.pop(chat, None)
        return
    member = await bot.get_chat_member(chat, bot.id)
    if member.status not in ('administrator', 'creator'):
        raid_activity.pop(chat, None)
        return
    restricted = permitted(member, 'can_restrict_members')
    approved = event.via_join_request or getattr(event.invite_link, 'creates_join_request', False)
    if enabled['restrict_approvals'] and approved and restricted and permitted(member, 'can_invite_users'):
        allowed = option(chat, 'approval_admins', '').split(',')
        if actor.id != uid:
            approver = await bot.get_chat_member(chat, actor.id)
            if approver.status != 'creator' and str(actor.id) not in allowed:
                await bot.ban_chat_member(chat, uid)
                await bot.send_message(
                    chat, f'🚫 Користувача {uid} заблоковано. Заявку схвалив адміністратор {actor.id} без дозволу власника.')
                return
    if enabled['antiraid']:
        window = option(chat, 'raid_seconds', DEFAULTS['raid_seconds'])
        threshold = option(chat, 'raid_count', DEFAULTS['raid_count'])
        joins, raid_period = raid_activity.setdefault(chat, (deque(maxlen=100), (0, 0)))
        joins.append(date)
        count = sum(date - window < joined <= date for joined in joins)
        triggered = date >= raid_period[1] and count >= threshold
        if triggered:
            raid_period = (date, date + window)
            raid_activity[chat] = (joins, raid_period)
        banned = False
        if restricted and raid_period[0] <= date < raid_period[1] and option(chat, 'raid_ban', 0):
            try:
                banned = await bot.ban_chat_member(chat, uid)
            except TelegramAPIError:
                log.exception('Antiraid could not ban member %s', uid)
        if triggered:
            try:
                await bot.send_message(chat, f'⚠️ Антирейд: {count} вступів за {window} с.')
            except TelegramAPIError:
                log.exception('Could not send raid warning')
        if banned:
            try:
                await bot.send_message(chat, f'🚫 Антирейд: користувача {uid} заблоковано назавжди.')
            except TelegramAPIError:
                log.exception('Could not send antiraid ban notice')
            return
    else:
        raid_activity.pop(chat, None)
    if enabled['captcha']:
        await send_challenge(event, bool(enabled['quarantine'] and restricted and event.chat.type == 'supergroup'))


async def send_challenge(event, quarantine):
    chat = event.chat.id
    user = event.new_chat_member.user
    token = secrets.token_hex(8)
    left, right = secrets.randbelow(8) + 2, secrets.randbelow(8) + 2
    answer = left + right
    choices = [answer, answer + 1, answer - 2, answer + 3]
    random.shuffle(choices)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=str(choice), callback_data=f'joincheck:{token}:{choice}')
        for choice in choices
    ]])
    async with member_locks.setdefault((chat, user.id), asyncio.Lock()):
        name = html.escape(user.full_name)
        await event.bot.send_message(
            chat, f'🛡 <a href="tg://user?id={user.id}">{name}</a>, вибери правильну відповідь. Скільки буде {left} + {right}?',
            parse_mode='HTML', reply_markup=keyboard)
        with database() as db:
            db.execute('INSERT OR REPLACE INTO join_protection_challenges_by_chat VALUES (?,?,?,?,?)',
                       (chat, user.id, token, answer, int(quarantine)))
        if quarantine:
            try:
                await event.bot.restrict_chat_member(chat, user.id, ChatPermissions(can_send_messages=False))
            except TelegramBadRequest:
                with database() as db:
                    db.execute('UPDATE join_protection_challenges_by_chat SET restricted=0 WHERE chat=? AND uid=?',
                               (chat, user.id))
                log.exception('Could not quarantine new member %s', user.id)


async def forget_challenge(chat, uid):
    async with member_locks.setdefault((chat, uid), asyncio.Lock()):
        with database() as db:
            db.execute('DELETE FROM join_protection_challenges_by_chat WHERE chat=? AND uid=?', (chat, uid))


async def check_answer(query):
    _, token, choice = query.data.split(':')
    chat = query.message.chat.id
    uid = query.from_user.id
    async with member_locks.setdefault((chat, uid), asyncio.Lock()):
        with database() as db:
            row = db.execute('SELECT answer,restricted FROM join_protection_challenges_by_chat WHERE chat=? AND uid=? AND token=?',
                             (chat, uid, token)).fetchone()
        if row is None:
            await query.answer('Ця перевірка видана іншому учаснику або вже завершена.', show_alert=True)
            return
        answer, restricted = row
        if choice != str(answer):
            await query.answer('Неправильна відповідь. Спробуй ще раз.', show_alert=True)
            return
        if restricted:
            try:
                # All True removes the per-user restriction. Group permissions still apply.
                permissions = ChatPermissions(**dict.fromkeys(ChatPermissions.model_fields, True))
                await query.bot.restrict_chat_member(chat, uid, permissions, use_independent_chat_permissions=True)
            except TelegramAPIError:
                await query.answer('Не вдалося зняти карантин. Спробуй ще раз або звернись до адміністратора.', show_alert=True)
                return
        with database() as db:
            db.execute('DELETE FROM join_protection_challenges_by_chat WHERE chat=? AND uid=?', (chat, uid))
        await query.answer('Перевірку пройдено!')
        with suppress(TelegramAPIError):
            await query.message.edit_text('✅ Перевірку пройдено.')
