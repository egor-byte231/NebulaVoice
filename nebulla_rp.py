import asyncio
import html
import json
import random
import re
import sqlite3
import time
from pathlib import Path
from aiogram import F
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile

RP_PHOTOS = {"обійняти":"hug.jpg","цьом":"cheek.jpg","погладити":"pat.jpg","поцілувати":"kiss.jpg","потиснути руку":"handshake.jpg","полоскотати":"tickle.jpg","нагодувати":"feed.jpg","подарувати квіти":"flowers.jpg","фліртувати":"flirt.jpg","воскресити":"revive.jpg","притиснути":"hold.jpg","взяти":"take.jpg","зігріти":"warm.jpg","лайкнути":"like.jpg","дати пять":"highfive.jpg","вибач":"sorry.jpg","привіт":"congratulate.jpg","дякую":"thanks.jpg","пригорнутися":"cuddle.jpg","поніжитись":"snuggle.jpg","масаж":"massage.jpg","спокусити":"seduce.jpg","посидіти під пледом":"blanket.jpg","засосати":"makeout.jpg","вкусити":"bite.jpg","дати ляпаса":"slap.jpg","копнути":"kick.jpg","вбити":"kill.jpg","отруїти":"poison.jpg","викрасти":"kidnap.jpg","здати в дурдом":"hospital.jpg","кусь":"nom.jpg","ударити":"hit.jpg","шльопнути":"spank.jpg","заткнути":"silence.jpg","посваритись":"argue.jpg","плюнути":"spit.jpg","послати":"dismiss.jpg","покарати":"punish.jpg","зморозити":"freeze.jpg","проклясти":"curse.jpg","закопати":"bury.jpg","повісити":"hang.jpg","застрелити":"shoot.jpg","задушити":"choke.jpg","налякати":"scare.jpg","відпиздити":"beat.jpg","втопити":"drown.jpg","спалити":"burn.jpg","зв'язати":"tie.jpg","каструвати":"castrate.jpg","взяти в рабство":"enslave.jpg","здати на органи":"organs.jpg","потанцювати":"dance.jpg","випити":"drink.jpg","добраніч":"goodnight.jpg","добрий ранок":"goodmorning.jpg","покурити":"smoke.jpg","поспати":"sleep.jpg","прийняти ванну":"bath.jpg","мур":"purr.jpg","прогулятися":"walk.jpg","пук":"fart.jpg","заплакати":"cry.jpg"}
RP_PHOTO_DIR = Path(__file__).resolve().parent / 'rp_photos'

def rp_photo_path(name):
    return RP_PHOTO_DIR / RP_PHOTOS[name] if name in RP_PHOTOS else None

RP_TTL = 24 * 60 * 60
CHAT = -1003926014033
ACTIONS = [["обійняти","обнять","🤗","ніжно обіймає","цьом"],["цьом","чмок","😘","дарує цьом","обійняти"],["погладити","погладить","🥰","ніжно гладить по голові","обійняти"],["поцілувати","поцеловать","💋","дарує поцілунок","цьом"],["потиснути руку","пожать руку","🤝","тисне руку","потиснути руку"],["полоскотати","пощекотать","😂","лоскоче","вкусити"],["нагодувати","накормить","🍕","пригощає піцою","потиснути руку"],["подарувати квіти","подарить цветы","💐","дарує квіти","обійняти"],["фліртувати","флиртовать","😏","загадково підморгує","цьом"],["вкусити","укусить","🦷","кусає","полоскотати"],["дати ляпаса","дать пощёчину","👋","дає ляпаса","копнути"],["копнути","пнуть","🦵","дає копняка","дати ляпаса"],["вбити","убить","☠️","відправляє на той світ","воскресити"],["отруїти","отравить","🧪","отруює","воскресити"],["воскресити","воскресить","✨","повертає до життя","обійняти"],["викрасти","похитить","🚐","викрадає","воскресити"],["здати в дурдом","сдать в дурдом","🏥","відправляє до психлікарні","копнути"],["потанцювати","потанцевать","💃","запрошує на танець","обійняти"],["випити","выпить","🍻","піднімає келих за дружбу","потиснути руку"],["добраніч","спокойной ночи","🌙","бажає солодких снів","обійняти"]]
ACTIONS += [["притиснути","прижать","🤗","притискає до себе","обійняти"],["взяти","взять","🤝","бере за руку","обійняти"],["зігріти","согреть","🧣","зігріває","обійняти"],["лайкнути","лайкнуть","👍","ставить лайк","обійняти"],["дати пять","дать пять","✋","дає п’ять","обійняти"],["вибач","прости","🙏","просить вибачення","обійняти"],["привіт","привет","👋","привітався(-лася) з","обійняти"],["дякую","спасибо","💛","дякує","обійняти"],["пригорнутися","прижаться","🤗","пригортається","обійняти"],["поніжитись","понежиться","🥰","ніжиться поруч","обійняти"],["масаж","массаж","💆","робить масаж","обійняти"],["добрий ранок","доброе утро","☀️","бажає доброго ранку","обійняти"],["кусь","кусь","🦷","кусає","обійняти"],["ударити","ударить","👊","ударяє","обійняти"],["шльопнути","шлёпнуть","👋","шльопає","обійняти"],["заткнути","заткнуть","🤫","просить замовкнути","обійняти"],["посваритись","поссориться","😤","свариться","обійняти"],["плюнути","плюнуть","💦","плює","обійняти"],["послати","послать","🙄","посилає","обійняти"],["налякати","напугать","😱","лякає","обійняти"],["відпиздити","отпиздить","👊","відпизджує","обійняти"],["покарати","наказать","⚡","карає","обійняти"],["зморозити","заморозить","❄️","заморожує","обійняти"],["заплакати","заплакать","😢","плаче поруч","обійняти"],["проклясти","проклясть","🔮","проклинає","обійняти"],["спокусити","соблазнить","🌹","зачаровує","обійняти"],["задушити","задушить","☠️","душить","обійняти"],["втопити","утопить","🌊","топить","обійняти"],["спалити","сжечь","🔥","спалює","обійняти"],["закопати","закопать","🪦","закопує","обійняти"],["повісити","повесить","☠️","вішає","обійняти"],["застрелити","застрелить","💥","стріляє","обійняти"],["покурити","покурить","🚬","запрошує покурити","обійняти"],["поспати","поспать","💤","засинає поруч","обійняти"],["прийняти ванну","принять ванну","🛁","готує ванну","обійняти"],["мур","мур","🐈","муркоче","обійняти"],["посидіти під пледом","посидеть под пледом","🧣","ділить плед","обійняти"],["прогулятися","прогуляться","🚶","запрошує на прогулянку","обійняти"],["пук","пук","💨","пукає поруч","обійняти"],["засосати","засосать","💋","цілує","обійняти"],["зв'язати","связать","🪢","зв’язує","обійняти"],["каструвати","кастрировать","✂️","каструє","обійняти"],["взяти в рабство","взять в рабство","⛓️","бере в полон","обійняти"],["здати на органи","сдать на органы","🏥","здає на органи","обійняти"]]
PHRASES = {"обійняти":"{a} ніжно обіймає {b}","цьом":"{a} цілує {b} у щічку","погладити":"{a} гладить {b} по голові","поцілувати":"{a} цілує {b}","потиснути руку":"{a} тисне руку користувачу {b}","полоскотати":"{a} лоскоче {b}","нагодувати":"{a} пригощає {b} піцою","подарувати квіти":"{a} дарує квіти користувачу {b}","фліртувати":"{a} фліртує з користувачем {b}","вкусити":"{a} кусає {b}","дати ляпаса":"{a} дає ляпаса користувачу {b}","копнути":"{a} дає копняка користувачу {b}","вбити":"{a} відправляє {b} на той світ","отруїти":"{a} отруює {b}","воскресити":"{a} повертає {b} до життя","викрасти":"{a} викрадає {b}","здати в дурдом":"{a} відправляє {b} до психлікарні","потанцювати":"{a} запрошує {b} на танець","випити":"{a} піднімає келих разом із користувачем {b}","добраніч":"{a} бажає солодких снів користувачу {b}","притиснути":"{a} притискає {b} до себе","взяти":"{a} бере {b} за руку","зігріти":"{a} зігріває {b}","лайкнути":"{a} ставить лайк користувачу {b}","дати пять":"{a} дає п’ять користувачу {b}","вибач":"{a} просить вибачення у користувача {b}","привіт":"{a} привітався(-лася) з {b}","дякую":"{a} дякує користувачу {b}","пригорнутися":"{a} пригортається до користувача {b}","поніжитись":"{a} ніжиться поруч із користувачем {b}","масаж":"{a} робить масаж користувачу {b}","добрий ранок":"{a} бажає доброго ранку користувачу {b}","кусь":"{a} кусає {b}","ударити":"{a} ударяє {b}","шльопнути":"{a} шльопає {b}","заткнути":"{a} просить {b} замовкнути","посваритись":"{a} свариться з користувачем {b}","плюнути":"{a} плює в бік користувача {b}","послати":"{a} посилає {b} геть","налякати":"{a} лякає {b}","відпиздити":"{a} відпизджує {b}","покарати":"{a} карає {b}","зморозити":"{a} заморожує {b}","заплакати":"{a} плаче поруч із користувачем {b}","проклясти":"{a} проклинає {b}","спокусити":"{a} зачаровує {b}","задушити":"{a} душить {b}","втопити":"{a} топить {b}","спалити":"{a} спалює {b}","закопати":"{a} закопує {b}","повісити":"{a} вішає {b}","застрелити":"{a} стріляє в користувача {b}","покурити":"{a} запрошує {b} покурити","поспати":"{a} засинає поруч із користувачем {b}","прийняти ванну":"{a} готує ванну для користувача {b}","мур":"{a} муркоче поруч із користувачем {b}","посидіти під пледом":"{a} ділить плед із користувачем {b}","прогулятися":"{a} запрошує {b} на прогулянку","пук":"{a} пукає поруч із користувачем {b}","засосати":"{a} цілує {b}","зв'язати":"{a} зв’язує {b}","каструвати":"{a} каструє {b}","взяти в рабство":"{a} бере {b} в полон","здати на органи":"{a} здає {b} на органи"}
ALIASES = {alias: i for i, row in enumerate(ACTIONS) for alias in row[:2]}
NEGATIVE = set(["вкусити","дати ляпаса","копнути","вбити","отруїти","викрасти","здати в дурдом","кусь","ударити","шльопнути","заткнути","посваритись","плюнути","послати","налякати","відпиздити","покарати","зморозити","проклясти","задушити","втопити","спалити","закопати","повісити","застрелити","зв'язати","каструвати","взяти в рабство","здати на органи"])
NEUTRAL = set(["потанцювати","випити","добраніч","добрий ранок","покурити","поспати","прийняти ванну","прогулятися","пук","мур","заплакати"])
def category(name):
    return 'negative' if name in NEGATIVE else 'neutral' if name in NEUTRAL else 'positive'
CONTROL = {'!рп','!rp','!вимкнути рп','!увімкнути рп','!ігнор рп','!зняти ігнор рп'}
PATTERN = re.compile(r'^('+'|'.join(re.escape(x) for x in sorted(ALIASES,key=len,reverse=True))+r')(?:\s+(@[a-zA-Z0-9_]{5,32}))?$',re.I)
def db():
    c=sqlite3.connect('nebulla_rp.sqlite3')
    c.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value INTEGER)')
    c.execute('CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT, name TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS pending_actions_v2 (message_id TEXT PRIMARY KEY, created REAL NOT NULL, payload TEXT NOT NULL)')
    return c
def setting(key, default=0):
    with db() as c:
        row=c.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        return row[0] if row else default
def put(key,value):
    with db() as c:
        c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(key,value))
def remember(u):
    if u and not u.is_bot:
        with db() as c:
            c.execute('INSERT OR REPLACE INTO users VALUES (?,?,?)',(u.id,(u.username or '').lower(),u.full_name))
def link(uid,name):
    return '<a href="tg://user?id='+str(uid)+'">'+html.escape(name)+'</a>'
def install(dp):
    cooldown={}
    async def owned_photo(uid,name):
        try:
            from nebulla_social import selected_rp_photo
            return await selected_rp_photo(uid,name)
        except Exception:
            return None
    lock=asyncio.Lock()
    @dp.message.outer_middleware()
    async def rp_observe(handler,event,data):
        if event.chat.type in ('group','supergroup'):
            remember(event.from_user)
            if event.reply_to_message:
                remember(event.reply_to_message.from_user)
        return await handler(event,data)
    def matches(m):
        return bool(m.text and (m.text.strip().lower() in CONTROL or PATTERN.fullmatch(m.text.strip())))
    async def send(bot,chat_id,actor,target,i,history=()):
        row=ACTIONS[i]
        a,b=link(*actor),link(*target)
        phrase=PHRASES[row[0]].format(a=a,b=b)+'.'
        pool=[k for k,x in enumerate(ACTIONS) if category(x[0])==category(row[0]) and k!=i and x[0]!='кусь']
        recent={k for pair in history[-10:] for k in pair}
        fresh=[k for k in pool if k not in recent]
        if len(fresh)<2:
            older=[k for k in pool if k not in fresh]
            random.shuffle(older)
            older.sort(key=lambda k: max((n for n,pair in enumerate(history) if k in pair),default=-1))
            fresh+=older[:2-len(fresh)]
        choices=tuple(random.sample(fresh,2))
        keys=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=ACTIONS[j][2]+' '+ACTIONS[j][0],callback_data=f'rp:{j}') for j in choices]])
        photo=await owned_photo(actor[0],row[0])
        if photo:
            msg=await bot.send_photo(chat_id,FSInputFile(photo),caption=row[2]+' '+phrase,parse_mode='HTML',reply_markup=keys)
        else:
            msg=await bot.send_message(chat_id,row[2]+' '+phrase,parse_mode='HTML',reply_markup=keys)
        now=time.time()
        with db() as conn:
            conn.execute('DELETE FROM pending_actions_v2 WHERE created<=?',(now-RP_TTL,))
            conn.execute('INSERT OR REPLACE INTO pending_actions_v2 VALUES (?,?,?)',(str(chat_id)+':'+str(msg.message_id),now,json.dumps((actor,target,choices,now,(*history[-9:],choices)),ensure_ascii=False)))
    @dp.message(F.chat.type.in_({'group','supergroup'}),F.text,matches)
    async def rp_message(m):
        u=m.from_user
        if not u or u.is_bot or m.sender_chat: return
        raw=m.text.strip().lower()
        if raw in CONTROL:
            if raw in ('!рп','!rp'):
                return await m.answer('🎭 Nebulla RP — '+str(len(ACTIONS))+' дій\n\n'+'\n'.join(x[2]+' '+x[0]+' / '+x[1] for x in ACTIONS)+'\n\nВідповідай на повідомлення або додай @username.')
            if raw in ('!ігнор рп','!зняти ігнор рп'):
                put('ignore:'+str(u.id),int(raw=='!ігнор рп'))
                return await m.answer('Налаштування збережено.')
            member=await m.bot.get_chat_member(m.chat.id,u.id)
            if member.status not in ('administrator','creator'): return await m.answer('Лише адміністратор.')
            put('disabled:'+str(m.chat.id),int(raw=='!вимкнути рп'))
            return await m.answer('RP вимкнено.' if setting('disabled:'+str(m.chat.id)) else 'RP увімкнено.')
        if setting('disabled:'+str(m.chat.id)): return
        match=PATTERN.fullmatch(raw)
        if not match: return
        i=ALIASES[match.group(1)]
        target=None
        if match.group(2):
            with db() as c:
                rows=c.execute('SELECT id,name FROM users WHERE username=?',(match.group(2)[1:],)).fetchall()
            if len(rows)==1:
                try:
                    member=await m.bot.get_chat_member(m.chat.id,rows[0][0])
                    if member.status not in ('left','kicked') and not member.user.is_bot and (member.user.username or '').lower()==match.group(2)[1:]:
                        target=(member.user.id,member.user.full_name)
                except Exception: pass
        elif m.reply_to_message and m.reply_to_message.from_user and not m.reply_to_message.from_user.is_bot and not m.reply_to_message.sender_chat:
            v=m.reply_to_message.from_user
            target=(v.id,v.full_name)
        if not target: return await m.answer('Відповідай на повідомлення учасника або вкажи відомий @username.')
        if target[0]==u.id: return
        if setting('ignore:'+str(target[0])): return await m.answer('Цей учасник вимкнув RP-дії щодо себе.')
        now=time.monotonic()
        if now-cooldown.get(u.id,-100)<3: return
        cooldown[u.id]=now
        await send(m.bot,m.chat.id,(u.id,u.full_name),target,i)
    @dp.callback_query(F.data.startswith('rp:'))
    async def rp_callback(c):
        if not c.message or c.message.chat.type not in ('group','supergroup'): return await c.answer('Недоступно.',show_alert=True)
        async with lock:
            with db() as conn:
                stored=conn.execute('SELECT payload FROM pending_actions_v2 WHERE message_id=?',(str(c.message.chat.id)+':'+str(c.message.message_id),)).fetchone()
            item=json.loads(stored[0]) if stored else None
            if not item:
                if time.time()-c.message.date.timestamp()>=RP_TTL:
                    return await c.answer('Дія застаріла.',show_alert=True)
                return await c.answer('Дія вже використана або створена до оновлення.',show_alert=True)
            if time.time()-item[3]>=RP_TTL: return await c.answer('Дія застаріла.',show_alert=True)
            actor,target,choices,_,history=item
            if c.from_user.id!=target[0]: return await c.answer('Ця кнопка для іншого учасника.',show_alert=True)
            if setting('disabled:'+str(c.message.chat.id)) or setting('ignore:'+str(actor[0])): return await c.answer('Дія недоступна.',show_alert=True)
            if c.data not in {f'rp:{k}' for k in choices}: return await c.answer()
            j=int(c.data.split(':')[1])
            now=time.monotonic()
            if now-cooldown.get(target[0],-100)<3: return await c.answer('Зачекай 3 секунди.')
            cooldown[target[0]]=now
            with db() as conn:
                conn.execute('DELETE FROM pending_actions_v2 WHERE message_id=?',(str(c.message.chat.id)+':'+str(c.message.message_id),))
        await c.answer()
        await c.message.edit_reply_markup(reply_markup=None)
        await send(c.bot,c.message.chat.id,target,actor,j,history)
