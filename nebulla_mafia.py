"""Closed owner-only Mafia sandbox. No real payments or group moderation."""
from html import escape
import random
import asyncio
import secrets
import time
import sqlite3
import json
import os
from collections import Counter
from types import SimpleNamespace
from nebulla_mafia_engine import Game
from nebulla_mafia_phrases import night_phrase
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

ROLES = {
'Темний клан': ['Дон','Мафія','Адвокат','Провокатор','Чорна вдова'],
'Світлий клан': ['Мирний житель','Слідчий','Детектив','Лікар','Фельдшер','Дипломат','Ангел','Спокусниця','Мандрівник','Диверсант','Фартовий','Репортерка'],
'Нейтральний клан': ['Маніяк','Чаклун','Самовбивця','Фантом','Ляльковод','Отруювач','Смерть','Найманець']}
ROLE_DESCRIPTIONS = {
    "Дон": "🎩 Ти очолюєш Мафію. Щоночі обирай жертву разом із мафіозі. Спокусниця не блокує твій напад, якщо ти обрав її.",
    "Мафія": "🔫 Ти учасник темного клану. Голосуй за нічну жертву разом із Доном. Після його смерті можеш успадкувати його роль.",
    "Адвокат": "💼 Обирай союзника та світлу роль для маскування від перевірки Слідчого. Не обирай того самого союзника дві ночі поспіль.",
    "Провокатор": "🗣 Обирай мешканця вночі: наступного дня проти нього буде додано таємний голос. Ти не знаєш союзників.",
    "Чорна вдова": "🌹 Блокуй нічну здібність обраного мешканця. Після смерті Дона можеш успадкувати його роль або залишитися Вдовою.",
    "Мирний житель": "👤 Ти не маєш нічної здібності. Обговорюй підозри вдень, голосуй та допомагай викрити темний клан.",
    "Слідчий": "🕵️ Щоночі обирай: перевірити точну роль мешканця або усунути його. Пам’ятай, що Адвокат може підробити результат перевірки.",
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
    "Чаклун": "🔮 Нічні напади не усувають тебе. Обирай режим прощення або відбиття нападу. Після активації полювання можеш обирати жертву, крім звичайної Мафії.",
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
def player_link(name, uid=None):
    name=escape(str(name))
    return f'<a href="tg://user?id={int(uid)}">{name}</a>' if uid else name

def player_quote(lines, *, html=False):
    body='\n'.join(lines) or 'Поки немає'
    return '<blockquote expandable>'+(body if html else escape(body))+'</blockquote>'

def install(dp,owner):
    router=Router(name='mafia_beta')
    test_group=-1003926014033
    router.message.filter((F.from_user.id==owner) | (F.chat.id==test_group))
    router.callback_query.filter(F.data.startswith('mafb:'))
    state={'mode':0,'ratio':3,'limit':12,'test_count':8,'test_role':None}
    styles={}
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
    def checkpoint(game,group,private,bots_only,missed,result):
        with sqlite3.connect(db_path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS mafia_checkpoint (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
            db.execute('INSERT OR REPLACE INTO mafia_checkpoint VALUES (1,?)',(json.dumps(pack(dict(game=vars(game),group=group,private=private,bots_only=bots_only,missed=missed,result=result))),))
    def clear_checkpoint():
        with sqlite3.connect(db_path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS mafia_checkpoint (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
            db.execute('DELETE FROM mafia_checkpoint')
    async def restore_mafia(bot, **kwargs):
        with sqlite3.connect(db_path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS mafia_checkpoint (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
            row=db.execute('SELECT payload FROM mafia_checkpoint WHERE id=1').fetchone()
        if not row: return
        saved=unpack(json.loads(row[0]))
        game=Game.__new__(Game)
        vars(game).update(saved['game'])
        state.update(player=saved['private'],bots_only=saved['bots_only'],game=game,token=secrets.token_hex(4))
        message=SimpleNamespace(bot=bot,chat=SimpleNamespace(id=saved['group'],type='supergroup'))
        state['task']=asyncio.create_task(run_game(message,game,state['token'],saved['bots_only'],saved))
    router.startup.register(restore_mafia)
    test_roles=['Дон','Мафія','Лікар','Слідчий','Мирний житель','Фартовий','Спокусниця','Провокатор','Адвокат','Чорна вдова','Мандрівник','Детектив','Репортерка','Фельдшер','Самовбивця','Маніяк','Диверсант','Чаклун','Отруювач','Ангел','Найманець','Фантом','Смерть','Ляльковод','Дипломат']
    def setup_menu():
        return keyboard([[('🎭 Роль: '+(state['test_role'] or 'Випадкова'),'testrole')],[('👥 Гравців: '+str(state['test_count']),'testcount')],[('🎮 Почати гру','teststart')],[('🤖 Тільки боти','testbots')],[('⬅️ Назад','testback')]])
    def menu():
        return keyboard([[('🎭 Ролі','roles'),('🎒 Бафи','buffs')],[('⚙️ Режим','mode'),('⚖️ Баланс 1:3','ratio')],[('👥 Ліміт','limit'),('🧪 Тест розподілу','deal')],[('🎮 Почати гру','play')]])
    @router.message(Command('mafiastyle'), F.chat.type.in_({'group','supergroup'}))
    async def mafia_style(m):
        member=await m.bot.get_chat_member(m.chat.id,m.from_user.id)
        if m.from_user.id!=owner and member.status not in ('creator','administrator'): return
        value=m.text.split(maxsplit=1)[-1].strip().lower()
        if value not in ('short','full'):
            await m.answer('Стиль: /mafiastyle short або /mafiastyle full')
            return
        styles[m.chat.id]=value
        await m.answer('Стиль повідомлень: '+('короткий' if value=='short' else 'розширений'))
    async def announce_role(bot,group,game,role):
        if styles.get(group)=='short' or role in ('Дон','Мафія'):
            return
        if not hasattr(game,'last_night_phrase'):
            game.last_night_phrase={}
        label=night_phrase(role,game.last_night_phrase)
        if label: await bot.send_message(group,label)
    async def announce_night(bot,group,game,i):
        await announce_role(bot,group,game,game.roles[i])
    async def run_game(message,game,token, bots_only=False, restored=None):
        bot=message.bot
        group=message.chat.id if message.chat.type in ('group','supergroup') else test_group
        private=state['player']
        if bots_only: game.names[1]='Михайло'
        result='🎩 Гра розпочалася!'
        started=time.monotonic()
        missed=restored['missed'] if restored else 0
        if restored: result='🔄 Партію відновлено.\n'+restored['result']
        try:
            if not bots_only and not restored:
                await bot.send_message(private,role_card(game.roles[1]))
                if game.roles[1] in ('Дон','Мафія','Адвокат','Чорна вдова'):
                    allies=[game.names[i]+' — '+game.roles[i] for i in sorted(game.alive-{1}) if game.dark(i) and game.roles[i]!='Провокатор']
                    await bot.send_message(private,'Твої союзники: '+(', '.join(allies) if allies else 'немає'))
                if 1 in game.contracts:
                    await bot.send_message(private,'Секретний контракт: '+game.names[game.contracts[1]])
                if 1 in game.puppet_goals:
                    await bot.send_message(private,'Секретні цілі: '+', '.join(game.names[i] for i in sorted(game.puppet_goals[1])))
                if 1 in game.phantom_goals and game.phantom_goals[1] is not None:
                    await bot.send_message(private,'Твоя ціль — знайти Спокусницю.')
            while state.get('token')==token:
                checkpoint(game,group,private,bots_only,missed,result)
                public=escape(result)+'\n\nЖиві гравці — '+str(len(game.alive))+':\n'+player_quote([f'{i}. '+player_link(game.names[i],None if bots_only or i!=1 else private) for i in sorted(game.alive)],html=True)
                if game.winner:
                    elapsed=int(time.monotonic()-started)
                    summary=('🏆 Перемога: '+str(game.winner) if game.winner else 'Тест завершено: '+game.names[1]+' вибув.')
                    summary+='\n\n🎭 Ролі учасників:\n'+player_quote([player_link(game.names[i],None if bots_only or i!=1 else private)+' — '+escape(game.roles[i]) for i in sorted(game.roles)],html=True)
                    summary+=f'\n\n⏱ Тривалість: {elapsed//60} хв {elapsed%60} с\n🌙 Раунд: {game.round}'
                    if game.personal_winners:
                        summary+='\n\n🏆 Особисті перемоги:\n'+player_quote([player_link(game.names[i],None if bots_only or i!=1 else private)+' — '+escape(game.roles[i]) for i in sorted(game.personal_winners)],html=True)
                    await bot.send_message(group,public+'\n\n'+summary+'\n\n/game@Nebulavcbot',parse_mode='HTML')
                    if styles.get(group,'full')=='full' and game.history:
                        chunk='📊 Історія нічних дій після гри:\n'
                        for entry in game.history:
                            if len(chunk)+len(entry)>3500:
                                await bot.send_message(group,chunk)
                                chunk=''
                            chunk+=entry+'\n'
                        if chunk: await bot.send_message(group,chunk)
                    await bot.send_message(private,'Гру завершено.'+('\nТвоя особиста перемога!' if not bots_only and 1 in game.personal_winners else ''),reply_markup=menu() if private==owner else None)
                    clear_checkpoint()
                    return
                phase=game.phase
                duration={'night':30,'day':15,'vote':20,'trial':15,'sabotage':20,'inherit':20}[phase]
                targets=[] if bots_only else game.targets()
                label={'night':f'🌙 Ніч {game.round}. Місто засинає…','day':f'🌇 День {game.round}\n'+random.choice(['Місто прокидається. Час обговорення.','Світанок розкриває таємниці ночі.','На вулицях знову чути голоси.']),'vote':'🗳 Починається голосування в ЛС.','trial':'⚖️ Суд Лінча: '+game.names.get(game.accused,''),'sabotage':'Диверсант обирає жертву.','inherit':'Очікуємо завершення нічних дій.'}[phase]
                state['group']=group
                state['night_announced']=False
                state['choice']=None
                state['phase_key']=f'{token}:{secrets.token_hex(4)}:{phase}'
                rows=[[(({0:'👎 Ні',1:'👍 Так',2:'🕊 Скасувати вирок',3:'🔄 Повторне голосування'}[i]) if phase=='trial' else ({0:'Залишитися Чорною вдовою',1:'Стати Доном'}[i] if phase=='inherit' else (game.action_label(1,i) if phase=='night' else game.names[i])),f'turn:{state["phase_key"]}:{i}')] for i in targets]
                state['reporter_first']=None
                if phase=='night' and game.roles[1]=='Репортерка':
                    firsts=sorted({divmod(i-1000,36)[0] for i in targets})
                    rows=[[(game.names[i],f'pair:{state["phase_key"]}:{i}')] for i in firsts]
                state['lawyer_first']=None
                if phase=='night' and game.roles[1]=='Адвокат':
                    allies=sorted({divmod(i-3000,16)[0] for i in targets})
                    rows=[[(game.names[i],f'law:{state["phase_key"]}:{i}')] for i in allies]
                state['puppet_first']=None
                if phase=='night' and game.roles[1]=='Ляльковод':
                    voters=sorted({divmod(i-5000,36)[0] for i in targets})
                    rows=[[(game.names[i],f'puppet:{state["phase_key"]}:{i}')] for i in voters]
                stop=[('⏹ Завершити гру','stop:'+token)]
                state['action_chat']=group if phase=='trial' else private
                sent=await bot.send_message(group,public+f'\n{escape(label)}\n⏳ {duration} с',parse_mode='HTML',reply_markup=keyboard((rows if phase=='trial' else [])+[stop]))
                if phase=='night' and any(game.roles[i]=='Мирний житель' for i in game.alive):
                    await announce_role(bot,group,game,'Мирний житель')
                secret=None
                mafia_vote=phase=='night' and not bots_only and 1 in game.alive and game.roles[1] in ('Дон','Мафія')
                mafia_prompt='🌙 Голосування темної сторони: вибір спільної нічної жертви'
                if not bots_only and phase in ('night','vote','sabotage','inherit') and (1 in game.alive or phase=='sabotage'):
                    prompt='Успадкувати роль Дона?' if phase=='inherit' else 'Кого обираєш?' if targets else 'Ти спиш. Очікуй ранку.'
                    if mafia_vote: prompt=mafia_prompt+'\nГолоси: поки немає'
                    secret=await bot.send_message(private,prompt+f'\n⏳ {duration} с',reply_markup=keyboard(rows) if rows else None)
                night_actions={}
                if phase=='night':
                    loop=asyncio.get_running_loop()
                    start=loop.time()
                    actors=[i for i in game.alive if (bots_only or i!=1) and game.night_targets(i)]
                    schedule=sorted((random.uniform(2,duration-3),i) for i in actors)
                    last_tally=None
                    async def update_test_tally():
                        nonlocal last_tally
                        if not mafia_vote or not secret: return
                        votes=Counter(j for i,j in night_actions.items() if game.roles[i] in ('Дон','Мафія'))
                        selected=state.get('choice')
                        if selected is not None: votes[selected]+=1
                        body=mafia_prompt+'\nГолоси:\n'+('\n'.join(game.names[j]+' — '+str(n) for j,n in votes.most_common()) or 'Поки немає')
                        if body==last_tally: return
                        last_tally=body
                        try: await secret.edit_text(body,reply_markup=keyboard(rows) if selected is None and rows else None,parse_mode=None)
                        except Exception: pass
                    for delay,i in schedule:
                        while loop.time()<start+delay:
                            if state.get('token')!=token: return
                            await update_test_tally()
                            await asyncio.sleep(min(.25,max(0,start+delay-loop.time())))
                        if state.get('token')!=token: return
                        target=game.night_choice(i)
                        if target is not None:
                            night_actions[i]=target
                            await announce_night(bot,group,game,i)
                            await update_test_tally()
                    while targets and state.get('choice') is None and loop.time()<start+duration and state.get('token')==token:
                        await update_test_tally()
                        await asyncio.sleep(min(0.2,max(0,start+duration-loop.time())))
                    await update_test_tally()
                    if any(game.roles[i] in ('Дон','Мафія') for i in night_actions):
                        await bot.send_message(group,'🎩 Темний клан завершив вибір жертви.')
                else:
                    deadline=asyncio.get_running_loop().time()+duration
                    while asyncio.get_running_loop().time()<deadline and state.get('token')==token:
                        if phase!='day' and targets and state.get('choice') is not None: break
                        await asyncio.sleep(0.2)
                if state.get('token')!=token: return
                choice=state.get('choice')
                if bots_only and phase!='night':
                    options=game.targets()
                    choice=random.choice(options) if options else None
                if not bots_only and targets and phase in ('night','vote','trial') and 1 in game.alive:
                    missed = missed+1 if choice is None else 0
                    if missed>=3:
                        game.alive.discard(1)
                        game.check()
                        await bot.send_message(group,'🚪 Гравець вибув через три пропущені ходи.')
                        state['phase_key']=None
                        for item in (sent,secret):
                            if item:
                                try: await item.edit_reply_markup(reply_markup=None)
                                except Exception: pass
                        result='Гравець вибув через неактивність.'
                        if not game.winner:
                            game.advance(None,night_actions if phase=='night' else None)
                        continue
                    elif missed:
                        await bot.send_message(private,f'⚠️ Пропущено ходів поспіль: {missed}/3.')
                state['phase_key']=None
                for item in (sent,secret):
                    if item:
                        try: await item.edit_reply_markup(reply_markup=None)
                        except Exception: pass
                outcome=game.advance(choice,night_actions if phase=='night' else None)
                public_lines=[]
                for line in outcome.splitlines():
                    if line.startswith('Перевірка:'):
                        if not bots_only: await bot.send_message(private,line)
                    else: public_lines.append(line)
                if styles.get(group)=='short':
                    public_lines=[line.split('. ',1)[0] if line.startswith('🕯 Жертва ночі:') else line for line in public_lines]
                result='\n'.join(public_lines)
        finally:
            if state.get('token')==token:
                state['phase_key']=None
                state['game']=None
    @router.message(Command('mafia'), F.from_user.id==owner, (F.chat.type=='private') | (F.chat.id==test_group))
    async def open_mafia(m):
        await m.answer('🎩 Nebulla Mafia · закритий стенд власника\nКаталог і тест розподілу ролей. Доступна базова симуляція партії. Реальні партії та платежі ще недоступні.',reply_markup=menu())
    @router.message(Command('game'), F.chat.type.in_({'group','supergroup'}))
    async def group_game(m):
        if m.chat.id!=test_group: return
        if state.get('task') and not state['task'].done():
            await m.answer('Партія вже триває.')
            return
        try:
            await m.bot.send_message(m.from_user.id,'🎩 Підготовка до гри.')
        except Exception:
            await m.answer('Спочатку відкрий особистий чат із ботом та натисни Start.')
            return
        old=state.get('task')
        if old and not old.done(): old.cancel()
        state['bots_only']=False
        state['player']=m.from_user.id
        state['game']=Game(ratio=state['ratio'])
        state['token']=secrets.token_hex(4)
        state['task']=asyncio.create_task(run_game(m,state['game'],state['token']))
    @router.callback_query(F.data.startswith('mafb:'))
    async def action(c):
        key=c.data.split(':',1)[1]
        if c.from_user.id!=owner and (c.from_user.id!=state.get('player') or not key.startswith(('turn:','stop:','pair:','law:','puppet:'))):
            await c.answer('Недоступно',show_alert=True)
            return
        if key.startswith(('turn:','stop:','pair:','law:','puppet:')) and c.from_user.id!=state.get('player'):
            await c.answer('Це не твоя партія',show_alert=True)
            return
        await c.answer()
        if key in ('play','testback','testrole','testcount','teststart','testbots') or key.startswith(('tr:','tc:')):
            if c.from_user.id!=owner or (c.message.chat.type!='private' and c.message.chat.id!=test_group): return
            if key=='testback':
                await c.message.edit_text('Меню Мафії',reply_markup=menu())
                return
            if key=='testrole':
                await c.message.edit_text('Обери роль. Доступні реалізовані ролі.',reply_markup=keyboard([[('🎲 Випадкова','tr:random')]]+[[(r,'tr:'+str(i))] for i,r in enumerate(test_roles)]+[[('⬅️ Назад','play')]]))
                return
            if key=='testcount':
                values=list(range(4,36))
                await c.message.edit_text('Обери загальну кількість гравців:',reply_markup=keyboard([[(str(n),'tc:'+str(n)) for n in values[i:i+4]] for i in range(0,len(values),4)]+[[('⬅️ Назад','play')]]))
                return
            if key.startswith('tr:'):
                value=key[3:]
                if value=='random': state['test_role']=None
                elif value.isdigit() and int(value)<len(test_roles): state['test_role']=test_roles[int(value)]
                else: return
            if key.startswith('tc:'):
                value=key[3:]
                if not value.isdigit() or not 4<=int(value)<=35: return
                state['test_count']=int(value)
            if key not in ('teststart','testbots'):
                await c.message.edit_text('⚙️ Налаштування партії',reply_markup=setup_menu())
                return
            try:
                game=Game(state['test_count'],None if key=='testbots' else state['test_role'],state['ratio'])
            except ValueError as exc:
                await c.message.edit_text(str(exc),reply_markup=setup_menu())
                return
            await c.message.edit_text('🎮 Тестова партія розпочинається…',reply_markup=None)
            old=state.get('task')
            if old and not old.done(): old.cancel()
            state['player']=owner
            state['bots_only']=key=='testbots'
            state['game']=game
            state['token']=secrets.token_hex(4)
            state['task']=asyncio.create_task(run_game(c.message,state['game'],state['token'],bots_only=key=='testbots'))
            return
        elif key.startswith('stop:'):
            if key.split(':',1)[1]!=state.get('token'): return
            clear_checkpoint()
            state['token']=None
            state['phase_key']=None
            state['game']=None
            task=state.get('task')
            if task: task.cancel()
            await c.message.edit_text('Гру завершено.',reply_markup=menu() if c.from_user.id==owner and c.message.chat.type=='private' else None)
            if c.from_user.id==owner and c.message.chat.type!='private':
                await c.bot.send_message(owner,'Меню Мафії',reply_markup=menu())
            return
        elif key.startswith('puppet:'):
            game=state.get('game')
            if not game or game.phase!='night' or game.roles[1]!='Ляльковод' or state.get('night_announced'): return
            phase_key,first=key[7:].rsplit(':',1)
            if phase_key!=state.get('phase_key') or c.message.chat.id!=state.get('action_chat') or not first.isdigit(): return
            first=int(first)
            choices=[i for i in game.targets() if divmod(i-5000,36)[0]==first]
            if not choices: return
            state['puppet_first']=first
            await c.message.edit_reply_markup(reply_markup=keyboard([[(game.names[divmod(i-5000,36)[1]],f'turn:{phase_key}:{i}')] for i in choices]))
            return
        elif key.startswith('law:'):
            game=state.get('game')
            if not game or game.phase!='night' or game.roles[1]!='Адвокат' or state.get('night_announced'): return
            phase_key,first=key[4:].rsplit(':',1)
            if phase_key!=state.get('phase_key') or c.message.chat.id!=state.get('action_chat'): return
            first=int(first)
            choices=[i for i in game.targets() if divmod(i-3000,16)[0]==first]
            if not choices: return
            state['lawyer_first']=first
            await c.message.edit_reply_markup(reply_markup=keyboard([[(game.action_label(1,i).split(' — ',1)[1],f'turn:{phase_key}:{i}')] for i in choices]))
            return
        elif key.startswith('pair:'):
            game=state.get('game')
            if not game or game.phase!='night' or game.roles[1]!='Репортерка' or state.get('night_announced'): return
            phase_key,first=key[5:].rsplit(':',1)
            if phase_key!=state.get('phase_key') or c.message.chat.id!=state.get('action_chat'): return
            first=int(first)
            pairs=[i for i in game.targets() if divmod(i-1000,36)[0]==first]
            if not pairs: return
            state['reporter_first']=first
            await c.message.edit_reply_markup(reply_markup=keyboard([[(game.names[divmod(i-1000,36)[1]],f'turn:{phase_key}:{i}')] for i in pairs]))
            return
        elif key.startswith('turn:'):
            game=state.get('game')
            if not game or state.get('bots_only'): return
            try:
                phase_key,target=key[5:].rsplit(':',1)
                if phase_key!=state.get('phase_key') or c.message.chat.id!=state.get('action_chat') or int(target) not in game.targets(): return
                if game.phase=='night' and state.get('night_announced'): return
                if game.phase=='night' and game.roles[1]=='Репортерка' and divmod(int(target)-1000,36)[0]!=state.get('reporter_first'): return
                if game.phase=='night' and game.roles[1]=='Адвокат' and divmod(int(target)-3000,16)[0]!=state.get('lawyer_first'): return
                if game.phase=='night' and game.roles[1]=='Ляльковод' and divmod(int(target)-5000,36)[0]!=state.get('puppet_first'): return
                state['choice']=int(target)
                if game.phase=='night':
                    state['night_announced']=True
                    # Do not correlate public role announcements with a real player's click.
            except ValueError: return
            if game.phase=='trial':
                await c.message.answer('⚖️ Голос прийнято.')
            else:
                await c.bot.send_message(c.from_user.id,'Хід прийнято. Очікуй завершення фази.')
            return
        elif c.message.chat.type!='private' and c.message.chat.id!=test_group:
            return
        elif key=='roles':
            msg='\n\n'.join(k+':\n'+', '.join(v) for k,v in ROLES.items())
        elif key=='buffs':
            msg='🎒 Каталог (ціни за гайдом, купівля ще недоступна)\n'+'\n'.join(f'{k}: {v} мафкоїнів' for k,v in BUFFS.items())+'\nАктивна роль: 1 корона'
        elif key=='mode':
            state['mode']=(state['mode']+1)%len(MODES)
            msg='Режим стенда: '+MODES[state['mode']]
        elif key=='ratio':
            state['ratio']=3
            msg='Баланс: 1 мафія на '+str(state['ratio'])+' мирних'
        elif key=='limit':
            limits=[12,25,35]
            state['limit']=limits[(limits.index(state['limit'])+1)%3]
            msg='Тестовий ліміт: '+str(state['limit'])+' (не придбаний преміум)'
        elif key=='deal':
            n=state['limit']
            roles=list(Game(n,ratio=state['ratio']).roles.values())
            msg='🧪 Симуляція (не справжня партія)\n'+'\n'.join(f'{i+1}. {r}' for i,r in enumerate(roles))
        else:
            return
        await c.message.edit_text(msg,reply_markup=menu())
    dp.include_router(router)


    # Separate multiplayer beta, preserving the existing owner sandbox.
    multi=Router(name='mafia_multiplayer')
    rooms={}
    def multi_db():
        db=sqlite3.connect(db_path)
        db.execute('CREATE TABLE IF NOT EXISTS mafia_rooms (chat INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
        return db
    def stats_db():
        db=sqlite3.connect(db_path)
        db.execute('CREATE TABLE IF NOT EXISTS mafia_stats (uid INTEGER PRIMARY KEY, name TEXT, wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0, draws INTEGER DEFAULT 0, rating INTEGER DEFAULT 1000, streak INTEGER DEFAULT 0, best INTEGER DEFAULT 0)')
        db.execute('CREATE TABLE IF NOT EXISTS mafia_role_stats (uid INTEGER, role TEXT, games INTEGER DEFAULT 0, PRIMARY KEY(uid,role))')
        db.execute('CREATE TABLE IF NOT EXISTS mafia_finished (token TEXT PRIMARY KEY)')
        return db
    def record_match(room):
        game=room['game']
        with stats_db() as db:
            if not db.execute('INSERT OR IGNORE INTO mafia_finished VALUES (?)',(room['token'],)).rowcount: return
            for i,uid in room['ids'].items():
                win=i in game.personal_winners or (game.winner=='Мафія' and game.faction(i)=='dark') or (game.winner=='Мирні' and game.faction(i)=='light')
                draw=game.winner=='Нічия' and not win
                loss=not win and not draw
                db.execute('INSERT OR IGNORE INTO mafia_stats(uid,name) VALUES (?,?)',(uid,game.names[i]))
                db.execute('UPDATE mafia_stats SET name=?,wins=wins+?,losses=losses+?,draws=draws+?,rating=MAX(0,rating+?),streak=CASE WHEN ? THEN streak+1 WHEN ? THEN 0 ELSE streak END,best=MAX(best,CASE WHEN ? THEN streak+1 ELSE streak END) WHERE uid=?',(game.names[i],int(win),int(loss),int(draw),25 if win else -15 if loss else 0,int(win),int(loss),int(win),uid))
                db.execute('INSERT INTO mafia_role_stats VALUES (?,?,1) ON CONFLICT(uid,role) DO UPDATE SET games=games+1',(uid,game.roles[i]))
    @multi.message(Command('mafiaprofile'))
    async def multi_profile(m):
        uid=m.from_user.id
        with stats_db() as db:
            row=db.execute('SELECT wins,losses,draws,rating,streak,best FROM mafia_stats WHERE uid=?',(uid,)).fetchone()
            role=db.execute('SELECT role FROM mafia_role_stats WHERE uid=? ORDER BY games DESC,role LIMIT 1',(uid,)).fetchone()
        w,l,d,r,st,b=row or (0,0,0,1000,0,0)
        achievements=[label for condition,label in [(w>=1,'Перша перемога'),(w>=10,'Ветеран'),(b>=3,'Серія з трьох перемог'),(r>=1200,'Майстер мафії')] if condition]
        await m.answer(f'🎭 Профіль Mafia\nРейтинг: {r}\nПеремоги: {w}\nПоразки: {l}\nНічиї: {d}\nСерія: {st} (рекорд {b})\nНайчастіша роль: '+(role[0] if role else '—')+'\n🏅 Досягнення: '+(', '.join(achievements) or 'поки немає'))
    @multi.message(Command('mafiatop'))
    async def multi_top(m):
        with stats_db() as db:
            rows=db.execute('SELECT name,rating,wins FROM mafia_stats ORDER BY rating DESC,wins DESC,uid LIMIT 10').fetchall()
        await m.answer('🏆 Рейтинг Nebulla Mafia\n'+('\n'.join(f'{i}. {name} — {rating} ({wins} перемог)' for i,(name,rating,wins) in enumerate(rows,1)) or 'Поки немає завершених партій.'))
    def save_room(group,room):
        data={k:v for k,v in room.items() if k not in ('task','game','phase_token','options','choices','join_markup','vote_messages')}
        data['game']=vars(room['game']) if room['game'] is not None else None
        with multi_db() as db:
            db.execute('INSERT OR REPLACE INTO mafia_rooms VALUES (?,?)',(group,json.dumps(pack(data))))
    def delete_room(group):
        with multi_db() as db: db.execute('DELETE FROM mafia_rooms WHERE chat=?',(group,))
    async def restore_multi(bot, **kwargs):
        with multi_db() as db: rows=db.execute('SELECT chat,payload FROM mafia_rooms').fetchall()
        for group,payload in rows:
            room=unpack(json.loads(payload))
            if room['game'] is None:
                room['starting']=False
                me=await bot.get_me()
                room['join_markup']=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Приєднатися',url=f"https://t.me/{me.username}?start=mafia_{room['token']}")]])
                room['deadline']=time.monotonic()+max(15,room.get('deadline_wall',time.time()+120)-time.time())
                rooms[group]=room
                await refresh_lobby(bot,group,room)
                asyncio.create_task(lobby_timer(bot,group,room))
                continue
            game=Game.__new__(Game)
            vars(game).update(room['game'])
            room['game']=game
            rooms[group]=room
            room['task']=asyncio.create_task(multi_run(bot,group,room,restored=True))
    multi.startup.register(restore_multi)
    def mk(rows):
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t,callback_data=k)] for t,k in rows])
    def lobby_text(room):
        return '🎭 Починається реєстрація на гру в Мафію!\n\nГравці ('+str(len(room['users']))+'/35):\n'+player_quote([f'{i}. '+player_link(name,uid) for i,(uid,name) in enumerate(room['users'].items(),1)],html=True)
    async def refresh_lobby(bot,group,room,closed=None):
        try:
            await bot.edit_message_text(chat_id=group,message_id=room['message_id'],text=lobby_text(room)+(('\n'+escape(closed)) if closed else ''),parse_mode='HTML',reply_markup=None if closed else room['join_markup'])
        except Exception: pass
    async def start_lobby(bot,group,room):
        if rooms.get(group) is not room or room.get('starting'): return
        room['starting']=True
        if len(room['users'])<4:
            rooms.pop(group,None)
            delete_room(group)
            await refresh_lobby(bot,group,room,'Недостатньо гравців (мінімум 4).')
            return
        game=Game(len(room['users']),ratio=3)
        game.multiplayer=True
        room['game']=game
        room['ids']=dict(enumerate(room['users'],1))
        game.names={i:room['users'][u] for i,u in room['ids'].items()}
        room.pop('join_markup',None)
        save_room(group,room)
        await refresh_lobby(bot,group,room,'Реєстрацію завершено. Починаємо гру!')
        room['task']=asyncio.create_task(multi_run(bot,group,room))
    async def lobby_timer(bot,group,room):
        next_notice=time.monotonic()+30
        while rooms.get(group) is room and not room.get('starting'):
            now=time.monotonic()
            if now>=room['deadline']:
                await start_lobby(bot,group,room); return
            if now>=next_notice:
                next_notice+=30
                remaining=max(1,int(room['deadline']-now+.999))
                try: await bot.send_message(group,f'⏳ До кінця реєстрації залишилось {remaining} с.')
                except Exception: pass
            await asyncio.sleep(.25)
    @multi.message(Command('mafiagame'), F.chat.type.in_({'group','supergroup'}))
    async def multi_open(m):
        if m.chat.id!=test_group and m.from_user.id!=owner: return
        if m.chat.id in rooms:
            await m.answer('Партія або набір уже відкриті.'); return
        token=secrets.token_hex(5)
        me=await m.bot.get_me()
        if m.chat.id in rooms: return
        markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Приєднатися',url=f'https://t.me/{me.username}?start=mafia_{token}')]])
        room={'token':token,'host':m.from_user.id,'users':{},'game':None,'title':m.chat.title or str(m.chat.id),'deadline':time.monotonic()+120,'deadline_wall':time.time()+120,'join_markup':markup}
        rooms[m.chat.id]=room
        try:
            msg=await m.answer(lobby_text(room),reply_markup=markup,parse_mode='HTML')
            room['message_id']=msg.message_id
            save_room(m.chat.id,room)
        except Exception:
            rooms.pop(m.chat.id,None); raise
        asyncio.create_task(lobby_timer(m.bot,m.chat.id,room))
    @multi.message(Command('start'), F.chat.type=='private', F.text.regexp(r'^/start(?:@\\w+)? mafia_[0-9a-f]{10}$'))
    async def lobby_join(m):
        token=m.text.split()[-1][6:]
        entry=next(((g,r) for g,r in rooms.items() if r['token']==token),None)
        if not entry:
            await m.answer('Реєстрацію завершено.'); return
        group,room=entry
        uid=m.from_user.id
        if len(room['users'])>=35 and uid not in room['users']:
            await m.answer('Максимальна кількість гравців (35) уже набрана.'); return
        if room.get('starting') or time.monotonic()>=room['deadline']:
            await m.answer('Реєстрацію завершено.'); return
        room['users'][uid]=m.from_user.full_name[:60]
        save_room(group,room)
        full=len(room['users'])>=35
        if full:
            await start_lobby(m.bot,group,room)
        else:
            await refresh_lobby(m.bot,group,room)
        await m.answer('Вас зареєстровано на гру в чаті '+room['title']+'.',parse_mode=None)
    async def lobby_admin(m,room):
        if m.from_user.id==room['host'] and room['game'] is None: return True
        member=await m.bot.get_chat_member(m.chat.id,m.from_user.id)
        return member.status in ('administrator','creator')
    @multi.message(Command('extend'), F.chat.type.in_({'group','supergroup'}))
    async def lobby_extend(m):
        room=rooms.get(m.chat.id)
        if not room or room.get('starting') or not await lobby_admin(m,room): return
        if rooms.get(m.chat.id) is not room or room.get('starting'): return
        room['deadline']+=30
        room['deadline_wall']=time.time()+max(0,room['deadline']-time.monotonic())
        save_room(m.chat.id,room)
        await refresh_lobby(m.bot,m.chat.id,room)
        await m.answer('⏳ Реєстрацію продовжено на 30 секунд.')
    @multi.message(Command('stop'), F.chat.type.in_({'group','supergroup'}))
    async def lobby_stop(m):
        room=rooms.get(m.chat.id)
        if not room or not await lobby_admin(m,room): return
        if rooms.get(m.chat.id) is not room: return
        if room['game'] is None:
            room['starting']=True
            rooms.pop(m.chat.id,None)
            delete_room(m.chat.id)
            await refresh_lobby(m.bot,m.chat.id,room,'Реєстрацію скасовано.')
        else:
            room['task'].cancel()
            delete_room(m.chat.id)
            rooms.pop(m.chat.id,None)
            await m.answer('Гру зупинено адміністратором.')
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
        if action in ('v','p') and len(parts)==5 and room.get('phase_token')==parts[3] and c.message.chat.id==uid:
            i=next((i for i,u in room.get('ids',{}).items() if u==uid),None)
            if i is None or i not in room.get('options',{}):
                await c.answer('Хід недоступний.'); return
            options=room['options'][i]
            try: value=int(parts[4])
            except ValueError: return
            if action=='p':
                if value<0 or value>=len(options): return
                await c.answer()
                await c.message.edit_reply_markup(reply_markup=multi_keys(room,i,value))
            elif value in options:
                room['choices'][i]=value
                await c.answer('Хід прийнято.')
                await refresh_votes(c.bot,group,room)
    @multi.message(Command('lastword'), F.chat.type=='private')
    async def multi_lastword(m):
        uid=m.from_user.id
        eligible=[(group,room) for group,room in rooms.items() if uid in room.get('lastword_pending',{})]
        if len(eligible)!=1:
            await m.answer('Немає однозначно доступного останнього слова.'); return
        group,room=eligible[0]
        body=(m.text or '').partition(' ')[2].strip()
        if not body or len(body)>500:
            await m.answer('Використай /lastword текст (до 500 символів).'); return
        if uid not in room['lastword_pending']: return
        name=room['lastword_pending'].pop(uid)
        await m.bot.send_message(group,'🕯 Останнє слово — '+name+':\n'+body,parse_mode=None)
        await m.answer('Останнє слово надіслано.')
    async def lastwords(bot,group,room,dead):
        game=room['game']
        room['lastword_pending']={room['ids'][i]:game.names[i] for i in dead}
        for uid in list(room['lastword_pending']):
            try: await bot.send_message(uid,'🕯 Маєш 30 секунд на останнє слово. Напиши /lastword твій текст')
            except Exception: room['lastword_pending'].pop(uid,None)
        deadline=asyncio.get_running_loop().time()+30
        while room['lastword_pending'] and asyncio.get_running_loop().time()<deadline:
            await asyncio.sleep(.25)
        room.pop('lastword_pending',None)
    def multi_keys(room,i,offset=0):
        game=room['game']; opts=room['options'][i]; phase=game.phase
        prefix=room['token']+':'+room['phase_token']+':'
        labels={0:'Ні',1:'Так',2:'Скасувати вирок',3:'Повторне голосування'}
        rows=[((game.action_label(i,j) if phase=='night' else labels[j] if phase=='trial' else ('Стати Доном' if j else 'Залишитися Вдовою') if phase=='inherit' else game.names[j])[:80],'mafm:v:'+prefix+str(j)) for j in opts[offset:offset+20]]
        if offset: rows.append(('⬅️','mafm:p:'+prefix+str(max(0,offset-20))))
        if offset+20<len(opts): rows.append(('➡️','mafm:p:'+prefix+str(offset+20)))
        return mk(rows)
    async def refresh_votes(bot,group,room):
        game=room['game']
        phase=game.phase
        for i,msg in room.get('vote_messages',{}).items():
            if phase=='night' and game.roles[i] in ('Дон','Мафія'):
                votes=Counter(v for actor,v in room['choices'].items() if game.roles[actor] in ('Дон','Мафія'))
                label='🌙 Голосування темної сторони: вибір спільної нічної жертви'
                lines=[player_link(game.names[j],room['ids'][j])+': '+str(n) for j,n in votes.most_common()]
            elif phase in ('vote','trial'):
                votes=Counter(room['choices'].values())
                label='🗳 Денне голосування: вибір підозрюваного' if phase=='vote' else '⚖️ Суд: чи вигнати підозрюваного?'
                lines=[(player_link(game.names[j],room['ids'][j]) if phase=='vote' else {0:'Ні',1:'Так',2:'Скасувати',3:'Повторити'}.get(j,str(j)))+': '+str(n) for j,n in votes.most_common()]
            else: continue
            try: await bot.edit_message_text(chat_id=room['ids'][i],message_id=msg,text=label+'\\nГолоси:\\n'+('\\n'.join(lines) or 'Поки немає'),reply_markup=multi_keys(room,i),parse_mode='HTML')
            except Exception: pass
    async def multi_run(bot,group,room,restored=False):
        game=room['game']; ids=room['ids']; missed=room.setdefault('missed',Counter())
        game.multiplayer=True
        completed=False
        try:
            save_room(group,room)
            if restored: await bot.send_message(group,'🔄 Партію відновлено з початку останньої фази.')
            for i,uid in (ids.items() if not restored else []):
                await bot.send_message(uid,role_card(game.roles[i]))
                if game.roles[i] in ('Дон','Мафія','Адвокат','Чорна вдова'):
                    allies=[player_link(game.names[j],ids[j])+' — '+escape(game.roles[j]) for j in game.alive-{i} if game.dark(j) and game.roles[j]!='Провокатор']
                    await bot.send_message(uid,'Союзники:\n'+player_quote(allies,html=True),parse_mode='HTML')
                if i in game.contracts:
                    await bot.send_message(uid,'Контракт: '+game.names[game.contracts[i]])
                if i in game.puppet_goals:
                    await bot.send_message(uid,'Цілі:\n'+player_quote([player_link(game.names[j],ids[j]) for j in game.puppet_goals[i]],html=True),parse_mode='HTML')
            while not game.winner:
                save_room(group,room)
                phase=game.phase
                duration={'night':60,'day':45,'vote':40,'trial':30,'inherit':20,'sabotage':20}[phase]
                room['phase_token']=secrets.token_hex(4)
                room['choices']={}
                options={}
                for i in game.alive:
                    opts=game.night_targets(i) if phase=='night' else sorted(game.alive-{i}) if phase=='vote' else ([0,1]+([2,3] if game.roles[i]=='Дипломат' and i not in game.diplomat_used else [])) if phase=='trial' and i!=game.accused else []
                    if opts: options[i]=opts
                if phase in ('inherit','sabotage'):
                    options={game.special_actor: [0,1] if phase=='inherit' else sorted(game.alive)}
                room['options']=options
                label={'night':'🌙 Ніч','day':'☀️ День','vote':'🗳 Голосування','trial':'⚖️ Суд: '+game.names.get(game.accused,''),'inherit':'Очікуємо рішення щодо спадкування','sabotage':'💥 Диверсант обирає жертву'}[phase]
                await bot.send_message(group,f'{escape(label)} {game.round} — {duration} с\nЖиві:\n'+player_quote([f'{i}. '+player_link(game.names[i],ids[i]) for i in sorted(game.alive)],html=True),parse_mode='HTML')
                room['vote_messages']={}
                for i in options:
                    try:
                        prompt='🌙 Голосування темної сторони: вибір спільної нічної жертви' if phase=='night' and game.roles[i] in ('Дон','Мафія') else '🗳 Денне голосування: вибір підозрюваного' if phase=='vote' else '⚖️ Суд: чи вигнати підозрюваного?' if phase=='trial' else label
                        msg=await bot.send_message(ids[i],prompt,reply_markup=multi_keys(room,i))
                        room['vote_messages'][i]=msg.message_id
                    except Exception: pass
                deadline=asyncio.get_running_loop().time()+duration
                while asyncio.get_running_loop().time()<deadline:
                    if phase!='day' and options.keys()<=room['choices'].keys(): break
                    await asyncio.sleep(.25)
                choices=dict(room['choices']); room['phase_token']=None
                for i in options:
                    missed[i]=0 if i in choices else missed[i]+1
                    if missed[i]>=3 and phase not in ('inherit','sabotage'):
                        game.alive.discard(i)
                        await bot.send_message(group,game.names[i]+' вибув через AFK.')
                    elif missed[i]:
                        try: await bot.send_message(ids[i],f'⚠️ Пропущено ходів: {missed[i]}/3')
                        except Exception: pass
                if phase not in ('inherit','sabotage'): game.check()
                if game.winner: break
                old_roles=dict(game.roles)
                alive_before=set(game.alive)
                result=game.advance(choices.get(game.special_actor) if phase in ('inherit','sabotage') else None,night_actions=choices if phase=='night' else None,ballots_by_player=choices if phase=='vote' else None,trial_by_player=choices if phase=='trial' else None)
                for actor,messages in game.private_results.items():
                    if actor in ids:
                        try: await bot.send_message(ids[actor],'\n'.join(messages))
                        except Exception: pass
                public=[line for line in result.splitlines() if not line.startswith('Перевірка:')]
                if public: await bot.send_message(group,'\n'.join(public))
                dead=alive_before-game.alive
                if dead: await lastwords(bot,group,room,dead)
                for i in ids:
                    if old_roles[i]!=game.roles[i]:
                        await bot.send_message(ids[i],role_card(game.roles[i]))
            save_room(group,room)
            record_match(room)
            await bot.send_message(group,'🏆 '+escape(str(game.winner))+'\n'+player_quote([player_link(game.names[i],ids[i])+' — '+escape(game.roles[i]) for i in ids],html=True),parse_mode='HTML')
            completed=True
        except Exception:
            await bot.send_message(group,'⚠️ Помилка партії. Мультиплеєр перебуває у тестуванні.')
            raise
        finally:
            if completed: delete_room(group)
            rooms.pop(group,None)
    async def mafia_start_middleware(handler,event,data):
        if getattr(getattr(event,'chat',None),'type',None)=='private':
            parts=(getattr(event,'text',None) or '').split()
            if len(parts)==2 and parts[0].split('@')[0]=='/start' and parts[1].startswith('mafia_'):
                await lobby_join(event)
                return
        return await handler(event,data)
    dp.message.outer_middleware(mafia_start_middleware)
    dp.include_router(multi)
