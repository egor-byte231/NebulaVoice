"""Group-only Truth or Dare, using the prewritten Ukrainian prompt banks."""

import asyncio
import html
import json
import logging
import time
import random
import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path

from aiogram import F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, User
from nebulla_game_format import (game_card_keyboard, pin_game_card, player_link, player_quote, send_game_card,
                                 settings_back_key, settings_with_back, unpin_game_card)
from nebulla_registration import (BUSY_MESSAGE, claim_game, close_registration,
                                  open_registration, release_game)

GROUPS = {"group", "supergroup"}
TURN_LIMIT = 10
STRIKE_LIMIT = 3
MAX_PLAYERS = 20
LOBBY_SECONDS = 120
VOTE_SECONDS = 30
MODE_VOTE_SECONDS = 15
CHOICE_SECONDS = 60
UNLIMITED = -1
REPLACEMENT_OPTIONS = (UNLIMITED, 0, 1, 2, 3)
TITLE = "🎲 Правда чи дія"
INFO = "ℹ️ Інформація"
SETTINGS = "⚙️ Налаштування"
ROOT = Path(__file__).parent
ICONS = {"truth": "💬 Правда", "dare": "⚡ Дія"}
MODES = {"bot": "🤖 Бот", "players": "👥 Користувачі"}


def load_bank(filename):
    return json.loads((ROOT / filename).read_text(encoding="utf-8"))


BANKS = {"truth": load_bank("truth_questions.json"), "dare": load_bank("dare_tasks.json")}


def keyboard(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=f"td:{action}") for label, action in row]
        for row in rows
    ])


@dataclass(frozen=True)
class Rules:
    voting: bool = True
    replacements: int = 1
    mature: bool = True


def rules(chat, replacement=None):
    with sqlite3.connect("state.db", timeout=5) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS truth_dare_settings (
            chat INTEGER PRIMARY KEY, voting INTEGER, pause INTEGER,
            replacements INTEGER, mature INTEGER
        )""")
        if replacement is not None:
            db.execute("INSERT OR REPLACE INTO truth_dare_settings VALUES (?, ?, ?, ?, ?)", (
                chat, replacement.voting, 1, replacement.replacements, replacement.mature,
            ))
            return replacement
        row = db.execute(
            "SELECT voting, replacements, mature FROM truth_dare_settings WHERE chat = ?", (chat,)
        ).fetchone()
        return Rules(bool(row[0]), row[1], bool(row[2])) if row else Rules()


@dataclass
class Player:
    name: str
    turns: int = 0
    strikes: int = 0
    skip_next: bool = False

    @classmethod
    def from_user(cls, user: User):
        return cls(user.full_name[:60])


@dataclass
class Game:
    host: int
    players: dict = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    phase: str = "lobby"
    panel: int = 0
    message: int = 0
    queue: list = field(default_factory=list)
    rules: Rules = field(default_factory=Rules)
    decks: dict = field(default_factory=dict)
    mode: str = "bot"
    askers: dict = field(default_factory=dict)
    mode_votes: dict = field(default_factory=dict)
    mode_deadline: float = 0
    kind: str = ""
    prompt_text: str = ""
    replacements: int = 0
    voters: set = field(default_factory=set)
    votes: dict = field(default_factory=dict)
    timer: asyncio.Task | None = None

    @property
    def current(self):
        return self.queue[0]

    def mention(self, uid):
        return player_link(self.players[uid].name, uid)

    @property
    def asker(self):
        return self.askers[self.current]

    def lobby_text(self):
        names = player_quote([self.mention(uid) for uid in self.players], html=True)
        return f"{TITLE}\nРеєстрація · 2–{MAX_PLAYERS} гравців · 2 хв\nУчасники: {len(self.players)}\n{names}".rstrip()

    def info_text(self):
        if self.phase == "mode":
            return f"{TITLE}\nТриває голосування за того, хто задаватиме завдання."
        upcoming = [self.mention(uid) for uid in self.queue[1:]]
        queue = player_quote(upcoming, html=True) if upcoming else "—"
        scores = []
        for uid, player in self.players.items():
            suffix = " · пропустить наступний хід" if player.skip_next else ""
            scores.append(f"{self.mention(uid)} — {player.strikes}/{STRIKE_LIMIT} · {player.turns}/{TURN_LIMIT}{suffix}")
        return (f"{TITLE}\nЗараз ходить: {self.mention(self.current)}\nДалі\n{queue}\n\n"
                f"Штрафи · ходи\n{player_quote(scores, html=True)}")


LOBBY_KEYS = keyboard(
    [("➕ Вступити", "join"), ("➖ Вийти", "leave")],
    [("▶️ Почати", "start"), ("❌ Скасувати", "cancel")],
    [(SETTINGS, "settings")],
)
INFO_KEYS = keyboard([(INFO, "info")])
CHOICE_KEYS = keyboard([(ICONS["truth"], "truth"), (ICONS["dare"], "dare")])
VOTE_KEYS = keyboard([("✅ Зарахувати", "yes"), ("❌ Не зарахувати", "no")])


def install(dp, owner):
    games = {}

    def key(message):
        return message.chat.id, message.message_thread_id if message.is_topic_message else None

    async def admin(bot, chat, user):
        from nebulla_admin_levels import enabled, group_permission
        if enabled(chat): return await group_permission(bot,chat,user,minimum=3)
        if user == owner:
            return True
        try:
            return (await bot.get_chat_member(chat, user)).status in {"administrator", "creator"}
        except TelegramAPIError:
            return False

    async def send(bot, room, text, **kwargs):
        chat, thread = room
        return await bot.send_message(chat, text, message_thread_id=thread, **kwargs)

    async def quietly(operation, *args, **kwargs):
        try:
            await operation(*args, **kwargs)
        except TelegramAPIError:
            logging.info("Could not update Truth or Dare message", exc_info=True)

    def cancel_timer(game):
        if game.timer and game.timer is not asyncio.current_task():
            game.timer.cancel()
        game.timer = None

    def schedule(game, room, delay, operation):
        cancel_timer(game)

        async def run():
            await asyncio.sleep(delay)
            async with game.lock:
                if games.get(room) is game:
                    game.timer = None
                    await operation()

        game.timer = asyncio.create_task(run())

    async def finish(bot, room, game, text):
        cancel_timer(game)
        games.pop(room, None)
        chat, _ = room
        if game.phase == "lobby":
            await close_registration(bot, chat, game.panel)
        else:
            if game.message:
                await quietly(bot.edit_message_reply_markup, chat_id=chat, message_id=game.message, reply_markup=None)
            await unpin_game_card(bot, chat, game.panel)
            await quietly(bot.edit_message_reply_markup, chat_id=chat, message_id=game.panel,
                          reply_markup=game_card_keyboard("truth-or-dare"))
        release_game(chat, game)
        await quietly(send, bot, room, text)

    def count_turn(game):
        uid = game.queue.pop(0)
        player = game.players[uid]
        player.turns += 1
        if player.turns < TURN_LIMIT:
            game.queue.append(uid)
        return player

    async def next_turn(bot, room, game):
        while game.queue and game.players[game.current].skip_next:
            uid = game.current
            player = count_turn(game)
            player.skip_next = False
            player.strikes = 0
            await quietly(send, bot, room,
                          f"⏭ {game.mention(uid)} пропускає хід через штрафи. Ходи: {player.turns}/{TURN_LIMIT}.",
                          parse_mode="HTML")
        if not game.queue:
            return await finish(bot, room, game, f"🏁 Правда чи дія завершено. У всіх по {TURN_LIMIT} ходів.")
        msg = await send(bot, room, f"{game.mention(game.current)}, оберіть «Правда» або «Дія».\n"
                         f"Якщо не оберете за {CHOICE_SECONDS} с, бот вибере випадково.",
                         reply_markup=CHOICE_KEYS, parse_mode="HTML")
        game.message = msg.message_id
        game.replacements = game.rules.replacements
        game.phase = "choice"
        schedule(game, room, CHOICE_SECONDS,
                 lambda: prompt(bot, room, game, random.choice(tuple(ICONS)), game.replacements))

    def mode_keys(game):
        votes = list(game.mode_votes.values())
        return keyboard(
            [(f"{label} · {votes.count(mode)}", f"mode_{mode}") for mode, label in MODES.items()],
            [("🗳 Мій голос", "mode_mine")],
        )

    async def close_mode_vote(bot, room, game):
        votes = list(game.mode_votes.values())
        if votes.count("players") > votes.count("bot"):
            game.mode = "players"
            order = game.queue
            game.askers = dict(zip(order, order[-1:] + order[:-1]))
            game.queue = order[1:] + order[:1]
        await quietly(
            bot.edit_message_text,
            f"🗳 Хто задаватиме завдання?\n🤖 Бот: {votes.count('bot')}\n"
            f"👥 Користувачі: {votes.count('players')}\n\nОбрано: {MODES[game.mode]}",
            chat_id=room[0], message_id=game.message,
        )
        await next_turn(bot, room, game)

    async def start_mode_vote(bot, room, game):
        game.rules = rules(room[0])
        lobby_id = game.panel
        panel = await send_game_card(bot, *room, "truth-or-dare", rows=INFO_KEYS.inline_keyboard)
        try:
            msg = await send(bot, room, "🗳 Хто задаватиме питання та дії? Голосування триває 15 секунд.",
                             reply_markup=mode_keys(game))
        except TelegramAPIError:
            await quietly(bot.delete_message, room[0], panel.message_id)
            raise
        game.queue = list(game.players)
        game.phase = "mode"
        game.panel = panel.message_id
        game.message = msg.message_id
        game.mode_deadline = asyncio.get_running_loop().time() + MODE_VOTE_SECONDS
        schedule(game, room, MODE_VOTE_SECONDS, lambda: close_mode_vote(bot, room, game))
        await close_registration(bot, room[0], lobby_id)
        await pin_game_card(bot, room[0], game.panel)

    async def expire_lobby(bot, room, game):
        if len(game.players) >= 2:
            try:
                return await start_mode_vote(bot, room, game)
            except TelegramAPIError:
                return await finish(bot, room, game, "Не вдалося почати гру. Перевірте права бота й відкрийте /game знову.")
        await finish(bot, room, game, "Реєстрацію закрито: потрібно щонайменше 2 гравці.")

    async def deliver_prompt(bot, room, game, label, content, replacements, asker=None):
        task = "Питання для вас" if game.kind == "truth" else "Дія для вас"
        author = f"\nЗадав: {game.mention(asker)}" if asker is not None else ""
        instruction = ("Виконайте дію й надішліть результат реплаєм на це повідомлення бота."
                       if game.kind == "dare" else "Надішліть відповідь реплаєм на це повідомлення бота.")
        text = (f"{label}\n\n{game.mention(game.current)}, {task.lower()}:\n<blockquote>{html.escape(content)}</blockquote>{author}"
                f"\n\n{instruction}")
        markup = keyboard([("🔄 Замінити", "replace")]) if replacements else None
        msg = await send(bot, room, text, reply_markup=markup, parse_mode="HTML")
        cancel_timer(game)
        old, game.message = game.message, msg.message_id
        game.replacements = replacements
        game.prompt_text = content
        game.phase = "answer"
        await quietly(bot.edit_message_reply_markup, chat_id=room[0], message_id=old, reply_markup=None)

    async def prompt(bot, room, game, kind, replacements):
        game.kind = kind
        if game.mode == "players":
            task = "питання" if kind == "truth" else "дію"
            msg = await send(bot, room,
                             f"{game.mention(game.asker)}, задайте {task} для {game.mention(game.current)}. "
                             "Надішліть завдання реплаєм на це повідомлення бота.", parse_mode="HTML")
            cancel_timer(game)
            old, game.message = game.message, msg.message_id
            game.replacements = replacements
            game.phase = "ask"
            return await quietly(bot.edit_message_reply_markup, chat_id=room[0], message_id=old, reply_markup=None)

        deck = game.decks.setdefault(kind, [])
        if not deck:
            deck.extend(entry for entry in BANKS[kind] if game.rules.mature or not entry.get("adult"))
            random.shuffle(deck)
            if len(deck) > 1 and game.phase == "answer" and deck[-1]["text"] == game.prompt_text:
                deck[-1], deck[0] = deck[0], deck[-1]
        entry = deck[-1]
        label = "🔞 Правда" if entry.get("adult") else ICONS[kind]
        await deliver_prompt(bot, room, game, label, entry["text"], replacements)
        deck.pop()

    async def resolve(bot, room, game, rejected=False):
        cancel_timer(game)
        if game.phase == "vote":
            await quietly(bot.edit_message_reply_markup, chat_id=room[0], message_id=game.message, reply_markup=None)
        uid = game.current
        player = count_turn(game)
        if rejected:
            player.strikes += 1
            text = f"❌ Відповідь не зараховано. {game.mention(uid)} отримує штраф ({player.strikes}/{STRIKE_LIMIT})."
            if player.strikes == STRIKE_LIMIT and player.turns < TURN_LIMIT:
                player.skip_next = True
                text += " Наступний хід буде пропущено."
        else:
            text = "✅ Відповідь зараховано."
        await quietly(send, bot, room, text, parse_mode="HTML")
        await next_turn(bot, room, game)

    async def tally(bot, room, game):
        # A tie or no votes accepts the answer. Only a negative majority penalizes.
        negative = sum(vote == "no" for vote in game.votes.values())
        await resolve(bot, room, game, rejected=negative > len(game.votes) - negative)

    settings_text = (f"{SETTINGS} «Правда чи дія»\nЗа 3 штрафи гравець пропускає 1 хід."
                     "\nЗміни діють з наступного старту.")

    def replacement_label(value):
        return "Безкінечно" if value == UNLIMITED else str(value)

    def settings_keys(current):
        return keyboard(
            [(f"Перевірка відповіді · {'увімкнено' if current.voting else 'вимкнено'}", "voting")],
            [(f"Заміна питання чи дії за хід · {replacement_label(current.replacements)}", "replacements")],
            [(f"Питання 18+ від бота · {'увімкнено' if current.mature else 'вимкнено'}", "mature")],
        )

    def replacement_keys(current):
        choices = [
            (f"{'✓ ' if value == current.replacements else ''}{replacement_label(value)}", f"replacement:{value}")
            for value in REPLACEMENT_OPTIONS
        ]
        return keyboard([choices[0]], choices[1:], [("⬅️ Назад", "settings_home")])

    @dp.message(Command("dare_settings"), F.chat.type.in_(GROUPS))
    async def config(message, actor=None, back=None, query=None):
        actor = actor or message.from_user
        if not actor or not await admin(message.bot, message.chat.id, actor.id):
            if query:
                return await query.answer("Налаштування доступні адміністраторам.", show_alert=True)
            return await message.answer("Налаштування доступні адміністраторам.")
        markup = settings_with_back(settings_keys(rules(message.chat.id)), back)
        if query:
            await query.answer()
            return await quietly(message.edit_text, settings_text, reply_markup=markup)
        return await message.answer(settings_text, reply_markup=markup)

    async def leave(message, room, game):
        uid = message.from_user.id
        async with game.lock:
            if games.get(room) is not game or uid not in game.players:
                return await message.reply("Ви не берете участі в цій грі.")
            link = game.mention(uid)
            if game.phase == "lobby":
                del game.players[uid]
                await quietly(message.bot.edit_message_text, game.lobby_text(), chat_id=room[0],
                              message_id=game.panel, parse_mode="HTML", reply_markup=LOBBY_KEYS)
                return await message.reply("Ви вийшли з реєстрації «Правда чи дія».")
            was_current = bool(game.queue and game.current == uid)
            was_asker = game.phase == "ask" and game.asker == uid
            del game.players[uid]
            if uid in game.queue:
                game.queue.remove(uid)
            game.voters.discard(uid)
            game.votes.pop(uid, None)
            game.mode_votes.pop(uid, None)
            await quietly(send, message.bot, room, f"{link} виходить із гри.", parse_mode="HTML")
            if len(game.players) < 2:
                return await finish(message.bot, room, game, "🏁 Гру «Правда чи дія» завершено: залишилося менше двох учасників.")
            if game.phase == "mode":
                return await quietly(message.bot.edit_message_reply_markup, chat_id=room[0],
                                     message_id=game.message, reply_markup=mode_keys(game))
            if game.mode == "players":
                order = list(game.players)
                game.askers = dict(zip(order, order[-1:] + order[:-1]))
            if was_current:
                cancel_timer(game)
                await quietly(message.bot.edit_message_reply_markup, chat_id=room[0],
                              message_id=game.message, reply_markup=None)
                return await next_turn(message.bot, room, game)
            if was_asker:
                return await prompt(message.bot, room, game, game.kind, game.replacements)
            if game.phase == "vote" and game.votes.keys() == game.voters:
                await tally(message.bot, room, game)

    @dp.message(Command("dare"), F.chat.type.in_(GROUPS))
    async def open_game(message, actor=None):
        actor = actor or message.from_user
        if not actor or actor.is_bot:
            return
        from nebulla_chat_flags import allowed
        if not allowed(message.chat.id, "games") or not allowed(message.chat.id, "game_truthdare"):
            return await message.answer("Гру «Правда чи дія» вимкнено в цій групі.")
        room = key(message)
        game = Game(actor.id, players={actor.id: Player.from_user(actor)})
        if not claim_game(room[0], game, lambda event: leave(event, room, game)):
            return await send(message.bot, room, BUSY_MESSAGE)
        games[room] = game
        try:
            msg = await send(message.bot, room, game.lobby_text(), parse_mode="HTML", reply_markup=LOBBY_KEYS)
        except TelegramAPIError:
            games.pop(room, None)
            release_game(room[0], game)
            raise
        game.panel = msg.message_id
        async def expire():
            async with game.lock:
                if games.get(room) is game and game.phase == "lobby":
                    await expire_lobby(message.bot, room, game)

        await open_registration(message.bot, *room, game.panel, time.monotonic() + LOBBY_SECONDS, expire)

    @dp.callback_query(F.data.startswith("td:"))
    async def callback(query):
        if not isinstance(query.message, Message):
            return await query.answer()
        room = key(query.message)
        chat = room[0]
        uid = query.from_user.id
        action = query.data[3:]
        if action in {"voting", "replacements", "mature", "settings_home"} or action.startswith("replacement:"):
            if not await admin(query.bot, chat, uid):
                return await query.answer("Лише адміністратори.", show_alert=True)
            back = settings_back_key(query.message)
            current = rules(chat)
            if action == "replacements":
                await query.answer()
                markup = settings_with_back(replacement_keys(current), back, nested=True)
                return await quietly(query.message.edit_text,
                                     "🔄 Заміна питання чи дії за хід", reply_markup=markup)
            if action.startswith("replacement:"):
                option = action.removeprefix("replacement:")
                if option not in {str(value) for value in REPLACEMENT_OPTIONS}:
                    return await query.answer("Недоступне значення.")
                current = rules(chat, replace(current, replacements=int(option)))
            elif action in {"voting", "mature"}:
                current = rules(chat, replace(current, **{action: not getattr(current, action)}))
            markup = settings_with_back(settings_keys(current), back)
            await query.answer()
            return await quietly(query.message.edit_text, settings_text, reply_markup=markup)

        game = games.get(room)
        if game is None:
            return await query.answer("Гру завершено.")
        mid = query.message.message_id
        async with game.lock:
            if games.get(room) is not game:
                return await query.answer("Гру завершено.")
            if game.phase == "lobby" and mid == game.panel:
                if action == "settings":
                    return await config(query.message, actor=query.from_user, back="td:lobby_back", query=query)
                if action == "lobby_back":
                    if not await admin(query.bot, chat, uid):
                        return await query.answer("Лише адміністратори.", show_alert=True)
                    await query.answer()
                    return await quietly(query.message.edit_text, game.lobby_text(),
                                         parse_mode="HTML", reply_markup=LOBBY_KEYS)
                if action == "join":
                    if uid in game.players or len(game.players) >= MAX_PLAYERS:
                        return await query.answer("Ви вже в грі або всі місця зайняті.")
                    game.players[uid] = Player.from_user(query.from_user)
                elif action == "leave":
                    if game.players.pop(uid, None) is None:
                        return await query.answer("Ви не зареєстровані.")
                elif action in {"start", "cancel"}:
                    if uid != game.host and not await admin(query.bot, chat, uid):
                        return await query.answer("Лише організатор або адміністратор.")
                    if action == "cancel":
                        await query.answer()
                        return await finish(query.bot, room, game, "Гру скасовано.")
                    if len(game.players) < 2:
                        return await query.answer("Потрібно щонайменше 2 гравці.")
                    try:
                        await start_mode_vote(query.bot, room, game)
                    except TelegramAPIError:
                        return await query.answer("Не вдалося відкрити голосування. Спробуйте ще раз.", show_alert=True)
                    return await query.answer()
                else:
                    return await query.answer()
                await query.answer()
                return await quietly(query.message.edit_text, game.lobby_text(), parse_mode="HTML", reply_markup=LOBBY_KEYS)

            if action == "info" and mid == game.panel and game.phase != "lobby":
                await query.answer()
                return await send(query.bot, room, game.info_text(), parse_mode="HTML")
            if mid != game.message:
                return await query.answer("Цей хід уже закінчився.")
            if game.phase == "mode" and action in {"mode_bot", "mode_players", "mode_mine"}:
                if asyncio.get_running_loop().time() >= game.mode_deadline:
                    return await query.answer("Голосування завершено.")
                if uid not in game.players:
                    return await query.answer("Голосують лише зареєстровані гравці.")
                if action == "mode_mine":
                    mode = game.mode_votes.get(uid)
                    return await query.answer(f"Ваш голос: {MODES[mode]}" if mode else "Ви ще не голосували.", show_alert=True)
                mode = action.removeprefix("mode_")
                if game.mode_votes.get(uid) == mode:
                    return await query.answer(f"Ваш голос: {MODES[mode]}")
                game.mode_votes[uid] = mode
                await query.answer(f"Ваш голос: {MODES[mode]}")
                return await quietly(query.message.edit_reply_markup, reply_markup=mode_keys(game))
            if action in {"yes", "no"} and game.phase == "vote":
                if uid not in game.voters or uid in game.votes:
                    return await query.answer("Цей голос недоступний або вже врахований.")
                game.votes[uid] = action
                await query.answer("Голос враховано.")
                if game.votes.keys() == game.voters:
                    await tally(query.bot, room, game)
                return
            if not game.queue or uid != game.current:
                return await query.answer("Зараз хід іншого гравця.")
            if action in ICONS and game.phase == "choice":
                await query.answer()
                return await prompt(query.bot, room, game, action, game.replacements)
            if action == "replace" and game.phase == "answer" and game.replacements:
                await query.answer()
                remaining = game.replacements if game.replacements == UNLIMITED else game.replacements - 1
                return await prompt(query.bot, room, game, game.kind, remaining)
            await query.answer("Ця кнопка вже неактивна.")

    def is_game_reply(message):
        if not message.from_user or message.sender_chat or not message.reply_to_message:
            return False
        game = games.get(key(message))
        if not game or message.reply_to_message.message_id != game.message:
            return False
        if (message.text or "").startswith("/"):
            return False
        if game.phase == "ask":
            return message.from_user.id == game.asker and bool((message.text or "").strip())
        return game.phase == "answer" and message.from_user.id == game.current

    @dp.message(F.chat.type.in_(GROUPS), F.text | F.photo | F.video | F.animation | F.document |
                F.voice | F.video_note | F.audio | F.sticker, is_game_reply)
    async def answer(message):
        room = key(message)
        game = games.get(room)
        if game is None:
            return
        async with game.lock:
            if games.get(room) is not game or not is_game_reply(message):
                return
            if game.phase == "ask":
                content = message.text.strip()
                if len(content) > 3000:
                    return await message.reply("Скоротіть завдання до 3000 символів і відповідайте на повідомлення бота.")
                return await deliver_prompt(message.bot, room, game, ICONS[game.kind],
                                            content, game.replacements, asker=game.asker)
            voters = set(game.players) - {game.current}
            old = game.message
            if game.rules.voting and voters:
                vote = await message.reply("🗳 Зарахувати відповідь? Інші гравці мають 30 с.", reply_markup=VOTE_KEYS)
                game.voters = voters
                game.votes.clear()
                game.message = vote.message_id
                game.phase = "vote"
                schedule(game, room, VOTE_SECONDS, lambda: tally(message.bot, room, game))
            await quietly(message.bot.edit_message_reply_markup, chat_id=room[0], message_id=old, reply_markup=None)
            if game.phase == "answer":
                await resolve(message.bot, room, game)

    @dp.message(Command("dare_stop"), F.chat.type.in_(GROUPS))
    async def stop(message):
        room = key(message)
        game = games.get(room)
        if not game or not message.from_user:
            return await message.answer("Тут немає активної гри «Правда чи дія».")
        async with game.lock:
            if games.get(room) is not game:
                return
            uid = message.from_user.id
            if uid != game.host and not await admin(message.bot, room[0], uid):
                return await message.answer("Завершити гру може організатор або адміністратор.")
            await finish(message.bot, room, game, "🏁 Гру «Правда чи дія» завершено.")

    return open_game, config
