"""Join protection for the Chat Manager pilot group."""
import asyncio
from collections import deque
from contextlib import contextmanager, suppress
import html
import logging
import random
import secrets
import sqlite3

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup

from nebulla_chat_flags import option

CHAT = -1003926014033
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
joins = deque(maxlen=100)
raid_period = (0, 0)
member_lock = asyncio.Lock()
bulk_lock = asyncio.Lock()


@contextmanager
def database():
    connection = sqlite3.connect('state.db', timeout=5)
    try:
        with connection:
            connection.execute('''CREATE TABLE IF NOT EXISTS join_protection_requests
                (uid INTEGER PRIMARY KEY, requested_at INTEGER NOT NULL)''')
            connection.execute('''CREATE TABLE IF NOT EXISTS join_protection_challenges
                (uid INTEGER PRIMARY KEY, token TEXT NOT NULL, answer INTEGER NOT NULL,
                 restricted INTEGER NOT NULL)''')
            yield connection
    finally:
        connection.close()


def pending_count():
    with database() as db:
        return db.execute('SELECT COUNT(*) FROM join_protection_requests').fetchone()[0]


def clear_request(uid, timestamp):
    with database() as db:
        db.execute('DELETE FROM join_protection_requests WHERE uid=? AND requested_at<=?',
                   (uid, timestamp))


def permitted(member, right):
    return member.status == 'creator' or (
        member.status == 'administrator' and bool(getattr(member, right, False))
    )


async def keep_request(event):
    with database() as db:
        db.execute('''INSERT INTO join_protection_requests VALUES (?,?)
            ON CONFLICT(uid) DO UPDATE SET requested_at=MAX(requested_at,excluded.requested_at)''',
                   (event.from_user.id, int(event.date.timestamp())))


async def process_requests(bot, approve):
    async with bulk_lock:
        member = await bot.get_chat_member(CHAT, bot.id)
        if not permitted(member, 'can_invite_users'):
            raise PermissionError
        with database() as db:
            requests = db.execute('SELECT uid,requested_at FROM join_protection_requests ORDER BY requested_at').fetchall()
        counts = dict(done=0, stale=0, failed=0)
        method = bot.approve_chat_join_request if approve else bot.decline_chat_join_request
        for uid, timestamp in requests:
            try:
                await method(CHAT, uid)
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
            clear_request(uid, timestamp)
        return counts


def normalize_modes(settings):
    # Existing configurations could enable both. Keep antiraid in that case.
    if settings['antiraid']:
        settings['captcha'] = 0
    if not settings['captcha']:
        settings['quarantine'] = 0


async def handle_entry(event):
    global raid_period
    uid = event.new_chat_member.user.id
    date = int(event.date.timestamp())
    clear_request(uid, date)
    bot = event.bot
    actor = event.from_user
    if actor.id == bot.id:
        return
    enabled = {key: option(CHAT, key, 0) for key in
               ('antiraid', 'captcha', 'quarantine', 'restrict_approvals')}
    normalize_modes(enabled)
    if not any(enabled.values()):
        joins.clear()
        raid_period = (0, 0)
        return
    member = await bot.get_chat_member(CHAT, bot.id)
    if member.status not in ('administrator', 'creator'):
        joins.clear()
        raid_period = (0, 0)
        return
    restricted = permitted(member, 'can_restrict_members')
    approved = event.via_join_request or getattr(event.invite_link, 'creates_join_request', False)
    if enabled['restrict_approvals'] and approved and restricted and permitted(member, 'can_invite_users'):
        allowed = option(CHAT, 'approval_admins', '').split(',')
        if actor.id != uid:
            approver = await bot.get_chat_member(CHAT, actor.id)
            if approver.status != 'creator' and str(actor.id) not in allowed:
                await bot.ban_chat_member(CHAT, uid)
                await bot.send_message(
                    CHAT, f'🚫 Користувача {uid} заблоковано. Заявку схвалив адміністратор {actor.id} без дозволу власника.')
                return
    if enabled['antiraid']:
        window = option(CHAT, 'raid_seconds', DEFAULTS['raid_seconds'])
        threshold = option(CHAT, 'raid_count', DEFAULTS['raid_count'])
        joins.append(date)
        count = sum(date - window < joined <= date for joined in joins)
        triggered = date >= raid_period[1] and count >= threshold
        if triggered:
            raid_period = (date, date + window)
        banned = False
        if restricted and raid_period[0] <= date < raid_period[1] and option(CHAT, 'raid_ban', 0):
            try:
                banned = await bot.ban_chat_member(CHAT, uid)
            except TelegramAPIError:
                log.exception('Antiraid could not ban member %s', uid)
        if triggered:
            try:
                await bot.send_message(CHAT, f'⚠️ Антирейд: {count} вступів за {window} с.')
            except TelegramAPIError:
                log.exception('Could not send raid warning')
        if banned:
            try:
                await bot.send_message(CHAT, f'🚫 Антирейд: користувача {uid} заблоковано назавжди.')
            except TelegramAPIError:
                log.exception('Could not send antiraid ban notice')
            return
    else:
        joins.clear()
        raid_period = (0, 0)
    if enabled['captcha']:
        await send_challenge(event, bool(enabled['quarantine'] and restricted))


async def send_challenge(event, quarantine):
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
    async with member_lock:
        name = html.escape(user.full_name)
        await event.bot.send_message(
            CHAT, f'🛡 <a href="tg://user?id={user.id}">{name}</a>, вибери правильну відповідь. Скільки буде {left} + {right}?',
            parse_mode='HTML', reply_markup=keyboard)
        with database() as db:
            db.execute('INSERT OR REPLACE INTO join_protection_challenges VALUES (?,?,?,?)',
                       (user.id, token, answer, int(quarantine)))
        if quarantine:
            try:
                await event.bot.restrict_chat_member(CHAT, user.id, ChatPermissions(can_send_messages=False))
            except TelegramBadRequest:
                with database() as db:
                    db.execute('UPDATE join_protection_challenges SET restricted=0 WHERE uid=?', (user.id,))
                log.exception('Could not quarantine new member %s', user.id)


async def forget_challenge(uid):
    async with member_lock:
        with database() as db:
            db.execute('DELETE FROM join_protection_challenges WHERE uid=?', (uid,))


async def check_answer(query):
    _, token, choice = query.data.split(':')
    uid = query.from_user.id
    async with member_lock:
        with database() as db:
            row = db.execute('SELECT answer,restricted FROM join_protection_challenges WHERE uid=? AND token=?',
                             (uid, token)).fetchone()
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
                await query.bot.restrict_chat_member(CHAT, uid, permissions, use_independent_chat_permissions=True)
            except TelegramAPIError:
                await query.answer('Не вдалося зняти карантин. Спробуй ще раз або звернись до адміністратора.', show_alert=True)
                return
        with database() as db:
            db.execute('DELETE FROM join_protection_challenges WHERE uid=?', (uid,))
        await query.answer('Перевірку пройдено!')
        with suppress(TelegramAPIError):
            await query.message.edit_text('✅ Перевірку пройдено.')
