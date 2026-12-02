"""Opt-in private advertising, separate from manual broadcasts."""
import asyncio
import datetime as dt
import logging
from zoneinfo import ZoneInfo
from aiogram import F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramForbiddenError

ADS = [
("👀 Твій чат потроху помирає?", "Додай мене, і я допоможу його оживити! Цікаві запитання, жарти, спілкування та багато іншого.", [("➕ Оживити свій чат","group")]),
("У кожній компанії має бути хтось дивний.", "Пропоную свою кандидатуру. Додаси мене до свого чату? 😏", [("➕ Прийняти в компанію","group")]),
("🤖 Я не просто бот.", "Я можу стати повноцінним учасником твоєї групи: спілкуватися, жартувати, відповідати на запитання та розшифровувати голосові.", [("➕ Додати до групи","group"),("📖 Мої можливості","help")]),
("У вас там знову всі мовчать?", "Додавай мене, зараз виправимо ситуацію. 😎", [("🔥 Оживити чат","group")]),
("💜 Шукаю нову компанію!", "Вмію слухати, жартувати, знаходити музику та підтримувати розмову. Може, у твоїй групі є місце для мене?", [("➕ Запросити до групи","group")]),
("Твої друзі ще не знайомі зі мною?", "Це треба виправити! Додай мене до вашого чату та відкрийте нові можливості Telegram.", [("👥 Познайомити з друзями","group")]),
("🚀 Прокачай свій Telegram-чат!", "Штучний інтелект, автоматична транскрипція, пошук музики та випадкові запитання — усе в одному боті.", [("➕ Додати до групи","group"),("📖 Мої можливості","help")]),
("Кажуть, у хорошій компанії час летить швидше.", "Перевіримо? Додавай мене до своєї групи. 😉", [("➕ Запросити мене","group")]),
("Знову голосове на 10 хвилин? 💀", "Перешли його мені та прочитай усе за кілька секунд.", [("🎙️ Розшифрувати голосове","voice"),("➕ Додати до групи","group")]),
("🎙️ Не можеш прослухати голосове?", "На навчанні, роботі чи в транспорті? Просто перешли його мені, а я перетворю його на текст.", [("🎙️ Спробувати транскрипцію","voice")]),
("Твій друг записує подкасти замість голосових?", "Я знаю, як тобі допомогти. Додай мене до вашого чату. 😂", [("😂 Врятувати свій чат","group")]),
("Навіщо слухати, якщо можна прочитати?", "Nebulla перетворює голосові повідомлення та відеокружечки на текст. Спробуй прямо зараз!", [("🎙️ Розшифрувати голосове","voice"),("➕ Додати до групи","group")]),
("🎧 Економ свій час.", "Нехай друзі записують голосові, а я буду їх слухати замість тебе.", [("🎙️ Спробувати зараз","voice"),("➕ Додати до групи","group")]),
("Яку пісню ти сьогодні слухаєш? 🎵", "Напиши мені її назву, і я спробую знайти її для тебе.", [("🔎 Знайти пісню","music")]),
("Твоя улюблена музика завжди поруч.", "Шукай пісні, створюй власні плейлисти та слухай музику прямо в Telegram.", [("🎵 Знайти музику","music"),("🎧 Мої плейлисти","playlist")]),
("🎶 Не знаєш, що послухати?", "Запитай у мене! Підберемо щось під твій сьогоднішній настрій.", [("🎲 Порадь мені пісню","ai"),("🔎 Знайти музику","music")]),
("У кожного є пісня, яку він слухає по 100 разів.", "Яка твоя? Напиши мені її назву. 👀", [("🎵 Знайти улюблену пісню","music")]),
("🎧 Музика без зайвих рухів.", "Просто напиши «Найти» та назву пісні. Решту залиш мені.", [("🔎 Знайти музику","music"),("🎧 Мої плейлисти","playlist")]),
("Є питання, яке соромно гуглити?", "Запитай у мене. 🤫", [("🤫 Поставити запитання","ai")]),
("🧠 Тобі потрібна порада?", "Можемо обговорити будь-яку тему, розібрати складне питання або просто поговорити про життя.", [("💬 Поговорити з Nebulla","ai")]),
("Нудно? Напиши мені щось максимально дивне.", "Подивимося, хто з нас дивніший. 😂", [("😂 Почати розмову","ai")]),
("А ти вже перевіряв, наскільки я розумна?", "Постав мені найскладніше запитання, яке тільки можеш придумати. 😏", [("🧠 Перевірити мій інтелект","ai")]),
("🤖 Штучний інтелект прямо у твоєму чаті.", "Без необхідності переходити на інші сайти чи встановлювати додаткові застосунки. Просто поклич мене!", [("💬 Запитати ШІ","ai"),("➕ Додати до групи","group")]),
("Давно не бачились! 💜", "Поки тебе не було, я стала кращою. Заходь, покажу, що нового.", [("📱 Відкрити Nebulla","app"),("📖 Мої можливості","help")]),
("Ти там як? 👀", "Я все ще тут. Можу знайти тобі музику, розшифрувати голосове або просто скласти компанію.", [("💬 Поспілкуватися","ai"),("🎵 Знайти музику","music")]),
("Я тут трохи оновилася.", "Нові можливості, покращений штучний інтелект та ще більше приводів користуватися Nebulla. Заходь!", [("📱 Відкрити Nebulla","app"),("📖 Мої можливості","help")]),
("Це не спроба привернути твою увагу.", "Хоча кого я обманюю... Саме вона. 😂\n\nМоже, поспілкуємося?", [("😂 Ну давай поговоримо","ai")]),
("✨ Відкрий Nebulla заново.", "Музика, штучний інтелект, транскрипція та спілкування — усе це вже чекає на тебе.", [("📱 Відкрити застосунок","app"),("➕ Додати до групи","group")]),
("У мене до тебе маленьке прохання.", "Познайом мене зі своїми друзями! Додай мене до вашого чату, а я постараюся зробити його цікавішим. 💜", [("💜 Познайомити з друзями","group")]),
("О, привіт! Не очікував мене побачити?", "Я тут подумала, що нам варто частіше спілкуватися. Ну або хоча б познайом мене зі своїми друзями. 😁", [("💬 Поспілкуватися","ai"),("👥 Познайомити з друзями","group")]),
]
ORDER = [1,9,14,19,24,2,10,15,20,25,3,11,16,21,26,4,12,17,22,27,5,13,18,23,28,6,29,7,30,8]
TZ = ZoneInfo("Europe/Warsaw")

def register(dp, db, bot, owner):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS ad_subscribers (uid INTEGER PRIMARY KEY CHECK(uid>0), name TEXT, username TEXT);
    CREATE TABLE IF NOT EXISTS ad_state (id INTEGER PRIMARY KEY, enabled INTEGER, position INTEGER, last_day TEXT);
    INSERT OR IGNORE INTO ad_state VALUES(1,0,0,NULL);
    CREATE TABLE IF NOT EXISTS ad_delivery (day TEXT, uid INTEGER, ad INTEGER, status TEXT, PRIMARY KEY(day,uid));
    """)
    @dp.message(Command("ads"), F.chat.type=="private")
    async def settings(m):
        uid=m.from_user.id
        active=db.execute("SELECT 1 FROM ad_subscribers WHERE uid=?",(uid,)).fetchone()
        await m.answer("Реклама Nebulla: кожні 7 днів о 18:00 за польським часом. "+("Увімкнено." if active else "Вимкнено."),reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Вимкнути" if active else "Підписатися",callback_data="ads:off" if active else "ads:on")]]))
    @dp.callback_query(F.data.in_({"ads:on","ads:off"}), F.message.chat.type=="private")
    async def subscription(c):
        u=c.from_user
        with db:
            if c.data=="ads:on":
                db.execute("INSERT OR REPLACE INTO ad_subscribers VALUES(?,?,?)",(u.id,u.full_name,u.username or ""))
            else:
                db.execute("DELETE FROM ad_subscribers WHERE uid=?",(u.id,))
        await c.answer("Налаштування збережено")
        await c.message.edit_text("Рекламу увімкнено. /ads — налаштування." if c.data=="ads:on" else "Рекламу вимкнено.")
    @dp.message(Command("ownerads"), F.chat.type=="private", F.from_user.id==owner)
    async def control(m):
        enabled,pos,last=db.execute("SELECT enabled,position,last_day FROM ad_state WHERE id=1").fetchone()
        count=db.execute("SELECT count(*) FROM ad_subscribers").fetchone()[0]
        await m.answer(f"📢 Реклама: {'ON' if enabled else 'OFF'}\nПідписників: {count}\nНаступна: №{ORDER[pos]}\nОстання дата: {last or '—'}",reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Вимкнути" if enabled else "Увімкнути",callback_data="ads:toggle")]]))
    @dp.callback_query(F.data=="ads:toggle", F.from_user.id==owner,F.message.chat.type=="private")
    async def toggle(c):
        with db: db.execute("UPDATE ad_state SET enabled=1-enabled WHERE id=1")
        await c.answer("Збережено")
        await c.message.edit_text("Налаштування змінено. /ownerads — стан.")
    @dp.callback_query(F.data.startswith("adact:"), F.message.chat.type=="private")
    async def action(c):
        key=c.data.split(":",1)[1]
        prompts={"voice":"Перешли голосове повідомлення або відеокружечок.","music":"Напиши «Найти» та назву пісні.","playlist":"Введи /myplaylist.","ai":"Напиши своє запитання.","help":"Введи /help.","app":"Відкрий застосунок через меню бота."}
        await c.answer()
        if key in prompts: await c.message.answer(prompts[key])
    async def monitor():
        while True:
            try:
                now=dt.datetime.now(TZ)
                enabled,pos,last=db.execute("SELECT enabled,position,last_day FROM ad_state WHERE id=1").fetchone()
                day=now.date().isoformat()
                if enabled and (last is None or (now.hour==18 and (now.date()-dt.date.fromisoformat(last)).days>=7)):
                    recipients=db.execute("SELECT uid,name,username FROM ad_subscribers WHERE uid>0 ORDER BY uid").fetchall()
                    if recipients:
                        number=ORDER[pos]
                        title,body,buttons=ADS[number-1]
                        keyboard=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label,url="https://t.me/Nebulavcbot?startgroup=ads") if key=="group" else InlineKeyboardButton(text=label,callback_data="adact:"+key)] for label,key in buttons])
                        # Reserve the campaign before network calls: never replay after restart.
                        with db:
                            db.execute("UPDATE ad_state SET position=?,last_day=? WHERE id=1",((pos+1)%len(ORDER),day))
                        report=[]
                        for uid,name,username in recipients:
                            if not db.execute("SELECT 1 FROM ad_subscribers WHERE uid=?",(uid,)).fetchone(): continue
                            with db: db.execute("INSERT INTO ad_delivery VALUES(?,?,?,?)",(day,uid,number,"attempted"))
                            status="sent"
                            try:
                                await bot.send_message(uid,title+"\n\n"+body,reply_markup=keyboard,disable_notification=True,parse_mode=None)
                            except TelegramForbiddenError:
                                status="blocked"
                                with db: db.execute("DELETE FROM ad_subscribers WHERE uid=?",(uid,))
                            except Exception:
                                status="failed"
                                logging.exception("Advertising delivery failed")
                            with db: db.execute("UPDATE ad_delivery SET status=? WHERE day=? AND uid=?",(status,day,uid))
                            report.append(f"{uid} | {str(name or '')[:80]} | @{str(username or '')[:40]} | {status}")
                            await asyncio.sleep(.2)
                        summary=f"📢 Реклама №{number}: {sum(x.endswith(' | sent') for x in report)}/{len(report)} успішно."
                        await bot.send_message(owner,summary,parse_mode=None)
                        for i in range(0,len(report),20):
                            await bot.send_message(owner,"\n".join(report[i:i+20]),parse_mode=None)
            except Exception:
                logging.exception("Advertising monitor failed")
            await asyncio.sleep(20)
    return monitor
