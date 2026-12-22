"""Offline checks for the public join promo, its buttons and the error report flow."""
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

import nebulla_join_bounty as bounty
import nebulla_support as support

OWNER = 1015195089
USER = 777


def schema(db):
    db.execute('CREATE TABLE broadcast_chats (chat INTEGER PRIMARY KEY)')
    db.execute('CREATE TABLE overview_users (day TEXT, scope TEXT, user_id INTEGER, PRIMARY KEY(day,scope,user_id))')
    db.execute('CREATE TABLE text_groups (chat INTEGER PRIMARY KEY)')
    db.execute('CREATE TABLE group_overview_daily (day TEXT, chat INTEGER, PRIMARY KEY(day,chat))')
    db.execute('CREATE TABLE publication_membership (chat INTEGER PRIMARY KEY, present INTEGER NOT NULL)')
    support.schema(db)
    db.commit()


class PromoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        schema(self.db)
        self.bot = Obj(send_message=AsyncMock(), forward_message=AsyncMock())
        original=bounty.DEADLINE_TS
        bounty.DEADLINE_TS=int(time.time())+86400
        self.addCleanup(setattr,bounty,'DEADLINE_TS',original)

    def test_promo_mentions_deadline_and_new_year(self):
        self.assertIn('26 грудня 2026, 23:59', support.PROMO_TEXT)
        self.assertIn('26.12.2026 23:59', support.PROMO_TEXT)
        self.assertIn('🎄', support.PROMO_TEXT)
        self.assertIn('❄️', support.PROMO_TEXT)

    def test_keyboard_has_add_and_error_buttons(self):
        urls = [button.url for row in support.promo_keyboard('@Nebulavcbot').inline_keyboard for button in row]
        self.assertEqual(urls, ['https://t.me/Nebulavcbot?startgroup=true',
                                'https://t.me/Nebulavcbot?start=error'])

    def test_recipients_merge_sources_and_drop_removed_groups(self):
        self.db.execute('INSERT INTO broadcast_chats VALUES (-100)')
        self.db.execute('INSERT INTO broadcast_chats VALUES (777)')
        self.db.execute("INSERT INTO overview_users VALUES ('d','private',888)")
        self.db.execute('INSERT INTO text_groups VALUES (-200)')
        self.db.execute("INSERT INTO group_overview_daily VALUES ('d',-300)")
        self.db.execute('INSERT INTO publication_membership VALUES (-400,1)')
        self.db.execute('INSERT INTO publication_membership VALUES (-500,0)')
        self.db.commit()
        self.assertEqual(support.recipients(self.db), {-100, 777, 888, -200, -300, -400})

    async def test_broadcast_sends_to_all_and_counts_failures(self):
        for chat in (-100, 777, 888):
            self.db.execute('INSERT INTO broadcast_chats VALUES (?)', (chat,))
        self.db.commit()

        async def send(chat, *args, **kwargs):
            if chat == 888:
                raise RuntimeError('blocked')
            return Obj(message_id=1)

        self.bot.send_message = AsyncMock(side_effect=send)
        counts = await support.broadcast_promo(self.bot, self.db, 'Nebulavcbot')
        self.assertEqual(counts, {'groups': [1, 0], 'private': [1, 1]})
        sent = [call.args[0] for call in self.bot.send_message.await_args_list]
        self.assertEqual(sorted(sent), [-100, 777, 888])
        self.assertEqual(self.bot.send_message.await_args_list[0].kwargs['parse_mode'], 'HTML')

    async def test_broadcast_and_one_shot_skip_after_deadline(self):
        self.db.execute('INSERT INTO broadcast_chats VALUES (777)')
        self.db.commit()
        bounty.DEADLINE_TS=int(time.time())-1
        self.assertIsNone(await support.broadcast_promo(self.bot, self.db, 'Nebulavcbot'))
        self.bot.send_message.assert_not_awaited()
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / '.joinpromo_once'
            marker.write_text('go')
            self.assertIsNone(await support.promo_once(self.bot, self.db, 'Nebulavcbot', marker=str(marker), delay=0))
            self.assertFalse(marker.exists())
            self.assertFalse((Path(folder) / '.joinpromo_once.running').exists())

    async def test_promo_once_requires_marker_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / '.joinpromo_once'
            self.assertIsNone(await support.promo_once(self.bot, self.db, 'Nebulavcbot', marker=str(marker), delay=0))
            self.db.execute('INSERT INTO broadcast_chats VALUES (777)')
            self.db.commit()
            marker.write_text('go')
            counts = await support.promo_once(self.bot, self.db, 'Nebulavcbot', marker=str(marker), delay=0)
            self.assertEqual(counts, {'groups': [0, 0], 'private': [1, 0]})
            self.assertFalse(marker.exists())
            self.assertFalse((Path(folder) / '.joinpromo_once.running').exists())


class SupportFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        schema(self.db)
        self.bot = Obj(send_message=AsyncMock(), forward_message=AsyncMock())

    def message(self, text='Не працює /social', caption=None):
        return Obj(chat=Obj(id=USER, type='private'), message_id=5,
                   from_user=Obj(id=USER, is_bot=False, first_name='Тест', last_name=None, username='tester'),
                   text=text, caption=caption, answer=AsyncMock())

    async def test_ask_sets_pending_and_capture_clears_it(self):
        m = self.message()
        await support.ask(self.db, m)
        self.assertTrue(support.pending(self.db, USER))
        self.assertIn('Опиши', m.answer.await_args.args[0])
        await support.capture(self.bot, self.db, OWNER, m)
        self.assertFalse(support.pending(self.db, USER))
        header = self.bot.send_message.await_args.args[1]
        self.assertIn('Нове повідомлення про помилку', header)
        self.assertIn('Не працює /social', header)
        self.assertIn(str(USER), header)
        self.bot.forward_message.assert_not_awaited()
        self.assertIn('передано власнику', m.answer.await_args.args[0])

    async def test_media_report_is_forwarded(self):
        m = self.message(text=None, caption='Скріншот помилки')
        await support.ask(self.db, m)
        await support.capture(self.bot, self.db, OWNER, m)
        self.assertIn('Скріншот помилки', self.bot.send_message.await_args.args[1])
        self.bot.forward_message.assert_awaited_once_with(OWNER, USER, 5)

    async def test_pending_expires(self):
        self.db.execute('INSERT INTO support_pending VALUES (?,?)', (USER, int(time.time()) - support.PENDING_TTL - 5))
        self.db.commit()
        self.assertFalse(support.pending(self.db, USER))
        self.assertIsNone(self.db.execute('SELECT 1 FROM support_pending WHERE uid=?', (USER,)).fetchone())

    async def test_failed_delivery_restores_pending(self):
        m = self.message()
        await support.ask(self.db, m)
        self.bot.send_message = AsyncMock(side_effect=RuntimeError('telegram down'))
        await support.capture(self.bot, self.db, OWNER, m)
        self.assertTrue(support.pending(self.db, USER))
        self.assertIn('Не вдалося передати', m.answer.await_args.args[0])


if __name__ == '__main__':
    unittest.main()
