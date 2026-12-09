"""Group word-guessing game with a prewritten Ukrainian word bank."""

import asyncio
import html
import logging
import random
import unicodedata
from dataclasses import dataclass, field

from aiogram import F
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, User

GROUPS = {"group", "supergroup"}
TITLE = "🔤 Слова"
LOBBY_SECONDS = 120
TURN_SECONDS = 60
MAX_PLAYERS = 20

WORDS = """
абрикос автобус акваріум альбом апельсин аркуш арфа балкон банан барабан
башта бджола берег береза бібліотека блискавка блокнот борщ бочка браслет
будильник буряк білка валіза ведмідь велосипед вентилятор весло виделка
виноград вишня вогнище вокзал вовк водоспад волейбол вулкан вікно галерея
гамак гаманець гарбуз гвинт глибина глина глобус гніздо годинник голка
горобець горіх гроза груша губка гусак гітара двері дзеркало дим диван
диригент дисплей дощ дракон драбина дятел екран ескалатор жирафа журнал
жук замок парасолька зебра зірка зошит зубр кавун калина календар камін
камера канат капелюх картопля карусель каструля кінотеатр кит клавіатура
ключ ковдра ковзанка козак колодязь компас конверт конструктор коридор
корона кошик кран крокодил кропива кухоль лава ластівка лелека лимон
лис ліхтар ліфт літак ліжко ложка лопата лось луна магніт маяк медуза
метелик метро миша мило млин молоток монета море морозиво міст місяць
навушники намет намисто небо ножиці ножик носоріг окуляри олівець острів
павич павук палац пальма паркан паровоз пасіка печера печиво піаніно
пінгвін пісок піч плакат планшет пляшка подушка пожежник полиця помідор
поштівка праска причал пряник пустеля радіо ракета равлик райдуга
речення рибалка риба ринок ріжок ромашка рукавиця рушник рюкзак сад
самокат санчата свічка серветка скарб скейтборд скрипка слон смородина
сніговик собака сова соняшник степ стежка стілець сходи театр телефон
телескоп тигр торт трактор тролейбус туман тюлень тюльпан удочка
узбережжя фартух феєрверк флейта фонтан футбол халат хамелеон хатина
хмара холодильник цегла цукерка чайник чайка черепаха черешня чобіт
човен шапка шахи шишка шкарпетка шоколад шпак штори щітка яблуко якір
""".split()


def normalize(text):
    return unicodedata.normalize("NFC", text).strip().strip(".,!?…:;«»\"()").strip().casefold()


def keyboard(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=f"words:{action}") for label, action in row]
        for row in rows
    ])


LOBBY_KEYS = keyboard(
    [("➕ Вступити", "join"), ("➖ Вийти", "leave")],
    [("▶️ Почати", "start"), ("❌ Скасувати", "cancel")],
)
TURN_KEYS = keyboard([("⏭ Пропустити слово", "skip")])


@dataclass
class Game:
    host: int
    players: dict[int, User]
    scores: dict[int, int] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    lobby_id: int = 0
    turn_id: int = 0
    order: list[int] = field(default_factory=list)
    words: list[str] = field(default_factory=list)
    index: int = 0
    deadline: float = 0
    timer: asyncio.Task | None = None

    def lobby_text(self):
        names = "\n".join(user.full_name[:60] for user in self.players.values())
        return (f"{TITLE}\nРеєстрація · 2–{MAX_PLAYERS} гравців · 2 хв\n"
                "Відкрийте Nebulla в особистих повідомленнях і натисніть Start, щоб отримувати слова.\n\n"
                f"Учасники: {len(self.players)}\n{names}").rstrip()

    def mention(self, uid):
        user = self.players[uid]
        label = f"@{user.username}" if user.username else user.full_name[:60]
        return f'<a href="tg://user?id={uid}">{html.escape(label)}</a>'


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

    async def can_manage(bot, location, game, uid):
        if uid in {game.host, owner}:
            return True
        try:
            return (await bot.get_chat_member(location[0], uid)).status in {"administrator", "creator"}
        except TelegramAPIError:
            return False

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
        if game.turn_id:
            await edit(bot.edit_message_reply_markup, chat_id=location[0], message_id=game.turn_id, reply_markup=None)
        await edit(bot.edit_message_text, title, chat_id=location[0], message_id=game.lobby_id)
        if not game.order:
            return
        ranked = sorted(game.order, key=game.scores.get, reverse=True)
        results = "\n".join(f"{game.mention(uid)} — {game.scores[uid]}" for uid in ranked)
        await send(bot, location, f"{title}\n\nРахунок\n{results}", parse_mode="HTML")

    async def advance(bot, location, game):
        while game.index < len(game.order):
            uid = game.order[game.index]
            word = game.words[game.index]
            try:
                await bot.send_message(uid, f"{TITLE}\nТвоє слово — {word.upper()}\n\n"
                                           "Опиши його в групі своїми словами. Не називай слово або його форми.")
            except (TelegramBadRequest, TelegramForbiddenError):
                await send(bot, location, f"{game.mention(uid)}, бот не зміг надіслати тобі слово в особисті повідомлення. "
                                          "Хід пропущено.", parse_mode="HTML")
                game.index += 1
                continue
            try:
                turn = await send(bot, location, f"{TITLE} · {game.index + 1}/{len(game.order)}\n\n"
                                                f"{game.mention(uid)}, опиши слово в чаті. "
                                                f"Решта учасників мають {TURN_SECONDS} с, щоб написати відгадку.",
                                  parse_mode="HTML", reply_markup=TURN_KEYS)
            except TelegramAPIError:
                return await finish(bot, location, game, "Гру завершено. Бот не зміг надіслати повідомлення ходу.")
            game.turn_id = turn.message_id
            schedule(location, game, TURN_SECONDS, lambda: resolve(bot, location, game, timed_out=True))
            return
        await finish(bot, location, game, "🏁 Гру «Слова» завершено.")

    async def resolve(bot, location, game, guesser=None, timed_out=False):
        cancel_timer(game)
        turn, game.turn_id = game.turn_id, 0
        word = game.words[game.index]
        game.index += 1
        await edit(bot.edit_message_reply_markup, chat_id=location[0], message_id=turn, reply_markup=None)
        if guesser is not None:
            game.scores[guesser] += 1
            text = f"✅ {game.mention(guesser)} відгадує слово <b>{word}</b> і отримує +1 бал."
        elif timed_out:
            text = f"⌛ Час вичерпано. Слово — <b>{word}</b>."
        else:
            text = f"⏭ Хід пропущено. Слово — <b>{word}</b>."
        await send(bot, location, text, parse_mode="HTML")
        await advance(bot, location, game)

    async def start(bot, location, game):
        game.order = list(game.players)
        game.scores = dict.fromkeys(game.order, 0)
        game.words = random.sample(WORDS, len(game.order))
        await edit(bot.edit_message_text, f"{TITLE}\nГра триває. /words_stop — завершити.",
                   chat_id=location[0], message_id=game.lobby_id)
        await advance(bot, location, game)

    @dp.message(Command("words"), F.chat.type.in_(GROUPS))
    async def open_game(message, actor=None):
        actor = actor or message.from_user
        if not actor or actor.is_bot:
            return
        location = room(message)
        if location in games:
            return await send(message.bot, location, "«Слова» вже відкрито тут.")
        game = Game(actor.id, {actor.id: actor})
        games[location] = game
        try:
            lobby = await send(message.bot, location, game.lobby_text(), reply_markup=LOBBY_KEYS)
        except TelegramAPIError:
            games.pop(location, None)
            raise
        game.lobby_id = lobby.message_id

        async def expire():
            if len(game.players) >= 2:
                return await start(message.bot, location, game)
            await finish(message.bot, location, game, "Реєстрацію закрито: потрібно щонайменше 2 учасники.")

        schedule(location, game, LOBBY_SECONDS, expire)

    @dp.callback_query(F.data.startswith("words:"))
    async def callback(query):
        if not isinstance(query.message, Message):
            return await query.answer()
        location = room(query.message)
        game = games.get(location)
        if not game:
            return await query.answer("Гру завершено.")
        uid = query.from_user.id
        action = query.data.removeprefix("words:")
        mid = query.message.message_id
        async with game.lock:
            if games.get(location) is not game:
                return await query.answer("Гру завершено.")
            if action == "skip":
                if not game.turn_id or mid != game.turn_id:
                    return await query.answer("Цей хід уже закінчився.")
                if uid != game.order[game.index]:
                    return await query.answer("Слово може пропустити гравець, який його описує.")
                await query.answer()
                return await resolve(query.bot, location, game)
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
            await edit(query.message.edit_text, game.lobby_text(), reply_markup=LOBBY_KEYS)

    async def is_correct(message):
        game = games.get(room(message))
        if not game or not game.turn_id or not message.from_user or message.sender_chat:
            return False
        uid = message.from_user.id
        return (uid in game.players and uid != game.order[game.index]
                and asyncio.get_running_loop().time() < game.deadline
                and normalize(message.text) == game.words[game.index])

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

    return open_game
