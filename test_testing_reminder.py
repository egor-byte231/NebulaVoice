import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import nebulla_testing_reminder as reminders


class TestingReminderTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        reminders.initialize(self.db)

    def tearDown(self):
        self.db.close()

    def test_reminders_every_five_minutes_only_while_active(self):
        self.assertIsNone(reminders.claim_due(self.db, 0))
        state = reminders.set_enabled(self.db, True, 0)
        self.assertIsNone(reminders.claim_due(self.db, 299))
        claim = reminders.claim_due(self.db, 300)
        self.assertEqual(claim.session, state.session)
        self.assertIsNone(reminders.claim_due(self.db, 599))
        self.assertEqual(reminders.claim_due(self.db, 600).next_at, 900)
        reminders.set_enabled(self.db, False, 610)
        self.assertIsNone(reminders.claim_due(self.db, 1000))

    def test_mute_only_this_activation_and_stale_buttons(self):
        state = reminders.set_enabled(self.db, True, 0)
        self.assertTrue(reminders.action(self.db, state.session, 'mute', 100))
        self.assertIsNone(reminders.claim_due(self.db, 900))
        self.assertTrue(reminders.set_enabled(self.db, True, 1000).muted)
        reminders.set_enabled(self.db, False, 1001)
        fresh = reminders.set_enabled(self.db, True, 1002)
        self.assertNotEqual(state.session, fresh.session)
        self.assertFalse(reminders.action(self.db, state.session, 'mute', 1003))
        self.assertIsNotNone(reminders.claim_due(self.db, 1302))

    def test_snooze_40_hours_and_resume(self):
        state = reminders.set_enabled(self.db, True, 0)
        self.assertTrue(reminders.action(self.db, state.session, 'ask', 100))
        self.assertTrue(reminders.action(self.db, state.session, 'snooze', 105, reminders.parse_duration('40 год')))
        due = 105 + 40*3600
        self.assertIsNone(reminders.claim_due(self.db, due-1))
        self.assertIsNotNone(reminders.claim_due(self.db, due))
        self.assertIsNotNone(reminders.claim_due(self.db, due+300))

    def test_retry_does_not_override_new_snooze(self):
        state = reminders.set_enabled(self.db, True, 0)
        claim = reminders.claim_due(self.db, 300)
        reminders.action(self.db, state.session, 'ask', 301)
        reminders.action(self.db, state.session, 'snooze', 302, 2400)
        reminders.retry(self.db, claim, 303)
        self.assertEqual(reminders.sync(self.db, 304).next_at, 2702)

    def test_retry_schedule(self):
        reminders.set_enabled(self.db, True, 0)
        claim = reminders.claim_due(self.db, 300)
        reminders.retry(self.db, claim, 301)
        self.assertIsNone(reminders.claim_due(self.db, 330))
        self.assertIsNotNone(reminders.claim_due(self.db, 331))

    def test_restart_and_migration(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'state.db'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE testing_mode (id INTEGER PRIMARY KEY, enabled INTEGER)')
                db.execute('INSERT INTO testing_mode VALUES (1,1)')
            db.close()
            db = sqlite3.connect(path)
            reminders.initialize(db)
            state = reminders.sync(db, 100)
            reminders.action(db, state.session, 'mute', 101)
            db.close()
            db = sqlite3.connect(path)
            reminders.initialize(db)
            self.assertTrue(reminders.sync(db, 500).muted)
            self.assertIsNone(reminders.claim_due(db, 1000))
            db.close()

    def test_duration_and_cancel(self):
        for text, expected in [('40 хв',2400),('40 год',144000),('1година',3600),('12 хвилин',720),('2 години',7200),('5 min',300)]:
            self.assertEqual(reminders.parse_duration(text),expected)
        for text in ['0 хв','-2 год','999999 год','40','abc','1.5 год','40 год 1 хв']:
            self.assertIsNone(reminders.parse_duration(text))
        state = reminders.set_enabled(self.db, True, 0)
        reminders.action(self.db, state.session, 'ask', 1)
        reminders.action(self.db, state.session, 'cancel', 2)
        self.assertFalse(reminders.action(self.db, state.session, 'snooze', 3, 60))
        self.assertEqual(reminders.sync(self.db, 4).next_at, 300)


if __name__ == '__main__':
    unittest.main()
