import ast
import unittest
import sqlite3
from pathlib import Path
from nebulla_conversation import (conversational_intent, social_style, casual_temperature,
    dialogue_context_policy, clarification_context, plain_greeting_response, clean_social_reply, checkin_fallback,
    wants_recent_dialogue, load_reply_dialogue, recent_private_dialogue, requests_chat_history, recent_private_last_answer)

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
        for text in ("привіт", "здарова", "добрий день", "добрий вечір"):
            self.assertEqual(conversational_intent(text), "greeting")
        for text in ("а ти?", "ого!", "та ну", "це точно", "сам такий", "дякую)"):
            self.assertEqual(conversational_intent(text), "reaction")

    def test_checkins_are_not_greetings_or_clarifications(self):
        for q in ("Шо робиш?", "Що робиш?", "шо ти робиш зараз", "чо робиш?", "что делаешь?", "чим займаєшся?", "Як справи?", "Як ти?", "Привіт, як справи?", "ти тут?"):
            with self.subTest(q=q):
                self.assertEqual(conversational_intent(q),"checkin")
                self.assertEqual(dialogue_context_policy("checkin",replied=True),"fresh_social")
                self.assertIsNone(plain_greeting_response(q))
                self.assertTrue(checkin_fallback(q,1))
        self.assertIn("з тобою",checkin_fallback("Шо робиш?",1))
        self.assertIsNone(checkin_fallback("Шо робиш з базою даних?"))

    def test_repeated_greetings_and_generic_support_cleaned(self):
        draft="Привіт! Я тут, готовий чатитися. Чим можу допомогти?"
        self.assertEqual(clean_social_reply(draft,"Шо робиш?","checkin"),"")
        self.assertEqual(clean_social_reply("Привіт! Балакаю з тобою)","Шо робиш?","checkin"),"Балакаю з тобою)")
        self.assertEqual(clean_social_reply("Привіт) Теж нормально!", "Привіт, як справи?", "checkin"),"Привіт) Теж нормально!")
        self.assertEqual(clean_social_reply("Привіт) Навзаєм!","Привіт","greeting"),"Привіт) Навзаєм!")
        self.assertEqual(clean_social_reply("Привіт!", "Ахахах", "laughter"),"")
        self.assertEqual(clean_social_reply("Привіт!", "Напиши привітання",None),"Привіт!")
        self.assertEqual(clean_social_reply("Точно. Чим можу допомогти?", "А ти?", "reaction"),"Точно.")

    def test_followup_not_automatically_group_history(self):
        for text in ("А ти?", "а чому так?", "продовжуй", "Скільки мені років?", "Як мене звати?"):
            self.assertTrue(wants_recent_dialogue(text, conversational_intent(text)),text)
            self.assertFalse(requests_chat_history(text),text)
        self.assertFalse(requests_chat_history("Розкажи історію Франції"))
        self.assertTrue(requests_chat_history("Проаналізуй історію нашого чату"))
        self.assertTrue(requests_chat_history("Хто з чату найгрубіший?"))

    def test_context_full_pairs_in_order_no_cross_chat_or_stale_history(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE text_dialogue_turns (chat INTEGER,message_id INTEGER,parent_id INTEGER,participant TEXT,utterance TEXT,answer TEXT,PRIMARY KEY(chat,message_id))')
        db.executemany('INSERT INTO text_dialogue_turns VALUES (?,?,?,?,?,?)',[
            (1,5,0,'Maks','Давня тема','Давня відповідь'),
            (1,70,0,'Maks','Мене звати Максим','Приємно!'),
            (1,76,70,'Maks','Мені 23','Зрозумів!'),
            (1,83,76,'Maks','А ти?','Я ШІ'),
            (1,99,83,'Maks','Репліка з майбутнього','Не показувати'),
            (2,76,0,'Other','Секрет чужого чату','Не показувати'),
            (-22,83,76,'Group','Стороння група','Не показувати')])
        context,count=load_reply_dialogue(db,1,83,'Я Nebulla')
        self.assertEqual(count,6)
        for before,after in [("Мене звати Максим","Приємно!"),("Приємно!","Мені 23"),("Мені 23","Зрозумів!"),("Зрозумів!","А ти?"),("А ти?","Я Nebulla")]:
            self.assertLess(context.index(before),context.index(after))
        self.assertNotIn("Секрет", context)
        self.assertNotIn("Не показувати",context)
        self.assertNotIn("Я ШІ",context)
        recent,count=recent_private_dialogue(db,1,90)
        self.assertEqual(count,6)
        self.assertIn("Мені 23",recent)
        self.assertNotIn("Давня тема",recent)
        self.assertNotIn("Репліка з майбутнього",recent)
        self.assertEqual(recent_private_dialogue(db,-22,90),('',0))
        self.assertEqual(recent_private_last_answer(db,1,90),'Я ШІ')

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
        self.assertLess(source.index("if policy == 'fresh_social'"), source.index("previous, dialogue_count = load_reply_dialogue"))
        self.assertIn("await generate_text(m, question, '', group, diagnostic=diagnostic)", source)
        self.assertIn("SELECT participant,utterance FROM text_dialogue_turns", source)
        self.assertIn("clarification_context(reply_content", source)
        self.assertIn("recent_private_dialogue(db, chat, m.message_id)", source)
        generator=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="generate_text")
        generated=ast.unparse(generator)
        self.assertIn("answer = clean_social_reply(answer, question, cleanup_intent)",generated)
        self.assertIn("checkin_fallback(question, m.message_id)",generated)
        self.assertIn("not wants_recent_dialogue(question, social_intent)",generated)
        self.assertIn("recent_private_last_answer(db, chat, m.message_id)",generated)

class NaturalConversationTests(unittest.TestCase):
    def test_reported_chat(self):
        from nebulla_conversation import acknowledgment_reply, trim_social_question, correct_invented_activity
        self.assertEqual(conversational_intent('А ясно'),'reaction')
        self.assertEqual(conversational_intent('Та норм'),'reaction')
        self.assertEqual(conversational_intent('Нормально а твій?'),'checkin')
        self.assertNotIn('?',acknowledgment_reply('А ясно'))
        self.assertNotIn('?',acknowledgment_reply('Та норм'))
        self.assertEqual(clean_social_reply("Норм, щось кодувало. А ти?","Як справи?","checkin"),"")
        self.assertEqual(trim_social_question("Все добре. А ти?","Як справи?","checkin","Як твій день?",4),"Все добре.")
        self.assertIn("Невдало",correct_invented_activity("Що значить кодувало?","Норм, щось кодувало. А ти?"))
        self.assertIsNone(correct_invented_activity("Що значить кодувало?","Привіт)"))
        self.assertEqual(trim_social_question("Що саме?","Що?","clarification"),"Що саме?")
        self.assertEqual(trim_social_question("Нормально. А ти?","Як справи?","checkin","Привіт)",4),"Нормально. А ти?")
        
class ClosingDialogueTests(unittest.IsolatedAsyncioTestCase):
    def test_terminal_acknowledgments(self):
        from nebulla_conversation import should_end_dialogue, acknowledgment_answers_question
        for question in ("Ага", "ага)", "угу", "Ясно", "А ясно", "Ок", "Та норм", "Добре", "👍", "понятно"):
            with self.subTest(question=question):
                self.assertTrue(should_end_dialogue(question,"У Кракові завтра +4 °C."))
        for question in ("Ага?", "Ага, а завтра?", "Ок, поясни", "Добре, продовжуй", "Ясно, а чому?", "Привіт", "Що?", "Так, покажи"):
            self.assertFalse(should_end_dialogue(question,"Ага)"),question)
        # Positive confirmations can be essential to finishing a real request.
        self.assertTrue(acknowledgment_answers_question("Ага","Хочеш, щоб я пояснила?"))
        self.assertFalse(should_end_dialogue("Ага","Хочеш, щоб я пояснила?"))
        self.assertFalse(should_end_dialogue("Ок","Можу знайти прогноз на завтра?"))
        self.assertTrue(should_end_dialogue("Ага","Як справи?"))
        self.assertTrue(should_end_dialogue("Ага","А ти?"))
        self.assertTrue(should_end_dialogue("Ага","От і все)"))
        self.assertTrue(should_end_dialogue("Ага","Ага)"))
        self.assertTrue(should_end_dialogue("Ясно","Зрозумів?"))

    async def test_real_handler_closes_without_usage_or_reply(self):
        import re
        import time
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock
        from nebulla_conversation import should_end_dialogue
        tree=ast.parse(Path(__file__).with_name("main.py").read_text())
        handler=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="handle_ai_text")
        scope=dict(re=re,time=time,group_chat_sender=lambda m:False,bot=SimpleNamespace(id=1),
                   ai_followup_get=lambda *a:None,is_mafia_message=lambda *a:False,
                   icebreaker_schema=lambda:None,db=Mock(),group_enabled=lambda *a:True,
                   ai_personal_optout=AsyncMock(return_value=False),ai_settings_request=AsyncMock(return_value=False),
                   ai_trigger_enabled=lambda *a:True,reply_media_type=lambda reply:None,
                   should_end_dialogue=should_end_dialogue,overview_add=Mock(side_effect=AssertionError("request must not be charged")))
        scope["db"].execute.return_value.fetchone.return_value=None
        exec(compile(ast.Module(body=[handler],type_ignores=[]),"main.py","exec"),scope)
        for group in (False,True):
            for question,prior in (("Ясно","У Кракові завтра +4 °C."),("Ага","От і все)"),("Ага","Ага)")):
                msg=SimpleNamespace(from_user=SimpleNamespace(id=5,is_bot=False),sender_chat=None,
                    chat=SimpleNamespace(id=-3 if group else 3,type="group" if group else "private"),
                    reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=1),text=prior,caption=None,message_id=7),
                    voice=None,video_note=None,audio=None,reply=AsyncMock())
                await scope["handle_ai_text"](msg,question)
                msg.reply.assert_not_awaited()
        scope["overview_add"].assert_not_called()
        # Even the group auto-enable write/notice is skipped.
        self.assertFalse(any("INSERT" in call.args[0] for call in scope["db"].execute.call_args_list))
        source=ast.unparse(handler)
        self.assertLess(source.index("if should_end_dialogue(question, previous)"),source.index("overview_add(m, requests=1)"))
        self.assertLess(source.index("if should_end_dialogue(question, previous)"),source.index("await bot.send_chat_action(chat, 'typing')"))

class WordClarificationTests(unittest.IsolatedAsyncioTestCase):
    def test_checkins_and_unrelated_questions(self):
        for question in ("Розказуй як справи","Розкажи, як твої справи?","Ну як у тебе справи?",
                         "Як твій день?","Расскажи как твои дела"):
            self.assertEqual(conversational_intent(question),"checkin",question)
            self.assertIsNotNone(checkin_fallback(question))
        for question in ("Розкажи як справи в Україні","Розкажи як справи з ботом","Що означає інфляція?"):
            self.assertIsNone(conversational_intent(question),question)
        self.assertEqual(clean_social_reply("Та потих, потих) Все чітко. А в тебе як? Що нового?","Розказуй як справи","checkin"),"")
        self.assertEqual(clean_social_reply("Та ну, шмид, шмид.","Розказуй як справи","checkin"),"")
        self.assertEqual(clean_social_reply("Та нормально. День проходить — і то добре)","Як справи?","checkin"),"")
        self.assertEqual(clean_social_reply("Та все добре)","Як справи?","checkin"),"Та все добре)")
        self.assertLess(casual_temperature(True,intent="checkin"),casual_temperature(True))
    def test_word_echo_bound_to_previous_reply(self):
        from nebulla_conversation import quoted_word_clarification, explain_malformed_word
        prior="Та потих, потих) Все чітко. А в тебе як? Що нового?"
        for q in ("Шо потих?","Що означає потих?","потих?","В сенсі потих?","Шо за потих?"):
            self.assertEqual(quoted_word_clarification(q,prior),"потих",q)
            self.assertEqual(conversational_intent(q,prior),"clarification")
            self.assertIn("потихеньку",explain_malformed_word(q,prior))
        self.assertIsNone(quoted_word_clarification("Шо потих?","Привіт)"))
        self.assertIsNone(explain_malformed_word("Шо потих?","Привіт)"))
        self.assertEqual(quoted_word_clarification("Шо квота?","На сьогодні квота закінчилася."),"квота")
        self.assertEqual(conversational_intent("Шо робиш?","Що робиш?"),"checkin")
        self.assertEqual(dialogue_context_policy(conversational_intent("Шо потих?",prior),replied=True),"direct_reply_clarification")
    def test_multiple_questions_and_clarification(self):
        from nebulla_conversation import trim_social_question
        answer="Все добре. А в тебе як? Що нового?"
        self.assertEqual(trim_social_question(answer,"Розказуй як справи","checkin","",1),"Все добре.")
        self.assertEqual(trim_social_question(answer,"Розказуй як справи","checkin","",4),"Все добре. А в тебе як?")
        self.assertEqual(trim_social_question("Це означає «нормально». А в тебе як?","Шо потих?","clarification"),"Це означає «нормально».")
        self.assertEqual(trim_social_question("Що саме?","Що?","clarification"),"Що саме?")
    async def test_real_generator_explains_its_own_bad_word(self):
        import re
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from nebulla_conversation import clarification_candidate, quoted_word_clarification, explain_malformed_word, should_end_dialogue
        tree=ast.parse(Path(__file__).with_name("main.py").read_text())
        generator=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="generate_text")
        deliver=AsyncMock()
        scope=dict(re=re,bot=SimpleNamespace(id=1),compact_dialogue=str,
                   weather_request=lambda *a:None,weather_city=lambda *a:'',
                   reply_media_type=lambda r:None,db=None,group_used=lambda *a:0,
                   text_day=lambda:'2026-12-21',mini_daily_limit=lambda *a:100000,
                   miniapp=SimpleNamespace(username=''),should_search=lambda q:False,
                   TEXT_IDENTITY_QUESTION=re.compile('never matches'),conversational_intent=conversational_intent,
                   clarification_candidate=clarification_candidate,quoted_word_clarification=quoted_word_clarification,
                   explain_malformed_word=explain_malformed_word,should_end_dialogue=should_end_dialogue,
                   deliver_text_answer=deliver)
        exec(compile(ast.Module(body=[generator],type_ignores=[]),"main.py","exec"),scope)
        msg=SimpleNamespace(chat=SimpleNamespace(id=3),message_id=9,
            reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=1),text="Та потих, потих) Все чітко.",caption=None,message_id=8))
        diag={"attempts":[]}
        await scope["generate_text"](msg,"Шо потих?",diagnostic=diag)
        self.assertIn("потихеньку",deliver.call_args.args[2])
        self.assertNotIn("?",deliver.call_args.args[2])
        self.assertEqual(diag["user_tokens"],0)
        self.assertFalse(diag["attempts"])

if __name__=="__main__":
    unittest.main()
