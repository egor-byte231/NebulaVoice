"""Regression tests for per-chat game invitations, without Telegram or production DBs."""
import ast
import asyncio
import html
import json
import logging
import os
import random
import re
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo
from nebulla_chat_flags import allowed

ROOT = Path(__file__).resolve().parent
MAIN = ast.parse((ROOT / 'main.py').read_text())
MAFIA = ast.parse((ROOT / 'nebulla_mafia.py').read_text())
MINIAPP = ast.parse((ROOT / 'nebula_miniapp.py').read_text())
LEVELS = ast.parse((ROOT / 'nebulla_admin_levels.py').read_text())


def install_function(tree, name, scope):
    node = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    node.decorator_list = []
    code = ast.Module(body=[node], type_ignores=[])
    exec(compile(code, '<isolated handler>', 'exec'), scope)
    return scope[name]


class GameInvites(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, cwd)
        self.db = sqlite3.connect('state.db')
        self.addCleanup(self.db.close)
        self.scope = dict(sqlite3=sqlite3, os=os, json=json, db=self.db,
                          asyncio=asyncio, time=time, logging=logging, html=html, re=re,
                          Message=Obj, CallbackQuery=Obj)
        for node in MAIN.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in {
                '_AI_TOGGLES', '_AI_OPTIONS', '_AI_MAFIA', '_AI_PROTECTION_OPTIONS', '_AI_SETTINGS_LABELS'
            } for t in node.targets):
                exec(compile(ast.Module(body=[node], type_ignores=[]), '<registry>', 'exec'), self.scope)
        call = ModuleType('nebulla_call')
        call.CHOICES = call.RANGES = {}
        call.settings = Mock()
        call.save = Mock()
        call.is_chat_owner = AsyncMock(return_value=False)
        self.modules = {'nebulla_call': call}
        self.start_patch(patch.dict('sys.modules', self.modules))
        for name in ('ai_settings_valid', 'ai_settings_current', 'ai_settings_write',
                     'ai_settings_actor_allowed', 'ai_settings_denied', 'ai_settings_log'):
            install_function(MAIN, name, self.scope)
        self.db.executescript('''
            CREATE TABLE group_roster(chat INTEGER,present INTEGER);
            INSERT INTO group_roster VALUES(-42,1),(-43,1);
            CREATE TABLE broadcast_chats(chat INTEGER);
            CREATE TABLE text_groups(chat INTEGER);
            CREATE TABLE group_overview_daily(chat INTEGER);
            CREATE TABLE publication_membership(chat INTEGER,present INTEGER);
        ''')
        self.selected = [(123, 'Member', 'link')]

    def start_patch(self, p):
        value = p.start()
        self.addCleanup(p.stop)
        return value

    def write(self, chat, value):
        with self.db:
            self.scope['ai_settings_write'](chat, 'game_invites', value)

    def test_default_and_per_chat_persistence(self):
        self.assertTrue(allowed(-42,'game_invites'))
        self.assertEqual(self.scope['ai_settings_current'](-42,'game_invites'),'on')
        self.assertFalse(self.scope['ai_settings_valid']('game_invites',True))
        self.assertFalse(self.scope['ai_settings_valid']('game_invites','maybe'))
        self.write(-42,'off')
        self.assertFalse(allowed(-42,'game_invites'))
        self.assertEqual(self.scope['ai_settings_current'](-42,'game_invites'),'off')
        self.assertTrue(allowed(-43,'game_invites'))
        self.assertTrue(allowed(-42,'mafia'))
        self.write(-42,'on')
        self.assertTrue(allowed(-42,'game_invites'))

    def test_panel_reads_and_writes_same_flag(self):
        self.write(-42,'off')
        # Execute the actual Mini App's flag write and read branches in isolation.
        branch = next(n for n in ast.walk(MINIAPP) if isinstance(n,ast.If)
                      and "'game_invites'" in ast.unparse(n.test) and 'type(value)' in ast.unparse(n.test))
        read = next(n for n in ast.walk(MINIAPP) if isinstance(n,ast.For)
                    and "'game_invites'" in ast.unparse(n.iter))
        scope = dict(c=self.db,chat=-42,key='game_invites',value=True,settings={})
        exec(compile(ast.Module(body=[read],type_ignores=[]),'<panel read>','exec'),scope)
        self.assertFalse(scope['settings']['game_invites'])
        with self.db:
            exec(compile(ast.Module(body=[ast.If(test=branch.test,body=branch.body,orelse=[],lineno=branch.lineno,col_offset=branch.col_offset)],type_ignores=[]),'<panel write>','exec'),scope)
        self.assertEqual(self.scope['ai_settings_current'](-42,'game_invites'),'on')

    async def test_level_five_only_for_invites_and_owner_for_other_ai_settings(self):
        levels = ModuleType('nebulla_admin_levels')
        levels.enabled = lambda chat: True
        rank = AsyncMock(return_value=5)
        scope = dict(enabled=levels.enabled,user_level=rank)
        levels.group_permission = install_function(LEVELS,'group_permission',scope)
        self.start_patch(patch.dict('sys.modules',{'nebulla_admin_levels':levels}))
        bot = Obj(get_chat_member=AsyncMock(return_value=Obj(status='member')))
        user = Obj(id=99,is_bot=False)
        check = self.scope['ai_settings_actor_allowed']
        self.assertTrue(await check(bot,-42,user,'game_invites'))
        self.assertFalse(await check(bot,-42,user,'mafia'))
        for rank_value in range(5):
            rank.return_value = rank_value
            self.assertFalse(await check(bot,-42,user,'game_invites'))
        rank.return_value=5
        bot.get_chat_member.return_value=Obj(status='creator')
        self.assertTrue(await check(bot,-42,user,'game_invites'))
        self.assertTrue(await check(bot,-42,user,'mafia'))
        self.assertFalse(await check(bot,42,user,'game_invites'))
        self.assertFalse(await check(bot,-42,Obj(id=99,is_bot=True),'game_invites'))

    def scheduler(self, selector):
        from nebulla_engagement import observe
        for chat in (-42,-43):
            for _ in range(3): observe(self.db,chat)
        self.start_patch(patch('nebulla_engagement.night',return_value=False))
        fixed=datetime(2026,1,1,17,0,tzinfo=ZoneInfo('Europe/Kyiv'))
        scope=dict(sqlite3=sqlite3,db_path='mafia.db',datetime=Obj(now=lambda _:fixed),
                   ZoneInfo=ZoneInfo,time=time,random=random,json=json,logging=logging,
                   rooms={},owner=99,game_active=lambda _:False,select_invite_members=selector,
                   GAME_INVITE_PHRASES=['test'],game_invite_body=lambda *a:'test',_invite_global_retry=0,_invite_membership_retry={},
                   invite_history=Mock(),escape=html.escape)
        for name in ('_invite_retry_schema','invite_retry_remaining','invitation_chat_known_absent','invite_db','invites_enabled','invite_tick'):
            install_function(MAFIA,name,scope)
        with scope['invite_db']() as db:
            db.executemany('INSERT INTO mafia_invite_state(chat,day,minute) VALUES (?,?,?)',
                           [(-42,'2026-01-01',900),(-43,'2026-01-01',900)])
        return scope['invite_tick']

    async def test_daily_scheduler_skips_only_disabled_chat(self):
        self.write(-42,'off')
        selector=AsyncMock(return_value=self.selected)
        tick=self.scheduler(selector)
        bot=Obj(send_message=AsyncMock(return_value=Obj(chat=Obj(username=None,title='Group'),message_id=1)))
        await tick(bot)
        self.assertEqual([x.args[1] for x in selector.await_args_list],[-43])
        self.assertEqual([x.args[0] for x in bot.send_message.await_args_list],[-43,99])
        self.write(-42,'on')
        await tick(bot)
        self.assertEqual([x.args[0] for x in bot.send_message.await_args_list],[-43,99,-42,99])

    async def test_daily_scheduler_skips_departed_groups(self):
        with self.db:
            self.db.execute('INSERT INTO publication_membership VALUES(-42,0)')
        selector=AsyncMock(return_value=self.selected)
        tick=self.scheduler(selector)
        bot=Obj(send_message=AsyncMock(return_value=Obj(chat=Obj(username=None,title='Group'),message_id=1)))
        await tick(bot)
        self.assertEqual([x.args[1] for x in selector.await_args_list],[-43])

    async def test_membership_failures_are_rate_limited(self):
        class TelegramBadRequest(Exception): pass
        class TelegramForbiddenError(Exception): pass
        class TelegramRetryAfter(Exception):
            retry_after=60
        self.db.execute('DROP TABLE group_roster')
        self.db.execute('CREATE TABLE group_roster(chat INTEGER,present INTEGER,user_id INTEGER,name TEXT,last_seen INTEGER)')
        self.db.executemany('INSERT INTO group_roster VALUES(?,?,?,?,?)',[(-42,1,123,'A',1),(-43,1,124,'B',1)])
        self.db.commit()
        scope=dict(sqlite3=sqlite3,time=time,random=random,logging=logging,
                   _invite_global_retry=0,_invite_membership_retry={},invite_history=lambda chat:[],
                   TelegramBadRequest=TelegramBadRequest,TelegramForbiddenError=TelegramForbiddenError,TelegramRetryAfter=TelegramRetryAfter)
        for name in ('_invite_retry_schema','persist_invite_retry','clear_invite_retry','invite_retry_remaining','invite_membership_changed','invitation_chat_known_absent','invite_retry_delay','select_invite_members'):
            install_function(MAFIA,name,scope)
        select=scope['select_invite_members']
        bot=Obj(id=999,get_chat_member=AsyncMock(side_effect=TelegramBadRequest('chat not found')))
        with self.assertLogs(level='WARNING') as logs:
            self.assertEqual(await select(bot,-42),[])
            self.assertEqual(await select(bot,-42),[])
        self.assertEqual(len(logs.output),1)
        bot.get_chat_member.assert_awaited_once()
        bot.get_chat_member.side_effect=None
        bot.get_chat_member.return_value=Obj(status='member')
        self.assertEqual(await select(bot,-43),[(124,'B','')])
        # A fresh process has no in-memory state, but the persisted cooldown remains.
        scope['_invite_membership_retry'].clear()
        before=bot.get_chat_member.await_count
        self.assertEqual(await select(bot,-42),[])
        self.assertEqual(bot.get_chat_member.await_count,before)
        # An actual rejoin clears the group cooldown and still calls the handler.
        handler=AsyncMock()
        event=Obj(chat=Obj(id=-42,type='supergroup'),old_chat_member=Obj(status='left'),new_chat_member=Obj(status='member'))
        await scope['invite_membership_changed'](handler,event,{})
        handler.assert_awaited_once()
        self.assertEqual(await select(bot,-42),[(123,'A','')])
        bot.get_chat_member.side_effect=TelegramRetryAfter()
        with self.assertLogs(level='WARNING'):
            self.assertEqual(await select(bot,-42),[])
        before=bot.get_chat_member.await_count
        self.assertEqual(await select(bot,-43),[])
        self.assertEqual(bot.get_chat_member.await_count,before)
        scope['_invite_membership_retry'].clear()
        scope['_invite_global_retry']=0
        # The global flood-wait also persists after a restart or rejoin.
        await scope['invite_membership_changed'](handler,event,{})
        self.assertEqual(await select(bot,-42),[])
        self.assertEqual(bot.get_chat_member.await_count,before)
        scope['clear_invite_retry'](0)
        scope['clear_invite_retry'](-42)
        bot.get_chat_member.side_effect=None
        bot.get_chat_member.return_value=Obj(status='left')
        self.assertEqual(await select(bot,-42),[])
        before=bot.get_chat_member.await_count
        self.assertEqual(await select(bot,-42),[])
        self.assertEqual(bot.get_chat_member.await_count,before)

    async def test_daily_scheduler_rechecks_after_member_selection(self):
        async def select(bot,chat):
            self.write(chat,'off')
            return self.selected
        tick=self.scheduler(select)
        bot=Obj(send_message=AsyncMock())
        await tick(bot)
        bot.send_message.assert_not_awaited()

    async def test_manual_broadcast_respects_disabled_chat(self):
        self.start_patch(patch('nebulla_engagement.night',return_value=False))
        self.write(-42,'off')
        selector=AsyncMock(return_value=self.selected)
        mafia=ModuleType('nebulla_mafia')
        mafia.select_invite_members=selector
        mafia.game_invite_body=lambda *args:'test'
        mafia.invite_history=Mock()
        registration=ModuleType('nebulla_registration')
        registration.game_active=lambda _:False
        self.start_patch(patch.dict('sys.modules',{'nebulla_mafia':mafia,'nebulla_registration':registration}))
        bot=Obj(get_chat=AsyncMock(return_value=Obj(type='supergroup',title='Group')),
                send_message=AsyncMock())
        self.scope.update(bot=bot,mafia_now_lock=asyncio.Lock())
        handler=install_function(MAIN,'mafia_now',self.scope)
        progress=Obj(edit_text=AsyncMock())
        message=Obj(text='/gamenow -42',answer=AsyncMock(return_value=progress))
        await handler(message)
        selector.assert_not_awaited()
        bot.send_message.assert_not_awaited()
        self.assertIn('запрошення вимкнено',progress.edit_text.await_args.args[0])
        self.write(-42,'on')
        async def disable_during_selection(bot,chat):
            self.write(chat,'off')
            return self.selected
        selector.side_effect=disable_during_selection
        await handler(message)
        selector.assert_awaited_once()
        bot.send_message.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
