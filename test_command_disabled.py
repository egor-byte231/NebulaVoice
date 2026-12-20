"""Disabled moderation commands: persistence, access checks and AI validation."""
import ast
import asyncio
import logging
import os
import re
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import ModuleType, SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parent

def extract(path, name, scope):
    tree=ast.parse((ROOT/path).read_text())
    fn=next(n for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name)
    fn.decorator_list=[]
    exec(compile(ast.Module(body=[fn],type_ignores=[]),path,'exec'),scope)
    return scope[name]

class CommandDisabled(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd=os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir,cwd)
        self.levels=ModuleType('nebulla_admin_levels')
        tree=ast.parse((ROOT/'nebulla_admin_levels.py').read_text())
        tree.body=[n for n in tree.body if not (isinstance(n,ast.ImportFrom) and n.module=='aiogram')]
        exec(compile(tree,'nebulla_admin_levels.py','exec'),self.levels.__dict__)
        rp=ModuleType('nebulla_rp')
        rp.ACTIONS=[]
        rp.ALIASES={}
        rp.PATTERN=re.compile(r'(?!)')
        p=patch.dict('sys.modules',{'nebulla_admin_levels':self.levels,'nebulla_rp':rp})
        p.start()
        self.addCleanup(p.stop)

    def test_existing_database_migration_and_per_chat_disable(self):
        l=self.levels
        with sqlite3.connect('state.db') as db:
            db.execute('CREATE TABLE nebulla_command_levels(chat INTEGER,command TEXT,level INTEGER CHECK(level BETWEEN 0 AND 5),PRIMARY KEY(chat,command))')
            db.execute('INSERT INTO nebulla_command_levels VALUES(-42,"!мут",4)')
            db.execute('INSERT INTO nebulla_command_levels VALUES(-42,"+варн",2)')
        self.assertEqual(l.command_levels(-42)['!мут'],4)
        self.assertEqual(l.command_levels(-42)['варн'],2)
        l.set_command_levels(1,{k:l.DISABLED_LEVEL for k in l.DISABLABLE_COMMANDS},-42)
        for k in l.DISABLABLE_COMMANDS:
            self.assertEqual(l.command_levels(-42)[k],l.DISABLED_LEVEL)
            self.assertEqual(l.command_levels(-43)[k],l.COMMAND_LEVELS[k])
        for bad in ({'/help':6},{'!мут':0},{'!бан':True},{'варн':7}):
            with self.assertRaises(ValueError): l.set_command_levels(1,bad,-42)
        l.set_command_levels(1,{'!мут':3,'варн':1},-42)
        self.assertEqual(l.command_levels(-42)['!мут'],3)
        self.assertEqual(l.command_levels(-42)['варн'],1)

    async def test_disabled_commands_stop_before_punishment(self):
        l=self.levels
        l.set_command_levels(1,{k:6 for k in l.DISABLABLE_COMMANDS},-42)
        bot=Obj(get_chat_member=AsyncMock(),get_chat_administrators=AsyncMock())
        msg=Obj(chat=Obj(id=-42,type='supergroup'),bot=bot,from_user=Obj(id=1),sender_chat=None,reply=AsyncMock())
        handler=AsyncMock()
        mod=ModuleType('nebulla_test_moderation')
        scope=dict(enabled=l.enabled,command_key=l.command_key,MOD_LEVELS=l.MOD_LEVELS,
                   moderation_match=l.moderation_match,time=time,chat_lock=l.chat_lock,
                   closing=closing,sqlite3=sqlite3,tables=Mock(),command_levels=l.command_levels,
                   DISABLED_LEVEL=l.DISABLED_LEVEL,
                   logging=logging,FAST_ACTIONS=l.FAST_ACTIONS)
        mod.handle=extract('nebulla_test_moderation.py','handle',scope)
        with patch.dict('sys.modules',{'nebulla_test_moderation':mod}):
            for text in ('мут @username','!бан @username','+варн @username',
                         '/unmute @username','/unban @username','-варн @username'):
                msg.text=text
                await l.command_gate(handler,msg,{})
                msg.reply.assert_not_awaited()
            # Anonymous administrators must not get a denial message either.
            msg.sender_chat=Obj(id=-42)
            for key in l.DISABLABLE_COMMANDS:
                msg.text=key+' @username'
                await l.command_gate(handler,msg,{})
                msg.reply.assert_not_awaited()
            msg.sender_chat=None
            # Direct entry into the moderation executor is also blocked.
            for key in l.DISABLABLE_COMMANDS:
                msg.text=key+' @username'
                await mod.handle(msg)
                msg.reply.assert_not_awaited()
        handler.assert_not_awaited()
        bot.get_chat_member.assert_not_awaited()
        bot.get_chat_administrators.assert_not_awaited()

    async def test_ai_permission_validation_and_level_five_access(self):
        l=self.levels
        scope=dict(re=re)
        for name in ('ai_permission_aliases','ai_permission_normalize','ai_permission_explicit','ai_settings_actor_allowed'):
            extract('main.py',name,scope)
        variants=l.command_variants()
        levels=l.command_levels(-42)
        normal=scope['ai_permission_normalize']
        explicit=scope['ai_permission_explicit']
        self.assertEqual(normal(explicit('Вимкни команду мут'),variants,levels,l.minimum_level),{'!мут':6})
        self.assertEqual(normal({'розбан':'disabled','зняти варн':'off'},variants,levels,l.minimum_level),{'!розбан':6,'-варн':6})
        self.assertEqual(normal(explicit('Встанови для команди мут 2 рівень'),variants,levels,l.minimum_level),{'!мут':2})
        for bad in ({'/help':'disabled'},{'!мут':0},{'!бан':True}):
            with self.assertRaises(ValueError): normal(bad,variants,levels,l.minimum_level)
        bot=Obj(get_chat_member=AsyncMock(return_value=Obj(status='member')))
        user=Obj(id=1,is_bot=False)
        with patch.object(l,'user_level',AsyncMock(return_value=5)) as rank:
            self.assertTrue(await scope['ai_settings_actor_allowed'](bot,-42,user,'__command_permissions__'))
            self.assertFalse(await scope['ai_settings_actor_allowed'](bot,-42,user,'mafia'))
            rank.return_value=4
            self.assertFalse(await scope['ai_settings_actor_allowed'](bot,-42,user,'__command_permissions__'))

if __name__=='__main__':
    unittest.main()
