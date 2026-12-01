import re
import asyncio
import logging
import tempfile
from pathlib import Path

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import ForceReply, InlineKeyboardButton, InlineKeyboardMarkup, FSInputFile

from music_search import MUSIC_UNAVAILABLE, music_error_detail, report_music_error, search_music

COMMAND = re.compile(r'^/myplaylist(?:@\w+)?\s*$', re.IGNORECASE)
SEARCH = re.compile(r'^(?:найти|небулла\s+найди)(?:\s+|$)', re.IGNORECASE)
PAGE_SIZE = 5


def clean_track_query(value):
    return SEARCH.sub('', value.strip(), count=1).strip()


def button(text, action):
    return InlineKeyboardButton(text=text, callback_data='mpl:' + action)


def add_to_playlist_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[[button('➕ Додати в плейлист', 'pick')], [InlineKeyboardButton(text='🎛 Редагувати', callback_data='med:open')]])


def install_playlists(dp, db, owner_id):
    pending = {}
    picks = {}
    edit_slots = asyncio.Semaphore(2)
    active_editors = set()
    effects = {
        'fast': ('Прискорити 1.25×', 'atempo=1.25'),
        'slow': ('Сповільнити 0.8×', 'atempo=0.8'),
        'night': ('Nightcore', 'aresample=44100,asetrate=55125,aresample=44100'),
        'reverb': ('Slowed + Reverb', 'aresample=44100,asetrate=35280,aresample=44100,aecho=0.8:0.8:60|120:0.25|0.15'),
        '8d': ('8D Audio', 'aformat=channel_layouts=stereo,apulsator=hz=0.12:amount=0.9'),
        'bass': ('Bass Boost', 'bass=g=7:f=100,alimiter=limit=0.9'),
    }

    effect_order = ('fast', 'slow', 'night', 'reverb', 'bass', '8d')
    speed_modes = {'fast', 'slow', 'night', 'reverb'}

    def editor_keyboard(user_id, mask=0):
        rows = []
        for key in ('8d', 'fast', 'slow', 'night', 'reverb', 'bass'):
            bit = 1 << effect_order.index(key)
            rows.append([InlineKeyboardButton(text=('✅ ' if mask & bit else '▫️ ') + effects[key][0], callback_data=f'med:{user_id}:toggle:{mask}:{key}')])
        rows.append([InlineKeyboardButton(text='⬇️ Завантажити', callback_data=f'med:{user_id}:download:{mask}')])
        rows.append([InlineKeyboardButton(text='Скинути', callback_data=f'med:{user_id}:reset:{mask}'), InlineKeyboardButton(text='Закрити', callback_data=f'med:{user_id}:close:{mask}')])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    @dp.callback_query(F.data.startswith('med:'))
    async def audio_editor(callback):
        message = callback.message
        if not message or not hasattr(message, 'reply'):
            return await callback.answer()
        uid = callback.from_user.id
        if callback.data == 'med:open':
            if not message.audio:
                return await callback.answer('Аудіо недоступне.', show_alert=True)
            await callback.answer()
            return await message.reply('🎛 Редактор аудіо — обери один або кілька ефектів. Повторне натискання вимикає ефект.', reply_markup=editor_keyboard(uid))
        _, owner, action, raw_mask, *args = callback.data.split(':')
        if owner != str(uid):
            return await callback.answer('Це редактор іншого користувача.', show_alert=True)
        if not raw_mask.isdecimal() or not 0 <= int(raw_mask) < (1 << len(effect_order)):
            return await callback.answer('Відкрий редактор повторно.', show_alert=True)
        mask = int(raw_mask)
        if action in ('toggle', 'reset'):
            if action == 'reset':
                new_mask = 0
            else:
                if len(args) != 1 or args[0] not in effects:
                    return await callback.answer()
                key = args[0]
                bit = 1 << effect_order.index(key)
                new_mask = mask ^ bit
                if key in speed_modes and new_mask & bit:
                    for other in speed_modes - {key}:
                        new_mask &= ~(1 << effect_order.index(other))
            await callback.answer()
            if message.reply_markup != editor_keyboard(uid, new_mask):
                await message.edit_reply_markup(reply_markup=editor_keyboard(uid, new_mask))
            return
        if action == 'close':
            await callback.answer()
            return await message.delete()
        source = message.reply_to_message
        if action != 'download' or not source or not source.audio:
            return await callback.answer('Початкове аудіо недоступне.', show_alert=True)
        selected = [key for i, key in enumerate(effect_order) if mask & (1 << i)]
        if not selected:
            return await callback.answer('Обери хоча б один ефект.', show_alert=True)
        if len(speed_modes.intersection(selected)) > 1:
            return await callback.answer('Обери лише один режим швидкості.', show_alert=True)
        audio = source.audio
        if (audio.file_size or 0) > 20 * 1024 * 1024:
            return await callback.answer('Редактор підтримує файли до 20 МБ.', show_alert=True)
        if uid in active_editors or edit_slots.locked():
            return await callback.answer('Редактор зайнятий. Спробуй трохи пізніше.', show_alert=True)
        active_editors.add(uid)
        try:
            await callback.answer('Обробляю аудіо…')
            async with edit_slots:
                status = await message.reply('🎛 Обробляю аудіо…')
                try:
                    with tempfile.TemporaryDirectory(prefix='nebulla-edit-') as tmp:
                        src, dst = Path(tmp)/'input', Path(tmp)/'edited.mp3'
                        await callback.bot.download(audio, destination=src, timeout=60)
                        label = ' + '.join(effects[key][0] for key in selected)
                        effect = ','.join(effects[key][1] for key in selected)
                        proc = await asyncio.create_subprocess_exec('ffmpeg','-nostdin','-loglevel','error','-threads','1','-i',str(src),'-vn','-af',effect,'-ac','2','-c:a','libmp3lame','-b:a','192k','-threads','1',str(dst),stderr=asyncio.subprocess.DEVNULL)
                        try:
                            await asyncio.wait_for(proc.wait(), 120)
                        finally:
                            if proc.returncode is None:
                                proc.kill()
                                await proc.wait()
                        if proc.returncode or not dst.is_file() or not 0 < dst.stat().st_size < 49*1024*1024:
                            raise RuntimeError('Audio conversion failed')
                        short_names = {'fast':'1.25×','slow':'0.8×','night':'Nightcore','reverb':'Slowed+Reverb','bass':'Bass','8d':'8D'}
                        suffix = ' (' + '+'.join(short_names[key] for key in selected) + ')'
                        title = (audio.title or 'Аудіо')[:max(1,64-len(suffix))] + suffix
                        await message.reply_audio(FSInputFile(dst), title=title, performer=audio.performer, caption='via by @Nebulavcbot', reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button('➕ Додати в плейлист','pick')]]))
                except Exception:
                    logging.exception('Audio editor failed')
                    await message.reply('Не вдалося обробити аудіо.')
                finally:
                    try: await status.delete()
                    except Exception: pass
        finally:
            active_editors.discard(uid)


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

        if 'file_id' not in {row[1] for row in db.execute('PRAGMA table_info(music_playlist_tracks)')}:
            with db: db.execute('ALTER TABLE music_playlist_tracks ADD COLUMN file_id TEXT')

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

    def add_track(user_id, playlist_id, query, file_id=None):
        with db:
            result = db.execute(
                '''INSERT OR IGNORE INTO music_playlist_tracks (playlist_id, query, query_key, file_id)
                   SELECT id, ?, ?, ? FROM music_playlists WHERE id = ? AND user_id = ?''',
                (query, ' '.join(query.casefold().split()), file_id, playlist_id, user_id),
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
            file_id = None
            if message.audio and (not SEARCH.match(origin_text) or not query):
                query = ' — '.join(filter(None, (message.audio.performer, message.audio.title))) or 'Аудіо'
                file_id = message.audio.file_id
            if not query:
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
            picks[(message.chat.id, user_id)] = (picker.message_id, query, file_id)
            return
        if action in ('save', 'cancel'):
            key = (message.chat.id, user_id)
            selection = picks.get(key)
            if not selection or selection[0] != message.message_id:
                return await callback.answer('Цей вибір застарів. Натисни «Додати в плейлист» ще раз.', show_alert=True)
            picks.pop(key, None)
            if action == 'save':
                added = add_track(user_id, int(args[0]), selection[1], selection[2])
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
            row = db.execute('SELECT t.query, t.file_id FROM music_playlist_tracks t JOIN music_playlists p ON p.id = t.playlist_id '
                             'WHERE t.id = ? AND p.user_id = ?', (int(args[0]), playlist_owner)).fetchone()
            if row:
                try:
                    if row[1]:
                        await message.reply_audio(row[1], caption='via by @Nebulavcbot', reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button('➕ Додати в плейлист','pick')]]))
                    else:
                        await search_music(message, clean_track_query(row[0]), db, owner_id, add_to_playlist_keyboard())
                except TelegramBadRequest as error:
                    await report_music_error(message, owner_id, [music_error_detail(error)])
                    await message.answer(MUSIC_UNAVAILABLE)
