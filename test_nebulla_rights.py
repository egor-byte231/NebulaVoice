"""Access checks without starting polling or connecting to production storage."""
import ast
import logging
import sqlite3
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch
from aiogram.types import Message, CallbackQuery, ChatMemberUpdated
import nebulla_admin_levels as levels
from smart_moderation import SmartModeration, set_smart_enabled


def main_handlers():
    # Load only the relevant handlers; importing main creates a real bot.
    tree=ast.parse(Path(__file__).with_name("main.py").read_text())
    scope=dict(Message=Message, CallbackQuery=CallbackQuery, ChatMemberUpdated=ChatMemberUpdated,
               logging=logging, quiet_social_text=levels.quiet_social_text, publication_membership=lambda *a:None,
               publication_present=lambda m:True, _group_rights_cache={})
    for fn in tree.body:
        if isinstance(fn,ast.AsyncFunctionDef) and fn.name in ('joined','group_feature_gate'):
            fn.decorator_list=[]
            exec(compile(ast.Module(body=[fn],type_ignores=[]),'main.py','exec'),scope)
    return Obj(**{key:scope[key] for key in ('joined','group_feature_gate')})


class Rights(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.main=main_handlers()

    def setUp(self):
        self.bot=Obj(id=1,get_chat_member=AsyncMock(return_value=Obj(status='member')),send_message=AsyncMock())
        self.m=Obj(bot=self.bot,chat=Obj(id=-42,type='supergroup'),from_user=Obj(id=22,is_bot=False),
                   sender_chat=None,reply=AsyncMock(),message_id=10,caption=None,voice=None,
                   video_note=None,reply_to_message=None,text='Привет')
        self.handler=AsyncMock()
        p=patch.object(levels,'command_levels',return_value={})
        p.start()
        self.addCleanup(p.stop)

    async def test_plain_rp_allowed_without_bot_admin(self):
        for text in ('Привет','Доброе утро','Добрий ранок','Привіт','Дякую','Спасибо','Добраніч'):
            self.m.text=text
            for target in (None,Obj()):
                self.m.reply_to_message=target
                await levels.command_gate(self.handler,self.m,{})
        self.assertEqual(self.handler.await_count,14)
        self.m.reply.assert_not_awaited()
        self.bot.get_chat_member.assert_not_awaited()

    async def test_explicit_and_public_access(self):
        for text in ('!привіт','обнять @someuser','/game'):
            self.m.text=text
            await levels.command_gate(self.handler,self.m,{})
        self.assertEqual(self.handler.await_count,2)
        self.assertEqual(self.m.reply.await_count,1)
        for text in ('/help','хто я','просто текст','/social','зп','баланс','!рп'):
            self.m.text=text
            await levels.command_gate(self.handler,self.m,{})
        self.assertEqual(self.handler.await_count,9)
        self.bot.get_chat_member.return_value=Obj(status='administrator')
        self.m.text='Привет'
        await levels.command_gate(self.handler,self.m,{})
        self.assertEqual(self.handler.await_count,10)

    async def test_partial_permissions_inner_gate(self):
        m=Message.model_validate(dict(message_id=3,date=1,chat=dict(id=-42,type='supergroup'),text='Доброе утро'))
        gate=self.main.group_feature_gate
        lookup=AsyncMock(return_value=(False,'missing'))
        with patch.dict(gate.__globals__,nebulla_group_rights_details=lookup),patch.object(Message,'reply',new_callable=AsyncMock) as reply:
            await gate(self.handler,m,{})
            reply.assert_not_awaited()
            self.handler.assert_not_awaited()
            lookup.return_value=(True,'')
            await gate(self.handler,m,{})
            self.handler.assert_awaited_once()

    async def test_public_social_rp_and_music_clip_inner_gate(self):
        gate=self.main.group_feature_gate
        lookup=AsyncMock(return_value=(False,'missing'))
        m=Message.model_validate(dict(message_id=3,date=1,chat=dict(id=-42,type='supergroup'),text='/social'))
        with patch.dict(gate.__globals__,nebulla_group_rights_details=lookup):
            for name,module in (('social_webapp_command','main'),('social_group_money','main'),('rp_message','nebulla_rp'),
                                ('marriage_message','nebulla_rp'),('adopt','nebulla_rp')):
                await gate(self.handler,m,{'handler':Obj(callback=Obj(__name__=name,__module__=module))})
            for prefix in ('musicclip:','rp:','mar:','adopt:'):
                event=CallbackQuery.model_validate(dict(id='1',from_user=dict(id=22,is_bot=False,first_name='Test'),
                         chat_instance='x',message=m.model_dump(),data=prefix+'1'))
                await gate(self.handler,event,{})
            self.assertEqual(self.handler.await_count,9)
            lookup.assert_not_awaited()

    async def test_settings_and_restrictions(self):
        self.m.text='!налаштування чату'
        with patch.object(levels,'user_level',AsyncMock(return_value=5)):
            await levels.command_gate(self.handler,self.m,{})
        self.handler.assert_not_awaited()
        self.assertIn('видаляти',self.m.reply.await_args.args[0])
        for key in levels.FAST_ACTIONS:
            self.assertTrue(await levels.bot_rights_error(self.bot,-42,key))
        self.bot.get_chat_member.return_value=Obj(status='administrator',can_restrict_members=False)
        for key in levels.FAST_ACTIONS:
            self.assertIn('обмежувати',await levels.bot_rights_error(self.bot,-42,key))

    async def test_demotion_stays_silent(self):
        for old,new in [('administrator','member'),('member','member'),('member','left'),('administrator','administrator')]:
            await self.main.joined(Obj(bot=self.bot,chat=self.m.chat,old_chat_member=Obj(status=old),new_chat_member=Obj(status=new)))
        self.bot.send_message.assert_not_awaited()

    async def test_background_pauses_and_resumes(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        mod=SmartModeration(self.bot,db,99)
        set_smart_enabled(db,-42,1)
        mod.classify=AsyncMock(return_value=('NEUTRAL','test',1,'ok'))
        self.m.text='ідіот'
        for status in ('member','administrator'):
            self.bot.get_chat_member.return_value=Obj(status=status,can_restrict_members=False)
            await mod.inspect(self.m)
        mod.classify.assert_not_awaited()
        self.bot.get_chat_member.return_value=Obj(status='administrator',can_restrict_members=True)
        await mod.inspect(self.m)
        mod.classify.assert_awaited_once()
        self.m.reply.assert_not_awaited()
