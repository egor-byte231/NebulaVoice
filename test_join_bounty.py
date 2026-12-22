"""Offline checks for the owner-only group join bounty and its removal penalty."""
import datetime
import sqlite3
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

import nebulla_join_bounty as bounty

OWNER = 1015195089
OTHER = 555


def at(hours=0, minutes=0):
    return datetime.datetime(2026, 12, 22, 12, 0, tzinfo=datetime.timezone.utc) + datetime.timedelta(hours=hours, minutes=minutes)


class JoinBountyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        bounty.schema(self.db)
        self.bot = Obj(send_message=AsyncMock())
        self.set_members(12)

    def set_members(self, count):
        self.bot.get_chat_member_count = AsyncMock(return_value=count)

    def event(self, uid=OWNER, chat=-100, when=None, title='Тестова група'):
        return Obj(chat=Obj(id=chat, title=title), from_user=Obj(id=uid) if uid is not None else None,
                   date=when or at())

    def ledger(self, uid=OWNER):
        return self.db.execute('SELECT ref,item,delta FROM social_ledger WHERE uid=? ORDER BY id', (uid,)).fetchall()

    def balance(self, uid=OWNER):
        return self.db.execute('SELECT COALESCE(SUM(delta),0) FROM social_ledger WHERE uid=?', (uid,)).fetchone()[0]

    async def test_owner_reward_for_ten_plus_group(self):
        paid = await bounty.bot_joined(self.bot, self.db, self.event(), OWNER)
        self.assertEqual(paid, 500)
        self.assertEqual(self.ledger(), [('join-bounty:-100:1797940800', 'join-bounty', 500)])
        self.assertEqual(self.balance(), 500)
        self.bot.send_message.assert_awaited_once()
        self.assertIn('+500 N-Coins', self.bot.send_message.await_args.args[1])
        self.assertEqual(self.db.execute('SELECT rewarded,members FROM join_bounty WHERE chat=-100').fetchone(), (1, 12))

    async def test_join_after_deadline_is_not_paid(self):
        late = datetime.datetime(2026, 12, 27, 0, 1, tzinfo=datetime.timezone.utc)
        self.assertIsNone(await bounty.bot_joined(self.bot, self.db, self.event(when=late), OWNER))
        self.assertEqual(self.balance(), 0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM join_bounty').fetchone()[0], 0)
        self.assertIn('завершилася', self.bot.send_message.await_args.args[1])

    async def test_join_exactly_at_deadline_is_paid(self):
        edge = datetime.datetime(2026, 12, 26, 21, 59, tzinfo=datetime.timezone.utc)
        self.assertEqual(await bounty.bot_joined(self.bot, self.db, self.event(when=edge), OWNER), 500)
        self.assertEqual(self.balance(), 500)

    async def test_any_human_inviter_is_paid_and_unknown_count_is_not(self):
        self.assertEqual(await bounty.bot_joined(self.bot, self.db, self.event(uid=OTHER), OWNER), 500)
        self.assertEqual(self.balance(OTHER), 500)
        self.assertEqual(self.db.execute('SELECT inviter FROM join_bounty WHERE chat=-100').fetchone(), (OTHER,))
        self.bot.get_chat_member_count = None
        self.assertEqual(await bounty.bot_joined(self.bot, self.db, self.event(chat=-101), OWNER), None)
        self.assertEqual(self.balance(), 0)
        bot_event = self.event(chat=-102)
        bot_event.from_user.is_bot = True
        self.assertEqual(await bounty.bot_joined(self.bot, self.db, bot_event, OWNER), None)

    async def test_small_group_is_reported_but_not_paid(self):
        self.set_members(7)
        paid = await bounty.bot_joined(self.bot, self.db, self.event(), OWNER)
        self.assertEqual(paid, None)
        self.assertEqual(self.balance(), 0)
        self.assertEqual(self.db.execute('SELECT rewarded,members FROM join_bounty WHERE chat=-100').fetchone(), (0, 7))
        self.assertIn('лише 7 учасників', self.bot.send_message.await_args.args[1])

    async def test_repeat_entry_does_not_pay_twice(self):
        await bounty.bot_joined(self.bot, self.db, self.event(), OWNER)
        self.assertEqual(await bounty.bot_joined(self.bot, self.db, self.event(when=at(hours=1)), OWNER), None)
        self.assertEqual(self.balance(), 500)
        self.bot.send_message.assert_awaited_once()

    async def test_small_group_can_be_paid_after_it_grows(self):
        self.set_members(7)
        await bounty.bot_joined(self.bot, self.db, self.event(), OWNER)
        self.set_members(11)
        paid = await bounty.bot_joined(self.bot, self.db, self.event(when=at(hours=2)), OWNER)
        self.assertEqual(paid, 500)
        self.assertEqual(self.balance(), 500)
        self.assertEqual(self.db.execute('SELECT rewarded,members FROM join_bounty WHERE chat=-100').fetchone(), (1, 11))

    async def test_removal_within_six_hours_charges_500_once(self):
        await bounty.bot_joined(self.bot, self.db, self.event(), OWNER)
        fine = await bounty.bot_left(self.bot, self.db, self.event(when=at(hours=1)), OWNER)
        self.assertEqual(fine, -500)
        self.assertEqual(self.balance(), 0)
        self.assertEqual([row[0] for row in self.ledger()],
                         ['join-bounty:-100:1797940800', 'join-bounty-fine:-100:1797940800'])
        self.assertIn('−500 N-Coins', self.bot.send_message.await_args.args[1])
        self.assertEqual(await bounty.bot_left(self.bot, self.db, self.event(when=at(hours=2)), OWNER), None)
        self.assertEqual(self.balance(), 0)

    async def test_removal_after_six_hours_has_no_fine(self):
        await bounty.bot_joined(self.bot, self.db, self.event(), OWNER)
        self.assertEqual(await bounty.bot_left(self.bot, self.db, self.event(when=at(hours=7)), OWNER), None)
        self.assertEqual(self.balance(), 500)
        self.assertEqual(self.db.execute('SELECT left_at,fined FROM join_bounty WHERE chat=-100').fetchone(),
                         (1797966000, 1))

    async def test_balance_can_go_negative(self):
        await bounty.bot_joined(self.bot, self.db, self.event(), OWNER)
        self.db.execute("INSERT INTO social_ledger(uid,ref,item,delta) VALUES (?,?,?,?)",
                        (OWNER, 'test:purchase', 'case', -900))
        self.db.commit()
        self.assertEqual(self.balance(), -400)
        self.assertEqual(await bounty.bot_left(self.bot, self.db, self.event(when=at(hours=1)), OWNER), -500)
        self.assertEqual(self.balance(), -900)

    async def test_fine_is_charged_to_the_inviter(self):
        self.db.execute('INSERT INTO join_bounty(chat,inviter,joined_at,members,rewarded) VALUES (?,?,?,?,1)',
                        (-100, OTHER, int(at().timestamp()), 12))
        self.db.commit()
        self.assertEqual(await bounty.bot_left(self.bot, self.db, self.event(when=at(hours=1)), OWNER), -500)
        self.assertEqual(self.balance(OTHER), -500)
        self.assertEqual(self.balance(), 0)


if __name__ == '__main__':
    unittest.main()
