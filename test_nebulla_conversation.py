import ast
import unittest
from pathlib import Path
from nebulla_conversation import conversational_intent, social_style, casual_temperature

class ConversationTests(unittest.TestCase):
    def test_laughter_and_typo_reactions(self):
        for text in ("ХАХВХВХВХ", "ахахах", "хпхпх", "😂😂", "XD", "лол)"):
            with self.subTest(text=text):
                self.assertEqual(conversational_intent(text), "laughter")

    def test_direct_banter(self):
        for text in ("Гандон", "ну ти клоун)", "ти тупий?", "ой ты дурак 😂", "душнила"):
            with self.subTest(text=text):
                self.assertEqual(conversational_intent(text), "banter")
        self.assertIn("не принижуй", social_style("banter"))
        self.assertIn("не відповідай образою", social_style("banter").casefold())

    def test_greetings_and_short_followups(self):
        for text in ("привіт", "здарова", "як справи?", "добрий день"):
            self.assertEqual(conversational_intent(text), "greeting")
        for text in ("а ти?", "ого!", "та ну", "це точно", "сам такий", "шо?", "дякую)"):
            self.assertEqual(conversational_intent(text), "reaction")

    def test_substantive_requests_not_misclassified(self):
        for text in ("Що означає слово гандон?", "ти знаєш хто мене образив?",
                     "ахах, а тепер поясни цей закон", "Забань клоуна", "Хто з чату найгрубіший?",
                     "Яка столиця Франції?", "я хочу поміняти налаштування", "Напиши жарт",
                     "Папа", "хаха, як знайти роботу?", "Я не знаю що робити з цим"):
            with self.subTest(text=text):
                self.assertIsNone(conversational_intent(text))

    def test_temperature_preserves_noncasual_defaults(self):
        self.assertEqual(casual_temperature(False),0.2)
        self.assertEqual(casual_temperature(False, local=True),0.1)
        self.assertGreater(casual_temperature(True),casual_temperature(False))
        self.assertGreater(casual_temperature(True, local=True),casual_temperature(False, local=True))

    def test_trigger_and_history_wiring(self):
        # Parse only; importing main would initialize a real Telegram bot and DB.
        tree=ast.parse(Path(__file__).with_name("main.py").read_text())
        handle=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="handle_ai_text")
        source=ast.unparse(handle)
        self.assertLess(source.index("if not (mentioned or replied or icebreaker)"),source.index("social_intent = conversational_intent"))
        self.assertIn("classification = {'historyDecision': False}",source)
        self.assertIn("await classify_history(question, replied, budget, reply)",source)
        self.assertIn("Цитована репліка іншого учасника",source)
        self.assertIn("await bot.send_chat_action(chat, 'typing')",source)

if __name__=="__main__":
    unittest.main()
