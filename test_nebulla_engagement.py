import sqlite3
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo
from nebulla_engagement import active, observe, idle_claim, night, social_feedback, casual_reply, schema

class EngagementTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        schema(self.db)
        self.now=200000
    def test_idle_resumes_after_three_human_messages(self):
        for i in range(3): observe(self.db,-1,self.now+i)
        self.assertTrue(active(self.db,-1,self.now+5))
        self.assertFalse(active(self.db,-1,self.now+3602))
        for i in range(2):
            observe(self.db,-1,self.now+3700+i)
            self.assertFalse(active(self.db,-1,self.now+3700+i))
        observe(self.db,-1,self.now+3702)
        self.assertTrue(active(self.db,-1,self.now+3702))
    def test_idle_once_per_episode_and_never_after_hour(self):
        for i in range(3): observe(self.db,-1,self.now+i)
        self.assertFalse(idle_claim(self.db,-1,self.now+301))
        self.assertTrue(idle_claim(self.db,-1,self.now+302))
        self.assertFalse(idle_claim(self.db,-1,self.now+900))
        self.assertFalse(idle_claim(self.db,-1,self.now+3602))
    def test_night_uses_custom_and_wraparound(self):
        def stamp(h):
            return datetime(2026,1,1,h,tzinfo=ZoneInfo('Europe/Kyiv')).timestamp()
        with patch('nebulla_chat_flags.option',side_effect=lambda chat,key,default: {'night_start':1320,'night_end':420}.get(key,default)):
            self.assertTrue(night(self.db,-1,stamp(23)))
            self.assertTrue(night(self.db,-1,stamp(6)))
            self.assertFalse(night(self.db,-1,stamp(7)))
    def test_social_threshold_and_cooldown(self):
        with patch('nebulla_engagement.night',return_value=False):
            self.assertFalse(social_feedback(self.db,1,self.now))
            self.assertFalse(social_feedback(self.db,1,self.now+1))
            self.assertTrue(social_feedback(self.db,1,self.now+2))
            for i in range(5): self.assertFalse(social_feedback(self.db,1,self.now+10+i))
    def test_neutral_laugh_and_rare_rhyme(self):
        self.assertTrue(casual_reply('ахахахахах'))
        self.assertEqual(casual_reply('да',roll=0),'пизда')
        self.assertIsNone(casual_reply('да',roll=.1))
        self.assertIsNone(casual_reply('да','Продолжим?',roll=0))
        self.assertIsNone(casual_reply('да, конечно',roll=0))
