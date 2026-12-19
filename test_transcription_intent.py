"""Exercise the actual settings handlers against a temporary group database."""
import ast
import html
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from transcription_intent import transcription_toggle

ROOT = Path(__file__).resolve().parent


def load_handlers():
    # Keep module-level Telegram initialization out of tests.
    tree = ast.parse((ROOT / 'main.py').read_text())
    names = set('''handle_ai_text ai_personal_optout ai_settings_request ai_settings_preview_batch
        ai_settings_confirm ai_settings_current ai_settings_valid ai_settings_display ai_settings_write
        ai_settings_report ai_settings_rights ai_settings_actor_allowed ai_settings_denied ai_settings_family
        ai_settings_log ai_followup_get ai_followup_save'''.split())
    constants = {'_AI_FAMILIES', '_AI_TOGGLES', '_AI_NO_BOT_ADMIN'}
    nodes = []
    for f in tree.body:
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name in names:
            f.decorator_list = []
            nodes.append(f)
        elif isinstance(f, ast.Assign) and getattr(f.targets[0], 'id', '') in constants:
            nodes.append(f)
    return compile(ast.Module(nodes, []), 'main.py', 'exec', flags=__import__('__future__').annotations.compiler_flag)


class TranscriptionTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.code = load_handlers()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        self.db = sqlite3.connect('state.db')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE icebreaker_posts(chat, message_id, question)')
        self.user = NS(id=51, is_bot=False, first_name='Maks', full_name='Maks')
        self.chat = NS(id=-111, type='supergroup')
        self.bot = NS(id=123)
        self.msg = NS(chat=self.chat, bot=self.bot, from_user=self.user, sender_chat=None,
                      reply_to_message=None, reply=AsyncMock(return_value=NS(message_id=7)))
        self.sent = Message.model_validate(dict(message_id=7, date=1, chat=vars(self.chat)))
        self.auth = AsyncMock(return_value=True)
        modules = patch.dict(sys.modules, {
            'nebulla_call': NS(CHOICES={}, RANGES={}, display=None, settings=None, save=None, is_chat_owner=self.auth),
            'nebulla_admin_levels': NS(enabled=lambda _: False, group_permission=self.auth),
        })
        modules.start()
        self.addCleanup(modules.stop)
        env = dict(globals(), db=self.db, bot=self.bot, _ai_settings_pending={}, _ai_followups={},
                   _AI_OPTIONS={}, group_enabled=lambda _: True, group_chat_sender=lambda _: False,
                   is_mafia_message=lambda *_: False, icebreaker_schema=lambda: None)
        exec(self.code, env)
        env['_AI_SETTINGS_LABELS'] = env['_AI_TOGGLES']
        self.h = NS(**env)
        edit = patch.object(Message, 'edit_text', new_callable=AsyncMock)
        self.edit = edit.start()
        self.addCleanup(edit.stop)

    def state(self):
        return [self.h.ai_settings_current(self.chat.id, key) for key in ('voice','circle')]

    async def request(self, text):
        await self.h.handle_ai_text(self.msg, text)
        markup = self.msg.reply.await_args.kwargs['reply_markup']
        return NS(bot=self.bot, from_user=self.user, message=self.sent, answer=AsyncMock(),
                  data=markup.inline_keyboard[0][0].callback_data)

    def test_phrases(self):
        for phrase in ['Небулла виключи транскрипцію у чаті','Вимкни транскрипцію',
                       'Выключи расшифровку в чате', 'Відключи транскрипцію гс та кружечків']:
            self.assertEqual(transcription_toggle(phrase), {'voice':'off','circle':'off'})
        self.assertEqual(transcription_toggle('Увімкни транскрипцію голосових у цій групі'), {'voice':'on'})
        self.assertEqual(transcription_toggle('виключи транскрипцію тільки для відеокружечків'), {'circle':'off'})
        for phrase in ['не вимкни транскрипцію','як вимкнути транскрипцію?', 'вимкни ШІ',
                       'вимкни транскрипцію в іншій групі','«вимкни транскрипцію»','вимкни транскрипцію на годину']:
            self.assertIsNone(transcription_toggle(phrase))

    async def test_confirmation(self):
        q = await self.request('Небулла виключи транскрипцію у чаті')
        self.assertEqual(self.state(), ['on','on'])
        await self.h.ai_settings_confirm(q)
        self.assertEqual(self.state(), ['off','off'])
        self.assertEqual(self.h.ai_settings_current(-999,'voice'), 'on')
        self.assertEqual(self.db.execute('SELECT count(*) FROM ai_settings_audit').fetchone()[0], 2)
        self.msg.reply_to_message = NS(from_user=self.bot, message_id=7)
        await self.h.ai_settings_confirm(await self.request('Увімкни транскрипцію голосових'))
        self.assertEqual(self.state(), ['on','off'])
        await self.h.ai_settings_confirm(await self.request('Включи транскрипцію кружечків'))
        self.assertEqual(self.state(), ['on','on'])

    async def test_reply_and_cancel(self):
        self.msg.reply_to_message = NS(from_user=self.bot, message_id=4, text='Попередня відповідь')
        q = await self.request('Вимкни транскрипцію')
        q.data = q.data.replace(':yes:', ':no:')
        await self.h.ai_settings_confirm(q)
        self.assertEqual(self.state(), ['on','on'])
        self.assertFalse(self.h._ai_settings_pending)

    async def test_permissions(self):
        self.auth.return_value = False
        await self.h.handle_ai_text(self.msg, 'Небулла виключи транскрипцію у чаті')
        self.assertFalse(self.h._ai_settings_pending)
        self.auth.return_value = True
        q = await self.request('Небулла виключи транскрипцію у чаті')
        q.from_user = NS(id=99, is_bot=False)
        await self.h.ai_settings_confirm(q)
        self.assertEqual(self.state(), ['on','on'])
        q.from_user = self.user
        self.auth.return_value = False
        await self.h.ai_settings_confirm(q)
        self.assertEqual(self.state(), ['on','on'])

    async def test_stale(self):
        q = await self.request('Небулла виключи транскрипцію у чаті')
        with self.db:
            self.h.ai_settings_write(-111, 'voice', 'off')
        await self.h.ai_settings_confirm(q)
        self.assertEqual(self.state(), ['off','on'])

    async def test_mixed_and_repeat(self):
        with self.db:
            self.h.ai_settings_write(-111, 'voice', 'off')
        self.assertEqual(self.state(), ['off','on'])
        q = await self.request('Небулла виключи транскрипцію у чаті')
        self.assertEqual(self.state(), ['off','on'])
        await self.h.ai_settings_confirm(q)
        self.assertEqual(self.state(), ['off','off'])
        await self.h.handle_ai_text(self.msg, 'Небулла вимкни транскрипцію')
        self.assertFalse(self.h._ai_settings_pending)
        self.assertIn('вже встановлено', self.msg.reply.await_args.args[0])

    async def test_private_and_anonymous(self):
        self.chat.type = 'private'
        await self.h.handle_ai_text(self.msg, 'Вимкни транскрипцію')
        self.assertFalse(self.h._ai_settings_pending)
        self.chat.type = 'group'
        self.msg.sender_chat = self.chat
        await self.h.ai_settings_request(self.msg, 'Виключи транскрипцію у чаті')
        self.assertFalse(self.h._ai_settings_pending)
        self.auth.assert_not_awaited()

    async def test_expired(self):
        q = await self.request('@Nebulavcbot вимкни транскрипцію гс')
        with patch.object(time, 'monotonic', return_value=time.monotonic()+121):
            await self.h.ai_settings_confirm(q)
        self.assertEqual(self.state(), ['on','on'])
        self.assertFalse(self.h._ai_settings_pending)
