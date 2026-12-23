"""Category-level command disabling: persistence, protection and silent gate."""
import ast
import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent


class CommandCategories(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, cwd)
        self.levels = ModuleType('nebulla_admin_levels')
        tree = ast.parse((ROOT / 'nebulla_admin_levels.py').read_text())
        tree.body = [n for n in tree.body if not (isinstance(n, ast.ImportFrom) and n.module == 'aiogram')]
        exec(compile(tree, 'nebulla_admin_levels.py', 'exec'), self.levels.__dict__)
        rp = ModuleType('nebulla_rp')
        rp.ACTIONS = []
        rp.ALIASES = {}
        rp.PATTERN = re.compile(r'(?!)')
        maps = ModuleType('nebulla_maps')
        maps.maps_command_text = lambda raw: False
        self.patches = patch.dict('sys.modules', {'nebulla_admin_levels': self.levels,
                                                  'nebulla_rp': rp, 'nebulla_maps': maps})
        self.patches.start()
        self.addCleanup(self.patches.stop)

    def test_command_category_mapping(self):
        self.assertEqual(self.levels.command_category('!мут'), 'Модерація')
        self.assertEqual(self.levels.command_category('/game'), 'Ігри')
        self.assertEqual(self.levels.command_category('/social'), 'Social та активність')
        self.assertIsNone(self.levels.command_category('panel'))

    def test_category_toggle_and_protection(self):
        l = self.levels
        self.assertEqual(l.category_disabled(-42), set())
        l.set_category_disabled(1, 'Ігри', True, -42)
        self.assertEqual(l.category_disabled(-42), {'Ігри'})
        self.assertEqual(l.category_disabled(-43), set())
        l.set_category_disabled(1, 'Ігри', False, -42)
        self.assertEqual(l.category_disabled(-42), set())
        with self.assertRaises(ValueError):
            l.set_category_disabled(1, 'Основні', True, -42)
        with self.assertRaises(ValueError):
            l.set_category_disabled(1, 'Музика', True, -42)
        with self.assertRaises(ValueError):
            l.set_category_disabled(1, 'Social та активність', True, -42)
        with self.assertRaises(ValueError):
            l.set_category_disabled(1, 'Невідомий', True, -42)

    async def test_disabled_category_is_silently_ignored(self):
        l = self.levels
        l.set_category_disabled(1, 'Ігри', True, -42)
        bot = Obj(get_chat_member=AsyncMock(), get_chat_administrators=AsyncMock())
        msg = Obj(chat=Obj(id=-42, type='supergroup'), bot=bot, from_user=Obj(id=1),
                  sender_chat=None, reply=AsyncMock(), text='/game')
        handler = AsyncMock()
        await l.command_gate(handler, msg, {})
        handler.assert_not_awaited()
        msg.reply.assert_not_awaited()

    async def test_fast_action_category_is_ignored_before_moderation(self):
        l = self.levels
        l.set_category_disabled(1, 'Модерація', True, -42)
        bot = Obj(get_chat_member=AsyncMock(), get_chat_administrators=AsyncMock())
        msg = Obj(chat=Obj(id=-42, type='supergroup'), bot=bot, from_user=Obj(id=1),
                  sender_chat=None, reply=AsyncMock(), text='!мут @username')
        handler = AsyncMock()
        await l.command_gate(handler, msg, {})
        handler.assert_not_awaited()
        msg.reply.assert_not_awaited()

    def test_stale_protected_row_is_ignored(self):
        with sqlite3.connect('state.db') as db:
            db.execute('CREATE TABLE IF NOT EXISTS nebulla_command_category_disabled(chat INTEGER,category TEXT,PRIMARY KEY(chat,category))')
            db.execute('INSERT INTO nebulla_command_category_disabled VALUES (?,?)', (-42, 'Основні'))
        self.assertEqual(self.levels.category_disabled(-42), set())

    async def test_enabled_category_reaches_handler(self):
        l = self.levels
        bot = Obj(get_chat_member=AsyncMock(), get_chat_administrators=AsyncMock())
        msg = Obj(chat=Obj(id=-42, type='supergroup'), bot=bot, from_user=Obj(id=1),
                  sender_chat=None, reply=AsyncMock(), text='/start')
        handler = AsyncMock()
        await l.command_gate(handler, msg, {})
        handler.assert_awaited_once()


class AICategoryParser(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((ROOT / 'main.py').read_text())
        nodes = [n for n in tree.body
                 if (isinstance(n, ast.Assign) and any(getattr(t, 'id', None) == '_AI_CATEGORY_ALIASES' for t in n.targets))
                 or (isinstance(n, ast.FunctionDef) and n.name == 'ai_command_category_request')]
        scope = {'re': re}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'main.py', 'exec'), scope)
        self.parse = scope['ai_command_category_request']

    def test_disable_all_games_commands(self):
        self.assertEqual(self.parse('вимкни всі команди розділу Ігри'), ('Ігри', True))
        self.assertEqual(self.parse('Небулла, вимкни всі команди в розділі «Розваги».'), ('Ігри', True))

    def test_enable_and_protected(self):
        self.assertEqual(self.parse('увімкни команди розділу Ігри'), ('Ігри', False))
        self.assertEqual(self.parse('вимкни всі команди розділу Основні'), ('Основні', True))

    def test_not_a_category_request(self):
        self.assertIsNone(self.parse('вимкни мафію'))
        self.assertIsNone(self.parse('вимкни всі команди розділу Невідомий'))


if __name__ == '__main__':
    unittest.main()
