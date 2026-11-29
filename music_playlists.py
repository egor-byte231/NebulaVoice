import re

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import ForceReply, InlineKeyboardButton, InlineKeyboardMarkup

from music_search import MUSIC_UNAVAILABLE, music_error_detail, report_music_error, search_music

COMMAND = re.compile(r'^/myplaylist(?:@\w+)?\s*$', re.IGNORECASE)
SEARCH = re.compile(r'^найти\s+(.+)$', re.IGNORECASE | re.DOTALL)
PAGE_SIZE = 5


def clean_track_query(value):
    return re.sub(r'^найти(?:\s+|$)', '', value.strip(), count=1, flags=re.IGNORECASE).strip()


def button(text, action):
    return InlineKeyboardButton(text=text, callback_data='mpl:' + action)


def add_to_playlist_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[[button('➕ Додати в плейлист', 'pick')]])


def install_playlists(dp, db, owner_id):
    pending = {}

    def ensure_tables():
        db.execute('''CREATE TABLE IF NOT EXISTS music_playlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE
        )''')
        db.execute('''CREATE TABLE IF NOT EXISTS music_playlist_tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT, playlist_id INTEGER NOT NULL,
            query TEXT NOT NULL, query_key TEXT NOT NULL,
            UNIQUE (playlist_id, query_key)
        )''')

    def playlists():
        ensure_tables()
        return db.execute('SELECT id, name FROM music_playlists ORDER BY id').fetchall()

    def home():
        rows = [[button(name, f'open:{playlist_id}:0')] for playlist_id, name in playlists()]
        if len(rows) < 5:
            rows.append([button('➕ Створити плейлист', 'create')])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    async def show_playlist(message, playlist_id, page=0, edit=False):
        playlist = db.execute('SELECT name FROM music_playlists WHERE id = ?', (playlist_id,)).fetchone()
        if playlist is None:
            return
        tracks = db.execute(
            'SELECT id, query FROM music_playlist_tracks WHERE playlist_id = ? ORDER BY id LIMIT ? OFFSET ?',
            (playlist_id, PAGE_SIZE + 1, page * PAGE_SIZE),
        ).fetchall()
        rows = [[button(clean_track_query(query)[:60] or query[:60], f'play:{track_id}')] for track_id, query in tracks[:PAGE_SIZE]]
        navigation = []
        if page > 0:
            navigation.append(button('‹ Попередня', f'open:{playlist_id}:{page - 1}'))
        if len(tracks) > PAGE_SIZE:
            navigation.append(button('Наступна ›', f'open:{playlist_id}:{page + 1}'))
        if navigation:
            rows.append(navigation)
        rows.extend([[button('➕ Пісню', f'add:{playlist_id}')], [button('⬅️ Плейлисти', 'home')]])
        send = message.edit_text if edit else message.answer
        await send(f'🎵 {playlist[0]}' + ('' if tracks else '\nПлейлист поки порожній.'),
                   parse_mode=None, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

    def add_track(playlist_id, query):
        with db:
            result = db.execute(
                '''INSERT OR IGNORE INTO music_playlist_tracks (playlist_id, query, query_key)
                   SELECT id, ?, ? FROM music_playlists WHERE id = ?''',
                (query, ' '.join(query.casefold().split()), playlist_id),
            )
        return result.rowcount == 1

    async def prompt(message, action, text):
        question = await message.answer(text, reply_markup=ForceReply())
        pending[message.chat.id] = (question.message_id, action)

    def is_prompt_reply(message):
        state = pending.get(message.chat.id)
        return bool(state and message.reply_to_message and message.reply_to_message.message_id == state[0])

    @dp.message(F.from_user.id == owner_id, F.text.regexp(COMMAND))
    async def open_playlists(message):
        await message.answer('🎵 Мої плейлисти', reply_markup=home())

    @dp.message(F.from_user.id == owner_id, F.text, is_prompt_reply)
    async def playlist_input(message):
        _, (action, playlist_id) = pending.pop(message.chat.id)
        value = ' '.join(message.text.split())
        if action == 'create':
            if not 1 <= len(value) <= 50:
                return await prompt(message, (action, playlist_id), 'Введи назву від 1 до 50 символів.')
            with db:
                result = db.execute(
                    '''INSERT OR IGNORE INTO music_playlists (name, name_key)
                       SELECT ?, ? WHERE (SELECT COUNT(*) FROM music_playlists) < 5''',
                    (value, value.casefold()),
                )
            if result.rowcount:
                return await show_playlist(message, result.lastrowid)
            await message.answer('Є плейлист із такою назвою або вже створено п’ять.', reply_markup=home())
            return
        value = clean_track_query(value)
        if not 1 <= len(value) <= 160:
            return await prompt(message, (action, playlist_id), 'Введи виконавця й назву пісні, до 160 символів.')
        query_key = value.casefold()
        existing = db.execute(
            'SELECT 1 FROM music_playlist_tracks WHERE playlist_id = ? AND query_key = ?',
            (playlist_id, query_key),
        ).fetchone()
        if existing:
            await message.answer('Ця пісня вже є в плейлисті.')
            return await show_playlist(message, playlist_id)
        try:
            outcome, _ = await search_music(message, value, db, owner_id)
        except Exception as error:
            await report_music_error(message, owner_id, [music_error_detail(error)])
            await message.answer(MUSIC_UNAVAILABLE)
            return await show_playlist(message, playlist_id)
        if outcome != 'sent':
            return await show_playlist(message, playlist_id)
        if add_track(playlist_id, value):
            await message.answer('Пісню додано.')
        else:
            await message.answer('Ця пісня вже є в плейлисті.')
        await show_playlist(message, playlist_id)

    @dp.callback_query(F.data.startswith('mpl:'))
    async def playlist_action(callback):
        if callback.from_user.id != owner_id:
            return await callback.answer('Лише для власника бота.', show_alert=True)
        message = callback.message
        if message is None:
            return await callback.answer()
        ensure_tables()
        action, *args = callback.data.split(':')[1:]
        if action == 'create':
            if len(playlists()) >= 5:
                return await callback.answer('Можна створити до п’яти плейлистів.', show_alert=True)
            await callback.answer()
            return await prompt(message, ('create', None), 'Введи назву плейлиста.')
        if action == 'home':
            await callback.answer()
            return await message.edit_text('🎵 Мої плейлисти', reply_markup=home())
        if action in ('pick', 'save'):
            origin = message.reply_to_message
            match = SEARCH.fullmatch((origin.text or '').strip()) if origin else None
            if not match:
                return await callback.answer('Запит до цієї пісні недоступний.', show_alert=True)
            if action == 'pick':
                options = playlists()
                if not options:
                    return await callback.answer('Спочатку створи плейлист через /myplaylist.', show_alert=True)
                await callback.answer()
                rows = [[button(name, f'save:{playlist_id}')] for playlist_id, name in options]
                rows.append([button('Скасувати', 'cancel')])
                return await message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
            added = add_track(int(args[0]), match[1])
            await callback.answer('Пісню додано.' if added else 'Ця пісня вже є в плейлисті.')
            return await message.edit_reply_markup(reply_markup=add_to_playlist_keyboard())
        await callback.answer()
        if action == 'cancel':
            return await message.edit_reply_markup(reply_markup=add_to_playlist_keyboard())
        if action == 'open':
            return await show_playlist(message, int(args[0]), int(args[1]), edit=True)
        if action == 'add':
            return await prompt(message, ('add', int(args[0])), 'Введи виконавця й назву пісні. Наприклад, Miyagi Captain.')
        if action == 'play':
            row = db.execute('SELECT query FROM music_playlist_tracks WHERE id = ?', (int(args[0]),)).fetchone()
            if row:
                try:
                    await search_music(message, clean_track_query(row[0]), db, owner_id)
                except TelegramBadRequest as error:
                    await report_music_error(message, owner_id, [music_error_detail(error)])
                    await message.answer(MUSIC_UNAVAILABLE)
