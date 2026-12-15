from nebulla_profile_links import profile_link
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
import time

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup

from nebulla_chat_flags import option

PILOT_CHAT = -1003926014033
RANGES = {
    'antiraid': (0, 1),
    'raid_count': (2, 100),
    'raid_seconds': (1, 600),
    'raid_ban': (0, 1),
    'lock_join': (0, 1),
    'captcha': (0, 1),
    'captcha_seconds': (10, 3600),
    'restrict_approvals': (0, 1),
}
DEFAULTS = dict.fromkeys(RANGES, 0) | {
    'raid_count': 5, 'raid_seconds': 10, 'captcha_seconds': 60, 'approval_admins': '',
}
log = logging.getLogger(__name__)
raid_activity = {}
raid_locks = WeakValueDictionary()
raid_ban_notices = {}
RAID_NOTICE_INTERVAL = 15
member_locks = WeakValueDictionary()
bulk_locks = WeakValueDictionary()


@lru_cache(maxsize=1)
def initialize_database(path):
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS join_guard_stats (id INTEGER PRIMARY KEY, chat INTEGER, kind TEXT, uid INTEGER, name TEXT, at REAL)')
        db.execute('CREATE INDEX IF NOT EXISTS join_guard_stats_chat ON join_guard_stats(chat,kind,id)')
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
        columns = {row[1] for row in db.execute('PRAGMA table_info(join_protection_challenges_by_chat)')}
        for name, kind in (('deadline', 'REAL'), ('next_attempt', 'REAL'), ('message_id', 'INTEGER'), ('display_name', 'TEXT')):
            if name not in columns:
                db.execute(f'ALTER TABLE join_protection_challenges_by_chat ADD COLUMN {name} {kind}')
        db.execute('''CREATE INDEX IF NOT EXISTS join_protection_expiry
            ON join_protection_challenges_by_chat(next_attempt) WHERE next_attempt IS NOT NULL''')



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
    return settings


async def handle_entry(event):
    chat = event.chat.id
    uid = event.new_chat_member.user.id
    date = int(event.date.timestamp())
    clear_request(chat, uid, date)
    bot = event.bot
    actor = event.from_user
    if actor.id == bot.id and not option(chat, 'lock_join', 0):
        return
    enabled = {key: option(chat, key, 0) for key in
               ('antiraid', 'captcha', 'restrict_approvals', 'lock_join')}
    normalize_modes(enabled)
    if not any(enabled.values()):
        raid_activity.pop(chat, None)
        return
    member = await bot.get_chat_member(chat, bot.id)
    if member.status not in ('administrator', 'creator'):
        raid_activity.pop(chat, None)
        return
    restricted = permitted(member, 'can_restrict_members')
    if enabled['lock_join'] and restricted:
        if await guard_ban(bot, chat, event.new_chat_member.user, 'lock'):
            return
    approved = event.via_join_request or getattr(event.invite_link, 'creates_join_request', False)
    if enabled['restrict_approvals'] and approved and restricted and permitted(member, 'can_invite_users'):
        allowed = option(chat, 'approval_admins', '').split(',')
        if actor.id != uid:
            approver = await bot.get_chat_member(chat, actor.id)
            from nebulla_admin_levels import group_permission
            if not await group_permission(bot,chat,actor.id,owner_only=True) and str(actor.id) not in allowed:
                await bot.ban_chat_member(chat, uid)
                await bot.send_message(
                    chat, f'🚫 Користувача {uid} заблоковано. Заявку схвалив адміністратор {actor.id} без дозволу власника.')
                return
    if enabled['antiraid']:
        window = option(chat, 'raid_seconds', DEFAULTS['raid_seconds'])
        threshold = option(chat, 'raid_count', DEFAULTS['raid_count'])
        async with raid_locks.setdefault(chat, asyncio.Lock()):
            now = time.monotonic()
            joins, deadline = raid_activity.get(chat, (deque(maxlen=100), 0))
            active = bool(deadline and now < deadline)
            if deadline and not active:
                joins.clear()
                deadline = 0
            triggered = False
            if active:
                deadline = now + 5
            else:
                joins.append(now)
                while joins and joins[0] <= now - window:
                    joins.popleft()
                if len(joins) >= threshold:
                    triggered = True
                    deadline = now + 5
                    record_guard(chat, 'raid', 0, '')
            raid_activity[chat] = (joins, deadline)
        if triggered:
            with suppress(TelegramAPIError):
                await bot.send_message(chat, f'⚠️ Антирейд: {threshold} вступів за {window} с.')
        if active and restricted and option(chat, 'raid_ban', 0):
            if await guard_ban(bot, chat, event.new_chat_member.user, 'raid_ban'):
                return
    else:
        raid_activity.pop(chat, None)
    if enabled['captcha'] and restricted and event.chat.type == 'supergroup':
        await send_challenge(event, option(chat, 'captcha_seconds', DEFAULTS['captcha_seconds']))


async def send_challenge(event, seconds):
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
        prompt = await event.bot.send_message(
            chat, f'🛡 {profile_link(user.id,user.full_name,user.username or "",notify=True)}, скільки буде {left} + {right}?\n\n'
            f'На відповідь є {seconds} с. До перевірки писати в чаті не можна. '
            'Якщо час спливе, бот заблокує тебе в групі.',
            parse_mode='HTML', reply_markup=keyboard)
        deadline = time.time() + seconds
        with database() as db:
            db.execute('''INSERT OR REPLACE INTO join_protection_challenges_by_chat
                (chat,uid,token,answer,restricted,deadline,next_attempt,message_id,display_name) VALUES (?,?,?,?,1,?,?,?,?)''',
                       (chat, user.id, token, answer, deadline, deadline, prompt.message_id, user.full_name))
        try:
            await event.bot.restrict_chat_member(chat, user.id, ChatPermissions(can_send_messages=False))
        except (TelegramBadRequest, TelegramForbiddenError):
            with database() as db:
                db.execute('DELETE FROM join_protection_challenges_by_chat WHERE chat=? AND uid=? AND token=?',
                           (chat, user.id, token))
            with suppress(TelegramAPIError):
                await prompt.edit_text('⚠️ CAPTCHA скасована. Бот не зміг застосувати карантин.')
            log.exception('Could not quarantine new member %s in %s', user.id, chat)


async def expire_challenge(bot, chat, uid, token):
    async with member_locks.setdefault((chat, uid), asyncio.Lock()):
        with database() as db:
            row = db.execute('''SELECT message_id,display_name FROM join_protection_challenges_by_chat
                WHERE chat=? AND uid=? AND token=? AND next_attempt<=?''',
                             (chat, uid, token, time.time())).fetchone()
        if row is None:
            return
        message_id, display_name = row
        if not display_name:
            with suppress(TelegramAPIError):
                display_name = (await bot.get_chat_member(chat, uid)).user.full_name
        try:
            await bot.ban_chat_member(chat, uid)
        except TelegramAPIError as error:
            delay = error.retry_after if isinstance(error, TelegramRetryAfter) else 60
            with database() as db:
                db.execute('''UPDATE join_protection_challenges_by_chat SET next_attempt=?
                    WHERE chat=? AND uid=? AND token=?''', (time.time() + delay, chat, uid, token))
            log.warning('Could not ban member %s after CAPTCHA expired in %s: %s', uid, chat, error)
            return
        with database() as db:
            db.execute('DELETE FROM join_protection_challenges_by_chat WHERE chat=? AND uid=? AND token=?',
                       (chat, uid, token))
        name = html.escape(display_name or str(uid))
        try:
            await bot.send_message(
                chat, f'🚫 {profile_link(uid,display_name or str(uid),notify=True)} заблоковано. Причина: не пройшов CAPTCHA.',
                parse_mode='HTML')
        except TelegramAPIError:
            log.exception('Could not send CAPTCHA ban notice for member %s in %s', uid, chat)
        if message_id is not None:
            with suppress(TelegramAPIError):
                await bot.edit_message_reply_markup(chat_id=chat, message_id=message_id, reply_markup=None)


async def captcha_expiry_monitor(bot):
    while True:
        try:
            with database() as db:
                expired = db.execute('''SELECT chat,uid,token FROM join_protection_challenges_by_chat
                    WHERE next_attempt<=? ORDER BY next_attempt LIMIT 100''', (time.time(),)).fetchall()
            for chat, uid, token in expired:
                await expire_challenge(bot, chat, uid, token)
        except sqlite3.Error:
            log.exception('Could not process expired CAPTCHAs')
        for chat, (joins, deadline) in list(raid_activity.items()):
            if deadline and time.monotonic() >= deadline:
                async with raid_locks.setdefault(chat, asyncio.Lock()):
                    current = raid_activity.get(chat)
                    if not current or current[1] != deadline or time.monotonic() < deadline:
                        continue
                    raid_activity.pop(chat, None)
                if option(chat, 'antiraid', 0):
                    with suppress(TelegramAPIError):
                        await bot.send_message(chat, '✅ Антирейд: рейд завершено.')
        await flush_raid_ban_notices(bot)
        await asyncio.sleep(1)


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
            row = db.execute('SELECT answer,restricted,deadline FROM join_protection_challenges_by_chat WHERE chat=? AND uid=? AND token=?',
                             (chat, uid, token)).fetchone()
        if row is None:
            await query.answer('Ця перевірка видана іншому учаснику або вже завершена.', show_alert=True)
            return
        answer, restricted, deadline = row
        if deadline is not None and time.time() >= deadline:
            await query.answer('Час на CAPTCHA сплив.', show_alert=True)
            return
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


def record_guard(chat, kind, uid, name):
    with database() as db:
        db.execute('INSERT INTO join_guard_stats(chat,kind,uid,name,at) VALUES (?,?,?,?,?)',
                   (chat, kind, uid, name[:120], time.time()))


async def guard_ban(bot, chat, user, kind):
    try:
        if not await bot.ban_chat_member(chat, user.id):
            return False
    except TelegramAPIError:
        log.exception('Join protection ban failed in %s for %s', chat, user.id)
        return False
    record_guard(chat, kind, user.id, user.full_name)
    if kind == 'raid_ban':
        queue, deadline = raid_ban_notices.setdefault(chat, (deque(), time.monotonic() + RAID_NOTICE_INTERVAL))
        queue.append((user.id, user.full_name[:120]))
    return True


COMMAND_HELP = ('!дозволити вступ — вимкнути загальне блокування\n'
                '!статистика блокувань — список заблокованих нових учасників\n'
                '!статистика антирейду — статистика рейдів\n'
                '/lockjoin — заборонити вступ\n/unlockjoin — дозволити вступ\n'
                '/raidstats — статистика антирейду\n/lockstats — статистика блокувань')


async def guard_admin(bot, chat, user):
    if not user or user.is_bot:
        return False
    try:
        from nebulla_admin_levels import enabled, group_permission
        if enabled(chat): return await group_permission(bot,chat,user.id,minimum=5)
        return permitted(await bot.get_chat_member(chat, user.id), 'can_restrict_members')
    except TelegramAPIError:
        return False


def stats_view(chat, kind, page=0, confirm=False):
    with database() as db:
        total = db.execute('SELECT COUNT(*) FROM join_guard_stats WHERE chat=? AND kind=?', (chat, kind)).fetchone()[0]
        pages = max(1, (total + 9) // 10)
        page = max(0, min(page, pages - 1))
        rows = db.execute('SELECT uid,name FROM join_guard_stats WHERE chat=? AND kind=? ORDER BY id DESC LIMIT 10 OFFSET ?', (chat, kind, page*10)).fetchall()
        raids = db.execute("SELECT COUNT(*) FROM join_guard_stats WHERE chat=? AND kind='raid'", (chat,)).fetchone()[0]
    title = '🔒 Статистика блокувань' if kind == 'lock' else '🛡 Статистика антирейду'
    body = f'<b>{title}</b>\nЗаблоковано: {total}'
    if kind == 'raid_ban':
        body += f'\nВиявлено рейдів: {raids}'
    body += '\n<blockquote>' + ('\n'.join(f'{page*10+i+1}. {profile_link(uid,name or str(uid))}' for i,(uid,name) in enumerate(rows)) or 'Список порожній.') + '</blockquote>'
    body += f'\nСторінка {page+1}/{pages}'
    def button(label, action):
        return InlineKeyboardButton(text=label, callback_data=f'guardstats:{kind}:{action}')
    buttons = []
    nav = []
    if page: nav.append(button('◀ Назад', str(page-1)))
    if page+1 < pages: nav.append(button('Далі ▶', str(page+1)))
    if nav: buttons.append(nav)
    if confirm:
        buttons.append([button('Так, очистити', 'clear'), button('Скасувати', str(page))])
    elif total or (kind == 'raid_ban' and raids):
        buttons.append([button('🗑 Очистити', 'confirm')])
    return body, InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None


async def guard_command(message):
    chat = message.chat.id
    if not await guard_admin(message.bot, chat, message.from_user):
        return await message.reply('Недостатньо прав.')
    cmd = message.text.strip().lower().split('@')[0]
    if cmd in ('/lockjoin', '/unlockjoin', '!дозволити вступ'):
        value = int(cmd == '/lockjoin')
        if value and not permitted(await message.bot.get_chat_member(chat, message.bot.id), 'can_restrict_members'):
            return await message.reply('Надайте боту право обмежувати учасників.')
        with database() as db:
            db.execute('CREATE TABLE IF NOT EXISTS chat_manager_options (chat INTEGER,key TEXT,value TEXT,PRIMARY KEY(chat,key))')
            db.execute('INSERT OR REPLACE INTO chat_manager_options VALUES (?,?,?)', (chat, 'lock_join', str(value)))
        return await message.reply('🔒 Нові вступи блокуються.' if value else '✅ Вступ дозволено.')
    kind = 'raid_ban' if cmd in ('/raidstats', '!статистика антирейду') else 'lock'
    body, keyboard = stats_view(chat, kind)
    await message.reply(body, parse_mode='HTML', disable_web_page_preview=True, reply_markup=keyboard)


async def guard_stats_callback(query):
    if not query.message or not await guard_admin(query.bot, query.message.chat.id, query.from_user):
        return await query.answer('Недостатньо прав.', show_alert=True)
    _, kind, action = query.data.split(':')
    if kind not in ('lock', 'raid_ban'):
        return await query.answer()
    chat = query.message.chat.id
    if action == 'clear':
        with database() as db:
            db.execute('DELETE FROM join_guard_stats WHERE chat=? AND kind=?', (chat, kind))
            if kind == 'raid_ban':
                db.execute("DELETE FROM join_guard_stats WHERE chat=? AND kind='raid'", (chat,))
    body, keyboard = stats_view(chat, kind, int(action) if action.isdigit() else 0, action == 'confirm')
    await query.answer()
    with suppress(TelegramBadRequest):
        await query.message.edit_text(body, parse_mode='HTML', disable_web_page_preview=True, reply_markup=keyboard)


async def flush_raid_ban_notices(bot):
    for chat, (queue, deadline) in list(raid_ban_notices.items()):
        if time.monotonic() < deadline:
            continue
        # Keep each Telegram message below its length limit, even during large raids.
        while queue:
            batch = list(queue)[:20]
            links = [f'{profile_link(uid,name or str(uid))}'
                     for uid, name in batch]
            if len(links) == 1:
                body = f'🚫 Користувача {links[0]} заблоковано назавжди.\nПричина: антирейд.'
            else:
                body = (f'🚫 Заблоковано назавжди: {len(links)} учасників.\n'
                        'Причина: антирейд.\n<blockquote expandable>'
                        + '\n'.join(links) + '</blockquote>')
            try:
                await bot.send_message(chat, body, parse_mode='HTML', disable_web_page_preview=True)
            except TelegramAPIError as error:
                delay = max(RAID_NOTICE_INTERVAL, error.retry_after) if isinstance(error, TelegramRetryAfter) else RAID_NOTICE_INTERVAL
                raid_ban_notices[chat] = (queue, time.monotonic() + delay)
                log.warning('Could not send antiraid ban summary in %s: %s', chat, error)
                break
            for _ in batch:
                queue.popleft()
        if not queue:
            raid_ban_notices.pop(chat, None)
