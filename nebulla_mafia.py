"""Shared Mafia game controller."""
from html import escape
import random
import asyncio
import secrets
import time
import sqlite3
import json
import os
import logging
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import Counter
from types import SimpleNamespace
from nebulla_game_format import (pin_game_card, player_link, player_quote, send_game_card,
                                 settings_back_key, settings_with_back, unpin_game_card)
from nebulla_registration import BUSY_MESSAGE, claim_game, close_registration, open_registration, release_game, game_active
from nebulla_mafia_engine import Game
from nebulla_mafia_phrases import night_phrase
from aiogram import F, Router
from aiogram.exceptions import TelegramRetryAfter, TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

ROLES = {
'Темний клан': ['Дон','Мафія','Адвокат','Провокатор','Чорна вдова'],
'Світлий клан': ['Мирний житель','Слідчий','Детектив','Лікар','Фельдшер','Дипломат','Ангел','Спокусниця','Мандрівник','Диверсант','Фартовий','Репортерка'],
'Нейтральний клан': ['Маніяк','Чаклун','Самовбивця','Фантом','Ляльковод','Отруювач','Смерть','Найманець']}
ROLE_DESCRIPTIONS = {
    "Дон": "🎩 Ти очолюєш Мафію. Щоночі обирай жертву разом із мафіозі. Спокусниця не блокує твій напад, якщо ти обрав її.",
    "Мафія": "🔫 Ти учасник темного клану. Голосуй за нічну жертву разом із Доном. Після його смерті можеш успадкувати його роль.",
    "Адвокат": "💼 Обирай союзника та світлу роль для маскування від перевірки Слідчого. Не обирай того самого союзника дві ночі поспіль. Маскування враховується після завершення ночі; дочекайся початку дня.",
    "Провокатор": "🗣 Обирай мешканця вночі: наступного дня проти нього буде додано таємний голос. Ти не знаєш союзників.",
    "Чорна вдова": "🌹 Блокуй нічну здібність обраного мешканця. Після смерті Дона можеш успадкувати його роль або залишитися Вдовою.",
    "Мирний житель": "👤 Ти не маєш нічної здібності. Обговорюй підозри вдень, голосуй та допомагай викрити темний клан.",
    "Слідчий": "🕵️ Щоночі обирай: перевірити точну роль мешканця або усунути його. Результат надійде на початку дня. Пам’ятай, що Адвокат може підробити результат перевірки.",
    "Детектив": "🔎 Перевіряй, чи відвідували обраного мешканця вночі. Отримуй результати розслідувань Слідчого та успадкуй його роль після вибуття.",
    "Лікар": "💉 Щоночі обирай, кого лікувати. Не лікуй того самого мешканця дві ночі поспіль. Самолікування доступне з інтервалом у три ночі.",
    "Фельдшер": "🩺 Отримуй інформацію про вибір Лікаря. Після його вибуття успадкуєш його здібність.",
    "Дипломат": "🤝 Один раз за партію можеш скасувати вирок або ініціювати повторне голосування.",
    "Ангел": "🪽 Один раз за партію обирай: воскресити жертву попередньої ночі або захистити живого мешканця на дві ночі.",
    "Спокусниця": "💋 Блокуй нічну здібність обраного мешканця. Не відвідуй того самого дві ночі поспіль. Дон має особливий виняток, а Фантом небезпечний для тебе.",
    "Мандрівник": "🧳 Відвідуй мешканця вночі, щоб отримати інформацію про його відвідувачів.",
    "Диверсант": "💥 Якщо тебе виганяють денним голосуванням, можеш обрати іншого живого мешканця, який вибуде разом із тобою.",
    "Фартовий": "🍀 Маєш шанс пережити напад завдяки удачі. Вдень допомагай світлому клану голосуванням.",
    "Репортерка": "🎙 Обери двох різних мешканців і дізнайся, чи належать вони до одного клану.",
    "Маніяк": "🔪 Самостійно обирай нічну жертву. Можеш пропустити ніч, щоб наступний напад не блокувався. Мета — перемогти інші клани.",
    "Чаклун": "🔮 Нічні напади не усувають тебе. Обирай режим прощення або відбиття нападу. Після активації полювання можеш обирати жертву, крім звичайної Мафії. \n\n🏆 Умови особистої перемоги:\n1. Відбий хоча б один напад.\n2. Самостійно усунь хоча б одного гравця.\n3. Виживи до завершення партії.\n\nНеобхідно виконати всі три умови.",
    "Самовбивця": "🃏 Твоя особиста мета — домогтися власного вигнання денним голосуванням, а не загинути вночі.",
    "Фантом": "👻 Шукай Спокусницю та намагайся усунути її. Взаємодії з іншими ролями можуть змінити твої можливості. Мета — виконати особисте завдання.",
    "Ляльковод": "🎭 Вночі обирай, чий голос перенаправити та проти кого. Твоя особиста мета — домогтися вигнання двох таємних цілей.",
    "Отруювач": "☠️ Обирай мешканця для отруєння вночі. Твоя особиста мета — вижити до завершення партії.",
    "Смерть": "💀 Отримуй жетони за вибуття мешканців. За два жетони можеш воскресити, за три — усунути. Для особистої перемоги використай обидві здібності та виживи.",
    "Найманець": "🎯 Отримуєш таємну ціль. Можеш один раз замінити контракт. Для особистої перемоги самостійно усунь контрактну ціль."
}

def role_card(role):
    clan=next(k for k,v in ROLES.items() if role in v)
    goal={'Темний клан':'Перемога темного клану.','Світлий клан':'Перемога світлого клану.','Нейтральний клан':'Виконай умову своєї ролі.'}[clan]
    return f'🎭 Твоя роль — {role}\n{clan}\n\n{ROLE_DESCRIPTIONS[role]}\n\n🏆 Твоя мета: {goal}'

BUFFS={'Документи':200,'Захист':200,'Таксі Bolt':250,'Міна':450,'Рація Baofeng':200,'Контрацептив':250,'Кухонний ніж':400,'Тактична аптечка':300,'Фейк дія':250,'Турнікет':300,'Байрактар':1000,'FPV':700,'РЕБ':500}
MODES=['Без модифікації','Руїна','Обмін ролями','Половинки']
THRESHOLDS={'Лікар':4,'Фартовий':5,'Слідчий':6,'Спокусниця':8,'Самовбивця':9,'Мандрівник':10,'Диверсант':12,'Репортерка':13,'Фантом':14,'Детектив':15,'Маніяк':16,'Чаклун':16,'Адвокат':17,'Провокатор':17,'Чорна вдова':18,'Фельдшер':18,'Смерть':20,'Ангел':20,'Отруювач':22,'Найманець':24,'Ляльковод':25,'Дипломат':21}
def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label,callback_data='mafb:'+key) for label,key in row] for row in rows])
def mafia_message_db():
    db=sqlite3.connect(os.environ.get('MAFIA_STATE_DB','nebulla_mafia_state.sqlite3'))
    db.execute('CREATE TABLE IF NOT EXISTS mafia_messages (chat INTEGER, message_id INTEGER, PRIMARY KEY(chat,message_id))')
    return db

def is_mafia_message(chat,message_id):
    from contextlib import closing
    with closing(mafia_message_db()) as db:
        return db.execute('SELECT 1 FROM mafia_messages WHERE chat=? AND message_id=?',(chat,message_id)).fetchone() is not None

def mark_mafia_message(message):
    from contextlib import closing
    with closing(mafia_message_db()) as db, db:
        db.execute('INSERT OR IGNORE INTO mafia_messages VALUES (?,?)',(message.chat.id,message.message_id))
    return message

async def mafia_send(bot,*args,**kwargs):
    return mark_mafia_message(await bot.send_message(*args,**kwargs))

async def mafia_answer(message,*args,**kwargs):
    return mark_mafia_message(await message.answer(*args,**kwargs))

def invite_history(chat, selected=None):
    with sqlite3.connect(os.environ.get('MAFIA_STATE_DB','nebulla_mafia_state.sqlite3')) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS mafia_invite_history (id INTEGER PRIMARY KEY AUTOINCREMENT, chat INTEGER NOT NULL, uid INTEGER NOT NULL)')
        if selected is not None:
            conn.executemany('INSERT INTO mafia_invite_history(chat,uid) VALUES (?,?)',[(chat,uid) for uid in selected])
            conn.execute('DELETE FROM mafia_invite_history WHERE chat=? AND id NOT IN (SELECT id FROM mafia_invite_history WHERE chat=? ORDER BY id DESC LIMIT 20)',(chat,chat))
        return [r[0] for r in conn.execute('SELECT uid FROM mafia_invite_history WHERE chat=? ORDER BY id DESC LIMIT 20',(chat,))]

# Membership checks are shared by automatic and manual invitations. A failure is
# not evidence of missing administrator rights or permanent departure.
_invite_membership_retry={}
_invite_global_retry=0.0

def _invite_retry_schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS game_invite_retry (chat INTEGER PRIMARY KEY,until REAL NOT NULL,reason TEXT NOT NULL)")

def persist_invite_retry(chat,delay,reason):
    # Wall-clock deadlines survive a service restart. Chat 0 is the global
    # Telegram flood-wait, never a real group.
    try:
        with sqlite3.connect('state.db',timeout=1) as db:
            _invite_retry_schema(db)
            db.execute("INSERT INTO game_invite_retry VALUES (?,?,?) ON CONFLICT(chat) DO UPDATE SET until=MAX(game_invite_retry.until,excluded.until),reason=excluded.reason",
                       (chat,time.time()+delay,reason))
    except sqlite3.Error:
        # The in-memory deadline still protects this running process.
        logging.warning('Cannot persist game invitation retry chat=%s',chat)

def clear_invite_retry(chat):
    _invite_membership_retry.pop(chat,None)
    try:
        with sqlite3.connect('state.db',timeout=1) as db:
            _invite_retry_schema(db)
            db.execute("DELETE FROM game_invite_retry WHERE chat=?",(chat,))
    except sqlite3.Error:
        logging.warning('Cannot clear game invitation retry chat=%s',chat)

def invite_retry_remaining(chat):
    now=time.monotonic()
    remaining=max(0,_invite_global_retry-now,_invite_membership_retry.get(chat,0)-now)
    try:
        with sqlite3.connect('state.db',timeout=1) as db:
            _invite_retry_schema(db)
            row=db.execute("SELECT MAX(until) FROM game_invite_retry WHERE chat IN (0,?)",(chat,)).fetchone()
            if row and row[0] is not None:
                remaining=max(remaining,row[0]-time.time())
    except sqlite3.Error:
        pass
    return max(0,remaining)

async def invite_membership_changed(handler,event,data):
    # A real Telegram membership transition clears only this group's retry,
    # never the global flood-wait. Other handlers still receive the update.
    old=getattr(event,"old_chat_member",None); new=getattr(event,"new_chat_member",None)
    def present(member):
        return member is not None and member.status not in ('left','kicked') and (
            member.status!='restricted' or getattr(member,'is_member',False))
    if not present(old) and present(new) and getattr(event.chat,'type',None) in ('group','supergroup'):
        clear_invite_retry(event.chat.id)
    return await handler(event,data)

def invitation_chat_known_absent(db,chat):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_membership'").fetchone():
        return False
    row=db.execute("SELECT present FROM publication_membership WHERE chat=?",(chat,)).fetchone()
    return row is not None and row[0]==0

def invite_retry_delay(exc):
    if isinstance(exc,TelegramRetryAfter):
        return max(30,float(exc.retry_after)+1)
    if isinstance(exc,TelegramForbiddenError):
        return 6*3600
    if isinstance(exc,TelegramBadRequest) and any(x in str(exc).casefold() for x in
            ('chat not found','bot is not a member','bot was kicked','group chat was deactivated')):
        return 6*3600
    return 5*60

async def select_invite_members(bot,chat):
    global _invite_global_retry
    now=time.monotonic()
    if invite_retry_remaining(chat)>0:
        return []
    with sqlite3.connect('state.db') as roster:
        if invitation_chat_known_absent(roster,chat):
            return []
        candidates=roster.execute('SELECT user_id,name FROM group_roster WHERE chat=? AND present=1 ORDER BY last_seen DESC LIMIT 200',(chat,)).fetchall()
    if not candidates:
        return []
    # Reserve briefly before awaiting Telegram so concurrent invite checks do
    # not retry the same group simultaneously.
    _invite_membership_retry[chat]=now+30
    try:
        own=await bot.get_chat_member(chat,bot.id)
        if own.status in ('left','kicked') or (own.status=='restricted' and not getattr(own,'is_member',False)):
            _invite_membership_retry[chat]=time.monotonic()+6*3600
            persist_invite_retry(chat,6*3600,'not_member')
            logging.info('Game invitation skipped chat=%s: bot is not a member; retry in 6h',chat)
            return []
        admin=own.status in ('administrator','creator')
    except Exception as exc:
        delay=invite_retry_delay(exc)
        _invite_membership_retry[chat]=time.monotonic()+delay
        persist_invite_retry(chat,delay,type(exc).__name__)
        if isinstance(exc,TelegramRetryAfter):
            _invite_global_retry=time.monotonic()+delay
            persist_invite_retry(0,delay,"flood_wait")
        # Include the actual exception once, without a separate traceback for
        # an expected API failure. Genuine unexpected exceptions retain trace.
        if isinstance(exc,(TelegramBadRequest,TelegramForbiddenError,TelegramRetryAfter)):
            logging.warning('Game invitation membership check chat=%s retry=%ss: %s: %s',chat,int(delay),type(exc).__name__,' '.join(str(exc).split())[:400])
        else:
            logging.warning('Game invitation membership check chat=%s retry=%ss: %s',chat,int(delay),type(exc).__name__,exc_info=True)
        return []
    else:
        clear_invite_retry(chat)
    recent=invite_history(chat)
    rank={uid:recent.index(uid) for uid in set(recent)}
    if admin:
        random.shuffle(candidates)
    else:
        # Select three from activity ranks 12–15; use the last four in smaller groups.
        candidates=candidates[11:15] if len(candidates)>=15 else candidates[max(0,len(candidates)-4):]
        random.shuffle(candidates)
    candidates.sort(key=lambda row: (row[0] in rank,-rank.get(row[0],0)))
    selected=[]
    errors={}
    rejected=0
    for uid,name in candidates:
        if not admin:
            if uid==bot.id or not name: continue
            selected.append((uid,name,''))
            if len(selected)==3: break
            continue
        try:
            member=await bot.get_chat_member(chat,uid)
            if member.user.is_bot or member.status in ('left','kicked') or (member.status=='restricted' and not member.is_member):
                rejected+=1
                continue
            selected.append((uid,member.user.full_name or name,''))
        except TelegramRetryAfter as exc:
            delay=invite_retry_delay(exc)
            _invite_global_retry=time.monotonic()+delay
            _invite_membership_retry[chat]=_invite_global_retry
            persist_invite_retry(chat,delay,"member_flood_wait")
            persist_invite_retry(0,delay,"flood_wait")
            logging.warning('Game invitation member lookup rate limited chat=%s retry=%ss',chat,int(delay))
            return []
        except (TelegramBadRequest,TelegramForbiddenError) as exc:
            # The bot may lose access between its own membership check and a
            # candidate lookup. Stop the entire batch, not 200 failing calls.
            if invite_retry_delay(exc)>=6*3600:
                delay=invite_retry_delay(exc)
                _invite_membership_retry[chat]=time.monotonic()+delay
                persist_invite_retry(chat,delay,type(exc).__name__)
                logging.warning('Game invitation candidate lookup unavailable chat=%s retry=%ss type=%s',chat,int(delay),type(exc).__name__)
                return []
            key=f'{type(exc).__name__}: {exc}'
            errors[key]=errors.get(key,0)+1
            continue
        except Exception as exc:
            key=f'{type(exc).__name__}: {exc}'
            errors[key]=errors.get(key,0)+1
            continue
        if len(selected)==3: break
    if not selected:
        _invite_membership_retry[chat]=time.monotonic()+5*60
        persist_invite_retry(chat,5*60,'no_eligible_members')
        logging.warning('Mafia selection chat=%s candidates=%s rejected=%s API errors=%s',chat,len(candidates),rejected,errors)
    logging.info('Mafia selection chat=%s mode=%s selected=%s',chat,'api' if admin else 'roster',len(selected))
    return selected

GAME_INVITE_PHRASES = [
    "🚨 Увага! У чаті зафіксовано критичний рівень нудьги.\n\nЛікування: {games}.\n\n💊 Рецепт: /game",
    "😂 Пропоную замінити безкінечне гортання чату на щось веселіше.\n\n{lines}\n\nХто зі мною? /game",
    "🍿 Попкорн готовий. Не вистачає лише гравців!\n\n{games} — обирайте, що до душі.\n/game",
    "🦥 Хто сьогодні встановив рекорд з нічогонероблення? Час його побити в одній з ігор: {games}.\n\n/game",
    "🤭 Сьогодні дозволяю вам відкласти всі справи заради гри. Але тільки ненадовго!\n\n{lines}\n\n/game",
    "😅 У чаті стільки талантів, а ігри самі себе не зіграють.\n\n{games}.\n🎮 /game",
    "🛋 Диван почекає, а весела компанія вже тут. Зіграємо?\n\n{lines}\n\n/game",
    "😏 Ну що, герої клавіатури, покажете свої здібності?\n\n{lines}\n\nЧекаю вас у /game.",
    "👀 Хтось тут дуже впевнено роздає поради. Перевіримо, як ви граєте?\n\n{games} — /game.",
    "😎 Багато говорити легко. А от перемогти — інша справа.\n\nОбирайте: {games}.\n\n/game",
    "🤨 Є тут люди, які вміють програвати без слів «мені просто не пощастило»?\n\n{lines}\n/game",
    "😏 Ставлю на те, що після першої партії хтось попросить реванш.\n\n{games}.\n\n/game",
    "👑 Ну що, хто сьогодні претендує на звання легенди чату?\n\n{lines}\n\nПочинаємо через /game.",
    "🙃 Ви точно не боїтеся програти своїм друзям? Тоді обирайте: {games}.\n\n/game",
    "🥺 Я тут цілий день розшифровую голосові та відповідаю на питання… Може, хоча б пограємо разом?\n\n{games} — /game.",
    "💜 Мені теж хочеться трохи відпочити від серйозних розмов. Складете компанію?\n\n{lines}\n\n/game",
    "🤖 Я принесла ігри, а ви принесіть гарний настрій.\n\n{games}.\n\nЗустрінемося в /game.",
    "🎮 Я вже готова грати! Хто ще приєднається?\n\n{lines}\n/game",
    "🥹 Не залишайте мене саму з цілою колекцією ігор.\n\nОбирайте: {games}.\n\n/game",
    "💬 Сьогодні хочу почути не тільки ваші голосові, а й радість від перемоги.\n\n{lines}\n\n/game",
    "💜 З вами навіть найпростіша гра може перетворитися на цілу історію. Спробуємо?\n\n{games} — /game.",
    "🏆 Хто тут найхитріший, найрозумніший і найсміливіший?\n\nПеревіримо в іграх Nebulla: {games}.\n\n/game",
    "⚡ Пропоную дружнє змагання. Без виправдань, тільки гра!\n\n{lines}\n\n/game",
    "🎯 Зберіть команду, оберіть гру та покажіть, на що здатні.\n\n{games}.\n/game",
    "🔥 Хто готовий кинути виклик друзям? Обирайте гру, а переможця визначимо разом.\n\n{lines}\n/game",
    "🥇 Перемога сама в руки не прийде. Час показати майстерність!\n\n{games} — /game.",
    "💪 Потрібні сміливці для дружнього змагання. Є охочі?\n\n{lines}\n\n/game",
    "🎮 Один раунд. Одна компанія. Багато приводів для реваншу.\n\n{games} — /game.",
    "🗿 Знову сидите в чаті й займаєтесь невідомо чим?\n\nХоча б зіграйте: {games}.\n\n/game",
    "🙄 Так, меми чудові. Але може вже й пограємо?\n\n{lines}\n\n/game",
    "☕ Чат активно обговорює все на світі, крім того, у що сьогодні зіграти.\n\nВаріанти: {games}.\n/game",
    "😌 Можна ще годину вирішувати, чим зайнятися. А можна просто написати /game.\n\n{lines}",
    "🤷 Ну так, ігри самі не запустяться. Дивно, правда?\n\n{games}.\n\n/game",
    "🫠 Якщо знову хтось скаже «мені нудно», покажіть йому це повідомлення.\n\n{lines}\n/game",
    "😑 Навіть я, бот, придумала, чим зайнятися сьогодні. Ваша черга обирати.\n\n{games} — /game.",
    "💜 Народ, може, сьогодні пограємо?\n\n{games} — обирайте, що вам до душі.\n\n/game",
    "🎲 Хто має вільні кілька хвилин? Збираймося на гру!\n\n{lines}\n\n/game",
    "🌸 Гарна компанія вже є, залишилося обрати гру.\n\n{games}.\n/game",
    "😊 Давайте зробимо цей день трохи веселішим!\n\n{lines}\n\n/game",
    "🍀 Запрошую всіх охочих провести час разом. Обирайте будь-яку гру: {games}.\n\n/game",
    "🎉 Є пропозиція: зіграти разом і трохи відволіктися від буденності.\n\n{lines}\n/game",
    "🫶 Неважливо, новачок ти чи досвідчений гравець. Приєднуйся!\n\n{games} — /game.",
    "😈 Час перевірити вашу дружбу на міцність. Ну що, ризикнете?\n\n{lines}\n\n/game",
    "😏 Хто першим попросить реванш? Робіть ставки подумки й обирайте гру.\n\n{games}.\n/game",
    "🔥 Сьогодні дружба дружбою, а перемога перемогою.\n\n{lines}\n\n/game",
    "👊 Досить розминатися в чаті. Переходимо до справжнього змагання!\n\n{games} — /game.",
    "😈 Обережно: після гри може з'явитися новий привід підколювати друзів.\n\n{lines}\n/game",
    "😜 Збирайте компанію. Відмазки на кшталт «я не вмію» сьогодні не приймаються — навчимося разом.\n\n{games}.\n/game",
    "💥 Готові до веселого хаосу? Тоді обирайте, з чого почати.\n\n{lines}\n\n/game",
    "😂 Пропоную партію, після якої в чаті ще довго згадуватимуть найсмішніші моменти.\n\n{games} — /game.",
]

def game_invite_body(chat, selected, index=None):
    """Render the same invitation for scheduled and manual delivery."""
    from nebulla_chat_flags import allowed
    games=['❓ Хто я?', '🎲 Правда чи дія', '🔤 Слова']
    if allowed(chat,'mafia'): games.insert(0,'🎭 Мафія')
    plain_games=[name.split(' ',1)[1] for name in games]
    phrase=random.choice(GAME_INVITE_PHRASES) if index is None else GAME_INVITE_PHRASES[index]
    invitation=phrase.format(games=', '.join(plain_games),lines='\n'.join(games))
    names=player_quote([player_link(name,uid) for uid,name,_ in selected],html=True)
    return escape(invitation)+'\n\n'+names


def install(dp,owner):
    db_path=os.environ.get('MAFIA_STATE_DB','nebulla_mafia_state.sqlite3')
    def pack(v):
        if isinstance(v,Counter): return {'counter': [[pack(k),pack(x)] for k,x in v.items()]}
        if isinstance(v,dict): return {'dict': [[pack(k),pack(x)] for k,x in v.items()]}
        if isinstance(v,set): return {'set':[pack(x) for x in v]}
        if isinstance(v,tuple): return {'tuple':[pack(x) for x in v]}
        if isinstance(v,list): return [pack(x) for x in v]
        return v
    def unpack(v):
        if isinstance(v,list): return [unpack(x) for x in v]
        if isinstance(v,dict):
            if 'counter' in v: return Counter({unpack(k):unpack(x) for k,x in v['counter']})
            if 'dict' in v: return {unpack(k):unpack(x) for k,x in v['dict']}
            if 'set' in v: return set(map(unpack,v['set']))
            if 'tuple' in v: return tuple(map(unpack,v['tuple']))
        return v
    # Shared game controller for public and owner-configured matches.
    multi=Router(name='mafia_multiplayer')
    rooms={}
    def multi_db():
        db=sqlite3.connect(db_path)
        db.execute('CREATE TABLE IF NOT EXISTS mafia_rooms (chat INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
        return db
    defaults={'registration':120,'night':60,'day':30,'vote':20,'trial':20,'lastword':True,'afk':3,'rating':True,'reveal':True}
    setting_choices={'registration':[60,120,180,240,300],'night':[15,30,45,60,90],'day':[15,30,45,60,90],'vote':[15,20,30,45,60],'trial':[15,20,30,45,60],'lastword':[True,False],'afk':[0,2,3,4,5],'rating':[True,False],'reveal':[True,False]}
    setting_labels={'registration':'⏳ Реєстрація','night':'🌙 Ніч','day':'☀️ Обговорення','vote':'🗳 Голосування','trial':'⚖️ Суд Лінча','lastword':'🕯 Останнє слово','afk':'🚪 Виключення за AFK','rating':'🏆 Рейтинг','reveal':'🎭 Розкриття ролі після смерті'}
    def group_settings(group):
        with multi_db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS mafia_settings (chat INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
            row=db.execute('SELECT payload FROM mafia_settings WHERE chat=?',(group,)).fetchone()
        saved=json.loads(row[0]) if row else {}
        return {k:saved[k] if k in saved and saved[k] in setting_choices[k] else v for k,v in defaults.items()}
    def write_settings(group,cfg):
        with multi_db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS mafia_settings (chat INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
            db.execute('INSERT OR REPLACE INTO mafia_settings VALUES (?,?)',(group,json.dumps(cfg)))
    def setting_value(k,v):
        if k in ('lastword','rating','reveal'): return 'Увімкнено' if v else 'Вимкнено'
        if k=='afk': return str(v)+' проп.' if v else 'Вимкнено'
        return str(v)+' с'
    def settings_keys(group,key=None):
        cfg=group_settings(group)
        if key:
            rows=[[InlineKeyboardButton(text=('✓ ' if cfg[key]==v else '')+setting_value(key,v),callback_data=f'mafcfg:set:{key}:{n}')] for n,v in enumerate(setting_choices[key])]
            rows.append([InlineKeyboardButton(text='⬅️ Назад',callback_data='mafcfg:back')])
        else:
            rows=[[InlineKeyboardButton(text=setting_labels[k]+' — '+setting_value(k,v),callback_data='mafcfg:open:'+k)] for k,v in cfg.items()]
            rows.append([InlineKeyboardButton(text='↩️ Скинути налаштування',callback_data='mafcfg:reset')])
        return InlineKeyboardMarkup(inline_keyboard=rows)
    async def settings_admin(bot,group,uid):
        from nebulla_admin_levels import group_permission
        try: return await group_permission(bot,group,uid,minimum=5)
        except Exception: return False
    report_times={}
    @multi.message(Command('mafiabug'))
    async def mafia_bug_report(m):
        if not m.from_user: return
        parts=(m.text or '').split(maxsplit=1)
        if len(parts)<2 or not parts[1].strip():
            await mafia_answer(m,'Опиши помилку: /mafiabug текст помилки',parse_mode=None); return
        uid=m.from_user.id
        now=time.monotonic()
        if now-report_times.get(uid,-1000)<60:
            await mafia_answer(m,'Наступний звіт можна надіслати через хвилину.'); return
        report_times[uid]=now
        room=rooms.get(m.chat.id)
        game=room.get('game') if room else None
        context=f'Раунд: {game.round}; фаза: {game.phase}' if game else 'Активна партія не визначена'
        body=f'🐛 Звіт про помилку Nebulla Mafia\nАвтор: {m.from_user.full_name} (@{m.from_user.username or "—"})\nID: {uid}\nЧат: {m.chat.title or "ЛС"} ({m.chat.id})\n{context}\n\n{parts[1].strip()[:3000]}'
        try:
            await mafia_send(m.bot,owner,body,parse_mode=None)
        except Exception:
            report_times.pop(uid,None)
            await mafia_answer(m,'Не вдалося доставити звіт. Спробуй пізніше.'); return
        await mafia_answer(m,'✅ Звіт надіслано власнику. Дякуємо за допомогу!')
    @multi.message(Command('mafiasettings'), F.chat.type.in_({'group','supergroup'}))
    async def mafia_settings(m, actor=None, back=None, query=None):
        actor = actor or m.from_user
        if not actor or not await settings_admin(m.bot,m.chat.id,actor.id):
            if query:
                return await query.answer('Налаштування доступні адміністраторам.',show_alert=True)
            return await mafia_answer(m,'Налаштування доступні адміністраторам.')
        text='⚙️ Налаштування Nebulla Mafia\nЗміни діють з наступної партії.'
        markup=settings_with_back(settings_keys(m.chat.id),back)
        if query:
            await query.answer()
            return await m.edit_text(text,reply_markup=markup)
        return await mafia_answer(m,text,reply_markup=markup)

    @multi.callback_query(F.data.startswith('mafcfg:'))
    async def mafia_settings_callback(c):
        group=c.message.chat.id
        if not await settings_admin(c.bot,group,c.from_user.id):
            await c.answer('Лише для адміністраторів.',show_alert=True); return
        parts=c.data.split(':'); action=parts[1]
        key=parts[2] if len(parts)>2 else None
        back=settings_back_key(c.message)
        if action=='open' and key in defaults:
            markup=settings_with_back(settings_keys(group,key),back,nested=True)
            await c.message.edit_text(setting_labels[key],reply_markup=markup)
        elif action=='set' and key in defaults and len(parts)==4 and parts[3].isdigit() and int(parts[3])<len(setting_choices[key]):
            cfg=group_settings(group); cfg[key]=setting_choices[key][int(parts[3])]
            write_settings(group,cfg)
            await c.message.edit_text('⚙️ Налаштування Nebulla Mafia\nЗміни діють з наступної партії.',
                                      reply_markup=settings_with_back(settings_keys(group),back))
        elif action in ('reset','back'):
            if action=='reset': write_settings(group,defaults.copy())
            await c.message.edit_text('⚙️ Налаштування Nebulla Mafia\nЗміни діють з наступної партії.',
                                      reply_markup=settings_with_back(settings_keys(group),back))
        await c.answer()
    def stats_db():
        db=sqlite3.connect(db_path)
        db.execute('CREATE TABLE IF NOT EXISTS mafia_stats (uid INTEGER PRIMARY KEY, name TEXT, wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0, draws INTEGER DEFAULT 0, rating INTEGER DEFAULT 1000, streak INTEGER DEFAULT 0, best INTEGER DEFAULT 0)')
        db.execute('CREATE TABLE IF NOT EXISTS mafia_role_stats (uid INTEGER, role TEXT, games INTEGER DEFAULT 0, PRIMARY KEY(uid,role))')
        db.execute('CREATE TABLE IF NOT EXISTS mafia_finished (token TEXT PRIMARY KEY)')
        return db
    def record_match(room):
        if room.get('test'): return
        rated=room.get('settings',defaults)['rating']
        game=room['game']
        with stats_db() as db:
            if not db.execute('INSERT OR IGNORE INTO mafia_finished VALUES (?)',(room['token'],)).rowcount: return
            for i,uid in room['ids'].items():
                win=i not in room.get('withdrawn',()) and (i in game.personal_winners or (game.winner=='Мафія' and game.faction(i)=='dark') or (game.winner=='Мирні' and game.faction(i)=='light'))
                draw=game.winner=='Нічия' and not win
                loss=not win and not draw
                db.execute('INSERT OR IGNORE INTO mafia_stats(uid,name) VALUES (?,?)',(uid,game.names[i]))
                db.execute('UPDATE mafia_stats SET name=?,wins=wins+?,losses=losses+?,draws=draws+?,rating=MAX(0,rating+?),streak=CASE WHEN ? THEN streak+1 WHEN ? THEN 0 ELSE streak END,best=MAX(best,CASE WHEN ? THEN streak+1 ELSE streak END) WHERE uid=?',(game.names[i],int(win),int(loss),int(draw),(25 if win else -15 if loss else 0) if rated else 0,int(win),int(loss),int(win),uid))
                db.execute('INSERT INTO mafia_role_stats VALUES (?,?,1) ON CONFLICT(uid,role) DO UPDATE SET games=games+1',(uid,game.roles[i]))
    @multi.message(Command('mafiaprofile'))
    async def multi_profile(m):
        uid=m.from_user.id
        with stats_db() as db:
            row=db.execute('SELECT wins,losses,draws,rating,streak,best FROM mafia_stats WHERE uid=?',(uid,)).fetchone()
            role=db.execute('SELECT role FROM mafia_role_stats WHERE uid=? ORDER BY games DESC,role LIMIT 1',(uid,)).fetchone()
        w,l,d,r,st,b=row or (0,0,0,1000,0,0)
        achievements=[label for condition,label in [(w>=1,'Перша перемога'),(w>=10,'Ветеран'),(b>=3,'Серія з трьох перемог'),(r>=1200,'Майстер мафії')] if condition]
        await mafia_answer(m,f'🎭 Профіль Mafia\nРейтинг: {r}\nПеремоги: {w}\nПоразки: {l}\nНічиї: {d}\nСерія: {st} (рекорд {b})\nНайчастіша роль: '+(role[0] if role else '—')+'\n🏅 Досягнення: '+(', '.join(achievements) or 'поки немає'))
    async def multi_top(m):
        with stats_db() as db:
            rows=db.execute('SELECT uid,name,rating,wins FROM mafia_stats ORDER BY rating DESC,wins DESC,uid LIMIT 10').fetchall()
        ranking=player_quote([f'{i}. {player_link(name,uid)} — {rating} ({wins} перемог)' for i,(uid,name,rating,wins) in enumerate(rows,1)],html=True) if rows else 'Поки немає завершених партій.'
        await mafia_answer(m,'🏆 Рейтинг Nebulla Mafia\n'+ranking,parse_mode='HTML')
    def save_room(group,room):
        data={k:v for k,v in room.items() if k not in ('task','game','phase_token','options','join_markup','vote_messages')}
        data['game']=vars(room['game']) if room['game'] is not None else None
        with multi_db() as db:
            db.execute('INSERT OR REPLACE INTO mafia_rooms VALUES (?,?)',(group,json.dumps(pack(data))))
    def delete_room(group):
        with multi_db() as db: db.execute('DELETE FROM mafia_rooms WHERE chat=?',(group,))
    async def restore_multi(bot, **kwargs):
        with multi_db() as db: rows=db.execute('SELECT chat,payload FROM mafia_rooms').fetchall()
        for group,payload in rows:
            room=unpack(json.loads(payload))
            if not claim_game(group,room,lambda message, current=room: leave_game(message,current)): continue
            if room['game'] is None:
                room['starting']=False
                me=await bot.get_me()
                room['join_markup']=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Приєднатися',url=f"https://t.me/{me.username}?start=mafia_{room['token']}")],[InlineKeyboardButton(text='📖 Документація',url='https://nebulla-mafia.duckdns.org/games/mafia.html')]])
                room['deadline']=time.monotonic()+max(15,room.get('deadline_wall',time.time()+120)-time.time())
                rooms[group]=room
                await refresh_lobby(bot,group,room)
                await register_lobby(bot,group,room)
                continue
            game=Game.__new__(Game)
            vars(game).update(room['game'])
            room['game']=game
            rooms[group]=room
            await cleanup_lobby(bot,group,room)
            room['task']=asyncio.create_task(multi_run(bot,group,room,restored=True))
    multi.startup.register(restore_multi)
    def invite_db():
        db=sqlite3.connect(db_path)
        db.execute('CREATE TABLE IF NOT EXISTS mafia_invite_users (chat INTEGER, uid INTEGER, name TEXT, link TEXT, seen REAL, PRIMARY KEY(chat,uid))')
        db.execute("CREATE TABLE IF NOT EXISTS mafia_invite_state (chat INTEGER PRIMARY KEY, day TEXT, minute INTEGER, sent INTEGER DEFAULT 0, previous TEXT DEFAULT '[]', used TEXT DEFAULT '[]')")
        return db
    async def invite_observe(event):
        if event.chat.type not in ('group','supergroup') or not event.from_user or event.from_user.is_bot or event.sender_chat:
            return
        chat=event.chat
        link=(f'https://t.me/{chat.username}/{event.message_id}' if chat.username else f'https://t.me/c/{str(chat.id)[4:]}/{event.message_id}' if str(chat.id).startswith('-100') else '')
        if not link: return
        with invite_db() as db:
            db.execute('INSERT OR REPLACE INTO mafia_invite_users VALUES (?,?,?,?,?)',(chat.id,event.from_user.id,event.from_user.full_name[:60],link,time.time()))
    def invites_enabled():
        with invite_db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS mafia_invite_config (id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL)')
            row=db.execute('SELECT enabled FROM mafia_invite_config WHERE id=1').fetchone()
            return bool(row[0]) if row else True
    def invite_menu():
        enabled=invites_enabled()
        return ('🎮 Щоденні запрошення в ігри: '+('увімкнено' if enabled else 'вимкнено'), InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Вимкнути' if enabled else 'Увімкнути',callback_data='mafinvite:off' if enabled else 'mafinvite:on')]]))
    @multi.message(Command('mafiainvites','gameinvites'), F.chat.type=='private')
    async def invite_settings(m):
        if not m.from_user or m.from_user.id!=owner: return
        body,markup=invite_menu()
        await m.answer(body,reply_markup=markup)
    @multi.callback_query(F.data.in_({'mafinvite:on','mafinvite:off'}))
    async def invite_settings_callback(c):
        if c.from_user.id!=owner:
            await c.answer('Лише для власника.',show_alert=True); return
        invites_enabled()
        with invite_db() as db:
            db.execute('INSERT OR REPLACE INTO mafia_invite_config VALUES (1,?)',(int(c.data=='mafinvite:on'),))
        body,markup=invite_menu()
        await c.answer()
        await c.message.edit_text(body,reply_markup=markup)
    async def invite_tick(bot):
        if not invites_enabled(): return
        from nebulla_chat_flags import allowed
        from nebulla_engagement import may_invite
        now=datetime.now(ZoneInfo('Europe/Kyiv'))
        day=now.date().isoformat()
        minute=now.hour*60+now.minute
        with invite_db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS game_invite_template_versions (version INTEGER PRIMARY KEY)')
            if db.execute('INSERT OR IGNORE INTO game_invite_template_versions VALUES (2)').rowcount:
                db.execute("UPDATE mafia_invite_state SET used='[]'")
            db.execute('DELETE FROM mafia_invite_users WHERE seen<?',(time.time()-7*86400,))
        with sqlite3.connect('state.db') as roster:
            chats=[(chat,) for (chat,) in roster.execute('SELECT DISTINCT chat FROM group_roster WHERE present=1 AND chat<0') if not invitation_chat_known_absent(roster,chat)]
        for (group,) in chats:
            if invite_retry_remaining(0)>0: break
            if invite_retry_remaining(group)>0: continue
            if not allowed(group,'game_invites') or not allowed(group,'games') or game_active(group) or not may_invite(group): continue
            with invite_db() as db:
                db.execute('INSERT OR IGNORE INTO mafia_invite_state(chat,day,minute) VALUES (?,?,?)',(group,day,random.randrange(900,1260)))
                db.execute('UPDATE mafia_invite_state SET day=?,minute=?,sent=0 WHERE chat=? AND day<>?',(day,random.randrange(900,1260),group,day))
                _,_,due,sent,previous,used=db.execute('SELECT * FROM mafia_invite_state WHERE chat=?',(group,)).fetchone()
            with invite_db() as db:
                db.execute("CREATE TABLE IF NOT EXISTS mafia_invite_daily_guard (chat INTEGER PRIMARY KEY, last_sent REAL NOT NULL)")
                last=db.execute("SELECT last_sent FROM mafia_invite_daily_guard WHERE chat=?",(group,)).fetchone()
            if sent or (last and time.time()-last[0]<86400) or not due<=minute<1260 or group in rooms or game_active(group): continue
            selected=await select_invite_members(bot,group)
            if not selected or group in rooms or game_active(group) or not invites_enabled() or not allowed(group,'game_invites') or not allowed(group,'games') or not may_invite(group): continue
            used=json.loads(used)
            choices=[i for i in range(len(GAME_INVITE_PHRASES)) if i not in used]
            if not choices: used=[]; choices=list(range(len(GAME_INVITE_PHRASES)))
            idx=random.choice(choices)
            with invite_db() as db:
                claimed=db.execute('UPDATE mafia_invite_state SET sent=1,previous=?,used=? WHERE chat=? AND day=? AND sent=0',(json.dumps([u for u,_,_ in selected]),json.dumps(used+[idx]),group,day)).rowcount
            if claimed:
                with invite_db() as db:
                    guard=db.execute("INSERT INTO mafia_invite_daily_guard(chat,last_sent) VALUES (?,?) ON CONFLICT(chat) DO UPDATE SET last_sent=excluded.last_sent WHERE mafia_invite_daily_guard.last_sent<=excluded.last_sent-86400",(group,time.time())).rowcount
                if not guard: continue
                body=game_invite_body(group,selected,idx)
                try:
                    msg=await bot.send_message(group,body,parse_mode='HTML',disable_web_page_preview=True)
                    invite_history(group,[uid for uid,_,_ in selected])
                except Exception:
                    logging.exception('Daily games invite failed for %s',group)
                    continue
                try:
                    chat=msg.chat
                    url=(f'https://t.me/{chat.username}/{msg.message_id}' if chat.username else f'https://t.me/c/{str(group)[4:]}/{msg.message_id}' if str(group).startswith('-100') else None)
                    stamp=datetime.now(ZoneInfo('Europe/Kyiv')).strftime('%H:%M')
                    report=f'📨 <b>Надіслано запрошення в ігри Nebulla</b>\n\n👥 Група: {escape(chat.title or str(group))}\n🆔 ID: {group}\n🕒 Час: {stamp} (Київ)\n\n📝 Текст повідомлення:\n\n{body}'
                    markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='🔗 Перейти до повідомлення',url=url)]]) if url else None
                    await bot.send_message(owner,report,parse_mode='HTML',reply_markup=markup,disable_web_page_preview=True)
                except Exception:
                    logging.exception('Games invite owner report failed for %s',group)
    invite_task=None
    async def invite_loop(bot):
        while True:
            try: await invite_tick(bot)
            except Exception: logging.exception('Games invite scheduler')
            await asyncio.sleep(30)
    async def start_invites(bot, **kwargs):
        nonlocal invite_task
        invite_task=asyncio.create_task(invite_loop(bot))
    async def stop_invites(**kwargs):
        if invite_task:
            invite_task.cancel()
            await asyncio.gather(invite_task,return_exceptions=True)
    multi.startup.register(start_invites)
    multi.shutdown.register(stop_invites)
    def mk(rows):
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t,callback_data=k)] for t,k in rows])
    def lobby_text(room):
        return '🎭 Починається реєстрація на гру в Мафію!\n\nГравці ('+str(len(room['users'])) +'):\n'+player_quote([f'{i}. '+player_link(name,uid) for i,(uid,name) in enumerate(room['users'].items(),1)],html=True)
    async def refresh_lobby(bot,group,room,closed=None):
        try:
            await bot.edit_message_text(chat_id=group,message_id=room['message_id'],text=lobby_text(room)+(('\n'+escape(closed)) if closed else ''),parse_mode='HTML',reply_markup=None if closed else room['join_markup'])
        except Exception: pass
    async def cleanup_lobby(bot,group,room):
        mid=room.get('message_id')
        closed=await close_registration(bot,group,mid)
        if not closed and mid is not None:
            try: await bot.unpin_chat_message(group,message_id=mid)
            except Exception: pass
            for message_id in dict.fromkeys([mid,*room.get('registration_messages',[])]):
                try: await bot.delete_message(group,message_id)
                except Exception: logging.warning('Cannot delete Mafia registration message %s/%s',group,message_id)
        room.pop('message_id',None)
        room.pop('registration_messages',None)
    async def start_lobby(bot,group,room):
        if rooms.get(group) is not room or room.get('starting'): return
        room['starting']=True
        if len(room['users'])<4:
            await cleanup_lobby(bot,group,room)
            rooms.pop(group,None)
            release_game(group,room)
            delete_room(group)
            await mafia_send(bot,group,'Недостатньо гравців (мінімум 4). Гру скасовано.')
            return
        game=Game(len(room['users']),ratio=3)
        cfg=room.setdefault('settings',group_settings(group))
        game.multiplayer=True
        room['game']=game
        room['ids']=dict(enumerate(room['users'],1))
        game.names={i:room['users'][u] for i,u in room['ids'].items()}
        room.pop('join_markup',None)
        save_room(group,room)
        await cleanup_lobby(bot,group,room)
        save_room(group,room)
        room['task']=asyncio.create_task(multi_run(bot,group,room))
    async def register_lobby(bot,group,room):
        def save_deadline(deadline):
            room['deadline']=deadline
            room['deadline_wall']=time.time()+max(0,deadline-time.monotonic())
            save_room(group,room)

        thread=room.get('registration_thread')
        await open_registration(bot,group,thread,room['message_id'],room['deadline'],
                                lambda: start_lobby(bot,group,room),
                                notify=lambda text: mafia_send(bot,group,text,message_thread_id=thread),
                                save_deadline=save_deadline,
                                message_ids=room.setdefault('registration_messages',[]),
                                save_messages=lambda: save_room(group,room))
    @multi.message(Command('mafiagame'), F.chat.type.in_({'group','supergroup'}))
    async def multi_open(m, actor=None):
        actor=actor or m.from_user
        from nebulla_chat_flags import allowed
        if not allowed(m.chat.id,'games') or not allowed(m.chat.id,'mafia'): return await m.answer('Мафію вимкнено в цій групі.')
        if m.chat.id in rooms:
            await mafia_answer(m,'Партія або набір уже відкриті.'); return
        token=secrets.token_hex(5)
        me=await m.bot.get_me()
        if m.chat.id in rooms: return
        markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Приєднатися',url=f'https://t.me/{me.username}?start=mafia_{token}')],[InlineKeyboardButton(text='📖 Документація',url='https://nebulla-mafia.duckdns.org/games/mafia.html')]])
        cfg=group_settings(m.chat.id)
        room={'settings':cfg,'token':token,'host':actor.id,'users':{},'game':None,'title':m.chat.title or str(m.chat.id),'deadline':time.monotonic()+cfg['registration'],'deadline_wall':time.time()+cfg['registration'],'join_markup':markup}
        if not claim_game(m.chat.id,room,lambda message: leave_game(message,room)):
            return await mafia_answer(m,BUSY_MESSAGE)
        rooms[m.chat.id]=room
        try:
            msg=await mafia_answer(m,lobby_text(room),reply_markup=markup,parse_mode='HTML')
            room['message_id']=msg.message_id
            room['registration_thread']=msg.message_thread_id if msg.is_topic_message else None
            save_room(m.chat.id,room)
        except Exception:
            rooms.pop(m.chat.id,None)
            release_game(m.chat.id,room)
            raise
        await register_lobby(m.bot,m.chat.id,room)
    test_settings={}
    def test_menu(group):
        cfg=test_settings.setdefault(group,{'count':8,'role':None})
        return mk([('🎭 Роль: '+(cfg['role'] or 'Випадкова'),'maft:role'),('👥 Гравців: '+str(cfg['count']),'maft:count'),('🎮 Почати гру','maft:play'),('🤖 Тільки боти','maft:bots'),('⬅️ Назад','maft:back')])
    @multi.message(Command('mafiatest','mafia'), F.from_user.id==owner)
    async def owner_test(m):
        await mafia_answer(m,'Меню Мафії — налаштування тесту',reply_markup=test_menu(m.chat.id))
    @multi.callback_query(F.data.startswith('maft:'), F.from_user.id==owner)
    async def owner_test_callback(c):
        group=c.message.chat.id
        cfg=test_settings.setdefault(group,{'count':8,'role':None})
        action=c.data.split(':',1)[1]
        if action=='role':
            roles=[None]+list(ROLE_DESCRIPTIONS)
            rows=[]
            for first in range(0,len(roles),2):
                rows.append([InlineKeyboardButton(text=('✓ ' if roles[n]==cfg['role'] else '')+(roles[n] or '🎲 Випадкова'),callback_data=f'maft:r{n}') for n in range(first,min(first+2,len(roles)))])
            rows.append([InlineKeyboardButton(text='⬅️ Назад',callback_data='maft:settings')])
            await c.answer()
            await c.message.edit_text('🎭 Обери свою роль\n\nПоточна роль: '+(cfg['role'] or 'Випадкова'),reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
            return
        elif action.startswith('r') and action[1:].isdigit():
            roles=[None]+list(ROLE_DESCRIPTIONS)
            index=int(action[1:])
            if not 0<=index<len(roles):
                await c.answer('Недоступна роль.'); return
            cfg['role']=roles[index]
            await c.answer()
            await c.message.edit_text('Меню Мафії — налаштування тесту',reply_markup=test_menu(group))
            return
        elif action=='count':
            rows=[]
            for first in range(4,36,4):
                rows.append([InlineKeyboardButton(text=('✓ ' if n==cfg['count'] else '')+str(n),callback_data=f'maft:n{n}') for n in range(first,min(first+4,36))])
            rows.append([InlineKeyboardButton(text='⬅️ Назад',callback_data='maft:settings')])
            await c.answer()
            await c.message.edit_text('👥 Обери кількість гравців\n\nВід 4 до 35 учасників. Поточна кількість: '+str(cfg['count']),reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
            return
        elif action=='settings' or (action.startswith('n') and action[1:].isdigit()):
            if action!='settings':
                count=int(action[1:])
                if not 4<=count<=35:
                    await c.answer('Недоступна кількість.'); return
                cfg['count']=count
            await c.answer()
            await c.message.edit_text('Меню Мафії — налаштування тесту',reply_markup=test_menu(group))
            return
        elif action=='back':
            await c.answer()
            await c.message.edit_text('Меню закрито.')
            return
        elif action in ('play','bots'):
            if group in rooms:
                await c.answer('Партія або набір уже відкриті.',show_alert=True); return
            await c.answer()
            if not await launch_test(c.bot,group,c.from_user,cfg['count'],cfg['role'],action=='bots'):
                await mafia_send(c.bot,group,BUSY_MESSAGE)
            return
        await c.answer()
        await c.message.edit_reply_markup(reply_markup=test_menu(group))
    async def launch_test(bot,group,user,count,role,bots_only):
        if group in rooms: return
        game=Game(count,selected_role=None if bots_only else role,ratio=3)
        ids={i:-i for i in game.roles}
        if bots_only:
            game.names[1]='Михайло'
        else:
            ids[1]=owner
            game.names[1]=user.full_name
        room={'settings':group_settings(group),'token':secrets.token_hex(5),'host':owner,'users':{uid:game.names[i] for i,uid in ids.items()},'game':game,'ids':ids,'test':True,'starting':True}
        if not claim_game(group,room,lambda message, current=room: leave_game(message,current)): return False
        rooms[group]=room
        try:
            save_room(group,room)
        except Exception:
            rooms.pop(group,None)
            release_game(group,room)
            raise
        room['task']=asyncio.create_task(multi_run(bot,group,room))
        return True
    @multi.message(Command('start'), F.chat.type=='private', F.text.regexp(r'^/start(?:@\\w+)? mafia_[0-9a-f]{10}$'))
    async def lobby_join(m):
        token=m.text.split()[-1][6:]
        entry=next(((g,r) for g,r in rooms.items() if r['token']==token),None)
        if not entry:
            await mafia_answer(m,'Реєстрацію завершено.'); return
        group,room=entry
        uid=m.from_user.id
        if len(room['users'])>=35 and uid not in room['users']:
            await mafia_answer(m,'Максимальна кількість гравців (35) уже набрана.'); return
        if room.get('starting') or time.monotonic()>=room['deadline']:
            await mafia_answer(m,'Реєстрацію завершено.'); return
        room['users'][uid]=m.from_user.full_name[:60]
        save_room(group,room)
        full=len(room['users'])>=35
        if full:
            await start_lobby(m.bot,group,room)
        else:
            await refresh_lobby(m.bot,group,room)
        await mafia_answer(m,'Вас зареєстровано на гру в чаті '+room['title']+'.',parse_mode=None)
    async def leave_game(message,room):
        group=message.chat.id
        uid=message.from_user.id
        if rooms.get(group) is not room:
            return await mafia_answer(message,'Партію вже завершено.')
        game=room['game']
        if game is None:
            if room.get('starting') or room['users'].pop(uid,None) is None:
                return await mafia_answer(message,'Ви не зареєстровані в цій партії.')
            save_room(group,room)
            await refresh_lobby(message.bot,group,room)
            return await mafia_answer(message,'Ви вийшли з реєстрації «Мафія».')
        index=next((i for i,user_id in room['ids'].items() if user_id==uid),None)
        withdrawn=room.setdefault('withdrawn',set())
        if index is None or index in withdrawn or game.winner:
            return await mafia_answer(message,'Ви не берете участі в цій партії.')
        withdrawn.add(index)
        game.withdrawn=set(withdrawn)
        room.get('choices',{}).pop(index,None)
        room.get('lastword_pending',{}).pop(uid,None)
        save_room(group,room)
        await mafia_answer(message,'Ви вийшли з партії «Мафія».')
        await mafia_send(message.bot,group,player_link(game.names[index],uid)+' виходить із гри.',parse_mode='HTML')

    async def lobby_admin(m,room):
        from nebulla_admin_levels import enabled, group_permission
        if enabled(m.chat.id): return await group_permission(m.bot,m.chat.id,m.from_user.id,'/stop')
        if room.get('test') and m.from_user.id==owner: return True
        if m.from_user.id==room['host'] and room['game'] is None: return True
        member=await m.bot.get_chat_member(m.chat.id,m.from_user.id)
        return member.status in ('administrator','creator')
    @multi.message(Command('stop'))
    async def lobby_stop(m):
        room=rooms.get(m.chat.id)
        if not room or not await lobby_admin(m,room): return
        if rooms.get(m.chat.id) is not room: return
        if room['game'] is None:
            room['starting']=True
            await cleanup_lobby(m.bot,m.chat.id,room)
            rooms.pop(m.chat.id,None)
            release_game(m.chat.id,room)
            delete_room(m.chat.id)
            await mafia_answer(m,'Реєстрацію скасовано.')
        else:
            room['task'].cancel()
            delete_room(m.chat.id)
            rooms.pop(m.chat.id,None)
            release_game(m.chat.id,room)
            await mafia_answer(m,'Гру зупинено адміністратором.')
    @multi.callback_query(F.data.startswith('mafm:'))
    async def multi_callback(c):
        parts=c.data.split(':')
        if len(parts)<3: return
        action,token=parts[1:3]
        entry=next(((g,r) for g,r in rooms.items() if r['token']==token),None)
        if entry is None:
            await c.answer('Партія завершена.'); return
        group,room=entry
        uid=c.from_user.id
        if action in ('v','p','a') and len(parts)==5 and room.get('phase_token')==parts[3] and (c.message.chat.id==uid or (room['game'].phase=='trial' and c.message.chat.id==group and action=='v' and c.message.message_id==room.get('trial_message_id'))):
            i=next((i for i,u in room.get('ids',{}).items() if u==uid),None)
            if i is None or i in room.get('withdrawn',()) or i not in room.get('options',{}):
                await c.answer('Хід недоступний.'); return
            options=room['options'][i]
            try: value=int(parts[4])
            except ValueError: return
            staged=room['game'].phase=='night' and room['game'].roles[i] in staged_roles
            investigator=staged and room['game'].roles[i]=='Слідчий'
            if staged:
                if i in room['choices'] or c.message.message_id!=room.get('vote_messages',{}).get(i):
                    await c.answer('Хід завершено або кнопка застаріла.'); return
                modes=room.setdefault('investigator_modes',{})
                groups=action_groups(room,i)
                if action=='a':
                    if value==-1:
                        modes.pop(i,None)
                    elif i not in modes and value in groups:
                        if not any(j in room['game'].night_targets(i) for j in groups[value][1]):
                            await c.answer(night_status(room['game'],i) or 'Дія зараз недоступна.',show_alert=True); return
                        modes[i]=value
                    else:
                        await c.answer('Недоступна дія.'); return
                    room.setdefault('vote_pages',{})[i]=0
                    save_room(group,room)
                    await c.answer()
                    await c.message.edit_text('Обери дію або ціль:\n'+night_status(room['game'],i),reply_markup=multi_keys(room,i))
                    return
                if i not in modes or modes[i] not in groups:
                    if action!='p':
                        await c.answer('Спочатку обери дію.'); return
                    options=list(groups)
                else: options=groups[modes[i]][1]
            elif action=='a': return
            if action=='p':
                if value<0 or value%5 or value>=len([j for j in options if not (room['game'].phase=='vote' and j==0)]): return
                await c.answer()
                room.setdefault('vote_pages',{})[i]=value
                await c.message.edit_reply_markup(reply_markup=multi_keys(room,i,value))
            elif value in options and (c.message.chat.id==uid or value in (0,1)):
                if room['game'].phase=='night' and value not in room['game'].night_targets(i):
                    await c.answer(night_status(room['game'],i) or 'Дія зараз недоступна.',show_alert=True); return
                previous=room['choices'].get(i)
                room['choices'][i]=value
                save_room(group,room)
                if staged:
                    room['vote_messages'].pop(i,None)
                    await c.answer('Хід прийнято.')
                    try: await c.message.delete()
                    except Exception: pass
                    if investigator and value<100:
                        await safe_private(c.bot,uid,'🔎 Перевірку прийнято: '+room['game'].names[value]+'\n⏳ Результат надійде на початку дня, після всіх нічних дій.')
                    elif room['game'].roles[i]=='Адвокат':
                        await safe_private(c.bot,uid,'✓ Маскування обрано: '+room['game'].action_label(i,value)+'\n⏳ Дочекайся початку дня: маскування буде враховано після всіх нічних дій.')
                    else: await safe_private(c.bot,uid,'✓ Хід прийнято: '+room['game'].action_label(i,value))
                    return
                await c.answer(('✓ Твій голос: '+('Так' if value==1 else 'Ні')) if room['game'].phase=='trial' and value in (0,1) else 'Хід прийнято.')
                if room['game'].phase=='vote' and previous!=value:
                    await announce_nomination(c.bot,group,room,i,value,previous)
                await refresh_votes(c.bot,group,room)
    @multi.message(Command('lastword'), F.chat.type=='private')
    async def multi_lastword(m):
        uid=m.from_user.id
        eligible=[(group,room) for group,room in rooms.items() if uid in room.get('lastword_pending',{})]
        if len(eligible)!=1:
            await mafia_answer(m,'Немає однозначно доступного останнього слова.'); return
        group,room=eligible[0]
        body=(m.text or '').partition(' ')[2].strip()
        if not body or len(body)>500:
            await mafia_answer(m,'Використай /lastword текст (до 500 символів).'); return
        if uid not in room['lastword_pending']: return
        name=room['lastword_pending'].pop(uid)
        await mafia_send(m.bot,group,'🕯 Останнє слово — '+name+':\n'+body,parse_mode=None)
        await mafia_answer(m,'Останнє слово надіслано.')
    async def elimination_notice(bot,room,i,reason):
        uid=room['ids'][i]
        if uid<=0: return
        messages={
            'night':'🌑 Місто заснуло, але для тебе ця ніч стала останньою. Ти не пережив нічний напад.',
            'poison':'☠️ Отрута зробила свою справу. Цієї ночі твоє життя обірвалося.',
            'trial':'⚖️ Місто винесло вирок. Більшість проголосувала за твоє вигнання.',
            'sabotage':'💥 Останній удар забрав тебе з собою. Ти став жертвою вибуху.',
            'afk':f'🕰 Місто не дочекалося твоїх дій. Ти пропустив {room.get("settings",defaults)["afk"]} ходів поспіль.',
        }
        try: await mafia_send(bot,uid,messages[reason]+'\n\n🕯 Ти вибув із гри.',parse_mode=None)
        except Exception: pass
    async def lastwords(bot,group,room,dead):
        game=room['game']
        room['lastword_pending']={room['ids'][i]:game.names[i] for i in dead if room['ids'][i]>0}
        for uid in list(room['lastword_pending']):
            try: await mafia_send(bot,uid,'🕯 Маєш 30 секунд на останнє слово. Напиши /lastword твій текст')
            except Exception: room['lastword_pending'].pop(uid,None)
        deadline=asyncio.get_running_loop().time()+30
        while room['lastword_pending'] and asyncio.get_running_loop().time()<deadline:
            await asyncio.sleep(.25)
        room.pop('lastword_pending',None)
    async def announce_nomination(bot,group,room,i,value,previous=None):
        game=room['game']
        voter=player_link(game.names[i],room['ids'][i])
        if previous is not None and previous==value: return
        if previous is not None:
            body=voter+' змінив голос: пропускає голосування' if value==0 else voter+' змінив голос на '+player_link(game.names[value],room['ids'][value])
        else:
            body=voter+' пропустив голосування' if value==0 else voter+' проголосував за '+player_link(game.names[value],room['ids'][value])
        await send_phase_message(bot,group,'🗳 '+body,parse_mode='HTML')
    staged_roles={'Слідчий','Чаклун','Смерть','Найманець','Адвокат','Репортерка','Ляльковод'}
    def night_display_options(game,i):
        valid=game.night_targets(i)
        role=game.roles[i]
        extra=[]
        if role=='Смерть': extra=list(set(game.roles)-{i})
        elif role=='Ангел': extra=list((game.alive-{i}) | (game.night_dead-game.alive))
        elif role=='Чаклун': extra=[j for j in game.alive-{i} if game.roles[j]!='Мафія']
        elif role=='Найманець': extra=[9000]
        elif role=='Лікар' or i in game.phantom_healers: extra=[i]
        return sorted(set(valid)|set(extra))
    def night_status(game,i):
        role=game.roles[i]
        if role=='Смерть': return f'💀 Баланс: {game.death_tokens[i]} жетонів.\nВоскресіння — 2; напад — 3.'
        if role=='Ангел': return '🪽 Здібність уже використано.' if i in game.angel_used else '🪽 Здібність доступна один раз за гру.'
        if role=='Чаклун': return '🔮 Полювання активне.' if i in game.sorcerer_active else '🔒 Полювання ще не активовано.'
        if role=='Найманець': return '📜 Заміна контракту вже використана.' if i in game.contract_replaced else '📜 Заміна контракту доступна один раз.'
        if role=='Лікар' or i in game.phantom_healers:
            return f'💊 Самолікування: через {max(0,3-(game.round-game.last_heal.get(i,-99)))} ночей.'
        return ''
    def action_groups(room,i):
        game=room['game']; role=game.roles[i]; groups={}
        for j in room['options'][i]:
            if role=='Слідчий': k=int(j>=100); label='⚔️ Вбити' if k else '🔎 Перевірити'
            elif role=='Чаклун': k=j if j in (9100,9101) else 0; label={9100:'Пробачити нападника',9101:'Відбити напад',0:'Полювання'}[k]
            elif role=='Смерть': k=int(j in game.alive); label='⚔️ Вбити (3 жетони)' if k else '🪽 Воскресити (2 жетони)'
            elif role=='Найманець': k=int(j==9000); label='Замінити контракт' if k else 'Виконати контракт'
            else:
                base,divisor={'Адвокат':(3000,16),'Репортерка':(1000,36),'Ляльковод':(5000,36)}[role]
                k=(j-base)//divisor; label=game.names[k]
            groups.setdefault(k,(label,[]))[1].append(j)
        if role=='Смерть':
            groups.setdefault(0,('🪽 Воскресити (2 жетони)',[]))
            groups.setdefault(1,('⚔️ Вбити (3 жетони)',[]))
        return groups
    def multi_keys(room,i,offset=0):
        game=room['game']; opts=room['options'][i]; phase=game.phase
        prefix=room['token']+':'+room['phase_token']+':'
        staged=phase=='night' and game.roles[i] in staged_roles
        if staged:
            groups=action_groups(room,i)
            mode=room.get('investigator_modes',{}).get(i)
            if mode not in groups:
                entries=list(groups.items())
                rows=[(label,'mafm:a:'+prefix+str(k)) for k,(label,_) in entries[offset:offset+5]]
                if offset: rows.append(('⬅️','mafm:p:'+prefix+str(max(0,offset-5))))
                if offset+5<len(entries): rows.append(('➡️','mafm:p:'+prefix+str(offset+5)))
                return mk(rows)
            opts=groups[mode][1]
        labels={0:'Ні',1:'Так',2:'Скасувати вирок',3:'Повторне голосування'}
        choices=room.get('choices',{})
        votes=None
        if phase=='night' and game.roles[i] in ('Дон','Мафія'):
            votes=Counter(v for actor,v in choices.items() if game.roles[actor] in ('Дон','Мафія'))
        elif phase in ('vote','trial'):
            votes=Counter(choices.values())
        rows=[]
        page_opts=opts
        if phase=='vote' and 0 in opts:
            page_opts=[j for j in opts if j!=0]
        visible=page_opts[offset:offset+5]
        if phase=='vote' and 0 in opts: visible=[0]+visible
        for j in visible:
            label=game.action_label(i,j) if phase=='night' else labels[j] if phase=='trial' else ('Стати Доном' if j else 'Залишитися Вдовою') if phase=='inherit' else ('Пропустити голосування' if phase=='vote' and j==0 else game.names[j])
            suffix=(' — '+str(votes[j])) if votes is not None else ''
            mark='✓ ' if choices.get(i)==j else ''
            rows.append((mark+label[:80-len(mark)-len(suffix)]+suffix,'mafm:v:'+prefix+str(j)))
        if offset: rows.append(('⬅️','mafm:p:'+prefix+str(max(0,offset-5))))
        if offset+5<len(page_opts): rows.append(('➡️','mafm:p:'+prefix+str(offset+5)))
        if staged: rows.append(('⬅️ Назад до вибору','mafm:a:'+prefix+'-1'))
        return mk(rows)
    def trial_keys(room):
        votes=Counter(room.get('choices',{}).values())
        prefix=room['token']+':'+room['phase_token']+':'
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f'⚖️ Так — {votes[1]}',callback_data='mafm:v:'+prefix+'1'),InlineKeyboardButton(text=f'🕊 Ні — {votes[0]}',callback_data='mafm:v:'+prefix+'0')]])
    async def refresh_votes(bot,group,room):
        token=room.get('phase_token')
        if token and room['game'].phase=='trial' and room.get('trial_message_id'):
            try: await bot.edit_message_reply_markup(chat_id=group,message_id=room['trial_message_id'],reply_markup=trial_keys(room))
            except Exception: pass
        for i,msg in list(room.get('vote_messages',{}).items()):
            if not token or room.get('phase_token')!=token: return
            try:
                await bot.edit_message_reply_markup(chat_id=room['ids'][i],message_id=msg,reply_markup=multi_keys(room,i,room.get('vote_pages',{}).get(i,0)))
            except Exception: pass
    async def safe_private(bot,uid,body,**kwargs):
        try: return await mafia_send(bot,uid,body,**kwargs)
        except Exception: return None
    async def send_phase_message(bot,group,body,**kwargs):
        while True:
            try: return await mafia_send(bot,group,body,**kwargs)
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after+0.5)
    async def multi_run(bot,group,room,restored=False):
        game=room['game']; ids=room['ids']; missed=room.setdefault('missed',Counter())
        cfg=room.setdefault('settings',group_settings(group))
        game.multiplayer=True
        completed=False
        try:
            if not room.get('card_id'):
                card=await send_game_card(bot,group,room.get('registration_thread'),'mafia')
                room['card_id']=card.message_id
                save_room(group,room)
            await pin_game_card(bot,group,room['card_id'])
            save_room(group,room)
            for i,uid in (ids.items() if not restored else []):
                if uid<0: continue
                await safe_private(bot,uid,role_card(game.roles[i]))
                if game.roles[i] in ('Дон','Мафія','Адвокат','Чорна вдова'):
                    allies=[player_link(game.names[j],ids[j])+' — '+escape(game.roles[j]) for j in game.alive-{i} if game.dark(j) and game.roles[j]!='Провокатор']
                    await safe_private(bot,uid,'Союзники:\n'+player_quote(allies,html=True),parse_mode='HTML')
                if i in game.contracts:
                    await safe_private(bot,uid,'Контракт: '+game.names[game.contracts[i]])
                if i in game.puppet_goals:
                    await safe_private(bot,uid,'Цілі:\n'+player_quote([player_link(game.names[j],ids[j]) for j in game.puppet_goals[i]],html=True),parse_mode='HTML')
            while not game.winner:
                save_room(group,room)
                phase=game.phase
                duration=cfg.get(phase,20)
                room['phase_token']=secrets.token_hex(4)
                phase_key=(game.round,phase)
                resuming=restored and room.get('announced_phase')==phase_key
                if not resuming:
                    room['choices']={}
                    room['investigator_modes']={}
                    room['phase_deadline']=time.time()+duration
                else:
                    room.setdefault('choices',{})
                options={}
                for i in game.alive:
                    opts=night_display_options(game,i) if phase=='night' else ([0]+sorted(game.alive-{i})) if phase=='vote' else ([0,1]+([2,3] if game.roles[i]=='Дипломат' and i not in game.diplomat_used else [])) if phase=='trial' and i!=game.accused else []
                    if opts or (phase=='night' and game.roles[i]=='Смерть'): options[i]=opts
                if phase in ('inherit','sabotage'):
                    options={game.special_actor: [0,1] if phase=='inherit' else sorted(game.alive)}
                room['options']=options
                heading,story={
                    'night':(f'🌙 Ніч {game.round}','Місто засинає… За зачиненими дверима вирішуються долі мешканців.'),
                    'day':(f'☀️ День {game.round}','Світанок розкриває таємниці ночі. Мешканці збираються, щоб обговорити підозри.'),
                    'vote':('🗳 Голосування','Місто має зробити вибір. Хто постане перед судом Лінча?'),
                    'trial':('⚖️ Суд Лінча','Доля підозрюваного вирішується голосами мешканців.'),
                    'inherit':('🖤 Спадщина Дона','Темний клан очікує рішення щодо свого майбутнього.'),
                    'sabotage':('💥 Останній удар','Диверсант готує свій останній хід.')
                }[phase]
                phase_stories={
                    'day':["Світанок розкриває таємниці ночі. Час обговорити підозри.",
                        "Місто прокидається, але спокій залишився в минулому. Хто приховує правду?",
                        "На площі збираються мешканці. Кожне слово може змінити долю міста.",
                        "Перші промені сонця освітлюють порожні вулиці. Настав час шукати відповіді.",
                        "Ніч відступила, та недовіра залишилася. Прислухайтеся одне до одного.",
                        "Ранкова тиша поступається місцем суперечкам. Хто заслуговує на довіру?",
                        "Місто відкриває двері, а мешканці — свої підозри.",
                        "Сонце зійшло над містом інтриг. Час відокремити правду від брехні.",
                        "За ранковою кавою народжуються нові версії. Обговоріть події ночі.",
                        "На вулицях знову людно. Та чи всі прийшли з чистими намірами?",
                        "Ранок приносить запитання, на які ніхто не поспішає відповідати.",
                        "Місто збирається на нараду. Сьогодні мовчання теж може викликати підозру.",
                        "Темрява розсіялася, але таємниці нікуди не зникли.",
                        "Годинник відраховує час для розмов. Зважуйте кожне звинувачення.",
                        "Новий день — новий шанс викрити обман.",
                        "Мешканці виходять із домівок. Настав час зіставити свідчення.",
                        "На міській площі зростає напруга. Хто переконає інших?",
                        "Світанок дає місту можливість перехопити ініціативу.",
                        "За усмішками можуть ховатися таємниці. Час уважно слухати.",
                        "Місто знову на ногах. Нехай кожен висловить свою версію."],
                    'night':["Місто засинає… За зачиненими дверима вирішуються долі мешканців.",
                        "Останні ліхтарі згасають. Настає час таємних рішень.",
                        "Темрява огортає вулиці. Кожен має власні плани.",
                        "Місяць піднімається над дахами. Місто затамувало подих.",
                        "Двері зачиняються, голоси стихають. Ніч вступає у свої права.",
                        "Під покровом темряви починається невидима боротьба.",
                        "Годинник б'є північ. Не всі мешканці збираються спати.",
                        "Вулиці спорожніли. Та за вікнами ще не згасло світло.",
                        "Ніч приховує наміри та стирає сліди.",
                        "Місто поринає в сон, а його таємниці оживають.",
                        "Тіні стають довшими. Настав час зробити свій хід.",
                        "За темними вікнами народжуються нові плани.",
                        "Місячне світло падає на бруківку. Хто наважиться діяти?",
                        "Тиша заповнює провулки. Кожне рішення має значення.",
                        "Ніч опускає завісу над містом. Починається гра тіней.",
                        "Далекі кроки порушують спокій. Місто чекає світанку.",
                        "З вулиць зникають останні перехожі. Таємні справи лише починаються.",
                        "Темрява дає кожному шанс змінити перебіг подій.",
                        "Місто мовчить, але за його стінами кипить боротьба.",
                        "Над дахами сходить місяць. До світанку ще багато таємниць."]
                }
                if phase in phase_stories:
                    history=room.setdefault('phase_story_history',{})
                    current=room.get('phase_story')
                    if current and current[0]==game.round and current[1]==phase:
                        story=current[2]
                    else:
                        pool=phase_stories[phase]
                        used=history.setdefault(phase,[])
                        available=[x for x in pool if x not in used]
                        if not available:
                            available=[x for x in pool if not used or x!=used[-1]]
                            used.clear()
                        story=random.choice(available)
                        used.append(story)
                        room['phase_story']=[game.round,phase,story]
                label=heading+'\n\n'+story
                if phase=='trial':
                    label+='\nПідозрюваний: '+game.names.get(game.accused,'')
                if not resuming and phase!='trial':
                    body='<b>'+escape(heading)+'</b>\n\n'+escape(story)
                    if phase=='trial':
                        body+='\nПідозрюваний: '+player_link(game.names.get(game.accused,''),ids.get(game.accused))
                    body+=f'\n\nЖиві гравці — {len(game.alive)}:\n'+player_quote([f'{i}. '+player_link(game.names[i],ids[i]) for i in sorted(game.alive)],html=True)+f'\n\n⏳ Час: {duration} с'
                    await send_phase_message(bot,group,body,parse_mode='HTML')
                room['announced_phase']=phase_key
                save_room(group,room)
                restored=False
                room['vote_messages']={}
                room['vote_pages']={}
                old_trial=room.pop('trial_message_id',None)
                if phase=='trial':
                    if resuming and old_trial:
                        try:
                            await bot.edit_message_reply_markup(chat_id=group,message_id=old_trial,reply_markup=trial_keys(room))
                            room['trial_message_id']=old_trial
                        except Exception: pass
                    if not room.get('trial_message_id'):
                        msg=await send_phase_message(bot,group,'⚖️ <b>Суд Лінча</b>\n\nПідозрюваний: '+player_link(game.names[game.accused],ids[game.accused])+'\n\nЧи має підозрюваний покинути місто?',parse_mode='HTML',reply_markup=trial_keys(room))
                        room['trial_message_id']=msg.message_id
                    save_room(group,room)
                for i in options:
                    if phase=='trial' and not any(v in (2,3) for v in options[i]): continue
                    if ids[i]<0 or (phase=='night' and game.roles[i] in staged_roles and i in room['choices']): continue
                    try:
                        prompt='🌙 Голосування темної сторони\n\nПід покровом ночі оберіть спільну жертву.' if phase=='night' and game.roles[i] in ('Дон','Мафія') else '🗳 Денне голосування\n\nКого місто має викликати на суд?' if phase=='vote' else '⚖️ Суд Лінча\n\nЧи має підозрюваний покинути місто?' if phase=='trial' else label+'\n\nЗроби свій хід.'
                        if phase=='night' and night_status(game,i): prompt+='\n\n'+night_status(game,i)
                        msg=await mafia_send(bot,ids[i],prompt,reply_markup=multi_keys(room,i))
                        room['vote_messages'][i]=msg.message_id
                    except Exception: pass
                if not resuming:
                    room['phase_deadline']=time.time()+duration
                save_room(group,room)
                loop=asyncio.get_running_loop()
                deadline=loop.time()+max(0,room.get('phase_deadline',time.time()+duration)-time.time())
                schedule=sorted((loop.time()+random.uniform(1, max(2,duration-3)),i) for i in options if ids[i]<0 and i not in room['choices'])
                while loop.time()<deadline:
                    withdrawn=room.get('withdrawn',set())
                    if phase=='trial' and game.accused in withdrawn:
                        break
                    while schedule and schedule[0][0]<=loop.time():
                        _,i=schedule.pop(0)
                        choice=game.night_choice(i) if phase=='night' else random.choice(options[i])
                        if choice in options[i]:
                            room['choices'][i]=choice
                            save_room(group,room)
                            if phase=='vote': await announce_nomination(bot,group,room,i,choice)
                            if phase=='night' and game.roles[i] not in ('Дон','Мафія'):
                                phrase=night_phrase(game.roles[i],getattr(game,'last_night_phrase',{}))
                                if phrase: await send_phase_message(bot,group,phrase)
                        await refresh_votes(bot,group,room)
                    if phase!='day' and {i for i in options if i not in withdrawn and (phase!='night' or game.night_targets(i))}<=room['choices'].keys(): break
                    await asyncio.sleep(.25)
                choices=dict(room['choices']); room['phase_token']=None
                for actor,message_id in room.get('vote_messages',{}).items():
                    try: await bot.edit_message_reply_markup(chat_id=ids[actor],message_id=message_id,reply_markup=None)
                    except Exception: pass
                if phase=='trial' and room.get('trial_message_id'):
                    try: await bot.edit_message_reply_markup(chat_id=group,message_id=room.pop('trial_message_id'),reply_markup=None)
                    except Exception: pass
                withdrawn=room.get('withdrawn',set())
                if game.alive & withdrawn:
                    game.alive.difference_update(withdrawn)
                    game.last_population_change_round=game.round
                    save_room(group,room)
                choices={i:value for i,value in choices.items() if i not in withdrawn}
                for i in options:
                    if i in withdrawn or ids[i]<0 or (phase=='night' and not game.night_targets(i)): continue
                    missed[i]=0 if i in choices else missed[i]+1
                    if cfg['afk'] and missed[i]>=cfg['afk'] and phase not in ('inherit','sabotage'):
                        game.alive.discard(i)
                        await elimination_notice(bot,room,i,'afk')
                        await send_phase_message(bot,group,'🕯 Місто так і не дочекалося дій мешканця. '+game.names[i]+' залишає гру.')
                    elif missed[i] and cfg['afk']:
                        try: await mafia_send(bot,ids[i],f'⚠️ Пропущено ходів: {missed[i]}/{cfg["afk"]}')
                        except Exception: pass
                if phase=='trial' and game.accused not in game.alive:
                    game.accused=None
                    game.phase='night'
                    game.round+=1
                    room.pop('announced_phase',None)
                    room['choices']={}
                    game.check()
                    save_room(group,room)
                    continue
                if phase not in ('inherit','sabotage'): game.check()
                if game.winner: break
                old_roles=dict(game.roles)
                alive_before=set(game.alive)
                poison_due={i for i,due in game.poisoned.items() if due<=game.round} if phase=='night' else set()
                accused_before=game.accused if phase=='trial' else None
                result=game.advance(choices.get(game.special_actor) if phase in ('inherit','sabotage') else None,night_actions=choices if phase=='night' else None,ballots_by_player=choices if phase=='vote' else None,trial_by_player=choices if phase=='trial' else None)
                room.pop('announced_phase',None)
                room.pop('phase_deadline',None)
                room['choices']={}
                save_room(group,room)
                for actor,messages in game.private_results.items():
                    if actor in ids and ids[actor]>0:
                        try: await mafia_send(bot,ids[actor],'\n'.join(messages))
                        except Exception: pass
                dead=alive_before-game.alive
                public=[line for line in result.splitlines() if not line.startswith('Перевірка:')]
                victims=[line for line in public if line.startswith('🕯 Жертва ночі: ')]
                if victims:
                    public=[line for line in public if not line.startswith('🕯 Жертва ночі: ')]
                    fallen=[i for i in sorted(dead) if any(line.startswith('🕯 Жертва ночі: '+game.names[i]+' — '+game.roles[i]+'.') for line in victims)]
                    if len(fallen)==len(victims):
                        title='🕯 Жертва ночі' if len(fallen)==1 else f'🕯 Жертви ночі — {len(fallen)}'
                        story=random.choice(['Світанок приніс місту трагічні звістки.','Ніч залишила по собі мовчання та втрати.','Місто зустріло ранок із важкими новинами.'])
                        body='<b>'+title+'</b>\n\n'+story+'\n\n'+player_quote([player_link(game.names[i],ids[i])+(' — '+escape(game.roles[i]) if cfg['reveal'] else '') for i in fallen],html=True)
                        await send_phase_message(bot,group,body,parse_mode='HTML')
                    else:
                        public=victims+public
                if not cfg['reveal']:
                    for i in dead:
                        public=[line.replace(game.names[i]+' — '+game.roles[i],game.names[i]) for line in public]
                if public: await send_phase_message(bot,group,'\n\n'.join(public))
                for i in sorted(dead):
                    reason=('poison' if i in poison_due else 'night') if phase=='night' else ('trial' if i==accused_before else 'sabotage')
                    await elimination_notice(bot,room,i,reason)
                if dead and cfg['lastword']: await lastwords(bot,group,room,dead)
                for i in ids:
                    if ids[i]>0 and old_roles[i]!=game.roles[i]:
                        await safe_private(bot,ids[i],role_card(game.roles[i]))
            save_room(group,room)
            record_match(room)
            finale_stories={"Мафія":["Місто впало. Темний клан захопив владу.","Останній опір згас. Мафія диктує правила.","Тіні перемогли. Вулиці належать мафії.","Місто опинилося в руках темного клану.","Завіса опустилася. Дон святкує перемогу."],"Мирні":["Місто нарешті може видихнути. Загрозу усунуто.","Правда перемогла. Вулиці знову безпечні.","Мешканці вистояли проти темряви.","Світанок приніс свободу місту.","Спільними зусиллями місто здолало ворогів."],"Маніяк":["Остання таємниця міста належить Маніяку.","Самотній мисливець переграв усіх.","Місто не змогло зупинити Маніяка.","У цій історії переміг той, хто діяв сам.","Останнє слово залишилося за Маніяком."],"Нічия":["Жодна сторона не здобула переваги.","Місто завмерло між світлом і темрявою.","Протистояння завершилося без переможця.","Жоден клан не зміг поставити крапку.","Ця історія залишилася без переможного фіналу."]}
            finale_endings=["Завіса опускається.","Цю історію місто запам’ятає.","Остання сторінка справи перегорнута.","На цьому партію завершено."]
            headings={'Мафія':'🏆 Перемога темного клану!','Мирні':'🏆 Перемога світлого клану!','Маніяк':'🏆 Перемога Маніяка!','Нічия':'⚖️ Нічия!'}
            reasons={'Мафія':'Темний клан отримав чисельну перевагу або зрівнявся з рештою живих гравців. Маніяк вибув.','Мирні':'Усі представники темного клану та Маніяк вибули.','Маніяк':'Темний клан вибув, а в місті залишилося не більше двох живих.','Нічия':'Протягом десяти раундів кількість живих не змінювалася.'}
            winner=game.winner
            story=random.choice(finale_stories.get(winner,['Партію завершено.']))+' '+random.choice(finale_endings)
            winners=[i for i in ids if i not in room.get('withdrawn',()) and (i in game.personal_winners or (winner=='Мафія' and game.faction(i)=='dark') or (winner=='Мирні' and game.faction(i)=='light'))]
            def final_player(i):
                return player_link(game.names[i],ids[i])+' — '+escape(game.roles[i])
            body='<b>'+escape(headings.get(winner,str(winner)))+'</b>\n\n'+escape(story)+'\n\n'+escape(reasons.get(winner,''))+f'\n\n<b>📊 Результати гри</b>\n👥 Учасників: {len(ids)}\n🌙 Раунд завершення: {game.round}\n🕯 Живих: {len(game.alive)}'
            if winners:
                body+='\n\n<b>🏅 Переможці</b>\n'+player_quote([final_player(i) for i in winners],html=True)
            body+='\n\n<b>🎭 Ролі всіх учасників</b>\n'+player_quote([final_player(i)+(' — 🟢' if i in game.alive else ' — 🕯') for i in ids],html=True)
            body+='\n\n⚠️ Nebulla Mafia перебуває на стадії розробки. Якщо помітили помилку, повідомте власника: <code>/mafiabug текст помилки</code>.'
            await send_phase_message(bot,group,body,parse_mode='HTML')
            completed=True
        except Exception:
            await send_phase_message(bot,group,'⚠️ Помилка партії.')
            raise
        finally:
            await unpin_game_card(bot,group,room.get("card_id"))
            if completed: delete_room(group)
            if rooms.get(group) is room: rooms.pop(group,None)
            release_game(group,room)
    async def mafia_start_middleware(handler,event,data):
        try: await invite_observe(event)
        except Exception: logging.exception('Mafia invite activity tracking')
        if getattr(getattr(event,'chat',None),'type',None)=='private':
            parts=(getattr(event,'text',None) or '').split()
            if len(parts)==2 and parts[0].split('@')[0]=='/start' and parts[1].startswith('mafia_'):
                await lobby_join(event)
                return
        return await handler(event,data)
    dp.my_chat_member.outer_middleware(invite_membership_changed)
    dp.message.outer_middleware(mafia_start_middleware)
    dp.include_router(multi)
    return multi_open, mafia_settings
