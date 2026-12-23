"""Master and per-game switches used by /game."""
import ast
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nebulla_chat_flags import allowed

ROOT = Path(__file__).resolve().parent


class GameToggles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, cwd)
        with sqlite3.connect('state.db') as db:
            db.execute('CREATE TABLE chat_manager_disabled(chat INTEGER,key TEXT,PRIMARY KEY(chat,key))')
        tree = ast.parse((ROOT / 'main.py').read_text())
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'enabled_games')
        scope = {'GAMES': {'mafia': 0, 'whoami': 0, 'truthdare': 0, 'words': 0},
                 'GAME_FLAGS': {'mafia': 'mafia', 'whoami': 'game_whoami',
                                'truthdare': 'game_truthdare', 'words': 'game_words'},
                 'allowed': allowed}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), 'main.py', 'exec'), scope)
        self.enabled = scope['enabled_games']

    def disable(self, key):
        with sqlite3.connect('state.db') as db:
            db.execute('INSERT OR IGNORE INTO chat_manager_disabled VALUES (?,?)', (-42, key))

    def test_all_games_enabled_by_default(self):
        self.assertEqual(self.enabled(-42), ['mafia', 'whoami', 'truthdare', 'words'])

    def test_master_switch_off(self):
        self.disable('games')
        self.assertEqual(self.enabled(-42), [])

    def test_one_game_off(self):
        self.disable('mafia')
        self.assertEqual(self.enabled(-42), ['whoami', 'truthdare', 'words'])

    def test_all_individual_games_off(self):
        for key in ('mafia', 'game_whoami', 'game_truthdare', 'game_words'):
            self.disable(key)
        self.assertEqual(self.enabled(-42), [])


if __name__ == '__main__':
    unittest.main()
