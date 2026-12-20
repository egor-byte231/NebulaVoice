import ast
import unittest
from pathlib import Path
from nebulla_conversation import (conversational_intent, social_style, casual_temperature,
    dialogue_context_policy, clarification_context, plain_greeting_response)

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
        for text in ("а ти?", "ого!", "та ну", "це точно", "сам такий", "дякую)"):
            self.assertEqual(conversational_intent(text), "reaction")

    def test_clarification_is_not_generic_reaction(self):
        for text in ("Що", "шо?", "чо?", "Що саме?", "в сенсі?", "в смысле", "??", "чому?"):
            with self.subTest(text=text):
                self.assertEqual(conversational_intent(text), "clarification")
                self.assertEqual(dialogue_context_policy(conversational_intent(text), replied=True), "direct_reply_clarification")
        self.assertIn("не так зрозумів", social_style("clarification"))

    def test_plain_greeting_does_not_invent_topic(self):
        self.assertEqual(plain_greeting_response("Привіт!"), "Привіт)")
        self.assertEqual(plain_greeting_response("привет 😂"), "Привет)")
        self.assertEqual(plain_greeting_response("Hej"), "Hej!")
        for text in ("Привіт, як справи?", "як справи?", "Що робиш?", "привіт, розкажи про кота"):
            self.assertIsNone(plain_greeting_response(text))

    def test_screenshot_regression_context_selection(self):
        for text in ("Привіт", "Гандон"):
            self.assertEqual(dialogue_context_policy(conversational_intent(text), replied=True), "fresh_social")
        context = clarification_context("Ой, а я щойно спитала про кота.", "Maks", "Гандон")
        self.assertLess(context.index("Maks: Гандон"), context.index("Ой, а я"))
        self.assertNotIn("домашній улюбленець", context)
        self.assertIn("не так зрозумів", social_style("clarification"))
        self.assertEqual(dialogue_context_policy("laughter", replied=True), "dialogue")
        self.assertEqual(dialogue_context_policy("reaction", replied=True), "dialogue")
        self.assertEqual(dialogue_context_policy(None, replied=True), "dialogue")
        for extra in ({"icebreaker": True}, {"media": True}, {"quoted_other": True}):
            self.assertEqual(dialogue_context_policy("banter", replied=True, **extra), "dialogue")

    def test_miniapp_button_only_in_limit_and_help(self):
        tree = ast.parse(Path(__file__).with_name("main.py").read_text())
        methods = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        consumers = [name for name, node in methods.items() if "miniapp.keyboard(" in ast.unparse(node)]
        self.assertEqual(consumers, ["show_limit"])
        self.assertIn("limit_text(m.chat.id)", ast.unparse(methods["show_limit"]))
        help_source = ast.unparse(methods["help_view"])
        self.assertIn("page in ('root', 'mini') and miniapp.username", help_source)
        self.assertIn("miniapp.link(context, user_id)", help_source)
        for name in ("deliver_transcript", "deliver_text_answer", "generate_text"):
            self.assertNotIn("miniapp.keyboard(", ast.unparse(methods[name]))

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
        self.assertLess(source.index("if policy == 'fresh_social'"), source.index("while parent and parent not in seen"))
        self.assertIn("await generate_text(m, question, '', group, diagnostic=diagnostic)", source)
        self.assertIn("SELECT participant,utterance FROM text_dialogue_turns", source)
        self.assertIn("clarification_context(reply_content", source)

if __name__=="__main__":
    unittest.main()
