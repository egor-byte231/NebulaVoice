"""Shared Telegram formatting and reference cards for Nebulla games."""

import logging
from html import escape

from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def player_link(name, uid=None):
    name = escape(str(name))
    return f'<a href="tg://user?id={int(uid)}">{name}</a>' if uid and int(uid) > 0 else name


def player_quote(lines, *, html=False):
    body = "\n".join(lines) or "Поки немає"
    return "<blockquote expandable>" + (body if html else escape(body)) + "</blockquote>"


def settings_back_key(message):
    if message.reply_markup:
        for row in message.reply_markup.inline_keyboard:
            for button in row:
                action = button.callback_data
                if action and (action.startswith("gamepick:return:") or action in {"td:lobby_back", "wa:lobby_back"}):
                    return action
    return None


def settings_with_back(markup, action, *, nested=False):
    if not action:
        return markup
    label = "⬅️ До меню гри" if nested else "⬅️ Назад"
    if nested and action.endswith(":lobby_back"):
        label = "⬅️ До реєстрації"
    return InlineKeyboardMarkup(inline_keyboard=[
        *markup.inline_keyboard, [InlineKeyboardButton(text=label, callback_data=action)]
    ])


GAME_DOCS = "https://nebulla-mafia.duckdns.org/games/"
GAME_TITLES = {
    "mafia": "Мафія",
    "whoami": "Хто я?",
    "truth-or-dare": "Правда чи дія",
    "words": "Слова",
}
GAME_COMMANDS = {
    "mafia": (
        ("/mafiagame", "відкрити реєстрацію"),
        ("/mafiasettings", "змінити правила й таймери (адмін)"),
        ("/mafiaprofile", "переглянути свій рейтинг і статистику"),
        ("/lastword текст", "надіслати останнє слово в ЛС після вибуття, якщо його ввімкнено"),
        ("/stop", "зупинити гру (адмін) або скасувати реєстрацію (організатор)"),
        ("/mafiabug опис", "повідомити про помилку"),
        ("/start", "приєднатися в ЛС, якщо відкрив посилання з реєстрації"),
        ("/mafiatest або /mafia", "відкрити тестове меню (власник бота)"),
        ("/mafiainvites", "керувати запрошеннями в ЛС (власник бота)"),
    ),
    "whoami": (
        ("/whoami", "відкрити реєстрацію"),
        ("/whoamisettings", "вибрати категорії персонажів (адмін)"),
        ("/whoamistop", "завершити гру (організатор або адмін)"),
    ),
    "truth-or-dare": (
        ("/dare", "відкрити реєстрацію"),
        ("/dare_settings", "змінити перевірку, кількість замін і питання 18+ (адмін)"),
        ("/dare_stop", "завершити гру (організатор або адмін)"),
    ),
    "words": (
        ("/words", "відкрити реєстрацію"),
        ("/words_settings", "змінити тривалість ходу (адмін)"),
        ("/words_stop", "завершити гру (організатор або адмін)"),
    ),
}
COMMON_COMMANDS = (
    ("/game", "відкрити меню ігор"),
    ("/extend", "додати 30 секунд до відкритої реєстрації"),
    ("/leave", "вийти з реєстрації або партії"),
    ("/help", "відкрити довідку бота"),
)


def game_card_keyboard(game, rows=()):
    return InlineKeyboardMarkup(inline_keyboard=[
        *rows,
        [InlineKeyboardButton(text="📖 Документація", url=f"{GAME_DOCS}{game}.html")],
    ])


async def send_game_card(bot, chat, thread, game, *, rows=()):
    lines = ["Команди гри", *(f"{command} — {description}" for command, description in
                              (*COMMON_COMMANDS, *GAME_COMMANDS[game]))]
    title = f"🎲 <b>{GAME_TITLES[game]}</b>\nГра розпочалась."
    return await bot.send_message(chat, f"{title}\n\n{player_quote(lines)}", message_thread_id=thread,
                                  reply_markup=game_card_keyboard(game, rows), parse_mode="HTML")


_pinned_cards: set[tuple[int, int, int]] = set()


async def pin_game_card(bot, chat, message_id):
    try:
        await bot.pin_chat_message(chat, message_id, disable_notification=True)
        _pinned_cards.add((id(bot), chat, message_id))
    except TelegramAPIError:
        logging.info("Could not pin game card %s/%s", chat, message_id)


async def unpin_game_card(bot, chat, message_id):
    if message_id:
        _pinned_cards.discard((id(bot), chat, message_id))
        try:
            await bot.unpin_chat_message(chat, message_id=message_id)
        except TelegramAPIError:
            logging.info("Could not unpin game card %s/%s", chat, message_id)


async def unpin_game_cards(bot):
    cards = [(chat, message_id) for bot_id, chat, message_id in _pinned_cards if bot_id == id(bot)]
    for chat, message_id in cards:
        await unpin_game_card(bot, chat, message_id)
