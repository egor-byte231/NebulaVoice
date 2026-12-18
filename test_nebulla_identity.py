import asyncio
import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

import nebulla_identity as identity
from nebulla_test_moderation import handle


def member(uid, name, status='kicked'):
    return Obj(user=Obj(id=uid, username=name, full_name='User', is_bot=False), status=status)


class IdentityTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        old = os.getcwd()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, old)
        os.chdir(tmp.name)
        self.db = sqlite3.connect('state.db')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE group_roster(chat,user_id,username,first_seen,last_seen)')
        self.db.execute("INSERT INTO group_roster VALUES(-1,3,'Former',1,2)")
        identity.install(self.db)
        self.users = {1: member(1,'Owner','creator'), 2: member(2,'Erorr_Code_X'), 3: member(3,'Changed')}
        self.bot = AsyncMock()
        self.bot.id=99
        self.users[99]=member(99,'Nebulla','administrator')
        self.users[99].can_restrict_members=True
        self.bot.get_chat_member.side_effect = lambda chat, uid: self.users[uid]
        self.bot.get_chat_administrators.return_value = [self.users[1]]
        self.bot.unban_chat_member.return_value = True
        self.msg = Obj(chat=Obj(id=-1),from_user=self.users[1].user,sender_chat=None,
                       bot=self.bot,reply=AsyncMock(),reply_to_message=None)

    async def test_unban_aliases(self):
        with patch.object(identity,'remote',return_value=2) as remote:
            for cmd in ('/unban @Erorr_Code_X','Разбан @erorr_code_x','!розбан 2'):
                self.msg.text = cmd
                await handle(self.msg)
                self.bot.unban_chat_member.assert_awaited_once_with(-1,2,only_if_banned=True)
                self.bot.unban_chat_member.reset_mock()
                self.users[2].status = 'left'
            remote.assert_awaited_once()
            self.assertIn('бану вже не було',self.msg.reply.call_args.args[0])
            self.assertEqual(self.db.execute('SELECT user_id,banned FROM nebulla_ban_events').fetchall(),[(2,0)])

    async def test_history_is_not_authority(self):
        with self.db:
            self.db.execute("UPDATE group_roster SET username='Changed'")
        identity.install(self.db)
        self.assertEqual(set(self.db.execute('SELECT username FROM nebulla_names')), {('former',),('changed',)})
        with patch.object(identity,'remote',return_value=None):
            with self.assertRaises(ValueError):
                await identity.resolve(self.bot,self.db,-1,'Former')
        self.users[2].user.username = 'Former'
        with patch.object(identity,'remote',return_value=2):
            self.assertEqual((await identity.resolve(self.bot,self.db,-1,'Former')).user.id,2)

    async def test_ban_history(self):
        with self.db:
            identity.ban_event(self.db,-1,self.users[2].user,True,100)
            identity.ban_event(self.db,-1,self.users[2].user,False,101)
            self.db.execute('DELETE FROM nebulla_names')
        self.assertEqual((await identity.resolve(self.bot,self.db,-1,'Erorr_Code_X')).user.id,2)
        self.assertEqual(self.db.execute('SELECT count(*) FROM nebulla_ban_events').fetchone()[0],2)

    async def test_unknown_and_mismatched_names(self):
        with patch.object(identity,'remote',return_value=3):
            self.msg.text='/unban @Erorr_Code_X'
            await handle(self.msg)
            self.bot.unban_chat_member.assert_not_awaited()
            self.assertIn('підтвердити', self.msg.reply.call_args.args[0])

    async def test_mtproto(self):
        from telethon import types, functions
        client=AsyncMock()
        client.return_value=Obj(peer=types.PeerUser(2))
        with patch.dict(os.environ,TELEGRAM_API_ID='123',TELEGRAM_API_HASH='stub',BOT_TOKEN='stub'), \
             patch('telethon.TelegramClient',return_value=client):
            try:
                self.assertEqual(await identity.remote('erorr_code_x'),2)
                self.assertIsInstance(client.call_args.args[0],functions.contacts.ResolveUsernameRequest)
                client.is_connected=lambda:True
                client.return_value=Obj(peer=types.PeerChannel(2))
                self.assertIsNone(await identity.remote('other'))
            finally:
                await identity.close()

    async def test_mute_and_ban(self):
        self.users[2].status='member'
        with patch.object(identity,'remote',return_value=2) as remote:
            self.msg.text='!мут @Erorr_Code_X 10 хв'
            await handle(self.msg)
            self.bot.restrict_chat_member.assert_awaited_once()
            self.msg.text='!бан @Erorr_Code_X'
            await handle(self.msg)
            self.bot.ban_chat_member.assert_awaited_once()
            remote.assert_awaited_once()
            self.assertEqual(self.db.execute('SELECT user_id,banned FROM nebulla_ban_events').fetchall(),[(2,1)])

    async def test_admin_fallback(self):
        self.bot.get_chat_administrators.return_value=[self.users[1]]
        with patch.object(identity,'remote',return_value=None):
            self.assertEqual((await identity.resolve(self.bot,self.db,-1,'Owner')).user.id,1)

    async def test_other_group_does_not_wait(self):
        from nebulla_admin_levels import chat_lock
        self.msg.text='/unban 2'
        async with chat_lock(-2):
            await asyncio.wait_for(handle(self.msg),1)
        self.bot.unban_chat_member.assert_awaited_once()

    async def test_missing_rights(self):
        self.msg.text='/unban 2'
        self.users[99].can_restrict_members=False
        await handle(self.msg)
        self.bot.unban_chat_member.assert_not_awaited()
        self.users[99].can_restrict_members=True
        self.msg.from_user=self.users[3].user
        self.msg.text='!бан @Unknown'
        with patch.object(identity,'remote') as remote:
            await handle(self.msg)
            remote.assert_not_awaited()
        self.bot.ban_chat_member.assert_not_awaited()

    async def test_repeated_commands_serialized(self):
        self.msg.text='/unban 2'
        active=0
        peak=0
        async def unban(*args, **kwargs):
            nonlocal active,peak
            active+=1
            peak=max(active,peak)
            await asyncio.sleep(.01)
            active-=1
            return True
        self.bot.unban_chat_member.side_effect=unban
        await asyncio.gather(handle(self.msg),handle(self.msg))
        self.assertEqual(peak,1)
        self.assertEqual(self.bot.unban_chat_member.await_count,2)

    async def test_reply_and_hierarchy(self):
        self.msg.text='!розбан'
        self.msg.reply_to_message=Obj(from_user=self.users[2].user,sender_chat=None)
        await handle(self.msg)
        self.bot.unban_chat_member.assert_awaited_once_with(-1,2,only_if_banned=True)
        self.msg.text='/unban 1'
        await handle(self.msg)
        self.bot.unban_chat_member.assert_awaited_once()

if __name__ == '__main__':
    unittest.main()
