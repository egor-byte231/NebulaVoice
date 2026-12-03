import unittest
from nebulla_mafia_engine import Game

class MafiaTests(unittest.TestCase):
    def test_distribution(self):
        for ratio in (3,4):
            for count in range(4,36):
                with self.subTest(count=count,ratio=ratio):
                    game=Game(count,ratio=ratio)
                    self.assertEqual(len(game.roles),count)
                    core=max(1,count//(ratio+1))
                    roles=list(game.roles.values())
                    self.assertEqual(sum(game.dark(i) for i in game.alive),core+int(count>=17)+int(count>=18))
                    self.assertEqual(roles.count('Мафія'),core-1)
                    self.assertEqual(roles.count('Адвокат')+roles.count('Провокатор'),int(count>=17))
                    self.assertEqual(roles.count('Чорна вдова'),int(count>=18))
                    self.assertEqual(list(game.roles.values()).count('Дон'),1)

    def test_simulations(self):
        for ratio in (3,4):
            for count in range(4,36):
                for attempt in range(20):
                    with self.subTest(count=count,ratio=ratio,attempt=attempt):
                        game=Game(count,ratio=ratio)
                        for step in range(300):
                            if game.winner or (1 not in game.alive and game.phase!='sabotage'):
                                break
                            choices=game.targets()
                            if game.phase=='night':
                                choice=game.night_choice(1)
                            else:
                                choice=choices[0] if choices else None
                            game.advance(choice)
                            self.assertTrue(game.alive <= set(game.roles))
                            self.assertTrue(game.personal_winners <= set(game.roles))
                        else:
                            self.fail('Simulation exceeded 300 phases')

    def test_investigator_options(self):
        game=Game(6,'Слідчий')
        self.assertIn(2,game.targets())
        self.assertIn(102,game.targets())

    def test_reporter_pairs(self):
        game=Game(13,'Репортерка')
        self.assertEqual(len(game.targets()),66)
        for action in game.targets():
            a,b=divmod(action-1000,36)
            self.assertTrue(1<a<b<=13)

if __name__=='__main__':
    unittest.main()
