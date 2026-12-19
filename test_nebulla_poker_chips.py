import unittest
import nebulla_board_rules as rules


class PokerChipsTests(unittest.TestCase):
    def assert_conserved(self, s):
        v = rules.public(s, 0)
        self.assertEqual(sum(v['stacks']) + v['bank'], 2 * rules.POKER_START_CHIPS)
        self.assertTrue(all(x >= 0 for x in v['stacks']))
        for e in v['visual_events']:
            snap=e['state']
            self.assertEqual(sum(snap['stacks']) + snap['bank'], 2 * rules.POKER_START_CHIPS)

    def test_blinds_and_raise(self):
        s = rules.new('poker')
        initial = rules.public(s, 0)
        self.assertEqual(initial['stacks'], [99, 98])
        self.assertEqual(initial['bank'], 3)
        rules.act(s, 'raise')
        v = rules.public(s, 0)
        self.assertEqual(v['stacks'], [94, 98])
        self.assertEqual(v['bank'], 8)
        self.assert_conserved(s)

    def test_maximum_betting_round(self):
        s = rules.new('poker')
        while s['winner'] is None:
            actions=[x['id'] for x in rules.legal(s)]
            rules.act(s, 'raise' if 'raise' in actions else ('call' if 'call' in actions else 'check'))
            self.assert_conserved(s)
        self.assertEqual(s['pot'], 100)
        self.assertEqual(rules.public(s, 0)['bank'], 0)

    def test_fold_and_showdown_payout(self):
        s = rules.new('poker')
        rules.act(s, 'fold')
        v = rules.public(s, 0)
        self.assertEqual(v['payout'], [0, 3])
        self.assertEqual(v['stacks'], [99, 101])
        self.assertEqual(v['bank'], 0)
        self.assert_conserved(s)
        s['winner']=2
        v=rules.public(s, 0)
        self.assertEqual(v['payout'], [2, 1])
        self.assertEqual(sum(v['stacks']), 200)


if __name__ == '__main__':
    unittest.main()
