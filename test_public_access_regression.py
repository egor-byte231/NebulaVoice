import ast
import asyncio
import re
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch
import sys
import types

ROOT=Path(__file__).parent

def extract(file,names,scope):
    tree=ast.parse((ROOT/file).read_text())
    for node in tree.body:
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name in names:
            node.decorator_list=[]
            exec(compile(ast.Module(body=[node],type_ignores=[]),file,'exec'),scope)
        elif isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id in names for t in node.targets):
            exec(compile(ast.Module(body=[node],type_ignores=[]),file,'exec'),scope)
    return scope

class Message: pass
class CallbackQuery: pass

class Access(unittest.IsolatedAsyncioTestCase):
    async def test_inner_gate_bypasses_bot_rights_only_for_public_features(self):
        lookup=AsyncMock(return_value=(False,'missing'))
        env=extract('main.py',{'group_feature_gate'},dict(Message=Message,CallbackQuery=CallbackQuery,re=re,nebulla_group_rights_details=lookup))
        gate=env['group_feature_gate']; handler=AsyncMock()
        m=Message();m.chat=Obj(id=-42,type='supergroup');m.text='/social';m.new_chat_members=m.left_chat_member=m.migrate_to_chat_id=m.migrate_from_chat_id=m.successful_payment=None
        for name,module in [('social_top_command','main'),('social_webapp_command','main'),('social_group_money','main'),('rp_message','nebulla_rp'),('marriage_message','nebulla_rp'),('adopt','nebulla_rp')]:
            await gate(handler,m,{'handler':Obj(callback=Obj(__name__=name,__module__=module))})
        for prefix in ('socialtop:','musicclip:','rp:','mar:','adopt:'):
            c=CallbackQuery();c.message=m;c.data=prefix+'test'
            await gate(handler,c,{})
        self.assertEqual(handler.await_count,11)
        lookup.assert_not_awaited()
        # With actual moderator controls the rights query is still made.
        fake=types.ModuleType('nebulla_admin_levels')
        fake.rights_notice_command=lambda *a,**k:False
        fake.rights_notice_callback=lambda *a:False
        m.text='!вимкнути рп';m.reply_to_message=None
        with patch.dict(sys.modules,{'nebulla_admin_levels':fake}):
            await gate(handler,m,{'handler':Obj(callback=Obj(__name__='rp_message',__module__='nebulla_rp'))})
        lookup.assert_awaited_once()
        self.assertEqual(handler.await_count,11)

    async def test_internal_gate_preserves_configured_user_levels(self):
        fake=types.ModuleType('nebulla_rp');fake.ACTIONS=[('обійняти','обнять')]
        lookup=AsyncMock(return_value='bot has no rights')
        user_level=AsyncMock(return_value=0)
        env=extract('nebulla_admin_levels.py',{'NO_BOT_ADMIN','needs_bot_admin','command_gate'},dict(
            enabled=lambda chat:True,command_key=lambda text:text,FAST_ACTIONS={'!бан'},
            rights_notice_command=lambda *a:True,quiet_social_text=lambda *a:False,
            bot_rights_error=lookup,command_levels=lambda chat:{'обійняти':1},DISABLED_LEVEL=6,
            user_level=user_level,MOD_LEVELS={},logging=Obj(warning=lambda *a,**k:None)))
        m=Obj(chat=Obj(id=-42,type='supergroup'),bot=Obj(),from_user=Obj(id=1),sender_chat=None,
              reply=AsyncMock(),text='/social')
        handler=AsyncMock()
        with patch.dict(sys.modules,{'nebulla_rp':fake}):
            for txt in ('топ','/social','зп','баланс','!рп','шлюб'):
                m.text=txt;await env['command_gate'](handler,m,{})
            self.assertEqual(handler.await_count,6)
            m.text='обійняти';await env['command_gate'](handler,m,{})
            m.reply.assert_awaited_once()
            user_level.return_value=1
            await env['command_gate'](handler,m,{})
            self.assertEqual(handler.await_count,7)
            lookup.assert_not_awaited()
            self.assertTrue(env['needs_bot_admin']('!бан'))

    async def test_top_delete_by_author_without_membership_lookup(self):
        class TelegramBadRequest(Exception): pass
        class TelegramForbiddenError(Exception): pass
        perm=AsyncMock(return_value=False)
        env=extract('main.py',{'social_top_page'},dict(CallbackQuery=CallbackQuery,
            group_permission=perm,TelegramBadRequest=TelegramBadRequest,TelegramForbiddenError=TelegramForbiddenError))
        c=CallbackQuery()
        c.bot=Obj(get_chat_member=AsyncMock(side_effect=RuntimeError('not admin')))
        c.message=Obj(chat=Obj(id=-42,type='supergroup'),reply_to_message=Obj(from_user=Obj(id=10)),delete=AsyncMock())
        c.from_user=Obj(id=10);c.data='socialtop:delete';c.answer=AsyncMock()
        await env['social_top_page'](c)
        c.message.delete.assert_awaited_once()
        c.bot.get_chat_member.assert_not_awaited()
        perm.assert_not_awaited()
        c.from_user.id=11;c.message.delete.reset_mock()
        await env['social_top_page'](c)
        c.message.delete.assert_not_awaited()
        perm.assert_awaited_once()
        self.assertTrue(c.answer.await_args.kwargs['show_alert'])

    async def test_clip_author_gate_and_status_failure(self):
        env=extract('nebulla_music_clips.py',{'clip_callback'},dict(
            re=re,asyncio=asyncio,ReplyParameters=lambda **kw:Obj(**kw),
            ACTIVE_CLIP_USERS=set(),CLIP_SLOT=asyncio.Semaphore(2),log=Obj(warning=lambda *a,**kw:None)))
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        token='a'*32
        db.execute('CREATE TABLE music_launch(token TEXT PRIMARY KEY,query TEXT)')
        db.execute('CREATE TABLE music_clip_requests(token TEXT PRIMARY KEY,user_id INTEGER)')
        db.execute('INSERT INTO music_launch VALUES(?,?)',(token,'song'))
        db.execute('INSERT INTO music_clip_requests VALUES(?,?)',(token,10))
        bot=Obj(send_message=AsyncMock(side_effect=RuntimeError('send forbidden')))
        msg=Obj(date=1,chat=Obj(id=-42),message_id=123,is_topic_message=False)
        cb=Obj(data='musicclip:'+token,from_user=Obj(id=11),answer=AsyncMock(),message=msg,bot=bot)
        await env['clip_callback'](cb,db)
        bot.send_message.assert_not_awaited()
        self.assertIn('лише той',cb.answer.await_args.args[0])
        cb.from_user.id=10;cb.answer.reset_mock()
        await env['clip_callback'](cb,db)
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.kwargs['reply_parameters'].message_id,123)
        self.assertTrue(cb.answer.await_args.kwargs['show_alert'])
        self.assertFalse(env['ACTIVE_CLIP_USERS'])

    async def test_recent_rp_fallback_is_group_scoped(self):
        env=extract('nebulla_rp.py',{'recent_group_rp_target','resolve_rp_username'},dict(sqlite3=sqlite3,closing=closing,time=time))
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'state.db'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE group_roster(chat,user_id,name,username,present,last_seen)')
                db.executemany('INSERT INTO group_roster VALUES(?,?,?,?,?,?)',[(-42,1,'One','userone',1,time.time()),(-43,2,'Two','usertwo',1,time.time())])
            lookup=env['recent_group_rp_target']
            env['recent_group_rp_target']=lambda chat,user:lookup(chat,user,path)
            rp=sqlite3.connect(':memory:');self.addCleanup(rp.close)
            rp.execute('CREATE TABLE users(id,username,name)')
            rp.execute("INSERT INTO users VALUES(2,'usertwo','Two')")
            env['db']=lambda:rp
            bot=Obj(get_chat_member=AsyncMock(side_effect=RuntimeError('not admin')))
            self.assertEqual(await env['resolve_rp_username'](bot,-42,'userone'),(1,'One'))
            self.assertIsNone(await env['resolve_rp_username'](bot,-42,'usertwo'))
            bot.get_chat_member.side_effect=None;bot.get_chat_member.return_value=Obj(status='left')
            self.assertIsNone(await env['resolve_rp_username'](bot,-42,'userone'))
