"""Group-only Truth or Dare, using the prewritten Ukrainian prompt banks."""

import asyncio
import json
import logging
import random
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from aiogram import F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

GROUPS = {"group", "supergroup"}
TURN_LIMIT = 3
STRIKE_LIMIT = 3
MAX_PLAYERS = 20
LOBBY_SECONDS = 120
VOTE_SECONDS = 30
TITLE = "🎲 Правда чи дія"
INFO = "ℹ️ Інформація"
SETTINGS = "⚙️ Налаштування"
ROOT = Path(__file__).parent
ICONS = {"truth": "💬 Правда", "dare": "⚡ Дія"}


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
    pause: int = 60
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
                chat, replacement.voting, replacement.pause, replacement.replacements, replacement.mature,
            ))
            return replacement
        row = db.execute(
            "SELECT voting, pause, replacements, mature FROM truth_dare_settings WHERE chat = ?", (chat,)
        ).fetchone()
        return Rules(bool(row[0]), row[1], row[2], bool(row[3])) if row else Rules()


@dataclass
class Player:
    name: str
    turns: int = 0
    strikes: int = 0
    paused_until: float = 0

    def on_pause(self, now):
        if self.paused_until > now:
            return True
        if self.paused_until:
            self.paused_until = 0
            self.strikes = 0
        return False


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
    kind: str = ""
    replacements: int = 0
    voters: set = field(default_factory=set)
    votes: dict = field(default_factory=dict)
    timer: asyncio.Task | None = None

    @property
    def current(self):
        return self.queue[0]

    def lobby_text(self):
        names = "\n".join(player.name for player in self.players.values())
        return f"{TITLE}\nРеєстрація · 2–{MAX_PLAYERS} гравців · 2 хв\nУчасники: {len(self.players)}\n{names}".rstrip()

    def info_text(self):
        if self.phase == "waiting":
            heading = "Чекаємо на повернення гравців після паузи."
            upcoming = self.queue
        else:
            heading = f"Зараз ходить: {self.players[self.current].name}"
            upcoming = self.queue[1:]
        now = time.monotonic()
        names = " → ".join(self.players[uid].name for uid in upcoming if not self.players[uid].on_pause(now))
        lines = [TITLE, heading, f"Далі: {names or '—'}", "", "Штрафи · ходи"]
        for player in self.players.values():
            paused = int(player.paused_until - now + 0.999) if player.on_pause(now) else 0
            suffix = f" · пауза {paused} с" if paused else ""
            lines.append(f"{player.name} — {player.strikes}/{STRIKE_LIMIT} · {player.turns}/{TURN_LIMIT}{suffix}")
        return "\n".join(lines)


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
        if game.phase != "lobby":
            if game.message:
                await quietly(bot.edit_message_reply_markup, chat_id=chat, message_id=game.message, reply_markup=None)
            await quietly(bot.unpin_chat_message, chat, message_id=game.panel)
        await quietly(bot.edit_message_text, text, chat_id=chat, message_id=game.panel)

    async def next_turn(bot, room, game):
        if not game.queue:
            return await finish(bot, room, game, "🏁 Правда чи дія завершено. Усі зіграли по 3 ходи.")
        now = time.monotonic()
        for _ in range(len(game.queue)):
            player = game.players[game.current]
            if not player.on_pause(now):
                break
            game.queue.append(game.queue.pop(0))
        else:
            game.phase = "waiting"
            delay = min(game.players[uid].paused_until for uid in game.queue) - now
            schedule(game, room, delay, lambda: next_turn(bot, room, game))
            return await send(bot, room, "⏳ Наступний хід почнеться після повернення гравця з паузи.")
        player = game.players[game.current]
        msg = await send(bot, room, f"ВАШ ХІД, {player.name}\nОберіть «Правда» або «Дія».",
                         reply_markup=CHOICE_KEYS)
        game.message = msg.message_id
        game.replacements = game.rules.replacements
        game.phase = "choice"

    async def prompt(bot, room, game, kind, replacements):
        if not game.decks[kind]:
            return False
        label = "🔞 Правда" if game.decks[kind][-1].get("adult") else ICONS[kind]
        text = f"{label}\n\n{game.decks[kind][-1]['text']}\n\nНадішліть відповідь реплаєм на це повідомлення."
        markup = keyboard([("🔄 Замінити", "replace")]) if replacements and len(game.decks[kind]) > 1 else None
        msg = await send(bot, room, text, reply_markup=markup)
        old = game.message
        game.decks[kind].pop()
        game.message = msg.message_id
        game.replacements = replacements
        game.kind = kind
        game.phase = "answer"
        await quietly(bot.edit_message_reply_markup, chat_id=room[0], message_id=old, reply_markup=None)
        return True

    async def resolve(bot, room, game, rejected=False):
        cancel_timer(game)
        if game.phase == "vote":
            await quietly(bot.edit_message_reply_markup, chat_id=room[0], message_id=game.message, reply_markup=None)
        uid = game.queue.pop(0)
        player = game.players[uid]
        player.turns += 1
        if player.turns < TURN_LIMIT:
            game.queue.append(uid)
        if rejected:
            player.strikes += 1
            text = f"❌ Відповідь не зараховано. {player.name} отримує штраф ({player.strikes}/{STRIKE_LIMIT})."
            if player.strikes == STRIKE_LIMIT:
                player.paused_until = time.monotonic() + game.rules.pause
                text += f" Пауза — {game.rules.pause} с."
        else:
            text = "✅ Відповідь зараховано."
        await quietly(send, bot, room, text)
        await next_turn(bot, room, game)

    async def tally(bot, room, game):
        # A tie or no votes accepts the answer. Only a negative majority penalizes.
        negative = sum(vote == "no" for vote in game.votes.values())
        await resolve(bot, room, game, rejected=negative > len(game.votes) - negative)

    def settings_keys(current):
        return keyboard(
            [(f"Перевірка відповіді · {'увімкнено' if current.voting else 'вимкнено'}", "voting")],
            [(f"Пауза після вилучення · {current.pause} с", "pause")],
            [(f"Замін за хід · {current.replacements}", "replacements")],
            [(f"Питання 18+ · {'увімкнено' if current.mature else 'вимкнено'}", "mature")],
        )

    async def show_settings(message):
        await message.answer(f"{SETTINGS} «Правда чи дія»\nЗміни діють з наступного старту.",
                             reply_markup=settings_keys(rules(message.chat.id)))

    @dp.message(Command("truthdaresettings"), F.chat.type.in_(GROUPS))
    async def config(message):
        if message.from_user and await admin(message.bot, message.chat.id, message.from_user.id):
            return await show_settings(message)
        await message.answer("Налаштування доступні адміністраторам.")

    @dp.message(Command("truthdare"), F.chat.type.in_(GROUPS))
    async def open_game(message, actor=None):
        actor = actor or message.from_user
        if not actor or actor.is_bot:
            return
        room = key(message)
        if room in games:
            return await message.answer("«Правда чи дія» вже відкрита тут.")
        game = Game(actor.id, players={actor.id: Player(actor.full_name[:60])})
        games[room] = game
        try:
            msg = await send(message.bot, room, game.lobby_text(), reply_markup=LOBBY_KEYS)
        except TelegramAPIError:
            games.pop(room, None)
            raise
        game.panel = msg.message_id
        schedule(game, room, LOBBY_SECONDS, lambda: finish(
            message.bot, room, game, "Реєстрацію закрито. /truthdare — відкрити знову."
        ))

    @dp.callback_query(F.data.startswith("td:"))
    async def callback(query):
        if not isinstance(query.message, Message):
            return await query.answer()
        room = key(query.message)
        chat = room[0]
        uid = query.from_user.id
        action = query.data[3:]
        if action in {"settings", "voting", "pause", "replacements", "mature"}:
            if not await admin(query.bot, chat, uid):
                return await query.answer("Лише адміністратори.", show_alert=True)
            await query.answer()
            if action == "settings":
                return await show_settings(query.message)
            current = rules(chat)
            times = {30: 60, 60: 120, 120: 300, 300: 30}
            update = {
                "voting": not current.voting if action == "voting" else current.voting,
                "pause": times.get(current.pause, 60) if action == "pause" else current.pause,
                "replacements": (current.replacements + 1) % 4 if action == "replacements" else current.replacements,
                "mature": not current.mature if action == "mature" else current.mature,
            }
            return await quietly(query.message.edit_reply_markup, reply_markup=settings_keys(rules(chat, Rules(**update))))

        game = games.get(room)
        if game is None:
            return await query.answer("Гру завершено.")
        mid = query.message.message_id
        async with game.lock:
            if games.get(room) is not game:
                return await query.answer("Гру завершено.")
            if game.phase == "lobby" and mid == game.panel:
                if action == "join":
                    if uid in game.players or len(game.players) >= MAX_PLAYERS:
                        return await query.answer("Ви вже в грі або всі місця зайняті.")
                    game.players[uid] = Player(query.from_user.full_name[:60])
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
                        await query.bot.pin_chat_message(chat, mid, disable_notification=True)
                    except TelegramAPIError:
                        return await query.answer("Дайте боту право закріплювати повідомлення.", show_alert=True)
                    cancel_timer(game)
                    game.queue = list(game.players)
                    game.rules = rules(chat)
                    for kind, bank in BANKS.items():
                        game.decks[kind] = [entry for entry in bank if game.rules.mature or not entry.get("adult")]
                        random.shuffle(game.decks[kind])
                    await query.answer()
                    game.phase = "waiting"
                    await quietly(query.message.edit_text, f"{TITLE}\nГра триває. /truthdarestop — завершити.",
                                  reply_markup=INFO_KEYS)
                    return await next_turn(query.bot, room, game)
                else:
                    return await query.answer()
                await query.answer()
                return await quietly(query.message.edit_text, game.lobby_text(), reply_markup=LOBBY_KEYS)

            if action == "info" and mid == game.panel and game.phase != "lobby":
                await query.answer()
                return await send(query.bot, room, game.info_text())
            if mid != game.message:
                return await query.answer("Цей хід уже закінчився.")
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
                return await prompt(query.bot, room, game, game.kind, game.replacements - 1)
            await query.answer("Ця кнопка вже неактивна.")

    def is_game_reply(message):
        if not message.from_user or message.sender_chat or not message.reply_to_message:
            return False
        game = games.get(key(message))
        return bool(game and game.phase == "answer" and message.from_user.id == game.current
                    and message.reply_to_message.message_id == game.message
                    and not (message.text or "").startswith("/"))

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
            now = time.monotonic()
            voters = {uid for uid, player in game.players.items()
                      if uid != game.current and not player.on_pause(now)}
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

    @dp.message(Command("truthdarestop"), F.chat.type.in_(GROUPS))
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
            await message.answer("🏁 Гру «Правда чи дія» завершено.")

    return open_game
