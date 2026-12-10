"""Owner-only group call using bot-token MTProto."""
import asyncio
import html
import logging
import os
import random

from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import ReplyParameters

_active = set()
_EMOJI = "🌸 🐈 🍒 🦋 🍀 🐼 🍓 🐬 🌙 🐝 🐸 🍉 🦊 🐢 🍋 ⭐ 🐧 🌻 🐳 🍄".split()


async def run_call(message, text):
    if (not message.from_user or message.sender_chat
            or message.from_user.id != int(os.environ["OWNER_ID"])
            or message.chat.type not in ("group", "supergroup")):
        return
    chat_id = message.chat.id
    if chat_id in _active:
        return
    _active.add(chat_id)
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
        prefix = html.escape(text.strip())
        if len(text.encode("utf-16-le")) // 2 > 4000:
            return await message.reply("Текст заклику надто довгий.")
        if not ids:
            return await message.reply("Немає учасників для заклику.")
        await message.reply(
            f"📢 Розпочинаю заклик!\n\n👥 Учасників до згадування: {len(ids)}"
        )
        await asyncio.sleep(3.2)
        for start in range(0, len(ids), 5):
            batch = ids[start:start + 5]
            mentions = " ".join(
                f'<a href="tg://user?id={uid}">{emoji}</a>'
                for uid, emoji in zip(batch, random.sample(_EMOJI, len(batch)))
            )
            body = f"{prefix}\n\n{mentions}" if prefix else mentions
            for attempt in range(2):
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
                    await asyncio.sleep(exc.retry_after + 1)
            if start + 5 < len(ids):
                await asyncio.sleep(3.2)
    except Exception:
        logging.exception("Nebulla call failed")
        await message.reply("Не вдалося завершити заклик.")
    finally:
        _active.discard(chat_id)
