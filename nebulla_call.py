"""Owner-only group call using bot-token MTProto."""
import asyncio
import html
import logging
import os
import random

from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import ReplyParameters

_active = {}


async def stop_call(message):
    if not message.from_user or message.sender_chat or message.from_user.id != int(os.environ['OWNER_ID']):
        return
    event = _active.get(message.chat.id)
    if event is not None:
        event.set()
        await message.reply('🛑 Заклик зупинено.')


async def wait_or_stop(event, seconds):
    try:
        await asyncio.wait_for(event.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass
    return event.is_set()

_EMOJI = "🌸 🐈 🍒 🦋 🍀 🐼 🍓 🐬 🌙 🐝 🐸 🍉 🦊 🐢 🍋 ⭐ 🐧 🌻 🐳 🍄".split()


def ensure_call_preferences(db):
    db.execute("""CREATE TABLE IF NOT EXISTS nebulla_call_optout (
        chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
        PRIMARY KEY (chat_id, user_id)
    )""")


async def set_call_preference(message, db, enabled):
    if not message.from_user or message.from_user.is_bot or message.sender_chat:
        return
    chat_id, user_id = message.chat.id, message.from_user.id
    with db:
        ensure_call_preferences(db)
        if enabled:
            db.execute("DELETE FROM nebulla_call_optout WHERE chat_id=? AND user_id=?", (chat_id, user_id))
        else:
            db.execute("INSERT OR IGNORE INTO nebulla_call_optout VALUES (?, ?)", (chat_id, user_id))
    name = message.from_user.first_name
    if enabled:
        await message.reply(f"🔔 {name}, тебе знову включено до загальних закликів!", parse_mode=None)
    else:
        await message.reply(f"🔕 {name}, тебе більше не згадуватимуть під час закликів у цьому чаті.\n\nЩоб повернутися до закликів, напиши «рег».", parse_mode=None)


async def run_call(message, text, db):
    if (not message.from_user or message.sender_chat
            or message.from_user.id != int(os.environ["OWNER_ID"])
            or message.chat.type not in ("group", "supergroup")):
        return
    chat_id = message.chat.id
    if chat_id in _active:
        return
    event = asyncio.Event()
    _active[chat_id] = event
    try:
        from telethon import TelegramClient
        from telethon.sessions import MemorySession
        client = TelegramClient(
            MemorySession(), int(os.environ["TELEGRAM_API_ID"]),
            os.environ["TELEGRAM_API_HASH"], receive_updates=False,
        )
        try:
            await client.start(bot_token=os.environ["BOT_TOKEN"])
            users = await client.get_participants(chat_id)
        finally:
            await client.disconnect()
        ids = list(dict.fromkeys(u.id for u in users
                                 if not u.bot and not u.deleted))
        with db:
            ensure_call_preferences(db)
        excluded = {row[0] for row in db.execute(
            "SELECT user_id FROM nebulla_call_optout WHERE chat_id=?", (chat_id,)
        )}
        ids = [uid for uid in ids if uid not in excluded]
        prefix = html.escape(text.strip())
        if len(text.encode("utf-16-le")) // 2 > 3950:
            return await message.reply("Текст заклику надто довгий.")
        if event.is_set():
            return
        if not ids:
            return await message.reply("Немає учасників для заклику.")
        await message.reply(
            "📢 Розпочинаю заклик!\n\n<blockquote>!стоп — зупинити заклик</blockquote>", parse_mode="HTML"
        )
        if await wait_or_stop(event, 3.2):
            return
        for start in range(0, len(ids), 5):
            if event.is_set():
                return
            excluded = {row[0] for row in db.execute(
                "SELECT user_id FROM nebulla_call_optout WHERE chat_id=?", (chat_id,)
            )}
            batch = [uid for uid in ids[start:start + 5] if uid not in excluded]
            if not batch:
                continue
            mentions = " ".join(
                f'<a href="tg://user?id={uid}">{emoji}</a>'
                for uid, emoji in zip(batch, random.sample(_EMOJI, len(batch)))
            )
            body = f"{prefix}\n\n{mentions}" if prefix else mentions
            body += "\n\n<blockquote>!стоп — зупинити заклик</blockquote>"
            for attempt in range(2):
                if event.is_set():
                    return
                try:
                    await message.bot.send_message(
                        chat_id, body, parse_mode="HTML",
                        message_thread_id=message.message_thread_id if message.is_topic_message else None,
                        reply_parameters=ReplyParameters(message_id=message.message_id, allow_sending_without_reply=False),
                    )
                    break
                except TelegramRetryAfter as exc:
                    if attempt:
                        raise
                    if await wait_or_stop(event, exc.retry_after + 1):
                        return
            if start + 5 < len(ids):
                await asyncio.sleep(3.2)
    except Exception:
        logging.exception("Nebulla call failed")
        await message.reply("Не вдалося завершити заклик.")
    finally:
        _active.pop(chat_id, None)
