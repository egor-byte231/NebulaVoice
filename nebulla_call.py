"""Owner-only group call using bot-token MTProto."""
import asyncio
import html
import logging
import os
import random
import time
import json
import math
from aiogram.types import ForceReply
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import ReplyParameters

_active = {}


def anonymous_group_sender(message):
    sender=getattr(message,'sender_chat',None)
    return bool(sender and message.chat.type in ('group','supergroup') and sender.id==message.chat.id)

async def message_allowed(message,mode):
    from nebulla_chat_flags import group_sender_admin
    if message.sender_chat and await group_sender_admin(message):
        if mode=='owner':
            await message.reply("Для режиму «Власник групи» напишіть команду від особистого профілю.")
            return False
        return mode in ('admin','all')
    if message.sender_chat:
        return False
    return await allowed(message.bot,message.chat.id,message.from_user,mode)

async def call_bot_member(message):
    # The call itself is an administrative action, unlike reg/opt-out.
    chat=message.chat.id
    try:
        member=await message.bot.get_chat_member(chat,message.bot.id)
    except Exception:
        logging.info('Call skipped: bot rights unavailable chat=%s',chat)
        await message.reply("⚠️ Не вдалося перевірити права бота для заклику. Спробуйте ще раз.")
        return None
    if member.status not in ("administrator","creator"):
        await message.reply("⚠️ Для закликів Nebulla потрібні права адміністратора групи.")
        return None
    return member


async def stop_call(message, db):
    if await call_bot_member(message) is None:
        return
    if not await message_allowed(message,settings(db,message.chat.id)['access']):
        return
    event = _active.get(message.chat.id)
    if event is not None:
        event.set()
        await message.reply('🛑 Заклик зупинено.')


async def wait_or_stop(event, seconds):
    try:
        await asyncio.wait_for(event.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass
    return event.is_set()

_EMOJI = "🌸 🐈 🍒 🦋 🍀 🐼 🍓 🐬 🌙 🐝 🐸 🍉 🦊 🐢 🍋 ⭐ 🐧 🌻 🐳 🍄".split()


def ensure_call_preferences(db):
    db.execute("""CREATE TABLE IF NOT EXISTS nebulla_call_optout (
        chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
        expires_at REAL,
        PRIMARY KEY (chat_id, user_id)
    )""")
    if 'expires_at' not in {row[1] for row in db.execute('PRAGMA table_info(nebulla_call_optout)')}:
        db.execute('ALTER TABLE nebulla_call_optout ADD COLUMN expires_at REAL')

def opted_out(db,chat):
    with db:
        ensure_call_preferences(db)
        db.execute('DELETE FROM nebulla_call_optout WHERE chat_id=? AND expires_at IS NOT NULL AND expires_at<=?',(chat,time.time()))
        return {row[0] for row in db.execute('SELECT user_id FROM nebulla_call_optout WHERE chat_id=?',(chat,))}

def parse_optout_duration(text):
    import re
    text=text.casefold().strip().rstrip('.!').strip()
    text=re.sub(r'^на\s+','',text,count=1)
    match=re.fullmatch(r'(?:(\d{1,6}|один|одна|одну|одні|одне|одного)\s*)?(хв(?:илин[аиу]?)?|мин(?:ут[аыу]?)?|год(?:ин[аиу]?)?|час(?:а|ов)?|день|дні|днів|дня|дней|доб[ауи]|діб|сутки|суток|[mhd])',text)
    if not match: raise ValueError('duration')
    raw_amount,unit=match.groups()
    if raw_amount is None and unit not in ('хв','хвилина','хвилину','мин','минута','минуту','год','година','годину','час','день','доба','добу','сутки','m','h','d'):
        raise ValueError('duration')
    amount=int(raw_amount) if raw_amount and raw_amount.isdecimal() else 1
    multiplier=60 if unit.startswith(('хв','мин')) or unit=='m' else 3600 if unit.startswith(('год','час')) or unit=='h' else 86400
    seconds=amount*multiplier
    if not 60<=seconds<=365*86400: raise ValueError('duration')
    return seconds

def optout_duration_label(seconds):
    if seconds%86400==0: return f'{seconds//86400} дн.'
    if seconds%3600==0: return f'{seconds//3600} год.'
    return f'{seconds//60} хв.'

def update_call_preference(db,chat,user,enabled,seconds=None):
    if seconds is not None and (type(seconds) is not int or not 60<=seconds<=365*86400):
        raise ValueError('duration')
    with db:
        ensure_call_preferences(db)
        if enabled:
            db.execute("DELETE FROM nebulla_call_optout WHERE chat_id=? AND user_id=?", (chat,user))
        else:
            db.execute("INSERT OR REPLACE INTO nebulla_call_optout (chat_id,user_id,expires_at) VALUES (?,?,?)", (chat,user,time.time()+seconds if seconds is not None else None))

async def set_call_preference(message, db, enabled, seconds=None):
    if not message.from_user or message.from_user.is_bot or message.sender_chat:
        return
    update_call_preference(db,message.chat.id,message.from_user.id,enabled,seconds)
    name = message.from_user.first_name
    if enabled:
        await message.reply(f"🔔 {name}, тебе знову включено до загальних закликів!", parse_mode=None)
    elif seconds is not None:
        await message.reply(f"🔕 {name}, не тегатиму тебе протягом {optout_duration_label(seconds)} або до твого наступного повідомлення в цьому чаті — залежно від того, що станеться раніше.",parse_mode=None)
    else:
        await message.reply(f"🔕 {name}, тебе не згадуватимуть до твого наступного повідомлення в цьому чаті. Також можеш написати «рег».", parse_mode=None)


def verified_mentions(sent):
    return [int(entity.user.id) for entity in (sent.entities or [])
            if entity.type == "text_mention" and entity.user is not None]

def audit_message(db, chat, run, sent, expected, actual, auto_delete):
    with db:
        db.execute("""INSERT OR REPLACE INTO nebulla_call_audit
            (chat_id,run_id,message_id,expected,actual,delete_state)
            VALUES (?,?,?,?,?,?)""",
            (chat,run,sent.message_id,json.dumps(expected),json.dumps(actual),
             "pending" if auto_delete else "off"))
        if auto_delete:
            db.execute("INSERT OR REPLACE INTO nebulla_call_cleanup VALUES (?,?,?,?)",
                       (chat,sent.message_id,"delete",time.time()+auto_delete))

def deletion_stats(db, chat, run):
    return dict(db.execute("""SELECT delete_state,COUNT(*) FROM nebulla_call_audit
        WHERE chat_id=? AND run_id=? GROUP BY delete_state""",(chat,run)))

def deletion_label(stats):
    return (f"Автовидалено: {stats.get('deleted',0)}; "
            f"очікують: {stats.get('pending',0)}; "
            f"помилки: {stats.get('failed',0)}; "
            f"без автовидалення: {stats.get('off',0)}")

async def report_call(message, status, count, target, batches, errors, elapsed,
                      optout_count=None, message_ids=(), stats=None):
    chat = message.chat
    user = None if message.sender_chat else message.from_user
    sender_label=('Анонімний адміністратор групи' if anonymous_group_sender(message) else 'Канал: '+(message.sender_chat.title or str(message.sender_chat.id))) if message.sender_chat else 'Невідомий'
    link = getattr(message, "url", None)
    if not link and chat.type == "supergroup":
        link = f"https://t.me/c/{str(chat.id)[4:]}/{message.message_id}"
    body = (
        f"📊 Звіт про заклик\n\nЧат: {chat.title or chat.id}\nID чату: {chat.id}\n"
        f"Ініціатор: {user.full_name if user else sender_label}\n"
        f"ID ініціатора: {user.id if user else message.sender_chat.id if message.sender_chat else '—'}\n"
        f"Запит: {link or 'Посилання недоступне'}\nID повідомлення: {message.message_id}\n"
        f"Статус: {status}\nЗгадано: {count} із {target}\n"
        f"Повідомлень зі згадками: {batches}\n"
        f"В анрег на початку: {optout_count if optout_count is not None else 'невідомо'}\n"
        f"ID повідомлень зі згадками: {', '.join(map(str,message_ids)) or '—'}\n"
        f"{deletion_label(stats or {})}\n"
        f"Тривалість: {elapsed:.1f} с\n\n"
        + ("⚠️ Помилки та попередження:\n" + "\n".join(errors) if errors else "✅ Помилок немає.")
    )
    try:
        for start in range(0,len(body),1800):
            await message.bot.send_message(int(os.environ["OWNER_ID"]),body[start:start+1800],parse_mode=None)
    except Exception:
        logging.exception("Call report delivery failed")

def call_error(stage, exc):
    detail = str(exc)
    for key in ("BOT_TOKEN", "TELEGRAM_API_HASH", "TELEGRAM_API_ID"):
        secret = os.environ.get(key)
        if secret:
            detail = detail.replace(secret, "[REDACTED]")
    return f"{stage}: {type(exc).__name__}: {detail}"

async def send_call_message(message, text, **kwargs):
    """Reply when possible, but keep the call in the same topic if the command disappears."""
    thread_id = message.message_thread_id if message.is_topic_message else None
    try:
        return await message.bot.send_message(
            message.chat.id, text, message_thread_id=thread_id,
            reply_parameters=ReplyParameters(
                message_id=message.message_id, allow_sending_without_reply=True),
            **kwargs,
        )
    except TelegramBadRequest as exc:
        # Some Telegram responses still reject missing replies even with the flag.
        if "message to be replied not found" not in str(exc).casefold():
            raise
        return await message.bot.send_message(
            message.chat.id, text, message_thread_id=thread_id, **kwargs,
        )


async def run_call(message, text, db):
    if message.chat.type not in ("group", "supergroup"):
        return
    chat_id = message.chat.id
    # Keep direct and middleware execution consistent, including permission races.
    member=await call_bot_member(message)
    if member is None:
        return
    if not await message_allowed(message,settings(db,chat_id)["access"]):
        return
    if chat_id in _active:
        return await send_call_message(message, "Заклик уже триває.")
    cfg = settings(db, chat_id)
    # Large groups use at least ten mentions per message.
    began = time.monotonic()
    errors = []
    count = target = batches = 0
    status = "Не розпочато"
    optout_count = None
    verified = set()
    message_ids = []
    run_id = message.message_id
    async def report():
        stats = deletion_stats(db,chat_id,run_id)
        if stats.get("pending"):
            with db:
                db.execute("INSERT OR REPLACE INTO nebulla_call_audit_followup VALUES (?,?)",
                           (chat_id,run_id))
        await report_call(message,status,count,target,batches,errors,time.monotonic()-began,
                          optout_count,message_ids,stats)
    if cfg["pin"] != "off" and member.status != "creator" and not getattr(member, "can_pin_messages", False):
        errors.append("Перевірка прав: відсутнє право закріплення повідомлень.")
        await report()
        return await send_call_message(message, "⚠️ Надайте Nebulla право закріплювати повідомлення або вимкніть закріплення в налаштуваннях закликів.")
    if chat_id in _active:
        return await send_call_message(message, "Заклик уже триває.")
    schema(db)
    row = db.execute("SELECT until FROM nebulla_call_cooldown WHERE chat_id=?", (chat_id,)).fetchone()
    remaining = math.ceil(row[0]-time.time()) if row else 0
    if remaining > 0:
        name='Адміністратор' if message.sender_chat else message.from_user.first_name
        return await send_call_message(message, f"⏳ {name}, спробуй знову через {remaining} сек.", parse_mode=None)
    event = asyncio.Event()
    _active[chat_id] = event
    started = False
    try:
        stage = "Підключення MTProto та отримання учасників"
        from nebulla_mtproto_members import collect_members, persist_telegram_rows
        from telethon.errors import FloodWaitError
        try:
            users,member_rows=await collect_members(message.bot,chat_id,'call',stop=event)
        except FloodWaitError as exc:
            errors.append(call_error("MTProto FloodWait",exc))
            status="Завершено через обмеження Telegram"
            return
        if users is None:
            return
        try:
            persist_telegram_rows(chat_id,member_rows)
        except Exception as exc:
            errors.append(call_error("Збереження історії учасників",exc))
            logging.exception("Call participant history persistence failed")
        ids = list(dict.fromkeys(u.id for u in users
                                 if not u.bot and not u.deleted))
        with db:
            ensure_call_preferences(db)
        excluded = opted_out(db,chat_id)
        optout_count = len(set(ids) & excluded)
        ids = [uid for uid in ids if uid not in excluded]
        if cfg['limit']:
            recent = {row[0]: row[1] for row in db.execute(
                "SELECT user_id, seen FROM nebulla_call_activity WHERE chat_id=?", (chat_id,))}
            ids = sorted((uid for uid in ids if uid in recent), key=lambda uid: recent[uid], reverse=True)[:cfg['limit']]
        group_size = len(users)
        if group_size >= 1000:
            cfg["batch"] = max(50, cfg["batch"])
        elif group_size >= 500:
            cfg["batch"] = max(25, cfg["batch"])
        elif group_size >= 400:
            cfg["batch"] = max(15, cfg["batch"])
        elif group_size >= 200:
            cfg["batch"] = max(10, cfg["batch"])
        target = len(ids)
        stage = "Підготовка заклику"
        prefix = html.escape(text.strip())
        if len(text.encode("utf-16-le")) // 2 > 3950:
            errors.append("Текст заклику перевищує допустиму довжину.")
            return await send_call_message(message, "Текст заклику надто довгий.")
        if event.is_set():
            return
        if not ids:
            return await send_call_message(message, "Немає учасників для заклику.")
        stage = "Надсилання початкового повідомлення"
        opening = await send_call_message(message, 
            "📢 Розпочинаю заклик!\n\n<blockquote>!стоп — вимкнути заклик</blockquote>", parse_mode="HTML", reply_markup=keyboard([[("⚙️ Налаштування", "menu")]])
        )
        started = True
        if await lifecycle(opening, cfg, True, db, errors):
            status = "Завершено через обмеження Telegram"
            return
        if await wait_or_stop(event, cfg['delay']):
            return
        for start in range(0, len(ids), cfg['batch']):
            if event.is_set():
                return
            excluded = opted_out(db,chat_id)
            batch = [uid for uid in ids[start:start + cfg['batch']] if uid not in excluded]
            if not batch:
                continue
            links = [
                f'<a href="tg://user?id={uid}">{emoji}</a>'
                for uid, emoji in zip(batch, random.choices(_EMOJI, k=len(batch)))
            ]
            if len(links) >= 30:
                rows = [" ".join(links[i:i+5]) for i in range(0, len(links), 5)]
                mentions = "<blockquote expandable>" + "\n".join(rows) + "</blockquote>"
            else:
                mentions = " ".join(links)
            body = f"{prefix}\n\n{mentions}" if prefix else mentions
            while True:
                if event.is_set():
                    return
                try:
                    stage = "Надсилання згадок"
                    sent = await send_call_message(message, body, parse_mode="HTML")
                    batches += 1
                    message_ids.append(sent.message_id)
                    actual = verified_mentions(sent)
                    actual_ids = set(actual)
                    expected_ids = set(batch)
                    duplicates = len(actual)-len(actual_ids) + len(actual_ids & verified)
                    missing = expected_ids - actual_ids
                    unexpected = actual_ids - expected_ids
                    verified.update(actual_ids & expected_ids)
                    count = len(verified)
                    audit_message(db,chat_id,run_id,sent,batch,actual,cfg["delete"])
                    if missing or unexpected or duplicates:
                        errors.append(f"ID {sent.message_id}: відсутні згадки {len(missing)}, "
                                      f"неочікувані {len(unexpected)}, дублікати {duplicates}.")
                    if await lifecycle(sent, cfg, False, db, errors):
                        status = "Завершено через обмеження Telegram"
                        return
                    break
                except TelegramRetryAfter as exc:
                    errors.append(call_error("Обмеження Telegram, очікування повтору",exc))
                    if exc.retry_after > 30:
                        status = "Завершено через обмеження Telegram"
                        return
                    if await wait_or_stop(event, exc.retry_after + 1):
                        return
            if start + cfg['batch'] < len(ids):
                if await wait_or_stop(event, cfg['delay']):
                    return
        if not event.is_set():
            stage = "Надсилання повідомлення про завершення"
            await send_call_message(message, 'Заклик завершено!')
            status = "Завершено" if count == target else "Завершено з неповними згадками"
    except TelegramRetryAfter as exc:
        status = "Завершено через обмеження Telegram"
        errors.append(call_error(stage,exc))
    except Exception as exc:
        status = "Помилка"
        errors.append(call_error(stage,exc))
        logging.exception("Nebulla call failed")
        try:
            await send_call_message(message, "Не вдалося завершити заклик.")
        except Exception:
            logging.exception("Call failure notice delivery failed")
    finally:
        try:
            if started:
                with db:
                    db.execute("INSERT OR REPLACE INTO nebulla_call_cooldown VALUES (?,?)", (chat_id,time.time()+60))
        finally:
            _active.pop(chat_id, None)
            if event.is_set() and status != "Помилка":
                status = "Зупинено"
            await report()

DEFAULTS = dict(access="admin", pin="off", pin_time=60, limit=0, delete=0, delay=0, batch=5)
_pending = {}
_tasks = set()

def schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS nebulla_call_cooldown (chat_id INTEGER PRIMARY KEY, until REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS nebulla_call_cleanup (chat_id INTEGER, message_id INTEGER, action TEXT, due REAL, PRIMARY KEY(chat_id,message_id,action))")
    db.execute("CREATE TABLE IF NOT EXISTS nebulla_call_settings (chat_id INTEGER PRIMARY KEY, config TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS nebulla_call_activity (chat_id INTEGER, user_id INTEGER, seen REAL, PRIMARY KEY(chat_id,user_id))")
    db.execute("""CREATE TABLE IF NOT EXISTS nebulla_call_audit (
        chat_id INTEGER, run_id INTEGER, message_id INTEGER,
        expected TEXT NOT NULL, actual TEXT NOT NULL, delete_state TEXT NOT NULL,
        PRIMARY KEY(chat_id,message_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS nebulla_call_audit_followup (
        chat_id INTEGER, run_id INTEGER, PRIMARY KEY(chat_id,run_id))""")

def settings(db, chat):
    schema(db)
    row = db.execute("SELECT config FROM nebulla_call_settings WHERE chat_id=?", (chat,)).fetchone()
    stored=json.loads(row[0]) if row else {}
    return {**DEFAULTS, **{k:v for k,v in stored.items() if k in DEFAULTS}}

def save(db, chat, key, value):
    if key not in DEFAULTS: return
    cfg = settings(db, chat)
    cfg[key] = value
    with db:
        db.execute("INSERT OR REPLACE INTO nebulla_call_settings VALUES (?,?)", (chat,json.dumps(cfg)))

async def allowed(bot, chat, user, mode):
    if not user or user.is_bot:
        return False
    if mode == "all":
        return True
    try:
        from nebulla_admin_levels import enabled, group_permission
        if enabled(chat): return await group_permission(bot,chat,user.id,'калл')
        member = await bot.get_chat_member(chat, user.id)
        return member.status == "creator" or (mode == "admin" and member.status == "administrator")
    except Exception:
        return False

def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data="ncall:"+v) for t,v in row] for row in rows])

LABELS = {"access":"👮 Хто може запускати заклик","pin":"📌 Закріплення повідомлень","pin_time":"⏱ Тривалість закріплення","limit":"👥 Кількість активних учасників","delete":"🗑 Автовидалення","delay":"⏳ Затримка між повідомленнями","batch":"🔔 Згадок в одному повідомленні"}
DESCRIPTIONS = {
    "access":"Вибери, хто може запускати та зупиняти заклики.",
    "pin":"Вибери, які повідомлення бот закріплюватиме.",
    "pin_time":"Через скільки секунд бот відкріпить повідомлення?",
    "limit":"Скільки останніх активних учасників згадувати? Або вибери всіх.",
    "delete":"Через скільки секунд видаляти повідомлення заклику?",
    "delay":"Скільки секунд чекати між повідомленнями заклику?",
    "batch":"Скільки людей згадувати в одному повідомленні?"
}
RANGES = {"pin_time":(1,86400),"limit":(1,1000000),"delete":(1,60),"delay":(1,60),"batch":(1,25)}
CHOICES = {"access":[("Адміністратори","admin"),("Власник групи","owner"),("Усі","all")],"pin":[("Вимкнено","off"),("Лише початок","start"),("Кожне повідомлення","all")]}
PRESETS = {"pin_time":[30,60,120,300],"limit":[10,25,50,100],"delete":[5,10,30,60],"delay":[1,5,10,30,60],"batch":[1,5,10,15,20,25]}

def display(key,value):
    if key in CHOICES:
        return dict((v,k) for k,v in CHOICES[key])[value]
    if not value:
        return "Усі" if key=="limit" else "Не встановлено" if key=="delay" else "Вимкнено"
    return str(value)+(" с" if key in ("pin_time","delete","delay") else " осіб")

def menu_text(db,chat,section="root"):
    c=settings(db,chat)
    keys=["access"] if section=="root" else ["pin","pin_time","limit","delete","delay","batch"]
    return ("⚙️ Налаштування закликів" if section=="root" else "📢 Параметри заклику")+"\n\n"+"\n".join(LABELS[k]+": "+display(k,c[k]) for k in keys)

def menu(db,chat,section="root"):
    if section=="root":
        return keyboard([[("👮 Права доступу","access")],[("📢 Налаштування заклику","params")],[("✖️ Закрити","close")]])
    return keyboard([[(LABELS[k],k)] for k in ("pin","pin_time","limit","delete","delay","batch")]+[[("⬅️ Назад","back")]])

async def is_chat_owner(bot, chat, user):
    if not user or user.is_bot:
        return False
    try:
        from nebulla_admin_levels import group_permission
        return await group_permission(bot,chat,user.id,owner_only=True)
    except Exception:
        return False

async def callback(c, db):
    if not c.message or c.message.chat.type not in ("group","supergroup"):
        return await c.answer("Відкрий налаштування у групі.", show_alert=True)
    chat=c.message.chat.id
    if not await is_chat_owner(c.bot,chat,c.from_user):
        return await c.answer("Налаштування доступні лише власнику чату.",show_alert=True)
    action=c.data.split(":",1)[1]
    if action=="enabled" or action.startswith("enabled="):
        return await c.answer("Заклики не можна повністю вимкнути.",show_alert=True)
    async def show(section):
        await c.message.edit_text(menu_text(db,chat,section),reply_markup=menu(db,chat,section),parse_mode=None)
    if action=="menu":
        await c.message.answer(menu_text(db,chat),reply_markup=menu(db,chat),parse_mode=None)
    elif action=="close":
        await c.message.delete()
    elif action in ("back","params"):
        _pending.pop((chat,c.from_user.id),None)
        await show("root" if action=="back" else "params")
    elif action in LABELS:
        value=settings(db,chat)[action]
        if action in CHOICES:
            rows=[[(("✓ " if value==v else "")+label,action+"="+v)] for label,v in CHOICES[action]]
        else:
            buttons=[(("✓ " if value==v else "")+display(action,v),action+"="+str(v)) for v in PRESETS[action]]
            rows=[buttons[i:i+2] for i in range(0,len(buttons),2)]
            if action in ("limit","delete","delay"):
                rows.append([(("✓ " if not value else "")+display(action,0),action+"=0")])
            rows.append([("✏️ Ввести свою кількість" if action in ("limit","batch") else "✏️ Ввести свій час","input="+action)])
        rows.append([("⬅️ Назад","back" if action=="access" else "params")])
        await c.message.edit_text(LABELS[action]+"\n\n"+DESCRIPTIONS[action]+"\n\nПоточне значення: "+display(action,value),reply_markup=keyboard(rows),parse_mode=None)
    elif action.startswith("input="):
        key=action.split("=")[1]
        if key not in RANGES:
            return await c.answer()
        lo,hi=RANGES[key]
        
        unit="осіб" if key in ("limit","batch") else "секунд"
        prompt = await c.message.reply(LABELS[key]+"\n\n"+DESCRIPTIONS[key]+f"\n\nВідповідай на це повідомлення числом від {lo} до {hi} ({unit}).",reply_markup=ForceReply(selective=False),parse_mode=None)
        _pending[(chat,c.from_user.id)]=(key,time.monotonic()+120,prompt.message_id)
    elif "=" in action:
        key,value=action.split("=",1)
        if key in CHOICES and value in [v for _,v in CHOICES[key]]:
            save(db,chat,key,value)
        elif key in RANGES and value.isdigit():
            n=int(value)
            lo,hi=RANGES[key]
            if lo<=n<=hi or (n==0 and key in ("limit","delete","delay")):
                save(db,chat,key,n)
        await show("root" if key=="access" else "params")
    await c.answer()

async def observe(message, db):
    if message.chat.type not in ("group","supergroup") or not message.from_user or message.from_user.is_bot or message.sender_chat:
        return False
    chat,user=message.chat.id,message.from_user.id
    schema(db)
    with db:
        db.execute("INSERT OR REPLACE INTO nebulla_call_activity VALUES (?,?,?)",(chat,user,time.time()))
        ensure_call_preferences(db)
        import re
        if not re.fullmatch(r'!?анрег(?:\s+.*)?', (message.text or "").strip(),re.I):
            db.execute("DELETE FROM nebulla_call_optout WHERE chat_id=? AND user_id=?", (chat,user))
    pending=_pending.get((chat,user))
    if not pending or not message.text:
        return False
    key,expiry,prompt_id=pending
    if time.monotonic()>expiry:
        _pending.pop((chat,user),None)
        return False
    if not await is_chat_owner(message.bot,chat,message.from_user):
        _pending.pop((chat,user),None)
        return False
    if not message.reply_to_message or message.reply_to_message.message_id != prompt_id:
        return False
    if not message.text.strip().isascii() or not message.text.strip().isdigit() or len(message.text.strip()) > 7:
        return False
    value=int(message.text.strip())
    lo,hi=RANGES[key]
    if not lo<=value<=hi:
        await message.reply(f"{LABELS[key]}: введи значення від {lo} до {hi}.")
        return True
    save(db,chat,key,value)
    _pending.pop((chat,user),None)
    await message.reply("✅ Збережено: "+LABELS[key]+" — "+display(key,value)+"\n\n"+menu_text(db,chat,"params"),reply_markup=menu(db,chat,"params"),parse_mode=None)
    return True

async def lifecycle(message,cfg,opening,db,errors):
    limited=False
    pin=cfg["pin"]=="all" or (opening and cfg["pin"]=="start")
    if pin:
        try:
            while True:
                try:
                    await message.bot.pin_chat_message(message.chat.id,message.message_id,disable_notification=True)
                    break
                except TelegramRetryAfter as exc:
                    errors.append(call_error("Очікування закріплення",exc))
                    if exc.retry_after > 30:
                        limited=True
                        pin=False
                        break
                    event = _active.get(message.chat.id)
                    if event is not None and await wait_or_stop(event,exc.retry_after+1):
                        pin=False
                        break
                    if event is None:
                        await asyncio.sleep(exc.retry_after+1)
        except Exception as exc:
            errors.append(call_error("Закріплення повідомлення",exc))
            pin=False
            logging.exception("Call pin failed")
    with db:
        for delay,action in [(cfg["pin_time"] if pin else 0,"unpin"),(cfg["delete"] if opening else 0,"delete")]:
            if delay:
                db.execute("INSERT OR REPLACE INTO nebulla_call_cleanup VALUES (?,?,?,?)",(message.chat.id,message.message_id,action,time.time()+delay))

    return limited

async def cleanup_worker(bot,db):
    schema(db)
    while True:
        try:
            rows=db.execute("SELECT chat_id,message_id,action FROM nebulla_call_cleanup WHERE due<=? ORDER BY due LIMIT 100",(time.time(),)).fetchall()
            for chat,mid,action in rows:
                deletion_state = "deleted"
                try:
                    if action=="delete":
                        if not await bot.delete_message(chat,mid):
                            raise RuntimeError("Telegram не підтвердив видалення")
                    else:
                        await bot.unpin_chat_message(chat,mid)
                except TelegramRetryAfter as exc:
                    with db:
                        db.execute("UPDATE nebulla_call_cleanup SET due=? WHERE chat_id=? AND message_id=? AND action=?",(time.time()+exc.retry_after+1,chat,mid,action))
                    continue
                except Exception as exc:
                    deletion_state = "failed"
                    logging.warning("Call cleanup failed",exc_info=True)
                    try:
                        await bot.send_message(int(os.environ["OWNER_ID"]), f"⚠️ Помилка після заклику\nЧат: {chat}\nПовідомлення: {mid}\n"+call_error(action,exc),parse_mode=None)
                    except Exception:
                        logging.exception("Cleanup error report failed")
                with db:
                    if action == "delete":
                        db.execute("UPDATE nebulla_call_audit SET delete_state=? WHERE chat_id=? AND message_id=?",
                                   (deletion_state,chat,mid))
                    db.execute("DELETE FROM nebulla_call_cleanup WHERE chat_id=? AND message_id=? AND action=?",(chat,mid,action))
            followups = db.execute("SELECT chat_id,run_id FROM nebulla_call_audit_followup").fetchall()
            for chat,run in followups:
                stats = deletion_stats(db,chat,run)
                if stats.get("pending"):
                    continue
                try:
                    await bot.send_message(int(os.environ["OWNER_ID"]),
                        f"🗑 Підсумок автовидалення заклику\nID чату: {chat}\n"
                        f"ID запиту: {run}\n{deletion_label(stats)}",parse_mode=None)
                except Exception:
                    logging.exception("Call cleanup summary delivery failed")
                    continue
                with db:
                    db.execute("DELETE FROM nebulla_call_audit_followup WHERE chat_id=? AND run_id=?",(chat,run))
        except Exception:
            logging.exception("Call cleanup worker failed")
        await asyncio.sleep(1)
