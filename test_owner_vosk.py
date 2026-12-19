"""Run without a Telegram session, production DB, or installed model files."""
import ast
import asyncio
from pathlib import Path
import re
import sqlite3
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
import owner_vosk


def handlers(db):
    # main.py starts up bot integrations at import time. Load only these handlers.
    tree = ast.parse(Path(__file__).with_name('main.py').read_text())
    tree.body = [f for f in tree.body if isinstance(f, ast.AsyncFunctionDef)
                 and f.name in ('owner_action', 'owner_vosk_action', 'owner_panel_action', 'process_voice_inner')]
    for f in tree.body:
        f.decorator_list = []
    env = dict(globals(), OWNER=42, db=db, bot=NS(download=AsyncMock()),
               deliver_transcript=AsyncMock(), audio_has_speech=AsyncMock(return_value=False),
               UNRECOGNIZABLE_AUDIO='silence', testing_enabled=lambda: False)
    exec(compile(tree, 'main.py', 'exec', flags=__import__('__future__').annotations.compiler_flag), env)
    return NS(**env)


def message(uid=42, kind='private'):
    return NS(from_user=NS(id=uid, is_bot=False), sender_chat=None,
              chat=NS(type=kind, id=uid), voice=NS(duration=2), video_note=None)


class OwnerVoskTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.h = handlers(self.db)
        self.status = NS(edit_text=AsyncMock())

    @patch.object(owner_vosk, 'ready', return_value=True)
    async def test_access(self, ready):
        self.assertIsNone(owner_vosk.route(self.db, 42, message()))
        for uid, kind in [(99, 'private'), (42, 'supergroup')]:
            m = message(uid, kind)
            cb = NS(message=m, from_user=m.from_user, data='owner:vosk:uk', answer=AsyncMock())
            await self.h.owner_action(cb)
            cb.answer.assert_awaited_once_with('Тільки власник', show_alert=True)
            self.assertIsNone(owner_vosk.route(self.db, 42, message()))
        view = await self.h.owner_panel_action('owner:vosk:uk')
        self.assertIn('Українська', view['text'])
        self.assertEqual('uk', owner_vosk.route(self.db, 42, message()))
        self.assertIsNone(owner_vosk.route(self.db, 42, message(99)))
        self.assertIsNone(owner_vosk.route(self.db, 42, message(42, 'group')))
        ready.return_value = False
        with self.assertRaises(ValueError):
            owner_vosk.preference(self.db, 42, 'pl')
        self.assertEqual('uk', owner_vosk.route(self.db, 42, message()))
        await self.h.owner_panel_action('owner:vosk:off')
        self.assertIsNone(owner_vosk.route(self.db, 42, message()))

    @patch.object(owner_vosk, 'ready', return_value=True)
    async def test_audio(self, ready):
        owner_vosk.preference(self.db, 42, 'uk')
        m = message()
        with patch.object(owner_vosk, 'transcribe', return_value='тест') as local:
            for ext in ('.ogg', '.mp4'):
                selected = []
                await self.h.process_voice_inner(m, self.status, [], selected)
                self.assertEqual(selected, ['Vosk · uk'])
                self.assertEqual(local.await_args.args[1].suffix, ext)
                self.h.deliver_transcript.assert_awaited_with(m, self.status, 'тест', voice_question='тест')
                m.video_note, m.voice = m.voice, None
            local.side_effect = RuntimeError()
            await self.h.process_voice_inner(message(), self.status, [], [])
            self.h.audio_has_speech.assert_not_awaited()
            self.assertIn('Vosk', self.status.edit_text.await_args.args[0])
            for other in (message(99), message(42, 'group')):
                await self.h.process_voice_inner(other, self.status, [], [])
            self.assertEqual(self.h.audio_has_speech.await_count, 2)
            self.assertEqual(local.await_count, 3)
