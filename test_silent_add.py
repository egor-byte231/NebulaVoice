"""Offline behavior checks for private quiet-add and completely silent onboarding."""
import ast
import datetime
import logging
import random
import re
import sqlite3
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock

OWNER = 1015195089
SECOND = 7804222921
OTHER = 555


def load_handlers(db, bot):
    db.execute('CREATE TABLE publication_membership (chat INTEGER PRIMARY KEY,present INTEGER NOT NULL)')
    db.execute('CREATE TABLE icebreaker_settings (chat INTEGER PRIMARY KEY,enabled INTEGER,next_at REAL,last_question TEXT)')
    def membership(chat, present):
        db.execute('INSERT OR REPLACE INTO publication_membership VALUES (?,?)',(chat,int(present)))
        db.commit()
    scope=dict(OWNER=OWNER,db=db,bot=bot,Message=Obj,CallbackQuery=Obj,ChatMemberUpdated=Obj,
               InlineKeyboardButton=Obj,InlineKeyboardMarkup=Obj,TelegramBadRequest=RuntimeError,
               HELP_PAGES={'root':('Help','Menu'),'text':('AI','Info')},
               HELP_CHILDREN={'root':[('AI','text')]},HELP_LINKS={},GAMES={},GAME_DOCS='example',
               miniapp=Obj(username='Nebulavcbot'),WELCOME='Welcome',overview_user=Mock(),
               publication_membership=membership,_group_rights_cache={},logging=logging,
               roster_update=Mock(),icebreaker_schema=lambda:None,time=time,random=random,re=re)
    names={'silent_add_allowed','silent_add_enabled','silent_add_button','silent_add_keyboard',
           'silent_add_toggle','help_view','help_allowed','start','joined','publication_present','chat_manager_welcome'}
    for node in ast.parse(Path(__file__).with_name('main.py').read_text()).body:
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name in names:
            node.decorator_list=[]
            exec(compile(ast.Module(body=[node],type_ignores=[]),'main.py','exec'),scope)
    return scope


class SilentAddTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.bot=Obj(id=100,send_message=AsyncMock())
        self.h=load_handlers(self.db,self.bot)

    def toggle(self, uid, chat_type='private', chat_id=None, mode='on', source='help'):
        data='quiet_add:'+('help:' if source=='help' else '')+mode
        return Obj(from_user=Obj(id=uid),data=data,answer=AsyncMock(),
                   message=Obj(chat=Obj(id=uid if chat_id is None else chat_id,type=chat_type),
                               edit_reply_markup=AsyncMock()))

    def buttons(self, uid, chat, page='root', admin_chat=None):
        _,kb=self.h['help_view'](page,False,uid,admin_chat,chat_id=chat)
        return [b for row in kb.inline_keyboard for b in row]

    def quiet_buttons(self, uid, chat, page='root', admin_chat=None):
        return [b for b in self.buttons(uid,chat,page,admin_chat)
                if getattr(b,'callback_data','').startswith('quiet_add:')]

    async def activate(self, uid):
        await self.h['silent_add_toggle'](self.toggle(uid))

    async def add(self, uid, chat, old='left', new='member'):
        await self.h['joined'](Obj(bot=self.bot,chat=Obj(id=chat,type='supergroup'),
            old_chat_member=Obj(status=old),new_chat_member=Obj(status=new),from_user=Obj(id=uid),
            date=datetime.datetime.now(datetime.timezone.utc)))

    async def test_only_two_see_root_in_private(self):
        for uid in (OWNER,SECOND):
            self.assertEqual(len(self.quiet_buttons(uid,uid)),1)
            self.assertFalse(self.quiet_buttons(uid,-123))
            self.assertFalse(self.quiet_buttons(uid,uid,'text'))
            self.assertFalse(self.quiet_buttons(uid,uid,admin_chat=-100))
        self.assertFalse(self.quiet_buttons(OTHER,OTHER))
        self.assertFalse(self.quiet_buttons(OWNER,SECOND))
        self.assertEqual(self.quiet_buttons(OWNER,OWNER)[0].callback_data,'quiet_add:help:on')

    async def test_toggle_only_authorized_own_private_and_keeps_menu(self):
        for q in (self.toggle(OTHER),self.toggle(OWNER,'supergroup',-100),
                  self.toggle(SECOND,'private',OWNER)):
            await self.h['silent_add_toggle'](q)
            q.message.edit_reply_markup.assert_not_awaited()
        self.assertFalse(self.h['silent_add_enabled'](OTHER))
        self.assertFalse(self.h['silent_add_enabled'](OWNER))
        owner=self.toggle(OWNER)
        await self.h['silent_add_toggle'](owner)
        self.assertTrue(self.h['silent_add_enabled'](OWNER))
        self.assertFalse(self.h['silent_add_enabled'](SECOND))
        kb=owner.message.edit_reply_markup.await_args.kwargs['reply_markup']
        items=[b for row in kb.inline_keyboard for b in row]
        self.assertTrue(any(getattr(b,'callback_data','')=='helpnav:text' for b in items))
        self.assertTrue(any(getattr(b,'callback_data','')=='quiet_add:help:off' for b in items))
        await self.activate(SECOND)
        await self.h['silent_add_toggle'](self.toggle(OWNER,mode='off'))
        self.assertFalse(self.h['silent_add_enabled'](OWNER))
        self.assertTrue(self.h['silent_add_enabled'](SECOND))

    async def test_silent_join_and_start_no_messages(self):
        for uid,chat in ((OWNER,-101),(SECOND,-102)):
            await self.activate(uid)
            await self.add(uid,chat)
            self.assertEqual(self.db.execute('SELECT present FROM publication_membership WHERE chat=?',(chat,)).fetchone(),(1,))
            self.assertEqual(self.db.execute('SELECT enabled FROM icebreaker_settings WHERE chat=?',(chat,)).fetchone(),(0,))
            self.assertEqual(self.db.execute('SELECT chat FROM morning_disabled WHERE chat=?',(chat,)).fetchone(),(chat,))
            for content in ('/start','/start@Nebulavcbot nebula','/start quiet_group','/start ads'):
                m=Obj(chat=Obj(type='supergroup',id=chat),from_user=Obj(id=uid),text=content,answer=AsyncMock())
                await self.h['start'](m)
                m.answer.assert_not_awaited()
            # Even a combined service event cannot produce a welcome on quiet add.
            m=Obj(chat=Obj(type='supergroup',id=chat),from_user=Obj(id=uid),
                  new_chat_members=[Obj(id=self.bot.id,is_bot=True),Obj(id=333,is_bot=False)],bot=self.bot)
            await self.h['chat_manager_welcome'](m)
        self.bot.send_message.assert_not_awaited()
        self.assertEqual(self.h['roster_update'].call_count,2)

    async def test_normal_add_and_existing_settings_preserved(self):
        await self.add(OTHER,-123)
        self.bot.send_message.assert_awaited_once_with(-123,'Welcome',parse_mode='HTML')
        self.assertEqual(self.db.execute('SELECT enabled FROM icebreaker_settings WHERE chat=-123').fetchone(),(1,))
        await self.activate(OWNER)
        await self.add(OWNER,-123)
        self.assertEqual(self.db.execute('SELECT enabled FROM icebreaker_settings WHERE chat=-123').fetchone(),(1,))
        self.bot.send_message.assert_awaited_once()
        user=Obj(chat=Obj(type='group',id=-123),from_user=Obj(id=OTHER),text='/start quiet_group',answer=AsyncMock())
        await self.h['start'](user)
        user.answer.assert_awaited_once_with('Welcome',parse_mode='HTML')
        await self.h['silent_add_toggle'](self.toggle(OWNER,mode='off'))
        await self.add(OWNER,-124)
        self.assertEqual(self.bot.send_message.await_count,2)


if __name__=='__main__':
    unittest.main()
