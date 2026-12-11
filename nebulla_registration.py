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
from aiogram.types import Message

from nebulla_game_format import unpin_game_cards


NOTICE_INTERVAL = 30
EXTENSION = 30
BUSY_MESSAGE = "У цій групі вже відкрита реєстрація або триває партія. Дочекайтеся її завершення."
_active_games: dict[int, tuple[object, Callable[[Message], Awaitable[None]]]] = {}


def game_active(chat):
    return chat in _active_games


def claim_game(chat, game, leave):
    if chat in _active_games:
        return False
    _active_games[chat] = game, leave
    return True


def release_game(chat, game):
    active = _active_games.get(chat)
    if active and active[0] is game:
        del _active_games[chat]


@dataclass
class Registration:
    bot: object
    chat: int
    thread: int | None
    message_id: int
    deadline: float
    expire: Callable[[], Awaitable[None]]
    notify: Callable[[str], Awaitable[Message]] | None = None
    save_deadline: Callable[[float], None] | None = None
    message_ids: list[int] = field(default_factory=list)
    save_messages: Callable[[], None] | None = None
    task: asyncio.Task | None = None
    io_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pinned: bool = False

    @property
    def key(self):
        return id(self.bot), self.chat, self.message_id

    @property
    def active(self):
        return _open.get(self.key) is self

    async def send_and_track(self, operation):
        async with self.io_lock:
            if not self.active:
                return
            message = await operation()
            self.message_ids.append(message.message_id)
            if self.save_messages:
                self.save_messages()

    async def notice(self, text):
        if self.notify:
            await self.send_and_track(lambda: self.notify(text))
        else:
            await self.send_and_track(
                lambda: self.bot.send_message(self.chat, text, message_thread_id=self.thread)
            )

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


async def open_registration(bot, chat, thread, message_id, deadline, expire, *,
                            notify=None, save_deadline=None, message_ids=None, save_messages=None):
    entry = Registration(
        bot, chat, thread, message_id, deadline, expire, notify, save_deadline,
        message_ids if message_ids is not None else [], save_messages,
    )
    async with entry.io_lock:
        _open[entry.key] = entry
        entry.task = asyncio.create_task(entry.countdown())
        try:
            await bot.pin_chat_message(chat, message_id, disable_notification=True)
            entry.pinned = True
        except TelegramAPIError:
            logging.info("Could not pin game registration %s/%s", chat, message_id)


async def close_registration(bot, chat, message_id, *, delete=True):
    entry = _open.pop((id(bot), chat, message_id), None)
    if entry is None:
        return False
    async with entry.io_lock:
        if entry.task and entry.task is not asyncio.current_task():
            entry.task.cancel()
        if entry.pinned:
            try:
                await bot.unpin_chat_message(chat, message_id=message_id)
            except TelegramAPIError:
                logging.info("Could not unpin game registration %s/%s", chat, message_id)
        if delete:
            for mid in dict.fromkeys([message_id, *entry.message_ids]):
                try:
                    await bot.delete_message(chat, mid)
                except TelegramAPIError:
                    logging.info("Could not delete game registration message %s/%s", chat, mid)
    return True


def install(dp):
    @dp.shutdown()
    async def clear_registration_pins(bot):
        entries = [entry for entry in _open.values() if entry.bot is bot]
        for entry in entries:
            await close_registration(bot, entry.chat, entry.message_id, delete=entry.save_deadline is None)
        await unpin_game_cards(bot)

    def is_registration_pin(message):
        return (id(message.bot), message.chat.id, message.pinned_message.message_id) in _open

    @dp.message(F.chat.type.in_({"group", "supergroup"}), F.pinned_message, is_registration_pin)
    async def track_registration_pin(message):
        entry = _open.get((id(message.bot), message.chat.id, message.pinned_message.message_id))
        if not entry:
            return
        async with entry.io_lock:
            if entry.active:
                entry.message_ids.append(message.message_id)
                if entry.save_messages:
                    entry.save_messages()
            else:
                try:
                    await message.delete()
                except TelegramAPIError:
                    logging.info("Could not delete registration pin notice %s/%s", message.chat.id, message.message_id)

    @dp.message(Command("leave"), F.chat.type.in_({"group", "supergroup"}))
    async def leave_game(message):
        active = _active_games.get(message.chat.id)
        if not active or not message.from_user or message.sender_chat:
            return await message.reply("Ви не берете участі в грі цієї групи.")
        await active[1](message)

    @dp.message(Command("extend"), F.chat.type.in_({"group", "supergroup"}))
    async def extend(message):
        now = time.monotonic()
        target = next((entry for entry in _open.values()
                       if entry.bot is message.bot and entry.chat == message.chat.id and now < entry.deadline), None)
        if target is None:
            return await message.reply("У цій групі немає відкритої реєстрації.")
        deadline = target.deadline + EXTENSION
        if target.save_deadline:
            target.save_deadline(deadline)
        target.deadline = deadline
        await target.notice("⏳ Реєстрацію продовжено на 30 секунд.")
