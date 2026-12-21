import sqlite3
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock
from nebulla_engagement import repeated_word, repeat_candidate, repeat_group_word, repeat_vote

class ChorusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.bot=Obj(id=999,send_message=AsyncMock())
        self.now=200000
    def msg(self,uid,word='мяу',target=None,chat=-42,topic=0,is_bot=False,offset=0):
        return Obj(chat=Obj(id=chat,type='supergroup'),from_user=Obj(id=uid,is_bot=is_bot),
                   text=word,reply_to_message=target,message_id=uid+2000,
                   message_thread_id=topic,is_topic_message=bool(topic),
                   date=datetime.fromtimestamp(self.now+offset,timezone.utc))
    async def send(self,*args,**kwargs):
        return await repeat_group_word(self.db,self.bot,self.msg(*args,**kwargs),self.now+kwargs.get('offset',0))
    async def test_three_distinct_people_and_cooldown(self):
        for _ in range(4): self.assertFalse(await self.send(1))
        self.assertFalse(await self.send(2,'МЯУ!'))
        self.assertTrue(await self.send(3))
        self.bot.send_message.assert_awaited_once_with(-42,'мяу',parse_mode=None)
        for i in range(4,9): self.assertFalse(await self.send(i))
        self.assertEqual(self.bot.send_message.await_count,1)
    async def test_general_words_and_independent_targets(self):
        a=Obj(message_id=55,from_user=Obj(id=44),voice=True)
        b=Obj(message_id=56,from_user=Obj(id=44),video_note=True)
        await self.send(1,'гав',target=a,topic=9)
        await self.send(2,'ГАВ',target=a,topic=9)
        await self.send(3,'гав',target=b,topic=9)
        self.bot.send_message.assert_not_awaited()
        self.assertTrue(await self.send(4,'гав',target=a,topic=9))
        self.bot.send_message.assert_awaited_once_with(-42,'гав',parse_mode=None,message_thread_id=9,
             reply_parameters={'message_id':55,'allow_sending_without_reply':False})
        await self.send(5,'гав',target=b,topic=9)
        self.assertTrue(await self.send(6,'гав',target=b,topic=9))
        self.assertEqual(self.bot.send_message.await_args.kwargs['reply_parameters']['message_id'],56)
    async def test_no_bot_votes_or_own_replies(self):
        own=Obj(message_id=51,from_user=Obj(id=999))
        inline=Obj(message_id=52,from_user=Obj(id=20),via_bot=Obj(id=999))
        for target in (own,inline):
            for i in range(1,5): self.assertFalse(await self.send(i,target=target))
        for i in range(1,5): self.assertFalse(await self.send(i,is_bot=True))
        self.bot.send_message.assert_not_awaited()
    async def test_time_and_chat_isolation(self):
        await self.send(1)
        await self.send(2)
        await self.send(3,chat=-43)
        self.assertFalse(await self.send(3,offset=91))
        self.assertFalse(await self.send(4,offset=92))
        self.assertTrue(await self.send(5,offset=93))
    def test_only_safe_single_words(self):
        for text in ('/social','@username','https://example.com','мяу гав','12345','дебил','fuck','пизда'):
            self.assertIsNone(repeated_word(text),text)
        self.assertEqual(repeated_word('Мяу!'),'мяу')
        self.assertEqual(repeated_word('LOL'),'lol')
        self.assertEqual(repeated_word('ХАХАХА'),'хахаха')
