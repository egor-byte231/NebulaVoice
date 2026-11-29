import re

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import ForceReply, InlineKeyboardButton, InlineKeyboardMarkup

from music_search import MUSIC_UNAVAILABLE, music_error_detail, report_music_error, search_music

COMMAND = re.compile(r'^/myplaylist(?:@\w+)?\s*$', re.IGNORECASE)
SEARCH = re.compile(r'^(?:найти|небулла\s+найди)(?:\s+|$)', re.IGNORECASE)
PAGE_SIZE = 5


def clean_track_query(value):
    return SEARCH.sub('', value.strip(), count=1).strip()


def button(text, action):
    return InlineKeyboardButton(text=text, callback_data='mpl:' + action)


def add_to_playlist_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[[button('➕ Додати в плейлист', 'pick')]])


def install_playlists(dp, db, owner_id):
    pending = {}
    picks = {}

    def ensure_tables():
        db.execute('''CREATE TABLE IF NOT EXISTS music_playlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE
        )''')
        if 'user_id' not in {row[1] for row in db.execute('PRAGMA table_info(music_playlists)')}:
            with db:
                db.execute('ALTER TABLE music_playlists ADD COLUMN user_id INTEGER')
                db.execute('UPDATE music_playlists SET user_id = ?', (owner_id,))
        db.execute('''CREATE TABLE IF NOT EXISTS music_playlist_tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT, playlist_id INTEGER NOT NULL,
            query TEXT NOT NULL, query_key TEXT NOT NULL,
            UNIQUE (playlist_id, query_key)
        )''')

    def playlists(user_id):
        ensure_tables()
        return db.execute('SELECT id, name FROM music_playlists WHERE user_id = ? ORDER BY id', (user_id,)).fetchall()

    def menu_button(user_id, text, action):
        return button(text, f'u:{user_id}:{action}')

    def home(user_id):
        rows = [[menu_button(user_id, name, f'open:{playlist_id}:0')] for playlist_id, name in playlists(user_id)]
        if len(rows) < 5:
            rows.append([menu_button(user_id, '➕ Створити плейлист', 'create')])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    async def show_playlist(message, user_id, playlist_id, page=0, edit=False):
        playlist = db.execute('SELECT name FROM music_playlists WHERE id = ? AND user_id = ?', (playlist_id, user_id)).fetchone()
        if playlist is None:
            return
        tracks = db.execute(
            'SELECT id, query FROM music_playlist_tracks WHERE playlist_id = ? ORDER BY id LIMIT ? OFFSET ?',
            (playlist_id, PAGE_SIZE + 1, page * PAGE_SIZE),
        ).fetchall()
        rows = [[menu_button(user_id, clean_track_query(query)[:60] or query[:60], f'play:{track_id}')] for track_id, query in tracks[:PAGE_SIZE]]
        navigation = []
        if page > 0:
            navigation.append(menu_button(user_id, '‹ Попередня', f'open:{playlist_id}:{page - 1}'))
        if len(tracks) > PAGE_SIZE:
            navigation.append(menu_button(user_id, 'Наступна ›', f'open:{playlist_id}:{page + 1}'))
        if navigation:
            rows.append(navigation)
        rows.extend([[menu_button(user_id, '➕ Пісню', f'add:{playlist_id}')],
                     [menu_button(user_id, '🗑 Видалити плейлист', f'delete:{playlist_id}')],
                     [menu_button(user_id, '⬅️ Плейлисти', 'home')],
                     [menu_button(user_id, 'Закрити', f'close:{playlist_id}:{page}')]])
        send = message.edit_text if edit else message.answer
        await send(f'🎵 {playlist[0]}' + ('' if tracks else '\nПлейлист поки порожній.'),
                   parse_mode=None, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

    def add_track(user_id, playlist_id, query):
        with db:
            result = db.execute(
                '''INSERT OR IGNORE INTO music_playlist_tracks (playlist_id, query, query_key)
                   SELECT id, ?, ? FROM music_playlists WHERE id = ? AND user_id = ?''',
                (query, ' '.join(query.casefold().split()), playlist_id, user_id),
            )
        return result.rowcount == 1

    async def prompt(message, user_id, action, text):
        question = await message.answer(text, reply_markup=ForceReply())
        pending[(message.chat.id, user_id)] = (question.message_id, action)

    def is_prompt_reply(message):
        state = pending.get((message.chat.id, message.from_user.id))
        return bool(state and message.reply_to_message and message.reply_to_message.message_id == state[0])

    @dp.message(F.from_user, F.text.regexp(COMMAND))
    async def open_playlists(message):
        await message.answer('🎵 Мої плейлисти', reply_markup=home(message.from_user.id))

    @dp.message(F.from_user, F.text, is_prompt_reply)
    async def playlist_input(message):
        user_id = message.from_user.id
        _, (action, playlist_id) = pending.pop((message.chat.id, user_id))
        value = ' '.join(message.text.split())
        if action == 'create':
            if not 1 <= len(value) <= 50:
                return await prompt(message, user_id, (action, playlist_id), 'Введи назву від 1 до 50 символів.')
            if any(name.casefold() == value.casefold() for _, name in playlists(user_id)):
                return await message.answer('Плейлист із такою назвою вже існує.', reply_markup=home(user_id))
            with db:
                result = db.execute(
                    '''INSERT OR IGNORE INTO music_playlists (name, name_key, user_id)
                       SELECT ?, ?, ? WHERE (SELECT COUNT(*) FROM music_playlists WHERE user_id = ?) < 5''',
                    (value, f'{user_id}\x00{value.casefold()}', user_id, user_id),
                )
            if result.rowcount:
                return await show_playlist(message, user_id, result.lastrowid)
            await message.answer('Є плейлист із такою назвою або вже створено п’ять.', reply_markup=home(user_id))
            return
        value = clean_track_query(value)
        if not 1 <= len(value) <= 160:
            return await prompt(message, user_id, (action, playlist_id), 'Введи виконавця й назву пісні, до 160 символів.')
        query_key = value.casefold()
        existing = db.execute(
            'SELECT 1 FROM music_playlist_tracks WHERE playlist_id = ? AND query_key = ?',
            (playlist_id, query_key),
        ).fetchone()
        if existing:
            await message.answer('Ця пісня вже є в плейлисті.')
            return await show_playlist(message, user_id, playlist_id)
        try:
            outcome, _ = await search_music(message, value, db, owner_id)
        except Exception as error:
            await report_music_error(message, owner_id, [music_error_detail(error)])
            await message.answer(MUSIC_UNAVAILABLE)
            return await show_playlist(message, user_id, playlist_id)
        if outcome != 'sent':
            return await show_playlist(message, user_id, playlist_id)
        if add_track(user_id, playlist_id, value):
            await message.answer('Пісню додано.')
        else:
            await message.answer('Ця пісня вже є в плейлисті.')
        await show_playlist(message, user_id, playlist_id)

    @dp.callback_query(F.data.startswith('mpl:'))
    async def playlist_action(callback):
        user_id = callback.from_user.id
        message = callback.message
        if message is None:
            return await callback.answer()
        ensure_tables()
        action, *args = callback.data.split(':')[1:]
        playlist_owner = user_id
        if action == 'u':
            owner, action, *args = args
            if owner != str(user_id) and not (action == 'play' and message.chat.type in ('group', 'supergroup')):
                return await callback.answer('Це меню іншого користувача.', show_alert=True)
            playlist_owner = int(owner)
        elif action != 'pick' and (message.chat.type != 'private' or message.chat.id != user_id):
            return await callback.answer('Відкрий /myplaylist у приватному чаті.', show_alert=True)
        if action == 'create':
            if len(playlists(user_id)) >= 5:
                return await callback.answer('Можна створити до п’яти плейлистів.', show_alert=True)
            await callback.answer()
            return await prompt(message, user_id, ('create', None), 'Введи назву плейлиста.')
        if action == 'home':
            await callback.answer()
            return await message.edit_text('🎵 Мої плейлисти', reply_markup=home(user_id))
        if action == 'pick':
            origin = message.reply_to_message
            origin_text = (origin.text or '') if origin else ''
            query = clean_track_query(origin_text)
            if not SEARCH.match(origin_text) or not query:
                return await callback.answer('Запит до цієї пісні недоступний.', show_alert=True)
            options = playlists(user_id)
            if not options:
                return await callback.answer('Спочатку створи плейлист через /myplaylist.', show_alert=True)
            await callback.answer()
            rows = [[menu_button(user_id, name, f'save:{playlist_id}')] for playlist_id, name in options]
            rows.append([menu_button(user_id, 'Скасувати', 'cancel')])
            picker = await message.reply(
                'Обери плейлист.', reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
            picks[(message.chat.id, user_id)] = (picker.message_id, query)
            return
        if action in ('save', 'cancel'):
            key = (message.chat.id, user_id)
            selection = picks.get(key)
            if not selection or selection[0] != message.message_id:
                return await callback.answer('Цей вибір застарів. Натисни «Додати в плейлист» ще раз.', show_alert=True)
            picks.pop(key, None)
            if action == 'save':
                added = add_track(user_id, int(args[0]), selection[1])
                await callback.answer('Пісню додано.' if added else 'Пісня вже є або плейлист недоступний.')
            else:
                await callback.answer()
            return await message.edit_reply_markup(reply_markup=None)
        await callback.answer()
        if action in ('delete', 'confirm_delete'):
            playlist_id = int(args[0])
            playlist = db.execute('SELECT name FROM music_playlists WHERE id = ? AND user_id = ?',
                                  (playlist_id, user_id)).fetchone()
            if playlist is None:
                return
            if action == 'delete':
                return await message.edit_text(
                    f'Видалити плейлист «{playlist[0]}»?', parse_mode=None,
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                        menu_button(user_id, 'Так, видалити', f'confirm_delete:{playlist_id}'),
                        menu_button(user_id, 'Скасувати', f'open:{playlist_id}:0'),
                    ]]),
                )
            with db:
                db.execute('DELETE FROM music_playlist_tracks WHERE playlist_id = ?', (playlist_id,))
                db.execute('DELETE FROM music_playlists WHERE id = ? AND user_id = ?', (playlist_id, user_id))
            return await message.edit_text('Плейлист видалено.', reply_markup=home(user_id))
        if action == 'close':
            playlist_id, page = map(int, args)
            if not db.execute('SELECT 1 FROM music_playlists WHERE id = ? AND user_id = ?',
                              (playlist_id, user_id)).fetchone():
                return
            return await message.edit_text(
                'Плейлист закрито',
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    menu_button(user_id, 'Відкрити', f'open:{playlist_id}:{page}'),
                ]]),
            )
        if action == 'open':
            return await show_playlist(message, user_id, int(args[0]), int(args[1]), edit=True)
        if action == 'add':
            if not db.execute('SELECT 1 FROM music_playlists WHERE id = ? AND user_id = ?',
                              (int(args[0]), user_id)).fetchone():
                return
            return await prompt(message, user_id, ('add', int(args[0])), 'Введи виконавця й назву пісні. Наприклад, Miyagi Captain.')
        if action == 'play':
            row = db.execute('SELECT t.query FROM music_playlist_tracks t JOIN music_playlists p ON p.id = t.playlist_id '
                             'WHERE t.id = ? AND p.user_id = ?', (int(args[0]), playlist_owner)).fetchone()
            if row:
                try:
                    await search_music(message, clean_track_query(row[0]), db, owner_id)
                except TelegramBadRequest as error:
                    await report_music_error(message, owner_id, [music_error_detail(error)])
                    await message.answer(MUSIC_UNAVAILABLE)
