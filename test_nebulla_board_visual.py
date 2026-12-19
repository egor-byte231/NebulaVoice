import copy
import unittest

import nebulla_board_rules as rules


class BoardVisualEventsTests(unittest.TestCase):
    def test_all_games_record_public_events(self):
        for game in rules.GAMES:
            with self.subTest(game=game):
                s = rules.new(game)
                while s['winner'] is not None:
                    s = rules.new(game)
                actor = s['turn']
                a = rules.legal(s)[0]
                rules.act(s, a['id'])
                for player in (0, 1):
                    v = rules.public(s, player)
                    self.assertEqual(len(v['visual_events']), 1)
                    e = v['visual_events'][0]
                    self.assertEqual(e['actor'], actor)
                    self.assertEqual(e['seq'], 1)
                    self.assertEqual(e['state']['you'], player)
                    self.assertEqual(e['state']['legal'], [])
                    self.assertNotIn('views', e)
                    self.assertNotIn('deck', e['state'])
                    self.assertNotIn('fleets', e['state'])
                    self.assertEqual(e['state']['moves'], 1)

    def test_chess_steps_are_independent_and_keep_move_coordinates(self):
        s = rules.new('chess')
        rules.act(s, 'e2e4')
        first = copy.deepcopy(rules.public(s, 0)['visual_events'][0])
        rules.act(s, 'e7e5')
        events = rules.public(s, 0)['visual_events']
        self.assertEqual(events[0], first)
        self.assertEqual((events[0]['src'], events[0]['dst']), (12, 28))
        self.assertEqual((events[1]['src'], events[1]['dst']), (52, 36))
        self.assertEqual(events[0]['state']['board'][52], 'p')
        self.assertEqual(events[1]['state']['board'][52], '')

    def test_poker_history_does_not_reveal_hole_cards_or_mutate(self):
        s = rules.new('poker')
        rules.act(s, 'call')
        first = copy.deepcopy(rules.public(s, 0)['visual_events'][0])
        self.assertEqual(first['state']['opponent'], [])
        self.assertEqual(first['state']['board'], [])
        rules.act(s, 'check')
        v = rules.public(s, 0)
        self.assertEqual(v['visual_events'][0], first)
        self.assertEqual(len(v['board']), 3)
        self.assertEqual(v['visual_events'][1]['state']['opponent'], [])
        self.assertEqual(rules.public(s, 1)['visual_events'][0]['state']['hand'], s['hands'][1])

    def test_battleship_enemy_unhit_ships_stay_hidden(self):
        s = rules.new('battleship')
        aid = rules.legal(s)[0]['id']
        rules.act(s, aid)
        for p in (0, 1):
            v = rules.public(s, p)
            for e in v['visual_events']:
                self.assertNotIn('ship', e['state']['enemy'])
                self.assertNotIn('fleets', e['state'])

    def test_history_is_bounded_and_legacy_rooms_are_compatible(self):
        s = rules.new('chess')
        self.assertEqual(rules.public(s, 0)['visual_events'], [])
        for _ in range(32):
            if s['winner'] is not None:
                break
            rules.bot(s)
        self.assertLessEqual(len(s['visual_events']), 24)
        self.assertEqual(rules.public(s, 0)['visual_events'][-1]['seq'], s['moves'])


if __name__ == '__main__':
    unittest.main()
