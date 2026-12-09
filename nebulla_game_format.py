"""Telegram HTML formatting shared by game registration messages."""

from html import escape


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
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    label = "⬅️ До меню гри" if nested else "⬅️ Назад"
    if nested and action.endswith(":lobby_back"):
        label = "⬅️ До реєстрації"
    return InlineKeyboardMarkup(inline_keyboard=[
        *markup.inline_keyboard, [InlineKeyboardButton(text=label, callback_data=action)]
    ])
