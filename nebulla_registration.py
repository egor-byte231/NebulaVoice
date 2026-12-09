"""Shared registration countdown, pin and /extend routing for Nebulla games."""

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from aiogram import F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command


NOTICE_INTERVAL = 30
EXTENSION = 30


@dataclass
class Registration:
    bot: object
    chat: int
    thread: int | None
    message_id: int
    deadline: float
    expire: Callable[[], Awaitable[None]]
    notify: Callable[[str], Awaitable[None]] | None = None
    save_deadline: Callable[[float], None] | None = None
    task: asyncio.Task | None = None
    pin_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pinned: bool = False

    @property
    def key(self):
        return id(self.bot), self.chat, self.message_id

    @property
    def active(self):
        return _open.get(self.key) is self

    async def notice(self, text):
        if self.notify:
            await self.notify(text)
        else:
            await self.bot.send_message(self.chat, text, message_thread_id=self.thread)

    async def countdown(self):
        next_notice = time.monotonic() + NOTICE_INTERVAL
        while self.active:
            now = time.monotonic()
            if now >= self.deadline:
                await self.expire()
                return
            if now >= next_notice:
                next_notice += NOTICE_INTERVAL * (int((now - next_notice) // NOTICE_INTERVAL) + 1)
                try:
                    await self.notice(f"⏳ До кінця реєстрації залишилось {math.ceil(self.deadline - now)} с.")
                except TelegramAPIError:
                    logging.info("Could not send game registration countdown to %s", self.chat)
            await asyncio.sleep(max(0, min(next_notice, self.deadline) - time.monotonic()))


_open: dict[tuple[int, int, int], Registration] = {}


async def open_registration(bot, chat, thread, message_id, deadline, expire, *, notify=None, save_deadline=None):
    entry = Registration(bot, chat, thread, message_id, deadline, expire, notify, save_deadline)
    async with entry.pin_lock:
        _open[entry.key] = entry
        entry.task = asyncio.create_task(entry.countdown())
        try:
            await bot.pin_chat_message(chat, message_id, disable_notification=True)
            entry.pinned = True
        except TelegramAPIError:
            logging.info("Could not pin game registration %s/%s", chat, message_id)


async def close_registration(bot, chat, message_id):
    entry = _open.pop((id(bot), chat, message_id), None)
    if entry is None:
        return
    if entry.task and entry.task is not asyncio.current_task():
        entry.task.cancel()
    async with entry.pin_lock:
        if entry.pinned:
            try:
                await bot.unpin_chat_message(chat, message_id=message_id)
            except TelegramAPIError:
                logging.info("Could not unpin game registration %s/%s", chat, message_id)


def install(dp):
    @dp.shutdown()
    async def clear_registration_pins(bot):
        entries = [entry for entry in _open.values() if entry.bot is bot]
        for entry in entries:
            await close_registration(bot, entry.chat, entry.message_id)

    @dp.message(Command("extend"), F.chat.type.in_({"group", "supergroup"}))
    async def extend(message):
        thread = message.message_thread_id if message.is_topic_message else None
        now = time.monotonic()
        entries = [entry for entry in _open.values()
                   if entry.bot is message.bot and entry.chat == message.chat.id
                   and entry.thread == thread and now < entry.deadline]
        replied = message.reply_to_message
        if replied:
            target = next((entry for entry in entries if entry.message_id == replied.message_id), None)
        else:
            target = entries[0] if len(entries) == 1 else None
        if target is None:
            if entries:
                return await message.reply("Відповідай командою /extend на повідомлення потрібної реєстрації.")
            return await message.reply("Тут немає відкритої реєстрації.")
        deadline = target.deadline + EXTENSION
        if target.save_deadline:
            target.save_deadline(deadline)
        target.deadline = deadline
        await target.notice("⏳ Реєстрацію продовжено на 30 секунд.")
