import ast
import sqlite3
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

from nebulla_ai_boundaries import addressed, decide, direct_insult, gate, remaining


class BoundaryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)

    def test_strikes_expiry_and_no_extension(self):
        self.assertIn('без образ', decide(self.db, 1, 'Небулла ти дурень', now=1000))
        self.assertIn('припини', decide(self.db, 1, 'ты идиот', now=1001))
        self.assertIn('15 хв', decide(self.db, 1, 'йди нахуй', now=1002))
        self.assertEqual(remaining(self.db, 1, 1003), 899)
        self.assertIn('14 хв 59 с', decide(self.db, 1, 'Запит', now=1003))
        self.assertEqual(remaining(self.db, 1, 1004), 898)
        self.assertIsNone(decide(self.db, 2, 'Запит', now=1004))
        self.assertIsNone(decide(self.db, 1, 'Запит', now=1902))
        self.assertIn('1 год', decide(self.db, 1, 'ти дурень', now=1903))

    def test_safe_context_and_recovery(self):
        for phrase in ('ти дурень 😂', 'що значить дурень?', '«ти дурень»', 'він дурень', 'блять, яка погода?', 'ти дурень, але поясни'):
            self.assertFalse(direct_insult(phrase, direct=True), phrase)
        self.assertFalse(direct_insult('дурень', direct=False))
        self.assertTrue(direct_insult('Небулла, ти ідіот!', direct=True))
        self.assertTrue(direct_insult('@Nebulavcbot пошёл нахуй', direct=True))
        decide(self.db, 1, 'ти дурень', now=100)
        self.assertIsNone(decide(self.db, 1, 'вибач', now=101))
        self.assertIn('без образ', decide(self.db, 1, 'ти дурень', now=102))
        self.assertIn('без образ', decide(self.db, 1, 'ти дурень', now=100000))

    async def test_real_text_handler_stops_before_api(self):
        import re
        tree = ast.parse(Path(__file__).with_name('main.py').read_text())
        handler = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'handle_ai_text')
        scope = dict(re=re,time=time,group_chat_sender=lambda _:False,bot=NS(id=99),
                     group_enabled=lambda _: True,db=self.db,ai_settings_request=AsyncMock(),
                     ai_personal_optout=AsyncMock(),overview_add=Mock(),
                     conversational_intent=lambda _: None, is_mafia_message=lambda *_:False)
        exec(compile(ast.Module(body=[handler],type_ignores=[]),'main.py','exec'),scope)
        m = NS(from_user=NS(id=1,is_bot=False),sender_chat=None,chat=NS(id=-7,type='group'),
               reply_to_message=None,reply=AsyncMock(),voice=None,audio=None,video_note=None)
        for msg in ('Небулла ти дурень','Небулла ти ідіот','Небулла йди нахуй','Небулла розкажи жарт'):
            await scope['handle_ai_text'](m,msg)
        self.assertEqual(m.reply.await_count,4)
        self.assertIn('Причина:',m.reply.await_args.args[0])
        scope['ai_settings_request'].assert_not_awaited()
        scope['ai_personal_optout'].assert_not_awaited()
        scope['overview_add'].assert_not_called()
        await scope['handle_ai_text'](m,'Пишу в чаті')
        self.assertEqual(m.reply.await_count,4)
        # Same user's inline or voice conversational request uses the local gate.
        self.assertTrue(await gate(self.db,m,'Поясни'))
        self.assertTrue(addressed(NS(reply_to_message=NS(from_user=NS(id=99))), 'дурень', 99))

if __name__ == '__main__':
    unittest.main()
