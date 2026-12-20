"""Per-chat defaults for automatic voice and video-note transcription."""
import ast
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from nebulla_chat_flags import allowed, initialize_group_audio
from nebulla_chat_migration import migrate_chat

ROOT=Path(__file__).resolve().parent

def extract(path,name,scope):
    tree=ast.parse((ROOT/path).read_text())
    fn=next(n for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name)
    fn.decorator_list=[]
    exec(compile(ast.Module(body=[fn],type_ignores=[]),path,'exec'),scope)
    return scope[name]

class AudioDefaults(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd=os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir,cwd)
        self.db=sqlite3.connect('state.db')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE publication_membership(chat INTEGER PRIMARY KEY,present INTEGER NOT NULL)')
        self.db.execute('INSERT INTO publication_membership VALUES(-42,1)')
        self.db.commit()
        self.scope=dict(db=self.db, ai_settings_valid=lambda k,v: True, _AI_OPTIONS={})
        self.membership=extract('main.py','publication_membership',self.scope)
        self.ai_write=extract('main.py','ai_settings_write',self.scope)

    def test_existing_and_private_unchanged_new_groups_off(self):
        for key in ('voice','circle'):
            self.assertTrue(allowed(-42,key))
            self.assertTrue(allowed(123,key))
            self.assertFalse(allowed(-43,key)) # before a membership update
        self.membership(-44,True)
        for key in ('voice','circle'):
            self.assertFalse(allowed(-44,key))
        self.assertTrue(allowed(-44,'mafia'))
        self.assertTrue(allowed(-44,'game_invites'))

    def test_ai_write_and_rejoining_preserve_independent_switches(self):
        self.membership(-44,True)
        with self.db:
            self.ai_write(-44,'voice','on')
        self.assertTrue(allowed(-44,'voice'))
        self.assertFalse(allowed(-44,'circle'))
        self.membership(-44,False)
        self.membership(-44,True)
        self.assertTrue(allowed(-44,'voice'))
        self.assertFalse(allowed(-44,'circle'))
        with self.db:
            self.ai_write(-44,'circle','on')
            self.ai_write(-44,'voice','off')
        self.assertFalse(allowed(-44,'voice'))
        self.assertTrue(allowed(-44,'circle'))

    def test_migration_preserves_enabled_and_disabled_flags(self):
        self.membership(-44,True)
        with self.db:
            self.ai_write(-44,'voice','on')
        self.membership(-10044,True)
        self.assertFalse(allowed(-10044,'voice'))
        self.assertTrue(migrate_chat(self.db,-44,-10044))
        self.assertTrue(allowed(-10044,'voice'))
        self.assertFalse(allowed(-10044,'circle'))

if __name__=='__main__':
    unittest.main()
