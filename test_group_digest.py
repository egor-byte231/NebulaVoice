import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
import nebulla_group_digest as g

class DigestTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'state.db'
        self.now=datetime(2026,12,21,20,30,tzinfo=g.KYIV)
        with sqlite3.connect(self.path) as db:
            g.schema(db)
            db.execute("CREATE TABLE group_roster(chat INTEGER,user_id INTEGER,username TEXT,present INTEGER)")
            db.execute("CREATE TABLE mini_events(author INTEGER,kind TEXT,at INTEGER)")
            db.execute("CREATE TABLE social_release(id INTEGER,started INTEGER)")
            db.execute("INSERT INTO social_release VALUES(1,?)",(int(datetime(2026,12,1,tzinfo=g.KYIV).timestamp()),))
            for uid in range(1,7):
                db.execute("INSERT INTO group_roster VALUES(?,?,?,1)",(g.CHAT,uid,'test_user' if uid==1 else None))
                db.execute("INSERT INTO social_message_names VALUES(?,?)",(uid,'<Name&'+str(uid)+'>'))
                for n in range(7-uid):
                    for day in (20,21):
                        db.execute("INSERT INTO social_messages VALUES(?,?,?,?)",(g.CHAT,uid*100+day*10+n,uid,int(datetime(2026,12,day,10,tzinfo=g.KYIV).timestamp())))
            db.execute("INSERT INTO social_messages VALUES(-100999,1,999,?)",(int(self.now.timestamp())-5,))
    def test_preview_and_scheduled_rewards_once(self):
        rows=g.prepare(self.path,self.now)
        self.assertEqual(len(rows),3)
        daily=dict(rows)['preview-v1:daily']
        self.assertIn('21</b>',daily);self.assertIn('6</b>',daily)
        self.assertIn('blockquote expandable',daily)
        self.assertIn('https://t.me/test_user',daily)
        self.assertIn('https://t.me/c/3926014033/',daily)
        self.assertNotIn('tg://user',daily)
        self.assertIn('&lt;Name&amp;1&gt;',daily)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM social_ledger').fetchone()[0],0)
        for ref,_ in rows: g.mark_sent(self.path,ref)
        self.assertEqual(g.prepare(self.path,self.now),[])
        due=self.now.replace(hour=21,minute=0)
        rows=g.prepare(self.path,due)
        self.assertEqual(set(dict(rows)),{'daily:2026-12-21','weekly:2026-12-21'})
        self.assertIn('14.12.2026 00:00 — 21.12.2026 00:00',dict(rows)['weekly:2026-12-21'])
        g.prepare(self.path,due)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT uid,SUM(delta) FROM social_ledger GROUP BY uid ORDER BY uid').fetchall(),
                             [(1,600),(2,425),(3,300),(4,180),(5,120)])
        for ref,_ in rows: g.mark_sent(self.path,ref)
        self.assertEqual(g.prepare(self.path,due),[])
    def test_achievement_new_not_historical_or_other_group(self):
        rows=g.prepare(self.path,self.now)
        for ref,_ in rows: g.mark_sent(self.path,ref)
        with sqlite3.connect(self.path) as db:
            now=int(self.now.timestamp())
            db.executemany("INSERT INTO mini_events VALUES(?,?,?)",[(1,'text',now),(999,'text',now)])
        rows=g.prepare(self.path,self.now)
        self.assertEqual(set(dict(rows)),{'achievement:1:text:1','achievement:1:all:1'})
        for ref,body in rows:
            self.assertIn('https://t.me/test_user',body)
            g.mark_sent(self.path,ref)
        self.assertEqual(g.prepare(self.path,self.now),[])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM social_ledger').fetchone()[0],0)
    def test_kyiv_dst_and_weekly_cutoff(self):
        summer=datetime(2026,7,6,21,tzinfo=g.KYIV)
        winter=datetime(2026,12,21,21,tzinfo=g.KYIV)
        self.assertEqual(g.periods(summer)[0][3].utcoffset().total_seconds(),10800)
        self.assertEqual(g.periods(winter)[0][3].utcoffset().total_seconds(),7200)

if __name__=='__main__': unittest.main()
