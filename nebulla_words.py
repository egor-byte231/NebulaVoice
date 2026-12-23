"""Group word-guessing game with a prewritten Ukrainian word bank."""

import asyncio
import logging
import time
import random
import sqlite3
import unicodedata
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from aiogram import F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, User
from nebulla_game_format import (pin_game_card, player_link, player_quote, send_game_card,
                                 settings_back_key, settings_with_back, unpin_game_card)
from nebulla_registration import BUSY_MESSAGE, claim_game, close_registration, open_registration, release_game

GROUPS = {"group", "supergroup"}
TITLE = "🔤 Слова"
LOBBY_SECONDS = 120
TURN_SECONDS = 60
IDLE_SECONDS = 180
TURN_CHOICES = (30, 45, 60, 90, 120)
MAX_PLAYERS = 20

WORDS = tuple(Path(__file__).with_name("words_uk.txt").read_text(encoding="utf-8").split())
WORD_SET = frozenset(WORDS)
APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "`": "'"})


def normalize(text):
    return unicodedata.normalize("NFC", text).strip().strip(".,!?…:;«»\"()").strip().casefold().translate(APOSTROPHES)


def draw_word(chat_id, previous=None):
    # Serialize draws across sessions and across forum topics in the same chat.
    with closing(sqlite3.connect("state.db", timeout=5)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS words_group_history (
            chat_id INTEGER NOT NULL,
            word TEXT NOT NULL,
            PRIMARY KEY (chat_id, word)
        )""")
        db.execute("BEGIN IMMEDIATE")
        used = {word for word, in db.execute(
            "SELECT word FROM words_group_history WHERE chat_id = ?", (chat_id,)
        )}
        available = WORD_SET - used
        if not available:
            db.execute("DELETE FROM words_group_history WHERE chat_id = ?", (chat_id,))
            available = WORD_SET - {previous}
        word = random.choice(tuple(available))
        db.execute("INSERT INTO words_group_history (chat_id, word) VALUES (?, ?)", (chat_id, word))
        return word



def turn_seconds(chat, value=None):
    with closing(sqlite3.connect("state.db", timeout=5)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS words_settings (
            chat_id INTEGER PRIMARY KEY,
            turn_seconds INTEGER NOT NULL
        )""")
        if value is not None:
            db.execute("INSERT OR REPLACE INTO words_settings VALUES (?, ?)", (chat, value))
            return value
        row = db.execute("SELECT turn_seconds FROM words_settings WHERE chat_id = ?", (chat,)).fetchone()
        return row[0] if row and row[0] in TURN_CHOICES else TURN_SECONDS


def keyboard(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=f"words:{action}") for label, action in row]
        for row in rows
    ])


LOBBY_KEYS = keyboard(
    [("➕ Вступити", "join"), ("➖ Вийти", "leave")],
    [("▶️ Почати", "start"), ("❌ Скасувати", "cancel")],
)
TURN_KEYS = keyboard([("👁 Подивитись слово", "show"), ("⏭ Пропустити слово", "skip")])


@dataclass
class Game:
    host: int
    players: dict[int, User]
    scores: dict[int, int] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    lobby_id: int = 0
    card_id: int = 0
    turn_id: int = 0
    order: list[int] = field(default_factory=list)
    word: str = ""
    index: int = 0
    deadline: float = 0
    timer: asyncio.Task | None = None
    turn_seconds: int = TURN_SECONDS
    idle_deadline: float = 0
    idle_timer: asyncio.Task | None = None

    def lobby_text(self):
        names = player_quote([self.mention(uid) for uid in self.players], html=True)
        return (f"{TITLE}\nРеєстрація · 2–{MAX_PLAYERS} гравців · 2 хв\n"
                "Ведучий побачить слово через кнопку під повідомленням ходу.\n\n"
                f"Учасники: {len(self.players)}\n{names}").rstrip()

    def mention(self, uid):
        user = self.players[uid]
        return player_link(user.full_name[:60], uid)


def install(dp, owner):
    games = {}

    def room(message):
        return message.chat.id, message.message_thread_id if message.is_topic_message else None

    async def send(bot, location, text, **kwargs):
        chat, thread = location
        return await bot.send_message(chat, text, message_thread_id=thread, **kwargs)

    async def edit(operation, *args, **kwargs):
        try:
            await operation(*args, **kwargs)
        except TelegramAPIError:
            logging.info("Could not edit Words game message", exc_info=True)

    async def admin(bot, chat, uid):
        from nebulla_admin_levels import enabled, group_permission
        if enabled(chat): return await group_permission(bot,chat,uid,minimum=3)
        if uid == owner:
            return True
        try:
            return (await bot.get_chat_member(chat, uid)).status in {"administrator", "creator"}
        except TelegramAPIError:
            return False

    async def can_manage(bot, location, game, uid):
        from nebulla_admin_levels import enabled, group_permission
        if enabled(location[0]): return await group_permission(bot,location[0],uid,'/words_stop')
        return uid == game.host or await admin(bot, location[0], uid)

    def settings_keys(selected):
        return keyboard(*[
            [(f"{'✓ ' if seconds == selected else ''}{seconds} с", f"seconds:{seconds}")]
            for seconds in TURN_CHOICES
        ])

    @dp.message(Command("words_settings"), F.chat.type.in_(GROUPS))
    async def config(message, actor=None, back=None, query=None):
        actor = actor or message.from_user
        if not actor or not await admin(message.bot, message.chat.id, actor.id):
            if query:
                return await query.answer("Налаштування доступні адміністраторам.", show_alert=True)
            return await message.answer("Налаштування доступні адміністраторам.")
        text = "⚙️ «Слова» · Тривалість ходу\nЗміни діють з наступної партії."
        markup = settings_with_back(settings_keys(turn_seconds(message.chat.id)), back)
        if query:
            await query.answer()
            return await edit(message.edit_text, text, reply_markup=markup)
        return await message.answer(text, reply_markup=markup)

    def cancel_timer(game):
        if game.timer and game.timer is not asyncio.current_task():
            game.timer.cancel()
        game.timer = None

    def schedule(location, game, seconds, operation):
        cancel_timer(game)
        game.deadline = asyncio.get_running_loop().time() + seconds

        async def run():
            await asyncio.sleep(max(0, game.deadline - asyncio.get_running_loop().time()))
            async with game.lock:
                if games.get(location) is game:
                    game.timer = None
                    await operation()

        game.timer = asyncio.create_task(run())

    async def finish(bot, location, game, title):
        cancel_timer(game)
        games.pop(location, None)
        if game.idle_timer and game.idle_timer is not asyncio.current_task():
            game.idle_timer.cancel()
        await close_registration(bot, location[0], game.lobby_id)
        if game.turn_id:
            await edit(bot.edit_message_reply_markup, chat_id=location[0], message_id=game.turn_id, reply_markup=None)
        await unpin_game_card(bot, location[0], game.card_id)
        release_game(location[0], game)
        if not game.scores:
            return await send(bot, location, title)
        ranked = sorted(game.scores, key=game.scores.get, reverse=True)
        results = player_quote([f"{game.mention(uid)} — {game.scores[uid]}" for uid in ranked], html=True)
        await send(bot, location, f"{title}\n\nРахунок\n{results}", parse_mode="HTML")

    async def advance(bot, location, game):
        uid = game.order[game.index]
        try:
            turn = await send(bot, location, f"{game.mention(uid)} пояснює слово.\n"
                                             f"Учасники мають {game.turn_seconds} с, щоб написати відгадку.",
                              parse_mode="HTML", reply_markup=TURN_KEYS)
        except TelegramAPIError:
            return await finish(bot, location, game, "Гру завершено. Бот не зміг надіслати повідомлення ходу.")
        game.turn_id = turn.message_id
        try:
            game.word = await asyncio.to_thread(draw_word, location[0])
        except sqlite3.Error:
            logging.exception("Could not draw a Words game word")
            return await finish(bot, location, game, "Гру завершено. Бот не зміг вибрати слово.")
        schedule(location, game, game.turn_seconds, lambda: resolve(bot, location, game))

    async def resolve(bot, location, game, guesser=None):
        cancel_timer(game)
        turn, game.turn_id = game.turn_id, 0
        word, game.word = game.word, ""
        game.index = (game.index + 1) % len(game.order)
        await edit(bot.edit_message_reply_markup, chat_id=location[0], message_id=turn, reply_markup=None)
        if guesser is not None:
            touch(game)
            game.scores[guesser] += 1
            text = f"✅ {game.mention(guesser)} відгадує слово <b>{word}</b> і отримує +1 бал."
        else:
            text = f"⌛ Час вичерпано. Слово — <b>{word}</b>."
        await send(bot, location, text, parse_mode="HTML")
        await advance(bot, location, game)

    def touch(game):
        game.idle_deadline = asyncio.get_running_loop().time() + IDLE_SECONDS

    async def idle_watch(bot, location, game):
        loop = asyncio.get_running_loop()
        while games.get(location) is game:
            await asyncio.sleep(max(0, game.idle_deadline - loop.time()))
            async with game.lock:
                if games.get(location) is game and loop.time() >= game.idle_deadline:
                    return await finish(bot, location, game, "🏁 Гру «Слова» завершено через 3 хвилини без активності.")

    async def leave(message, location, game):
        uid = message.from_user.id
        async with game.lock:
            if games.get(location) is not game or uid not in game.players or (game.scores and uid not in game.order):
                return await message.reply("Ви не берете участі в цій грі.")
            if not game.scores:
                del game.players[uid]
                await edit(message.bot.edit_message_text, game.lobby_text(), chat_id=location[0],
                           message_id=game.lobby_id, parse_mode="HTML", reply_markup=LOBBY_KEYS)
                return await message.reply("Ви вийшли з реєстрації «Слова».")
            removed = game.order.index(uid)
            was_current = removed == game.index
            game.order.remove(uid)
            await edit(send, message.bot, location, f"{game.mention(uid)} виходить із гри.", parse_mode="HTML")
            if not game.order:
                return await finish(message.bot, location, game, "🏁 Усі гравці вийшли з гри «Слова».")
            if removed < game.index:
                game.index -= 1
            game.index %= len(game.order)
            if was_current or len(game.order) < 2:
                cancel_timer(game)
                turn_id, game.turn_id = game.turn_id, 0
                game.word = ""
                if turn_id:
                    await edit(message.bot.edit_message_reply_markup, chat_id=location[0], message_id=turn_id, reply_markup=None)
                if len(game.order) >= 2:
                    await advance(message.bot, location, game)
                else:
                    await edit(send, message.bot, location, "Залишився один учасник. Партія завершиться за таймером неактивності.")

    @dp.message.outer_middleware()
    async def track_activity(handler, event, data):
        game = games.get(room(event))
        if (game and game.turn_id and event.from_user and not event.sender_chat
                and event.from_user.id in game.order and (
                    (event.text and not event.text.startswith("/")) or event.voice or event.photo or event.video_note
                    or event.video or event.sticker or event.animation
                )):
            touch(game)
        return await handler(event, data)

    async def start(bot, location, game):
        game.turn_seconds = turn_seconds(location[0])
        game.order = list(game.players)
        game.scores = dict.fromkeys(game.order, 0)
        await close_registration(bot, location[0], game.lobby_id)
        try:
            card = await send_game_card(bot, *location, "words")
        except TelegramAPIError:
            return await finish(bot, location, game, "Гру завершено. Бот не зміг надіслати повідомлення про початок.")
        game.card_id = card.message_id
        await pin_game_card(bot, location[0], game.card_id)
        touch(game)
        game.idle_timer = asyncio.create_task(idle_watch(bot, location, game))
        await advance(bot, location, game)

    @dp.message(Command("words"), F.chat.type.in_(GROUPS))
    async def open_game(message, actor=None):
        actor = actor or message.from_user
        if not actor or actor.is_bot:
            return
        from nebulla_chat_flags import allowed
        if not allowed(message.chat.id, "games") or not allowed(message.chat.id, "game_words"):
            return await message.answer("Гру «Слова» вимкнено в цій групі.")
        location = room(message)
        game = Game(actor.id, {actor.id: actor})
        if not claim_game(location[0], game, lambda event: leave(event, location, game)):
            return await send(message.bot, location, BUSY_MESSAGE)
        games[location] = game
        try:
            lobby = await send(message.bot, location, game.lobby_text(), parse_mode="HTML", reply_markup=LOBBY_KEYS)
        except TelegramAPIError:
            games.pop(location, None)
            release_game(location[0], game)
            raise
        game.lobby_id = lobby.message_id

        async def expire():
            async with game.lock:
                if games.get(location) is not game or game.order:
                    return
                if len(game.players) >= 2:
                    return await start(message.bot, location, game)
                await finish(message.bot, location, game, "Реєстрацію закрито: потрібно щонайменше 2 учасники.")

        await open_registration(message.bot, *location, game.lobby_id, time.monotonic() + LOBBY_SECONDS, expire)

    @dp.callback_query(F.data.startswith("words:"))
    async def callback(query):
        if not isinstance(query.message, Message):
            return await query.answer()
        location = room(query.message)
        uid = query.from_user.id
        action = query.data.removeprefix("words:")
        if action.startswith("seconds:"):
            value = action.removeprefix("seconds:")
            if value not in {str(seconds) for seconds in TURN_CHOICES}:
                return await query.answer("Недоступне значення.")
            if not await admin(query.bot, location[0], uid):
                return await query.answer("Лише адміністратори.", show_alert=True)
            selected = turn_seconds(location[0], int(value))
            await query.answer(f"Тривалість ходу: {selected} с.")
            markup = settings_with_back(settings_keys(selected), settings_back_key(query.message))
            return await edit(query.message.edit_reply_markup, reply_markup=markup)
        game = games.get(location)
        if not game:
            return await query.answer("Гру завершено.")
        mid = query.message.message_id
        async with game.lock:
            if games.get(location) is not game:
                return await query.answer("Гру завершено.")
            if action in {"show", "skip"}:
                if not game.turn_id or mid != game.turn_id or asyncio.get_running_loop().time() >= game.deadline:
                    return await query.answer("Цей хід уже закінчився.", show_alert=True)
                if uid != game.order[game.index]:
                    return await query.answer("Слово доступне лише тому, хто його пояснює.", show_alert=True)
                touch(game)
                word = game.word
                if action == "show":
                    return await query.answer(f"Ваше слово: {word}", show_alert=True)
                try:
                    new_word = await asyncio.to_thread(draw_word, location[0], word)
                except sqlite3.Error:
                    logging.exception("Could not replace a Words game word")
                    return await query.answer("Не вдалося замінити слово. Спробуйте ще раз.", show_alert=True)
                game.word = new_word
                return await query.answer(f"Ви змінили слово: {word} на {new_word}", show_alert=True)
            if game.order or mid != game.lobby_id:
                return await query.answer("Реєстрацію закрито.")
            if action == "join":
                if uid in game.players or len(game.players) >= MAX_PLAYERS:
                    return await query.answer("Ви вже в грі або всі місця зайняті.")
                game.players[uid] = query.from_user
            elif action == "leave":
                if game.players.pop(uid, None) is None:
                    return await query.answer("Ви не зареєстровані.")
            elif action in {"start", "cancel"}:
                if not await can_manage(query.bot, location, game, uid):
                    return await query.answer("Доступно організатору або адміну.")
                if action == "cancel":
                    await query.answer()
                    return await finish(query.bot, location, game, "Гру «Слова» скасовано.")
                if len(game.players) < 2:
                    return await query.answer("Потрібно щонайменше 2 гравці.")
                cancel_timer(game)
                await query.answer()
                return await start(query.bot, location, game)
            else:
                return await query.answer()
            await query.answer()
            await edit(query.message.edit_text, game.lobby_text(), parse_mode="HTML", reply_markup=LOBBY_KEYS)

    async def is_correct(message):
        game = games.get(room(message))
        if not game or not game.turn_id or not game.word or not message.from_user or message.sender_chat:
            return False
        uid = message.from_user.id
        return (uid in game.order and uid != game.order[game.index]
                and asyncio.get_running_loop().time() < game.deadline
                and normalize(message.text) == game.word)

    @dp.message(F.chat.type.in_(GROUPS), F.text, is_correct)
    async def guess(message):
        location = room(message)
        game = games.get(location)
        if not game:
            return
        async with game.lock:
            if games.get(location) is game and await is_correct(message):
                await resolve(message.bot, location, game, guesser=message.from_user.id)

    @dp.message(Command("words_stop"), F.chat.type.in_(GROUPS))
    async def stop(message):
        location = room(message)
        game = games.get(location)
        if not game or not message.from_user:
            return await send(message.bot, location, "Тут немає активної гри «Слова».")
        async with game.lock:
            if games.get(location) is not game:
                return
            if not await can_manage(message.bot, location, game, message.from_user.id):
                return await send(message.bot, location, "Завершити гру може організатор або адмін.")
            await finish(message.bot, location, game, "🏁 Гру «Слова» завершено.")

    return open_game, config
