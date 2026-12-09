"""Telegram HTML formatting shared by game registration messages."""

from html import escape


def player_link(name, uid=None):
    name = escape(str(name))
    return f'<a href="tg://user?id={int(uid)}">{name}</a>' if uid and int(uid) > 0 else name


def player_quote(lines, *, html=False):
    body = "\n".join(lines) or "Поки немає"
    return "<blockquote expandable>" + (body if html else escape(body)) + "</blockquote>"
