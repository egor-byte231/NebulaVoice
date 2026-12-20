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

    async def test_internal_rank_does_not_query_telegram_admin_status(self):
        l=self.levels
        with sqlite3.connect('state.db') as db:
            l.schema(db)
            db.execute('INSERT INTO nebulla_admin_levels VALUES(-42,10,2,0)')
            db.execute('INSERT INTO nebulla_admin_levels VALUES(-42,11,3,0)')
            db.execute('INSERT INTO nebulla_chat_owner VALUES(-42,99)')
        bot=Obj(id=1,get_chat_member=AsyncMock(side_effect=RuntimeError('Telegram unavailable')),
                get_chat_administrators=AsyncMock(side_effect=RuntimeError('Telegram unavailable')))
        self.assertEqual(await l.user_level(bot,-42,10),2)
        self.assertEqual(await l.user_level(bot,-42,11),3)
        self.assertEqual(await l.user_level(bot,-42,12),0)
        self.assertEqual(await l.user_level(bot,-43,12),0)
        self.assertTrue(await l.group_permission(bot,-42,11,'калл'))
        self.assertFalse(await l.group_permission(bot,-42,10,'калл'))
        bot.get_chat_member.assert_not_awaited()
        bot.get_chat_administrators.assert_not_awaited()
        # A recorded owner's automatic rank is not granted if ownership cannot
        # be confirmed, even if a stale database still names them owner.
        with self.assertRaises(RuntimeError):
            await l.user_level(bot,-42,99)
        bot.get_chat_administrators.side_effect=None
        bot.get_chat_administrators.return_value=[Obj(user=Obj(id=100),status='creator')]
        self.assertEqual(await l.user_level(bot,-42,99),0)
        self.assertEqual(await l.user_level(bot,-42,100),5)

    async def test_call_low_rank_has_specific_denial_and_missing_bot_rights_warn(self):
        l=self.levels
        with sqlite3.connect('state.db') as db:
            l.schema(db)
            db.execute('INSERT INTO nebulla_admin_levels VALUES(-42,10,2,0)')
            db.execute('INSERT INTO nebulla_admin_levels VALUES(-42,11,3,0)')
            db.execute('INSERT INTO nebulla_chat_owner VALUES(-42,99)')
        bot=Obj(id=1,get_chat_member=AsyncMock(return_value=Obj(status='administrator')),
                get_chat_administrators=AsyncMock(side_effect=RuntimeError('unavailable')))
        msg=Obj(chat=Obj(id=-42,type='supergroup'),bot=bot,from_user=Obj(id=10),sender_chat=None,
                reply=AsyncMock(),reply_to_message=None,text='Калл хто в пд')
        handler=AsyncMock()
        await l.command_gate(handler,msg,{})
        msg.reply.assert_awaited_once_with('⛔ Потрібен рівень 3 або вище.')
        handler.assert_not_awaited()
        msg.reply.reset_mock()
        msg.from_user.id=11
        await l.command_gate(handler,msg,{})
        handler.assert_awaited_once()
        msg.reply.assert_not_awaited()
        bot.get_chat_administrators.assert_not_awaited()
        self.assertTrue(all(c.args==(-42,bot.id) for c in bot.get_chat_member.await_args_list))
        bot.get_chat_member.return_value=Obj(status='member')
        for text in ('Калл хто в пд','!калл всіх','!заклик привіт','!стоп'):
            msg.text=text
            msg.reply.reset_mock()
            await l.command_gate(handler,msg,{})
            self.assertIn('не має прав адміністратора',msg.reply.await_args.args[0])
            self.assertEqual(msg.reply.await_count,1)
        self.assertEqual(handler.await_count,1)
        msg.reply.reset_mock()
        bot.get_chat_member.side_effect=RuntimeError('unavailable')
        for text in ('рег','!рег','анрег 5 хв','!анрег 2 години'):
            msg.text=text
            await l.command_gate(handler,msg,{})
        msg.reply.assert_not_awaited()
        self.assertEqual(handler.await_count,5)
        msg.text='Калл хто в пд'
        await l.command_gate(handler,msg,{})
        self.assertIn('Не вдалося перевірити права Nebulla',msg.reply.await_args.args[0])
        self.assertEqual(handler.await_count,5)

    async def test_direct_call_warns_but_public_report_is_silent_without_bot_admin(self):
        scope=dict(logging=logging,settings=Mock(),message_allowed=AsyncMock())
        extract('nebulla_call.py','call_bot_member',scope)
        run_call=extract('nebulla_call.py','run_call',scope)
        stop_call=extract('nebulla_call.py','stop_call',scope)
        bot=Obj(id=1,get_chat_member=AsyncMock(return_value=Obj(status='member')))
        message=Obj(chat=Obj(id=-42,type='supergroup'),from_user=Obj(id=10,is_bot=False),
                    sender_chat=None,bot=bot,reply=AsyncMock(),text='/report')
        await run_call(message,'hello',None)
        self.assertIn('потрібні права адміністратора',message.reply.await_args.args[0])
        message.reply.reset_mock()
        await stop_call(message,None)
        self.assertIn('потрібні права адміністратора',message.reply.await_args.args[0])
        bot.get_chat_member.side_effect=RuntimeError('Telegram unavailable')
        message.reply.reset_mock()
        await run_call(message,'hello',None)
        self.assertIn('Не вдалося перевірити права бота',message.reply.await_args.args[0])
        scope['settings'].assert_not_called()
        scope['message_allowed'].assert_not_awaited()
        message.reply.reset_mock()
        inspect_scope=dict(smartmod_rights_error=AsyncMock(return_value='missing'))
        inspect=extract('smart_moderation.py','inspect',inspect_scope)
        self.assertTrue(await inspect(Obj(bot=bot),message))
        message.reply.assert_not_awaited()

    async def test_personal_optout_persists_without_admin_api(self):
        scope=dict(time=time)
        for name in ('ensure_call_preferences','optout_duration_label','update_call_preference',
                     'set_call_preference','opted_out'):
            extract('nebulla_call.py',name,scope)
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        bot=Obj(id=1,get_chat_member=AsyncMock(side_effect=RuntimeError('unavailable')))
        message=Obj(chat=Obj(id=-42,type='group'),from_user=Obj(id=10,is_bot=False,first_name='Test'),
                    sender_chat=None,bot=bot,reply=AsyncMock())
        await scope['set_call_preference'](message,db,False,1800)
        self.assertEqual(scope['opted_out'](db,-42),{10})
        self.assertIn('не тегатиму',message.reply.await_args.args[0])
        await scope['set_call_preference'](message,db,True)
        self.assertEqual(scope['opted_out'](db,-42),set())
        self.assertIn('знову включено',message.reply.await_args.args[0])
        bot.get_chat_member.assert_not_awaited()

    async def test_missing_bot_rights_only_for_games_and_admin_commands(self):
        l=self.levels
        bot=Obj(id=1,get_chat_member=AsyncMock(return_value=Obj(status='member')))
        msg=Obj(chat=Obj(id=-42,type='supergroup'),bot=bot,from_user=Obj(id=1),sender_chat=None,
                reply=AsyncMock(),reply_to_message=None)
        handler=AsyncMock()
        mod=ModuleType('nebulla_test_moderation')
        mod.handle=AsyncMock()
        with patch.dict('sys.modules',{'nebulla_test_moderation':mod}):
            for text in ('шлюб','!ігнор','/social','бан був учора','мут це покарання','правила написали'):
                msg.text=text
                await l.command_gate(handler,msg,{})
            msg.reply.assert_not_awaited()
            mod.handle.assert_not_awaited()
            handler.assert_not_awaited()
            for text in ('/game','!налаштування чату','!правила','Калл кто в пд','!калл всіх','!заклик привіт','!стоп'):
                msg.text=text
                await l.command_gate(handler,msg,{})
            self.assertEqual(msg.reply.await_count,7)
            msg.text='!бан @username'
            await l.command_gate(handler,msg,{})
            mod.handle.assert_awaited_once()
            bot.get_chat_member.return_value=Obj(status='administrator')
            msg.text='шлюб'
            await l.command_gate(handler,msg,{})
            handler.assert_awaited_once()

    async def test_public_group_commands_pass_both_gates_without_admin(self):
        class Message(Obj): pass
        class CallbackQuery(Obj): pass
        lookup=AsyncMock(return_value=(False,'missing'))
        scope=dict(Message=Message,CallbackQuery=CallbackQuery,nebulla_group_rights_details=lookup,
                   GROUP_RIGHTS_NOTICE='missing',re=re)
        gate=extract('main.py','group_feature_gate',scope)
        bot=Obj(id=1,get_chat_member=AsyncMock(side_effect=RuntimeError('not available')))
        msg=Message(bot=bot,chat=Obj(id=-42,type='supergroup'),from_user=Obj(id=10),sender_chat=None,
                    text='',reply=AsyncMock(),reply_to_message=None,new_chat_members=None,left_chat_member=None,
                    migrate_to_chat_id=None,migrate_from_chat_id=None,successful_payment=None)
        handler=AsyncMock()
        async def route(event,data): return await gate(handler,event,data)
        cases=(('/help','help_command','main'),('/limit','show_limit','main'),
               ('хто я','member_profile_command','main'),('хто ти','member_profile_command','main'),
               ('/detect','launch','watermark_detector'),('бот','text_message','main'),
               ('найти пісню','music_search_command','main'),('топ','social_top_command','main'),
               ('/track','recognition','nebulla_recognition'),('/webapp','music_webapp_command','main'),
               ('рег','text_message','main'),('!рег','text_message','main'),
               ('анрег','text_message','main'),('анрег 30 хвилин','text_message','main'),
               ('!анрег 2 години','text_message','main'))
        for chat in (-42,-1001234567890):
            msg.chat.id=chat
            msg.chat.type='group' if chat==-42 else 'supergroup'
            for command,name,module in cases:
                msg.text=command
                matched=Obj(callback=Obj(__name__=name,__module__=module))
                await self.levels.command_gate(route,msg,{'handler':matched})
        self.assertEqual(handler.await_count,len(cases)*2)
        bot.get_chat_member.assert_not_awaited()
        lookup.assert_not_awaited()
        msg.reply.assert_not_awaited()

    async def test_inner_gate_silences_nonadmin_messages_and_callbacks(self):
        class Message(Obj): pass
        class CallbackQuery(Obj): pass
        lookup=AsyncMock(return_value=(False,'missing'))
        scope=dict(Message=Message,CallbackQuery=CallbackQuery,nebulla_group_rights_details=lookup,
                   GROUP_RIGHTS_NOTICE='missing',re=re,_channel_actions={'call':(0,None,'call')})
        gate=extract('main.py','group_feature_gate',scope)
        chat=Obj(id=-42,type='supergroup')
        msg=Message(chat=chat,text='шлюб',reply=AsyncMock(),reply_to_message=None,new_chat_members=None,
                    left_chat_member=None,migrate_to_chat_id=None,migrate_from_chat_id=None,successful_payment=None)
        handler=AsyncMock()
        for text in ('шлюб','!ігнор','Привіт','звичайне повідомлення'):
            msg.text=text
            await gate(handler,msg,{})
        msg.reply.assert_not_awaited()
        handler.assert_not_awaited()
        for text in ('/game','!налаштування чату','!мут @username','Калл кто в пд','!калл всіх','!заклик привіт','!стоп'):
            msg.text=text
            await gate(handler,msg,{})
        self.assertEqual(msg.reply.await_count,7)
        query=CallbackQuery(message=msg,data='rp:123',answer=AsyncMock())
        await gate(handler,query,{})
        query.answer.assert_awaited_once_with()
        for callback in ('ncall:pin','channelact:call'):
            query.answer.reset_mock()
            query.data=callback
            await gate(handler,query,{})
            query.answer.assert_awaited_once_with('Призначте Nebulla адміністратором групи.',show_alert=True)
        query.answer.reset_mock()
        query.data='gamepick:mafia:1'
        await gate(handler,query,{})
        query.answer.assert_awaited_once_with('Призначте Nebulla адміністратором групи.',show_alert=True)
        lookup.return_value=(True,'')
        msg.text='шлюб'
        await gate(handler,msg,{})
        handler.assert_awaited_once()

    async def test_demotion_sends_no_unsolicited_warning(self):
        scope=dict(publication_membership=Mock(),publication_present=lambda m:True,
                   _group_rights_cache={},logging=logging,ChatMemberUpdated=Obj)
        joined=extract('main.py','joined',scope)
        bot=Obj(send_message=AsyncMock())
        await joined(Obj(bot=bot,chat=Obj(id=-42,type='supergroup'),
                         old_chat_member=Obj(status='administrator'),new_chat_member=Obj(status='member')))
        bot.send_message.assert_not_awaited()

if __name__=='__main__':
    unittest.main()
