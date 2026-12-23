"""Three-round group game in which players guess their own characters."""

import asyncio
import html
import re
import time
import unicodedata
from dataclasses import dataclass, field

from aiogram import F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from nebulla_game_format import (pin_game_card, player_link, player_quote, send_game_card,
                                 settings_back_key, settings_with_back, unpin_game_card)
from nebulla_registration import (BUSY_MESSAGE, claim_game, close_registration,
                                  open_registration, release_game)
from whoami_categories import CATEGORIES, choose_characters, enabled_categories, set_category

GROUPS = {"group", "supergroup"}
ROUNDS = 3
MAX_PLAYERS = 20


def kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=f"wa:{action}") for label, action in row]
        for row in rows
    ])


LOBBY_KEYS = kb(
    [("➕ Вступити", "join"), ("➖ Вийти", "leave")],
    [("▶️ Почати", "start"), ("❌ Скасувати", "stop")],
    [("⚙️ Категорії", "settings")],
)
TURN_KEYS = kb([("⏭ Пропустити хід", "skip")])


def normalized(text):
    text = unicodedata.normalize("NFKC", text).casefold().translate(str.maketrans("", "", "'’ʼ"))
    return " ".join(re.findall(r"[^\W_]+", text))


@dataclass
class Game:
    host: int
    players: dict[int, User] = field(default_factory=dict)
    scores: dict[int, int] = field(default_factory=dict)
    departed: set[int] = field(default_factory=set)
    order: list[int] = field(default_factory=list)
    characters: list[dict] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    lobby_id: int = 0
    card_id: int = 0
    turn_id: int = 0
    index: int = 0

    @property
    def current(self):
        return self.order[self.index % len(self.order)]

    @property
    def character(self):
        return self.characters[self.index]["name"]

    def link(self, uid):
        return player_link(self.players[uid].full_name[:60], uid)

    def lobby_text(self):
        names = player_quote([self.link(uid) for uid in self.players], html=True)
        return ("🎭 Хто я?\nРеєстрація: 2–20 гравців.\nВідкрийте бота в ЛС перед вступом.\n"
                f"Учасники: {len(self.players)}\n{names}")


def install(dp, owner):
    games = {}

    def room(message):
        return message.chat.id, message.message_thread_id if message.is_topic_message else None

    async def send(bot, location, text, **kwargs):
        return await bot.send_message(location[0], text, message_thread_id=location[1], **kwargs)

    async def admin(bot, chat, uid):
        from nebulla_admin_levels import enabled, group_permission
        if enabled(chat): return await group_permission(bot,chat,uid,minimum=3)
        if uid == owner:
            return True
        try:
            return (await bot.get_chat_member(chat, uid)).status in {"administrator", "creator"}
        except TelegramAPIError:
            return False

    async def edit(operation, *args, **kwargs):
        try:
            await operation(*args, **kwargs)
        except TelegramAPIError:
            pass

    def settings(chat):
        enabled = enabled_categories(chat)
        return kb(*[[((("✅ " if category in enabled else "❌ ") + category), f"cat:{index}")]
                    for index, category in enumerate(CATEGORIES)])

    async def finish(bot, location, game, title):
        games.pop(location, None)
        await close_registration(bot, location[0], game.lobby_id)
        if game.turn_id:
            await edit(bot.edit_message_reply_markup, chat_id=location[0], message_id=game.turn_id, reply_markup=None)
        await unpin_game_card(bot, location[0], game.card_id)
        release_game(location[0], game)
        if not game.order:
            return await send(bot, location, title)
        ranked = sorted(game.order, key=game.scores.get, reverse=True)
        best = max((game.scores[uid] for uid in ranked if uid not in game.departed), default=-1)
        winners = [game.link(uid) for uid in ranked if game.scores[uid] == best and uid not in game.departed]
        heading = "🏆 Переможець" if len(winners) == 1 else "🏆 Спільна перемога"
        scores = [f"{game.link(uid)} — {game.scores[uid]}" for uid in ranked]
        leaders = f"\n\n{heading}\n{player_quote(winners, html=True)}" if winners else ""
        await send(bot, location, f"{title}{leaders}\n\nБали\n{player_quote(scores, html=True)}", parse_mode="HTML")

    async def next_turn(bot, location, game):
        while game.index < len(game.characters) and game.current in game.departed:
            game.index += 1
        if game.index == len(game.characters):
            return await finish(bot, location, game, "🏁 Гру «Хто я?» завершено.")
        round_index, offset = divmod(game.index, len(game.order))
        if all(uid in game.departed for uid in game.order[:offset]):
            first = round_index * len(game.order)
            failed = []
            for uid in game.order:
                if uid in game.departed:
                    continue
                roles = [f"{game.link(other)} — {html.escape(game.characters[first + i]['name'])}"
                         for i, other in enumerate(game.order) if other != uid and other not in game.departed]
                try:
                    await bot.send_message(uid, f"🎭 Хто я? · Раунд {round_index + 1}/{ROUNDS}\n"
                                                f"Персонажі інших гравців\n{player_quote(roles, html=True)}",
                                           parse_mode="HTML")
                except TelegramAPIError:
                    failed.append(game.link(uid))
            if failed:
                await send(bot, location, "Деякі гравці не отримали повідомлення з персонажами. "
                                          "Підказки можна давати в групі.\n" + player_quote(failed, html=True),
                           parse_mode="HTML")
        turn = await send(bot, location, f"🎭 Хто я? · Раунд {round_index + 1}/{ROUNDS}\n"
                                         f"Хід: {game.link(game.current)}\n\n"
                                         "Став запитання в чаті. Інші відповідають «так» або «ні».\n"
                                         "Щоб відгадати, напиши ім’я свого персонажа повністю у звичайному "
                                         "повідомленні, наприклад «Я думаю, що я [ім’я персонажа]». "
                                         "Якщо ім’я є в повідомленні, бот зарахує +1 бал.\n"
                                         "Хід без таймера. Можна відгадати або натиснути «Пропустити хід».",
                          parse_mode="HTML", reply_markup=TURN_KEYS)
        game.turn_id = turn.message_id

    async def resolve(bot, location, game, correct):
        uid, character, turn = game.current, html.escape(game.character), game.turn_id
        game.turn_id = 0
        game.index += 1
        await edit(bot.edit_message_reply_markup, chat_id=location[0], message_id=turn, reply_markup=None)
        if correct:
            game.scores[uid] += 1
            text = f"✅ {game.link(uid)} відгадує: <b>{character}</b>. +1 бал."
        else:
            text = f"⏭ {game.link(uid)} пропускає хід. Персонаж — <b>{character}</b>."
        await send(bot, location, text, parse_mode="HTML")
        await next_turn(bot, location, game)

    @dp.message(Command("whoamisettings"), F.chat.type.in_(GROUPS))
    async def config(message, actor=None, back=None, query=None):
        actor = actor or message.from_user
        if not actor or not await admin(message.bot, message.chat.id, actor.id):
            if query:
                return await query.answer("Лише адміністратори.", show_alert=True)
            return await message.answer("Лише адміністратори.")
        text = "⚙️ Категорії гри Хто я?"
        markup = settings_with_back(settings(message.chat.id), back)
        if query:
            await query.answer()
            return await edit(message.edit_text, text, reply_markup=markup)
        return await message.answer(text, reply_markup=markup)

    async def leave(message, location, game):
        uid = message.from_user.id
        async with game.lock:
            if games.get(location) is not game or uid not in game.players or uid in game.departed:
                return await message.reply("Ви не берете участі в цій грі.")
            if not game.order:
                del game.players[uid]
                await edit(message.bot.edit_message_text, game.lobby_text(), chat_id=location[0],
                           message_id=game.lobby_id, parse_mode="HTML", reply_markup=LOBBY_KEYS)
                return await message.reply("Ви вийшли з реєстрації «Хто я?».")
            game.departed.add(uid)
            await edit(send, message.bot, location, f"{game.link(uid)} виходить із гри.", parse_mode="HTML")
            if game.turn_id and uid == game.current:
                await edit(message.bot.edit_message_reply_markup, chat_id=location[0], message_id=game.turn_id,
                           reply_markup=None)
                game.turn_id = 0
                game.index += 1
                await next_turn(message.bot, location, game)

    @dp.message(Command("whoami"), F.chat.type.in_(GROUPS))
    async def open_game(message, actor=None):
        actor = actor or message.from_user
        if not actor or actor.is_bot:
            return
        from nebulla_chat_flags import allowed
        if not allowed(message.chat.id, "games") or not allowed(message.chat.id, "game_whoami"):
            return await message.answer("Гру «Хто я?» вимкнено в цій групі.")
        location = room(message)
        game = Game(actor.id)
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
                if games.get(location) is game and not game.order:
                    await finish(message.bot, location, game, "Реєстрацію завершено. Запустіть /whoami знову.")

        await open_registration(message.bot, *location, game.lobby_id, time.monotonic() + 120, expire)

    @dp.callback_query(F.data.startswith("wa:"))
    async def callback(query: CallbackQuery):
        if not isinstance(query.message, Message):
            return await query.answer()
        location = room(query.message)
        chat, uid, action = location[0], query.from_user.id, query.data[3:]
        if action.startswith("cat:"):
            if not await admin(query.bot, chat, uid):
                return await query.answer("Лише адміністратори.", show_alert=True)
            suffix = action[4:]
            if not suffix.isdecimal() or int(suffix) >= len(CATEGORIES):
                return await query.answer("Невідома категорія.")
            category = CATEGORIES[int(suffix)]
            try:
                set_category(chat, category, category not in enabled_categories(chat))
            except ValueError:
                return await query.answer("Залиште хоча б одну категорію.", show_alert=True)
            await query.answer()
            markup = settings_with_back(settings(chat), settings_back_key(query.message))
            return await edit(query.message.edit_reply_markup, reply_markup=markup)
        game = games.get(location)
        if not game:
            return await query.answer("Гру завершено.")
        async with game.lock:
            if games.get(location) is not game:
                return await query.answer("Гру завершено.")
            mid = query.message.message_id
            if action == "skip":
                if not game.turn_id or mid != game.turn_id:
                    return await query.answer("Цей хід уже закінчився.")
                if uid != game.current:
                    return await query.answer("Пропустити може лише той, чий зараз хід.", show_alert=True)
                await query.answer()
                return await resolve(query.bot, location, game, correct=False)
            if game.order or mid != game.lobby_id:
                return await query.answer("Реєстрацію закрито.")
            if action == "settings":
                return await config(query.message, actor=query.from_user, back="wa:lobby_back", query=query)
            if action == "lobby_back":
                if not await admin(query.bot, chat, uid):
                    return await query.answer("Лише адміністратори.", show_alert=True)
                await query.answer()
                return await edit(query.message.edit_text, game.lobby_text(), parse_mode="HTML", reply_markup=LOBBY_KEYS)
            if action == "join":
                if uid in game.players or len(game.players) >= MAX_PLAYERS:
                    return await query.answer("Ви вже в грі або всі місця зайняті.")
                try:
                    await query.bot.send_message(uid, "🎭 Ви приєднуєтесь до гри «Хто я?»")
                except TelegramAPIError:
                    return await query.answer("Спочатку відкрийте бота в ЛС та натисніть Start.", show_alert=True)
                game.players[uid] = query.from_user
            elif action == "leave":
                if game.players.pop(uid, None) is None:
                    return await query.answer("Ви не зареєстровані.")
            elif action in {"start", "stop"}:
                if uid != game.host and not await admin(query.bot, chat, uid):
                    return await query.answer("Лише організатор або адміністратор.")
                if action == "stop":
                    await query.answer()
                    return await finish(query.bot, location, game, "Гру «Хто я?» скасовано.")
                if len(game.players) < 2:
                    return await query.answer("Потрібно мінімум 2 гравці.")
                try:
                    game.characters = choose_characters(chat, len(game.players) * ROUNDS)
                except ValueError:
                    return await query.answer("Замало персонажів. Увімкніть більше категорій.", show_alert=True)
                game.order = list(game.players)
                game.scores = dict.fromkeys(game.order, 0)
                await query.answer()
                await close_registration(query.bot, chat, game.lobby_id)
                try:
                    card = await send_game_card(query.bot, *location, "whoami")
                except TelegramAPIError:
                    return await finish(query.bot, location, game, "Гру завершено. Бот не зміг надіслати повідомлення про початок.")
                game.card_id = card.message_id
                await pin_game_card(query.bot, chat, game.card_id)
                return await next_turn(query.bot, location, game)
            else:
                return await query.answer()
            await query.answer()
            await edit(query.message.edit_text, game.lobby_text(), parse_mode="HTML", reply_markup=LOBBY_KEYS)

    async def matches_character(message):
        game = games.get(room(message))
        if not game or not game.turn_id or not message.from_user or message.sender_chat:
            return False
        if message.from_user.id != game.current or message.text.startswith("/"):
            return False
        answer = normalized(game.character)
        return {"matched_turn": game.turn_id} if answer and f" {answer} " in f" {normalized(message.text)} " else False

    @dp.message(F.chat.type.in_(GROUPS), F.text, matches_character)
    async def guess(message, matched_turn):
        location = room(message)
        game = games.get(location)
        if not game:
            return
        async with game.lock:
            if games.get(location) is game and game.turn_id == matched_turn:
                await resolve(message.bot, location, game, correct=True)

    @dp.message(Command("whoamistop"), F.chat.type.in_(GROUPS))
    async def stop(message):
        location = room(message)
        game = games.get(location)
        if not game or not message.from_user:
            return
        async with game.lock:
            if games.get(location) is not game:
                return
            uid = message.from_user.id
            if uid != game.host and not await admin(message.bot, location[0], uid):
                return await message.answer("Завершити гру може організатор або адмін.")
            await finish(message.bot, location, game, "🏁 Гру «Хто я?» завершено.")

    return open_game, config
