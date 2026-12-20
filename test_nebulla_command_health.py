"""Offline diagnostic tests: don't connect or send anything to real chats."""
import sqlite3
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock
from nebulla_command_health import known_groups, group_config, inspect_groups, member_state, report_pages


class HealthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE publication_membership(chat INTEGER,present INTEGER);
            INSERT INTO publication_membership VALUES(-1,1),(-2,0),(-3,1),(100,1);
            CREATE TABLE broadcast_chats(chat INTEGER);
            INSERT INTO broadcast_chats VALUES(-2),(-4),(100);
            CREATE TABLE nebulla_chat_owner(chat INTEGER,user_id INTEGER);
            INSERT INTO nebulla_chat_owner VALUES(-1,77);
            CREATE TABLE text_disabled(chat INTEGER);
            INSERT INTO text_disabled VALUES(-3);
            CREATE TABLE nebulla_command_levels(chat INTEGER,command TEXT,level INTEGER);
            INSERT INTO nebulla_command_levels VALUES(-1,'/help',2),(-1,'!бан',3);
        ''')
        self.db.commit()

    def test_group_discovery_and_config_are_read_only(self):
        before=self.db.total_changes
        groups,excluded=known_groups(self.db)
        self.assertEqual(groups,[-4,-3,-1])
        self.assertEqual(excluded,1)
        cfg=group_config(self.db,groups)
        self.assertEqual(cfg[-1],dict(owner=True,ai=True,levels={'/help':2}))
        self.assertFalse(cfg[-3]['ai'])
        self.assertEqual(self.db.total_changes,before)

    def test_member_states(self):
        self.assertEqual(member_state(Obj(status='left'))[0],'absent')
        self.assertEqual(member_state(Obj(status='restricted',is_member=True,can_send_messages=False))[0],'blocked')
        self.assertEqual(member_state(Obj(status='member'),Obj(permissions=Obj(can_send_messages=False)))[0],'blocked')
        self.assertEqual(member_state(Obj(status='member'))[0],'public')
        self.assertEqual(member_state(Obj(status='administrator',can_delete_messages=True,can_restrict_members=True,can_pin_messages=False))[0],'partial')
        self.assertEqual(member_state(Obj(status='administrator',can_delete_messages=True,can_restrict_members=True,can_pin_messages=True))[0],'full')

    async def test_all_known_groups_inspected_without_sending(self):
        async def get_member(chat,uid):
            self.assertEqual(uid,7)
            if chat==-4: raise RuntimeError('private exception')
            return Obj(status='member' if chat==-3 else 'administrator',
                       can_delete_messages=True,can_restrict_members=True,can_pin_messages=True)
        async def get_chat(chat):
            return Obj(title='Group '+str(chat),type='supergroup',permissions=Obj(can_send_messages=True))
        bot=Obj(id=7,get_chat_member=AsyncMock(side_effect=get_member),get_chat=AsyncMock(side_effect=get_chat),send_message=AsyncMock())
        groups,excluded=known_groups(self.db)
        rows=await inspect_groups(bot,groups)
        self.assertEqual({r['state'] for r in rows},{'unknown','public','full'})
        self.assertEqual(bot.get_chat_member.await_count,3)
        bot.send_message.assert_not_awaited()
        pages=report_pages(rows,group_config(self.db,groups),excluded,True,True,lambda _:True)
        report='\n'.join(pages)
        self.assertIn('УВІМКНЕНО',report)
        self.assertIn('/help=2',report)
        self.assertIn('ШІ вимкнено',report)
        self.assertIn('не підтвердження фактичної відповіді',report)
        self.assertNotIn('private exception',report)

    def test_page_lengths(self):
        rows=[dict(chat=-i-1,title='🌌'*120,state='public',detail='без адмінки') for i in range(120)]
        pages=report_pages(rows,{},0,False,None,lambda _:True)
        self.assertGreater(len(pages),1)
        self.assertTrue(all(len(p.encode('utf-16-le'))//2<=3900 for p in pages))


if __name__=='__main__':
    unittest.main()
