import unittest
import random
from nebulla_mafia_engine import Game

class Regression(unittest.TestCase):
    def test_balance(self):
        for n in range(4,36):
            for _ in range(30):
                g=Game(n)
                self.assertEqual(len(g.roles),n)
                self.assertEqual(sum(role in ('Дон','Мафія') for role in g.roles.values()),n//4)
                self.assertEqual(sum(g.dark(i) for i in g.roles),n//4+int(n>=17)+int(n>=18))
                self.assertEqual(list(g.roles.values()).count('Дон'),1)
                if n>=8: self.assertIn('Мафія',g.roles.values())
    def test_random_multiplayer(self):
        rng=random.Random(42)
        for n in range(4,36):
            for _ in range(10):
                g=Game(n)
                g.multiplayer=True
                for step in range(250):
                    if g.winner: break
                    phase=g.phase
                    if phase=='night':
                        actions={}
                        for i in sorted(g.alive):
                            opts=g.night_targets(i)
                            if opts: actions[i]=rng.choice(opts)
                        g.advance(None,night_actions=actions)
                    elif phase=='vote':
                        g.advance(None,ballots_by_player={i:rng.choice(sorted(g.alive-{i})) for i in g.alive if len(g.alive)>1})
                    elif phase=='trial':
                        g.advance(None,trial_by_player={i:rng.randrange(2) for i in g.alive-{g.accused}})
                    elif phase in ('inherit','sabotage'):
                        g.advance(rng.choice(g.targets()) if g.targets() else None)
                    else:
                        g.advance(None)
                    self.assertTrue(g.alive<=set(g.roles))
                self.assertIsNotNone(g.winner,(n,g.phase,g.round))
    def test_no_simulated_votes(self):
        g=Game(8)
        g.phase='vote'
        g.advance(None,ballots_by_player={})
        self.assertEqual(g.phase,'night')

if __name__=='__main__':
    unittest.main()
