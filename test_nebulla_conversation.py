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

class GroupHistoryAnalysisTests(unittest.IsolatedAsyncioTestCase):
    def test_explicit_chat_behavior(self):
        from nebulla_conversation import chat_behavior_request
        for question in ("як тут себе люди поводять?","хто як себе веде","яка атмосфера в чаті",
                         "як поводяться учасники групи?","хто тут токсік","как здесь ведут себя люди?",
                         "хто в чаті найгрубший","хто тут спілкується ввічливо?"):
            self.assertTrue(chat_behavior_request(question),question)
        for question in ("як тут себе вести?","як справи?","яка погода в Кракові?",
                         "як люди поводяться в Польщі?","Розкажи історію Франції"):
            self.assertFalse(chat_behavior_request(question),question)
        tree=ast.parse(Path(__file__).with_name("main.py").read_text())
        methods={n.name:n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
        scope={"re":__import__("re"),"chat_behavior_request":chat_behavior_request,"requests_chat_history":requests_chat_history}
        exec(compile(ast.Module(body=[methods[n] for n in ("history_scope_question","chat_behavior_question","explicit_group_history")],type_ignores=[]),"main.py","exec"),scope)
        self.assertTrue(scope["explicit_group_history"]("як тут себе люди поводять?"))
        self.assertTrue(scope["explicit_group_history"]("Проаналізуй історію нашого чату"))
        self.assertFalse(scope["explicit_group_history"]("Скільки повідомлень можна надіслати за секунду?"))
        handler=ast.unparse(methods["handle_ai_text"])
        self.assertIn("classification = {'historyDecision': True}",handler)
        self.assertLess(handler.index("if forced_history:\n                classification"),handler.index("await classify_history"))
        self.assertIn("history = await read_history(chat, m.message_id, diagnostic, members=history_members)",handler)
        self.assertIn("size = 50 if decision is True else 0",handler)
        self.assertIn("if forced_history and (not clean)",handler)
        self.assertTrue(any(isinstance(n,ast.If) and "not forced_history" in ast.unparse(n.test) and "weather_request" in ast.unparse(n.test) for n in ast.walk(methods["handle_ai_text"])))

    def test_safe_profile_links(self):
        from nebulla_conversation import remember_analysis_member,render_history_reply,history_answer_mentions_member
        from nebulla_profile_links import profile_link
        members={}
        remember_analysis_member(members,123,"Maks <3","maks_real")
        remember_analysis_member(members,456,"Рейна","")
        rendered,plain=render_history_reply("[[user:123]] жартував, Рейна відповіла. @maks_real підтримав. @unknown [[user:999]] <b>текст</b>",members,profile_link)
        self.assertIn('<a href="https://t.me/maks_real">Maks &lt;3</a>',rendered)
        self.assertIn('<a href="tg://openmessage?user_id=456">Рейна</a>',rendered)
        self.assertNotIn("tg://user?id",rendered)
        self.assertNotIn("@unknown",rendered)
        self.assertNotIn("@maks_real",rendered)
        self.assertNotIn("999",rendered)
        self.assertIn("&lt;b&gt;текст&lt;/b&gt;",rendered)
        self.assertIn("Maks <3",plain)
        self.assertTrue(history_answer_mentions_member("[[user:123]] жартував",members))
        self.assertFalse(history_answer_mentions_member("Тут різні люди. [[user:999]]",members))
        # Two equal names must not link to the wrong user.
        remember_analysis_member(members,789,"Рейна","reyna2")
        rendered,_=render_history_reply("Рейна [[user:789]]",members,profile_link)
        self.assertTrue(rendered.startswith("Рейна "))
        self.assertIn("https://t.me/reyna2",rendered)

    async def test_real_history_reads_fifty_previous_and_keeps_old_rows(self):
        import time
        import re
        from nebulla_conversation import legacy_history_identity,remember_analysis_member,migrate_history_author_columns
        db=sqlite3.connect(":memory:")
        db.execute("CREATE TABLE chat_history(chat INTEGER,message_id INTEGER,sent_at REAL,line TEXT,PRIMARY KEY(chat,message_id))")
        db.execute("INSERT INTO chat_history VALUES (-1,1,1,'Maks (@maks) [ID:123]: старий запис')")
        migrate_history_author_columns(db)
        migrate_history_author_columns(db)
        self.assertEqual(db.execute("SELECT line FROM chat_history WHERE message_id=1").fetchone()[0],"Maks (@maks) [ID:123]: старий запис")
        db.execute("CREATE TABLE group_roster(chat INTEGER,user_id INTEGER,name TEXT,username TEXT)")
        db.execute("INSERT INTO group_roster VALUES (-1,123,'Maks','maks')")
        for i in range(2,55):
            db.execute("INSERT INTO chat_history VALUES (-1,?,?,?,123,'Maks','maks')",(i,i,f"Maks (@maks) [ID:123]: повідомлення {i}"))
        db.execute("INSERT INTO chat_history VALUES (-2,99,99,'Інший чат',99,'Інший',NULL)")
        async def local_query(session,sql,params):
            c=db.execute(sql,params)
            return [dict(zip([col[0] for col in c.description],row)) for row in c.fetchall()]
        tree=ast.parse(Path(__file__).with_name("main.py").read_text())
        func=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="read_history")
        scope=dict(db=db,local_query=local_query,history_session=None,time=time,re=re,legacy_history_identity=legacy_history_identity,remember_analysis_member=remember_analysis_member)
        exec(compile(ast.Module(body=[func],type_ignores=[]),"main.py","exec"),scope)
        members={}
        diagnostic={}
        rows=await scope["read_history"](-1,54,diagnostic,members)
        self.assertEqual(len(rows),50)
        self.assertTrue(rows[0].startswith("[Повідомлення #4]"))
        self.assertTrue(rows[-1].startswith("[Повідомлення #53]"))
        self.assertEqual(diagnostic["history_stored_count"],50)
        self.assertEqual(set(members),{123})
        self.assertNotIn("Інший чат"," ".join(rows))
        old_members={}
        old=await scope["read_history"](-1,2,{},old_members)
        self.assertEqual(len(old),1)
        self.assertIn(123,old_members)
        self.assertIsNone(legacy_history_identity("Fake [ID:456]: X [ID:123]: hello"))

class ReplyGreetingRoutingTests(unittest.IsolatedAsyncioTestCase):
    def test_existing_trigger_settings_migrate_and_explicit_disable_persists(self):
        from nebulla_conversation import ensure_ai_trigger_schema, dialogue_trigger_enabled, set_dialogue_trigger
        with sqlite3.connect(':memory:') as db:
            db.execute("CREATE TABLE text_trigger_settings (chat INTEGER NOT NULL,kind TEXT NOT NULL,PRIMARY KEY(chat,kind))")
            db.executemany("INSERT INTO text_trigger_settings VALUES (?,?)", [(-1,'voice'),(-1,'reply')])
            ensure_ai_trigger_schema(db)
            self.assertTrue(dialogue_trigger_enabled(db,-1,'voice'))
            self.assertTrue(dialogue_trigger_enabled(db,-1,'reply'))
            self.assertTrue(dialogue_trigger_enabled(db,-2,'reply'))
            self.assertFalse(dialogue_trigger_enabled(db,-2,'voice'))
            set_dialogue_trigger(db,-2,'reply',False)
            set_dialogue_trigger(db,-2,'voice',True)
            set_dialogue_trigger(db,-1,'voice',False)
            ensure_ai_trigger_schema(db)
            self.assertFalse(dialogue_trigger_enabled(db,-2,'reply'))
            self.assertTrue(dialogue_trigger_enabled(db,-2,'voice'))
            self.assertFalse(dialogue_trigger_enabled(db,-1,'voice'))
            set_dialogue_trigger(db,-2,'reply',True)
            self.assertTrue(dialogue_trigger_enabled(db,-2,'reply'))

    def test_actual_rp_filter_preserves_human_and_explicit_rp(self):
        import re
        from types import SimpleNamespace
        from nebulla_conversation import rp_greeting_is_addressed_to_bot
        tree=ast.parse(Path(__file__).with_name('nebulla_rp.py').read_text())
        matches=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='matches')
        scope=dict(PATTERN=re.compile(r'^(привіт|привет|добрий ранок|добраніч|обійняти)(?:\s+(@[A-Za-z0-9_]{5,32}))?$',re.I),
                   CONTROL={'!рп'},rp_greeting_is_addressed_to_bot=rp_greeting_is_addressed_to_bot)
        exec(compile(ast.Module(body=[matches],type_ignores=[]),'nebulla_rp.py','exec'),scope)
        for text,reply_to,expected in [
            ('Привіт',1,False),('Привет',1,False),('Добрий ранок',1,False),('Добраніч',1,False),
            ('Привіт @Nebulavcbot',None,False),('Привіт @Nebulavcbot',2,False),
            ('Привіт',2,True),('Привіт @Someone',1,True),('!привіт',1,True),
            ('Обійняти',1,True),('Привіт',None,False),('Як справи?',1,False),
        ]:
            with self.subTest(text=text,reply_to=reply_to):
                reply=SimpleNamespace(from_user=SimpleNamespace(id=reply_to)) if reply_to else None
                msg=SimpleNamespace(text=text,from_user=SimpleNamespace(id=5,is_bot=False),sender_chat=None,
                                    bot=SimpleNamespace(id=1),reply_to_message=reply)
                self.assertEqual(scope['matches'](msg),expected)

    async def test_real_handler_allows_text_replies_to_service_messages(self):
        import re
        import time
        from types import SimpleNamespace
        from unittest.mock import Mock, AsyncMock
        from nebulla_conversation import (ensure_ai_trigger_schema, dialogue_trigger_enabled,
            set_dialogue_trigger, should_end_dialogue, clarification_candidate)
        class ReachedAI(Exception):
            pass
        tree=ast.parse(Path(__file__).with_name('main.py').read_text())
        handler=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='handle_ai_text')
        settings_db=sqlite3.connect(':memory:')
        self.addCleanup(settings_db.close)
        ensure_ai_trigger_schema(settings_db)
        db=Mock()
        db.execute.return_value.fetchone.side_effect=lambda *a: None
        scope=dict(re=re,time=time,group_chat_sender=lambda m:False,bot=SimpleNamespace(id=1),
                   ai_followup_get=lambda *a:None,is_mafia_message=lambda *a:False,
                   icebreaker_schema=lambda:None,db=db,group_enabled=lambda *a:True,
                   ai_personal_optout=AsyncMock(return_value=False),ai_settings_request=AsyncMock(return_value=False),
                   ai_trigger_enabled=lambda *a:dialogue_trigger_enabled(settings_db,*a),
                   reply_media_type=lambda r:None,should_end_dialogue=should_end_dialogue,
                   conversational_intent=conversational_intent,clarification_candidate=clarification_candidate,
                   dialogue_context_policy=dialogue_context_policy,explicit_group_history=lambda q:False,
                   ukrainian_word_feedback=lambda q:False,overview_add=Mock(side_effect=ReachedAI))
        scope['recent_private_last_answer']=lambda *a:''
        exec(compile(ast.Module(body=[handler],type_ignores=[]),'main.py','exec'),scope)
        for text,prior,reply_to,group,allowed in [
            ('Як справи?','Учасник тепер у муті на 5 хвилин.',1,True,True),
            ('Привіт','Учасник тепер у муті на 5 хвилин.',1,True,True),
            ('Як справи?','🏆 Топ активних користувачів за сьогодні',1,True,True),
            ('Як справи?','Привіт',2,True,False),
            ('Привіт',None,None,True,False),
            ('Ага','Учасник тепер у муті на 5 хвилин.',1,True,False),
            ('Привіт',None,None,False,True),
            ('Небулла, привіт',None,None,True,True),
            ('Привіт @Nebulavcbot',None,None,True,True),
        ]:
            with self.subTest(text=text,reply_to=reply_to,group=group):
                reply=SimpleNamespace(from_user=SimpleNamespace(id=reply_to),text=prior,caption=None,message_id=7,audio=None) if reply_to else None
                msg=SimpleNamespace(from_user=SimpleNamespace(id=5,is_bot=False),sender_chat=None,
                    chat=SimpleNamespace(id=-3 if group else 3,type='group' if group else 'private'),
                    reply_to_message=reply,voice=None,video_note=None,audio=None,reply=AsyncMock(),message_id=9)
                if allowed:
                    with self.assertRaises(ReachedAI):
                        await scope['handle_ai_text'](msg,text)
                else:
                    await scope['handle_ai_text'](msg,text)
        set_dialogue_trigger(settings_db,-3,'reply',False)
        msg=SimpleNamespace(from_user=SimpleNamespace(id=5,is_bot=False),sender_chat=None,
            chat=SimpleNamespace(id=-3,type='group'),voice=None,video_note=None,audio=None,reply=AsyncMock(),
            reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=1),text='Мут на 5 хвилин',caption=None,message_id=7,audio=None))
        await scope['handle_ai_text'](msg,'Як справи?')
        scope['group_enabled']=lambda *a:False
        await scope['handle_ai_text'](msg,'Небулла привіт')

if __name__=="__main__":
    unittest.main()

class AnsweredSocialQuestionTests(unittest.TestCase):
    def test_activity_reply_is_not_new_question(self):
        from nebulla_conversation import trim_social_question, optional_followup
        previous="😂 Є, шарю! Чим зараз займаєшся?"
        for reply in ("дрочу же", "Граю в ігри", "Сплю", "Їм", "Зараз працюю", "Нічим"):
            intent=conversational_intent(reply,previous)
            self.assertEqual(intent,"social_answer",reply)
            self.assertEqual(dialogue_context_policy(intent,replied=True),"dialogue")
            self.assertFalse(optional_followup(reply,intent,previous,4))
            self.assertEqual(trim_social_question("Окей, розумію, чим зайнявся?",reply,intent,previous,4),"Окей, розумію")
            self.assertEqual(trim_social_question("А чим ти зараз займаєшся?",reply,intent,previous),"")
            self.assertEqual(trim_social_question("Зрозуміло, не відволікаю)",reply,intent,previous),"Зрозуміло, не відволікаю)")
        self.assertIn("не став нового",social_style("social_answer"))

    def test_other_questions_and_actual_requests(self):
        from nebulla_conversation import answers_social_question
        for prior in ("Ну що ти робиш? 😂", "Чем сейчас занимаешься?", "Як справи?", "Де ти?"):
            self.assertTrue(answers_social_question("Вдома",prior),prior)
        for reply in ("А ти?", "Чому так", "Напиши вірш", "Поясни формулу", "!трек", "Що робиш?", "Що таке RAM", "Як встановити Python"):
            self.assertFalse(answers_social_question(reply,"Чим займаєшся?"),reply)
        self.assertFalse(answers_social_question("Працюю","Як справи? Це добре."))
        self.assertIsNone(conversational_intent("Працюю",""))
        self.assertIsNone(conversational_intent("Працюю","Чи можна показати налаштування?"))
