import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as Obj
import nebulla_group_digest as g

OTHER=-1001234567890
ABSENT=-1009876543210
OFF=-1001234567891

class DigestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'state.db'
        self.now=datetime(2026,12,21,20,30,tzinfo=g.KYIV)
        g.initialize(self.path)
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE group_roster(chat INTEGER,user_id INTEGER,username TEXT,present INTEGER)")
            db.execute("CREATE TABLE mini_events(chat INTEGER,message INTEGER,kind TEXT,author INTEGER,at INTEGER,body TEXT,tokens INTEGER,PRIMARY KEY(chat,message,kind))")
            db.execute("INSERT INTO social_release VALUES(1,?)",(int(datetime(2026,12,1,tzinfo=g.KYIV).timestamp()),))
            db.execute("CREATE TABLE publication_membership(chat INTEGER PRIMARY KEY,present INTEGER)")
            db.executemany("INSERT INTO publication_membership VALUES(?,?)",[(g.CHAT,1),(OTHER,1),(ABSENT,0),(OFF,1)])
            db.execute("CREATE TABLE social_top_disabled(chat INTEGER PRIMARY KEY)")
            db.execute("INSERT INTO social_top_disabled VALUES(?)",(OFF,))
            for uid in range(1,7):
                db.execute("INSERT INTO group_roster VALUES(?,?,?,1)",(g.CHAT,uid,'test_user' if uid==1 else None))
                db.execute("INSERT INTO social_message_names VALUES(?,?)",(uid,'<Name&'+str(uid)+'>'))
                for n in range(7-uid):
                    for day in (20,21):
                        db.execute("INSERT INTO social_messages VALUES(?,?,?,?)",(g.CHAT,uid*100+day*10+n,uid,int(datetime(2026,12,day,10,tzinfo=g.KYIV).timestamp())))
            for chat in (OTHER,ABSENT,OFF):
                db.execute("INSERT INTO social_messages VALUES(?,?,?,?)",(chat,1,1,int(self.now.timestamp())-5))
        self.conn=sqlite3.connect(self.path)
        self.conn.row_factory=sqlite3.Row
        self.addCleanup(self.conn.close)

    async def query(self,sql,params=()):
        with self.conn:
            return [dict(row) for row in self.conn.execute(sql,params).fetchall()]

    async def test_all_groups_no_preview_and_awards_once_after_delivery(self):
        self.assertEqual(g.prepare(self.path,self.now),[])
        due=self.now.replace(hour=21,minute=0)
        rows=g.prepare(self.path,due)
        reports={(chat,ref):body for chat,ref,body in rows}
        self.assertEqual(set(reports),{(chat,ref) for chat in (g.CHAT,OTHER) for ref in ('daily:2026-12-21','weekly:2026-12-21')})
        daily=reports[g.CHAT,'daily:2026-12-21']
        self.assertIn('21</b>',daily);self.assertIn('6</b>',daily)
        self.assertIn('blockquote expandable',daily)
        self.assertIn('https://t.me/test_user',daily)
        self.assertIn('https://t.me/c/3926014033/',daily)
        self.assertNotIn('tg://user',daily)
        self.assertIn('&lt;Name&amp;1&gt;',daily)
        self.assertIn('14.12.2026 00:00 — 21.12.2026 00:00',reports[g.CHAT,'weekly:2026-12-21'])
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM social_ledger').fetchone()[0],0)
        g.prepare(self.path,due)
        for chat,ref,_ in rows:
            if chat==g.CHAT:
                body,_=g.refresh_pending_report(self.path,chat,ref,20)
                self.assertIn('Нагороди не видано: ніхто не набрав',body)
                g.mark_sent(self.path,chat,ref);g.mark_sent(self.path,chat,ref)
        self.assertEqual(list(self.conn.execute('SELECT uid,delta FROM social_ledger')),[])
        self.assertEqual({r[0] for r in g.prepare(self.path,due)},{OTHER})

    async def test_chat_retry_blocks_only_target_and_keeps_outbox(self):
        from unittest.mock import patch
        g.prepare(self.path,self.now)
        due=self.now.replace(hour=21,minute=0)
        rows=g.prepare(self.path,due)
        self.assertEqual({row[0] for row in rows},{g.CHAT,OTHER})
        with patch.object(g.clock,"time",return_value=due.timestamp()):
            g.postpone_chat(self.path,g.CHAT,3600,"chat_unavailable")
        self.assertEqual({row[0] for row in g.pending_only(self.path,due)},{OTHER})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM group_digest_outbox WHERE chat=? AND sent=0",(g.CHAT,)).fetchone()[0],2)
        self.assertEqual({row[0] for row in g.pending_only(self.path,due.replace(hour=22))},{g.CHAT,OTHER})
        g.clear_chat_retry(self.path,g.CHAT)
        self.assertEqual({row[0] for row in g.pending_only(self.path,due)},{g.CHAT,OTHER})
        self.assertEqual(g.digest_failure(Obj(message="Bad Request: chat not found")),("chat_unavailable",21600))

    async def test_digest_pagination_snapshot_and_rewards(self):
        due=self.now.replace(hour=21,minute=0)
        stamp=int(self.now.timestamp())
        with self.conn:
            for uid in range(1,6):
                self.conn.executemany("INSERT INTO social_messages VALUES(?,?,?,?)",
                                      ((g.CHAT,100000+uid*1000+n,uid,stamp) for n in range(200)))
            for uid in range(7,46):
                self.conn.execute("INSERT INTO social_message_names VALUES(?,?)",(uid,f'Participant-{uid}'))
                self.conn.execute("INSERT INTO social_messages VALUES(?,?,?,?)",(g.CHAT,90000+uid,uid,stamp))
        g.prepare(self.path,self.now)
        g.prepare(self.path,due)
        ref='daily:2026-12-21'
        g.refresh_pending_report(self.path,g.CHAT,ref,20)
        first,n=g.saved_page(self.path,g.CHAT,ref,0)
        second,n2=g.saved_page(self.path,g.CHAT,ref,1)
        third,n3=g.saved_page(self.path,g.CHAT,ref,2)
        self.assertEqual((n,n2,n3),(3,3,3))
        self.assertIn('45</b>',first)
        self.assertIn('20. ',first)
        self.assertNotIn('21. ',first)
        self.assertIn('21. ',second)
        self.assertIn('40. ',second)
        self.assertIn('41. ',third)
        self.assertIn('45. ',third)
        self.assertEqual(first.count(' · +'),5)
        self.assertNotIn(' · +',second+third)
        self.assertIsNone(g.saved_page(self.path,g.CHAT,ref,3))
        self.assertIsNone(g.saved_page(self.path,ABSENT,ref,0))
        self.assertEqual(g.page_buttons(ref,0,3),[('1 / 3',g.PAGE_PREFIX+ref+':noop'),('▶️',g.PAGE_PREFIX+ref+':1')])
        self.assertEqual(g.page_buttons(ref,1,3)[0],('◀️',g.PAGE_PREFIX+ref+':0'))
        self.assertEqual(len(g.page_buttons(ref,2,3)),2)
        self.assertEqual(g.page_buttons(ref,0,1),[])
        weekly,rewards=g.format_report_pages(self.conn,g.CHAT,'weekly',g.at(due.date()),due,member_count=20)
        self.assertEqual(len(weekly),3)
        self.assertEqual(rewards,list(enumerate(g.PRIZES['weekly'],1)))
        self.assertIn('45. ',weekly[-1])
        self.assertNotIn(' · +',weekly[1]+weekly[2])
        self.assertTrue(all(len(data.encode())<=64 for _,data in g.page_buttons(ref,1,3)))
        with self.conn:
            self.conn.execute("INSERT INTO social_messages VALUES(?,?,?,?)",(g.CHAT,99999,45,stamp))
        g.initialize(self.path)
        self.assertEqual(g.saved_page(self.path,g.CHAT,ref,2),(third,3))
        g.mark_sent(self.path,g.CHAT,ref);g.mark_sent(self.path,g.CHAT,ref)
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT uid,delta FROM social_ledger ORDER BY uid")],
                         list(enumerate(g.PRIZES['daily'],1)))

    async def test_reward_thresholds_group_size_and_legacy_pending(self):
        due=self.now.replace(hour=21,minute=0)
        # Exact boundary, one below, and eligible users outside the top five.
        with self.conn:
            self.conn.execute("DELETE FROM social_messages WHERE chat=?",(g.CHAT,))
            for day,counts in ((21,[105,104,103,102,100,100,99]),(20,[205,204,203,202,200,200,199])):
                stamp=int(datetime(2026,12,day,10,tzinfo=g.KYIV).timestamp())
                for uid,count in enumerate(counts,1):
                    self.conn.executemany("INSERT INTO social_messages VALUES(?,?,?,?)",
                        ((g.CHAT,day*100000+uid*1000+n,uid,stamp) for n in range(count)))
        g.prepare(self.path,self.now)
        g.prepare(self.path,due)
        for kind in ('daily','weekly'):
            ref=f'{kind}:2026-12-21'
            # Simulate pending rewards from before this update.
            with self.conn:
                self.conn.execute("INSERT INTO group_digest_awards VALUES(?,?,?,?)",(g.CHAT,ref,7,999))
            for members,reason in ((19,'у групі 19'),(None,'не вдалося перевірити')):
                body,_=g.refresh_pending_report(self.path,g.CHAT,ref,members)
                self.assertIn(reason,body)
                self.assertNotIn(' · +',body)
                self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM group_digest_awards WHERE chat=? AND ref=?",(g.CHAT,ref)).fetchone()[0],0)
            body,_=g.refresh_pending_report(self.path,g.CHAT,ref,20)
            self.assertEqual(body.count(' · +'),5)
            self.assertIn('7. ',body)
            self.assertEqual([tuple(r) for r in self.conn.execute("SELECT uid,amount FROM group_digest_awards WHERE chat=? AND ref=? ORDER BY uid",(g.CHAT,ref))],
                             list(enumerate(g.PRIZES[kind],1)))
            g.mark_sent(self.path,g.CHAT,ref)
            g.mark_sent(self.path,g.CHAT,ref)
            self.assertIsNone(g.refresh_pending_report(self.path,g.CHAT,ref,19))
        self.assertEqual([tuple(r) for r in self.conn.execute('SELECT uid,SUM(delta) FROM social_ledger GROUP BY uid ORDER BY uid')],
                         [(1,600),(2,425),(3,300),(4,180),(5,120)])

    async def test_partial_rewards_explain_insufficient_messages(self):
        due=self.now.replace(hour=21,minute=0)
        for kind,day in (('daily',21),('weekly',20)):
            minimum=g.MIN_MESSAGES[kind]
            stamp=int(datetime(2026,12,day,10,tzinfo=g.KYIV).timestamp())
            with self.conn:
                self.conn.execute("DELETE FROM social_messages WHERE chat=?",(g.CHAT,))
                for uid,count in ((1,minimum),(2,minimum-1)):
                    self.conn.executemany("INSERT INTO social_messages VALUES(?,?,?,?)",
                        ((g.CHAT,uid*1000+n,uid,stamp) for n in range(count)))
            start,end=(g.at(due.date()),due) if kind=='daily' else (g.at(due.date()-g.timedelta(days=7)),g.at(due.date()))
            pages,rewards=g.format_report_pages(self.conn,g.CHAT,kind,start,end,member_count=20)
            self.assertEqual(rewards,[(1,g.PRIZES[kind][0])])
            self.assertIn(f'без нагороди (мін. {minimum} повід.)',pages[0])
            self.assertNotIn('Нагороди не видано:',pages[0])

    def event(self,chat,uid,mid,stamp,kind='supergroup'):
        return Obj(chat=Obj(id=chat,type=kind),from_user=Obj(id=uid,full_name='Test <user>',username='test_user',is_bot=False),
                   message_id=mid,date=datetime.fromtimestamp(stamp,g.KYIV))

    async def test_achievement_instant_global_dedup_without_old_spam(self):
        stamp=int(self.now.timestamp())
        e=self.event(OTHER,1,10,stamp)
        before=await g.day_before(self.query,1,stamp)
        await self.query("INSERT INTO mini_events VALUES(?,?,?,?,?,?,?)",(OTHER,10,'text',1,stamp,'',0))
        g._WAKE.clear()
        await g.completed(self.query,e,before,'text')
        self.assertTrue(g._WAKE.is_set())
        rows=g.prepare(self.path,self.now)
        self.assertEqual({(chat,ref) for chat,ref,_ in rows},{(OTHER,'achievement:1:text:1'),(OTHER,'achievement:1:all:1')})
        self.assertTrue(all('https://t.me/test_user' in body for _,_,body in rows))
        await g.completed(self.query,self.event(g.CHAT,1,10,stamp),before,'text')
        self.assertEqual(len(g.prepare(self.path,self.now)),2)
        for chat,ref,_ in rows:g.mark_sent(self.path,chat,ref)
        await self.query("INSERT INTO mini_events VALUES(?,?,?,?,?,?,?)",(g.CHAT,11,'text',1,stamp,'',0))
        await g.completed(self.query,self.event(g.CHAT,1,11,stamp),await g.day_before(self.query,1,stamp),'text')
        self.assertEqual(g.prepare(self.path,self.now),[])

    async def test_day_achievement_and_private_privacy(self):
        stamp=int(self.now.timestamp())
        before=await g.day_before(self.query,99,stamp)
        self.assertTrue(before[1])
        await self.query("INSERT INTO social_active_days VALUES(?,?)",(99,stamp//86400))
        await self.query("INSERT INTO social_messages VALUES(?,?,?,?)",(OTHER,99,99,stamp))
        await g.completed(self.query,self.event(OTHER,99,99,stamp),before)
        rows=g.prepare(self.path,self.now)
        self.assertEqual([(r[0],r[1]) for r in rows],[(OTHER,'achievement:99:days:1')])
        g.mark_sent(self.path,*rows[0][:2])
        before=await g.day_before(self.query,100,stamp)
        await self.query("INSERT INTO social_active_days VALUES(?,?)",(100,stamp//86400))
        await g.completed(self.query,self.event(100,100,1,stamp,'private'),before)
        self.assertEqual(g.prepare(self.path,self.now),[])
        self.assertFalse((await g.day_before(self.query,100,stamp))[1])

    async def test_kyiv_dst_and_weekly_cutoff(self):
        summer=datetime(2026,7,6,21,tzinfo=g.KYIV)
        winter=datetime(2026,12,21,21,tzinfo=g.KYIV)
        self.assertEqual(g.periods(summer)[0][3].utcoffset().total_seconds(),10800)
        self.assertEqual(g.periods(winter)[0][3].utcoffset().total_seconds(),7200)

if __name__=='__main__': unittest.main()
