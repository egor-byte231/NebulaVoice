"""Per-group internal administrator hierarchy."""
import asyncio
import html
import logging
import os
import re
import sqlite3
import time
from contextlib import closing
from aiogram import F

TEST_CHAT=-1003926014033

def enabled(chat):
    return isinstance(chat,int) and chat<0 and (chat==TEST_CHAT or os.getenv('NEBULLA_ADMIN_GLOBAL','1')=='1')
from weakref import WeakValueDictionary
_chat_locks = WeakValueDictionary()
FAST_ACTIONS = {'!бан','!розбан','!мут','!розмут'}

def chat_lock(chat):
    return _chat_locks.setdefault(chat, asyncio.Lock())

COMMAND=re.compile(r'^(?:[+-]адм[іи]н(?:\s|$)|!?адм[іи]н\s+(?:[0-5](?:\s|$)|@[A-Za-z0-9_]{5,32}\s+[0-5](?:\s|$)))',re.I)
NAME=re.compile(r'^@[A-Za-z0-9_]{5,32}$')
def schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS nebulla_admin_levels(chat INTEGER NOT NULL,user_id INTEGER NOT NULL,level INTEGER NOT NULL CHECK(level BETWEEN 1 AND 5),updated INTEGER NOT NULL,PRIMARY KEY(chat,user_id))')
    db.execute('CREATE TABLE IF NOT EXISTS nebulla_admin_level_log(id INTEGER PRIMARY KEY,chat INTEGER,actor INTEGER,target INTEGER,old_level INTEGER,new_level INTEGER,created INTEGER)')
    db.execute('CREATE TABLE IF NOT EXISTS nebulla_chat_owner(chat INTEGER PRIMARY KEY,user_id INTEGER NOT NULL)')
    db.commit()

async def sync_chat_owner(bot, chat):
    """Use the live Telegram owner, never a cached or assigned level 5."""
    if not enabled(chat): return
    admins = await bot.get_chat_administrators(chat)
    owners = [m.user.id for m in admins if m.status == 'creator']
    if len(owners) != 1:
        raise RuntimeError('Cannot verify current Telegram owner')
    uid = owners[0]
    with closing(sqlite3.connect('state.db',timeout=5)) as db:
        schema(db)
        with db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT user_id FROM nebulla_chat_owner WHERE chat=?',(chat,)).fetchone()
            if row and row[0] != uid:
                previous = row[0]
                db.execute('DELETE FROM nebulla_admin_levels WHERE chat=? AND user_id=?',(chat,previous))
                db.execute('INSERT INTO nebulla_admin_level_log(chat,actor,target,old_level,new_level,created) VALUES (?,?,?,?,?,?)',(chat,uid,previous,5,0,int(time.time())))
                logging.info('Telegram owner changed chat=%s old=%s new=%s',chat,previous,uid)
            # Never retain a manual rank underneath the owner's automatic rank.
            db.execute('DELETE FROM nebulla_admin_levels WHERE chat=? AND user_id=?',(chat,uid))
            if not row or row[0] != uid:
                db.execute('INSERT OR REPLACE INTO nebulla_chat_owner VALUES (?,?)',(chat,uid))
    return uid

async def owner_membership_changed(event):
    """Handle transfers even if the previous owner was never cached."""
    if not enabled(event.chat.id): return
    old,new = event.old_chat_member,event.new_chat_member
    if old.status != 'creator' and new.status != 'creator': return
    async with chat_lock(event.chat.id):
        chat = event.chat.id
        uid = await sync_chat_owner(event.bot,chat)
        if old.status == 'creator' and new.status != 'creator' and old.user.id != uid:
            with closing(sqlite3.connect('state.db',timeout=5)) as db:
                schema(db)
                with db:
                    db.execute('DELETE FROM nebulla_admin_levels WHERE chat=? AND user_id=?',(chat,old.user.id))

def stored(db,uid,chat):
    row=db.execute('SELECT level FROM nebulla_admin_levels WHERE chat=? AND user_id=?',(chat,uid)).fetchone()
    return row[0] if row else 0

def effective_level(db, member, chat):
    # The current Telegram owner is always level 5, never a stored rank.
    if member.status == 'creator':
        return 5
    if member.status in ('administrator','member') or (member.status=='restricted' and member.is_member):
        return stored(db, member.user.id, chat)
    return 0

def hierarchy_allows(db, actor, target, chat):
    if target.status == 'creator' or actor.user.id == target.user.id:
        return False
    if actor.status == 'creator':
        return True
    rank = effective_level(db, actor, chat)
    return rank > effective_level(db, target, chat)

async def can_punish(bot, chat_id, actor_id, target_id):
    """Test-group hierarchy guard for administrator-issued punishments."""
    if not enabled(chat_id):
        return True
    try:
        await sync_chat_owner(bot, chat_id)
        actor = await bot.get_chat_member(chat_id, actor_id)
        target = await bot.get_chat_member(chat_id, target_id)
        with closing(sqlite3.connect('state.db', timeout=5)) as db:
            schema(db)
            return hierarchy_allows(db, actor, target, chat_id)
    except Exception:
        logging.exception('Unable to verify test-group moderation hierarchy')
        return False

def mention(user):
    return '<a href="tg://user?id='+str(user.id)+'">'+html.escape(user.full_name)+'</a>'

async def target_user(message, db, arg):
    chat=message.chat.id
    if not enabled(chat): raise ValueError('Недоступно.')
    if arg:
        if not NAME.fullmatch(arg): raise ValueError('Вкажи @username або відповідай на повідомлення.')
        from nebulla_identity import resolve
        return await resolve(message.bot, db, chat, arg[1:])
    original=message.reply_to_message
    if not original or not original.from_user or original.sender_chat: raise ValueError('Відповідай на повідомлення користувача або вкажи @username.')
    return await message.bot.get_chat_member(chat,original.from_user.id)

async def admin_levels_command(message):
    chat=message.chat.id
    if not enabled(chat) or message.chat.type not in ('group','supergroup'): return
    if not message.from_user or message.sender_chat: return await message.reply('Використай особистий акаунт, не анонімний режим.')
    error=await bot_rights_error(message.bot,chat,'+адмін')
    if error: return await message.reply(error)
    text=(message.text or '').strip()
    parts=text.split()
    add=not parts[0].startswith('-')
    level=0; arg=''
    if add:
        numbers=[x for x in parts[1:] if x in ('0','1','2','3','4','5')]
        names=[x for x in parts[1:] if x.startswith('@')]
        if len(numbers)!=1 or len(names)>1 or len(parts)!=1+len(numbers)+len(names):
            return await message.reply('Формат: адмін 0–5 (reply) або адмін 3 @username. 0 — зняти адмінку.')
        level=int(numbers[0]);arg=names[0] if names else ''
    else:
        if len(parts)>2: return await message.reply('Формат: -админ (reply) або -админ @username.')
        arg=parts[1] if len(parts)==2 else ''
    add=level>0
    async with chat_lock(chat):
        try:
            await sync_chat_owner(message.bot,chat)
            with closing(sqlite3.connect('state.db',timeout=5)) as db:
                schema(db)
                actor=await message.bot.get_chat_member(chat,message.from_user.id)
                owner=actor.status=='creator'
                rank=effective_level(db,actor,chat)
                if rank<max(1,command_levels(chat)['+адмін' if add else '-адмін']): return await message.reply('Недостатньо прав. Потрібен рівень адміністратора Nebulla.')
                target=await target_user(message,db,arg)
                uid=target.user.id
                if uid==actor.user.id or target.user.is_bot or target.status=='creator':
                    return await message.reply('Не можна змінювати власний рівень, власника групи або ботів.')
                if target.status in ('left','kicked') or (target.status=='restricted' and not target.is_member):
                    return await message.reply('Користувач має бути звичайним учасником або адміністратором групи без обмежень.')
                old=effective_level(db,target,chat)
                if not owner and (not hierarchy_allows(db, actor, target, chat) or rank<=level):
                    return await message.reply('Можна керувати лише адміністраторами нижчого рівня та призначати рівень нижче свого.')
                if not add and not old:
                    return await message.reply('Цей користувач не є адміністратором Nebulla.')
                with db:
                    if level:
                        db.execute('INSERT OR REPLACE INTO nebulla_admin_levels VALUES (?,?,?,?)',(chat,uid,level,int(time.time())))
                    else:
                        db.execute('DELETE FROM nebulla_admin_levels WHERE chat=? AND user_id=?',(chat,uid))
                    db.execute('INSERT INTO nebulla_admin_level_log(chat,actor,target,old_level,new_level,created) VALUES (?,?,?,?,?,?)',(chat,actor.user.id,uid,old,level,int(time.time())))
                result=('🛡 <b>Адміністратора Nebulla призначено</b>\n' if level else '✅ <b>Адмінку Nebulla знято</b>\n')+mention(target.user)+'\n'+('Рівень: '+str(level)+'/5' if level else 'Внутрішній рівень: 0.')+'\nІніціатор: '+mention(actor.user)
                await message.reply(result,parse_mode='HTML')
        except ValueError as e:
            await message.reply(str(e),parse_mode=None)
        except Exception:
            logging.exception('Test admin hierarchy failed')
            await message.reply('Не вдалося завершити операцію. Перевір поточні права учасника перед повтором.')


COMMAND_LEVELS = {k:0 for k in (
    '/start','/help','/limit','/ai_stats','/premium','/paysupport','/ads','бот',
    'найти','/webapp','/myplaylist','/track','/social','зп','баланс','топ','хто ти','хто я',
    '/game','/mafia','/mafiatest','/mafiagame','/mafiaprofile','/mafiabug','/lastword','/mafiainvites',
    '/whoami','/dare','/words','/leave','/extend','+ігнор','-ігнор','!ігнор',
    'рег','анрег','/detect','/morning','!рп','!ігнор рп','!зняти ігнор рп',
    'шлюб','розлучення','мій шлюб','шлюби','усиновити','романтичне побачення')}
COMMAND_LEVELS.update({k:3 for k in ('калл','!стоп','/stop','/whoamistop','/dare_stop','/words_stop')})
COMMAND_LEVELS.update({'+адмін':4,'-адмін':4})
# New test-group moderation commands, with safe minimum privilege floors.
MOD_LEVELS = {
    '!адміни':0,'!рівень':0,'!правила':0,'!варни':0,'!інфо':0,'!репорт':0,
    '!видалити':1,'варн':1,'-варн':1,
    '!мут':2,'!розмут':2,'!кік':2,'!неактив':2,
    '!бан':3,'!розбан':3,'!закріпити':3,'!відкріпити':3,
    '!очистити варни':3,'!банлист':3,'!мутлист':3,'!історія покарань':3,
    '!змінити правила':4,'!статистика адмінів':5,'!журнал':5,
}
COMMAND_LEVELS.update(MOD_LEVELS)
DISABLED_LEVEL = 6  # A command state, never an administrator rank.
DISABLABLE_COMMANDS = frozenset({'!мут','!бан','варн','!розмут','!розбан','-варн'})
PROTECTED_CATEGORIES = frozenset({'Основні','Музика','Social та активність'})
_CATEGORY_DISABLED_SCHEMA = ('CREATE TABLE IF NOT EXISTS nebulla_command_category_disabled('
                             'chat INTEGER,category TEXT,PRIMARY KEY(chat,category))')
_category_by_command = None

def command_category(key):
    global _category_by_command
    if _category_by_command is None:
        _category_by_command = {k: category for category, keys in command_categories().items() for k in keys}
    return _category_by_command.get(key)

def category_disabled(chat):
    with closing(sqlite3.connect('state.db',timeout=5)) as db:
        db.execute(_CATEGORY_DISABLED_SCHEMA)
        return {row[0] for row in db.execute('SELECT category FROM nebulla_command_category_disabled WHERE chat=?',(chat,)) if row[0] not in PROTECTED_CATEGORIES}

def set_category_disabled(uid, category, disabled, chat):
    if not enabled(chat): raise ValueError('Недоступно.')
    if category not in command_categories(): raise ValueError('Невідомий розділ.')
    if category in PROTECTED_CATEGORIES: raise ValueError('Цей розділ не можна вимкнути.')
    with closing(sqlite3.connect('state.db',timeout=5)) as db:
        db.execute(_CATEGORY_DISABLED_SCHEMA)
        with db:
            if disabled: db.execute('INSERT OR IGNORE INTO nebulla_command_category_disabled VALUES (?,?)',(chat,category))
            else: db.execute('DELETE FROM nebulla_command_category_disabled WHERE chat=? AND category=?',(chat,category))

def valid_command_level(key,value):
    return type(value) is int and (minimum_level(key)<=value<=5 or
        (key in DISABLABLE_COMMANDS and value==DISABLED_LEVEL))

def command_level_label(value):
    return 'Вимкнено' if value==DISABLED_LEVEL else str(value)

def minimum_level(key):
    if key in ('+адмін','-адмін'): return 1
    if key in MOD_LEVELS and MOD_LEVELS[key]>0: return 1
    return 0

def command_categories():
    from nebulla_rp import ACTIONS
    groups={
        'Основні':['/start','/help','/limit','/ai_stats','/premium','/paysupport','/ads','бот','/detect','/morning'],
        'Музика':['найти','/webapp','/myplaylist','/track'],
        'Social та активність':['/social','зп','баланс','топ','хто ти','хто я'],
        'Ігри':['/game','/mafiagame','/mafiaprofile','/mafiabug','/lastword','/mafiainvites','/whoami','/dare','/words','/leave','/extend','/stop','/whoamistop','/dare_stop','/words_stop'],
        'Ігнорування':['+ігнор','-ігнор','!ігнор'],
        'Заклики':['калл','!стоп','рег','анрег'],
        'RP':['!рп','!ігнор рп','!зняти ігнор рп']+[row[0] for row in ACTIONS],
        'Шлюби та сім’я':['шлюб','розлучення','мій шлюб','шлюби','усиновити','романтичне побачення'],
        'Інформація':['!адміни','!рівень','!правила','!варни','!інфо','!репорт'],
        'Модерація':['!видалити','варн','-варн','!мут','!розмут','!кік','!неактив','!бан','!розбан','!закріпити','!відкріпити','!очистити варни','!банлист','!мутлист','!історія покарань'],
        'Адміністрація':['+адмін','-адмін','!змінити правила','!статистика адмінів','!журнал'],
    }
    return groups

PANEL_ONLY = set(('/ai_on','/ai_off','/questions_on','/questions_off','/top_settings',
    '/lockjoin','/unlockjoin','/raidstats','/lockstats','!дозволити вступ',
    '!статистика блокувань','!статистика антирейду','!вимкнути рп','!увімкнути рп'))
def command_defaults():
    from nebulla_rp import ACTIONS
    return {**COMMAND_LEVELS, **{row[0]:0 for row in ACTIONS}}

_COMMAND_LEVEL_SCHEMA = 'CREATE TABLE IF NOT EXISTS nebulla_command_levels(chat INTEGER,command TEXT,level INTEGER CHECK(level BETWEEN 0 AND 6),PRIMARY KEY(chat,command))'

def command_level_schema(db):
    db.execute(_COMMAND_LEVEL_SCHEMA)
    sql=db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='nebulla_command_levels'").fetchone()[0]
    if 'BETWEEN 0 AND 5' in sql:
        # Preserve every existing per-chat permission while widening the constraint.
        with db:
            db.execute('BEGIN IMMEDIATE')
            sql=db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='nebulla_command_levels'").fetchone()[0]
            if 'BETWEEN 0 AND 5' in sql:
                db.execute('ALTER TABLE nebulla_command_levels RENAME TO nebulla_command_levels_old')
                db.execute(_COMMAND_LEVEL_SCHEMA)
                db.execute('INSERT INTO nebulla_command_levels SELECT chat,command,level FROM nebulla_command_levels_old')
                db.execute('DROP TABLE nebulla_command_levels_old')

def command_levels(chat):
    if not enabled(chat): raise ValueError('Недоступно.')
    defaults=command_defaults()
    with closing(sqlite3.connect('state.db',timeout=5)) as db:
        command_level_schema(db)
        defaults.update({('варн' if k=='+варн' else k):v for k,v in db.execute('SELECT command,level FROM nebulla_command_levels WHERE chat=?',(chat,)) if k in defaults or k=='+варн'})
    return defaults

def set_command_levels(uid,changes,chat):
    if not enabled(chat): raise ValueError('Недоступно.')
    defaults=command_defaults()
    if not isinstance(changes,dict) or len(changes)>len(defaults):
        raise ValueError('Некоректний список змін.')
    for key,value in changes.items():
        if key not in defaults or not valid_command_level(key,value):
            raise ValueError('Некоректна команда або рівень: '+str(key))
    command_levels(chat)
    with closing(sqlite3.connect('state.db',timeout=5)) as db:
        with db:
            for key,value in changes.items():
                if key=='варн': db.execute('DELETE FROM nebulla_command_levels WHERE chat=? AND command=?',(chat,'+варн'))
                if value==defaults[key]:
                    db.execute('DELETE FROM nebulla_command_levels WHERE chat=? AND command=?',(chat,key))
                else:
                    db.execute('INSERT OR REPLACE INTO nebulla_command_levels VALUES (?,?,?)',(chat,key,value))

def set_command_level(uid,key,value,chat):
    set_command_levels(uid,{key:value},chat)

def internal_level_record(chat,uid):
    with closing(sqlite3.connect('state.db',timeout=5)) as db:
        schema(db)
        owner=db.execute('SELECT user_id FROM nebulla_chat_owner WHERE chat=?',(chat,)).fetchone()
        return stored(db,uid,chat),owner[0] if owner else None

async def user_level(bot,chat,uid):
    # Assigned levels are Nebulla data, not Telegram administrator statuses.
    rank,owner=internal_level_record(chat,uid)
    if enabled(chat) and owner==uid:
        # Only the automatic owner privilege needs live verification; never
        # grant a former owner rank 5 from a stale record.
        await sync_chat_owner(bot,chat)
        rank,owner=internal_level_record(chat,uid)
        return 5 if owner==uid else rank
    return rank

async def owner_registry_worker(bot):
    """Discover group owners independently of users' command authorization."""
    next_refresh={}
    while True:
        try:
            with closing(sqlite3.connect('state.db',timeout=5)) as db:
                schema(db)
                chats={r[0] for r in db.execute('SELECT chat FROM nebulla_chat_owner')}
                for table in ('nebulla_admin_levels','publication_membership','group_roster'):
                    if db.execute('SELECT 1 FROM sqlite_master WHERE type="table" AND name=?',(table,)).fetchone():
                        chats.update(r[0] for r in db.execute(f'SELECT DISTINCT chat FROM {table} WHERE chat<0'))
                if db.execute('SELECT 1 FROM sqlite_master WHERE type="table" AND name="publication_membership"').fetchone():
                    chats.difference_update(r[0] for r in db.execute('SELECT chat FROM publication_membership WHERE present=0'))
            for chat in sorted(chats):
                if not enabled(chat) or next_refresh.get(chat,0)>time.monotonic(): continue
                try:
                    await asyncio.wait_for(sync_chat_owner(bot,chat),timeout=5)
                except Exception:
                    next_refresh[chat]=time.monotonic()+180
                    logging.info('Owner registry refresh unavailable chat=%s',chat)
                else:
                    next_refresh[chat]=time.monotonic()+900
                await asyncio.sleep(.2)
            next_refresh={chat:due for chat,due in next_refresh.items() if chat in chats}
        except Exception:
            logging.exception('Owner registry refresh failed')
        await asyncio.sleep(15)

def moderation_match(raw):
    for key in sorted(MOD_LEVELS,key=len,reverse=True):
        variants=(key,key.lstrip('!'),'!'+key.lstrip('!')) if key.startswith('!') or key=='варн' else (key,)
        if key=='варн': variants+=('+варн',)
        if key=='!розбан': variants+=('разбан','!разбан','/unban')
        if key=='!розмут': variants+=('говори','!говори','говорити','!говорити','говорить','!говорить','размут','!размут','unmute','/unmute')
        if key=='!адміни': variants+=('хто адмін','кто админ','!хто адмін','!кто админ')
        for variant in variants:
            if raw.casefold()==variant or raw.casefold().startswith(variant+' '):
                return key,raw[len(variant):].strip()
    return None,None

FAMILY_ALIASES={
        'шлюб':('запропонувати шлюб','запропнувати шлюб','одружити','одружитися','одружитись','взяти шлюб','укласти шлюб','брак','предложить брак','предложить свадьбу','предложить руку и сердце','жениться','пожениться','поженить','женить','выйти замуж','заключить брак','вступить в брак'),
        'розлучення':('розвестись','розвестися','розлучитись','розлучитися','розірвати шлюб','развестись','развестися','развод','расторгнуть брак'),
        'мій шлюб':('мій шлюб','мой брак'),'шлюби':('шлюби','браки'),
        'усиновити':('усиновити','удочерити','усыновить','удочерить'),
        'романтичне побачення':('романтичне побачення','романтическое свидание')}

def command_variants():
    from nebulla_rp import ACTIONS
    result={k:[k] for k in command_defaults()}
    for key in MOD_LEVELS:
        result[key]=list(dict.fromkeys([key,key.lstrip('!'),'!'+key.lstrip('!')])) if key.startswith('!') or key=='варн' else [key]
    result['варн']=['варн','!варн','+варн']
    result['!розбан']+=['разбан','!разбан','/unban']
    result['!розмут']+=['говори','!говори','говорити','!говорити','говорить','!говорить','размут','!размут','unmute','/unmute']
    result['!адміни']=['!адміни','адміни','хто адмін','кто админ','!хто адмін','!кто админ']
    for row in ACTIONS:
        result[row[0]]=list(dict.fromkeys([row[0],row[1],'!'+row[0],'!'+row[1]]))
    result.update({'/track':['/track','!трек','!track'],'найти':['найти','небулла найди'],'калл':['калл','!калл','!заклик'],'рег':['рег','!рег'],'анрег':['анрег','!анрег'],'!рп':['рп','!рп','rp','!rp'],'!ігнор':['!ігнор','!ігнори'],'+адмін':['+адмін','+админ','адмін','админ','!адмін','!админ'],'-адмін':['-адмін','-админ','адмін 0','админ 0','!адмін 0','!админ 0','+адмін 0','+админ 0'],'/mafiainvites':['/mafiainvites','/gameinvites'],'!ігнор рп':['!ігнор рп','ігнор рп'],'!зняти ігнор рп':['!зняти ігнор рп','зняти ігнор рп']})
    for key in ('шлюб','розлучення','мій шлюб','шлюби','усиновити','романтичне побачення'):
        result[key]=[v for word in FAMILY_ALIASES[key] for v in (word,'!'+word)]
    return result

async def group_permission(bot,chat,uid,command=None,minimum=1,owner_only=False):
    """Internal rank in test chat, unchanged Telegram authorization elsewhere."""
    try:
        if enabled(chat):
            if owner_only:
                return (await bot.get_chat_member(chat,uid)).status=='creator'
            rank=await user_level(bot,chat,uid)
            required=command_levels(chat).get(command,minimum) if command else minimum
            return rank >= required  # DISABLED_LEVEL is above every possible rank.
        member=await bot.get_chat_member(chat,uid)
        return member.status=='creator' if owner_only else member.status in ('creator','administrator')
    except Exception:
        return False

def command_key(raw):
    from nebulla_rp import ACTIONS, PATTERN
    raw=' '.join(raw.strip().casefold().split())
    first=raw.split(' ',1)[0] if raw else ''
    if first.startswith('/'):
        first=first.split('@',1)[0]
    if raw in ('налаштування чату','!налаштування чату','настройки чата','!настройки чата'):
        return 'panel'
    if raw.lstrip('!') in ('хто ти','кто ты'): return 'хто ти'
    if raw.lstrip('!') in ('хто я','кто я'): return 'хто я'
    from nebulla_maps import maps_command_text
    if first == '/maps' or maps_command_text(raw): return '/maps'
    if raw in PANEL_ONLY or first in PANEL_ONLY: return 'panel_only'
    if raw in ('!ігнор рп','ігнор рп','!зняти ігнор рп','зняти ігнор рп'): return '!'+raw.lstrip('!')
    aliases={'+админ':'+адмін','-админ':'-адмін','!ігнори':'!ігнор','!трек':'/track','!track':'/track',
        '!калл':'калл','!заклик':'калл','!рег':'рег','!анрег':'анрег','!rp':'!рп','rp':'!рп','рп':'!рп',
        '/gameinvites':'/mafiainvites'}
    if raw.startswith('небулла найди '): return 'найти'
    if COMMAND.match(raw): return '-адмін' if raw.startswith('-') or '0' in raw.split()[1:] else '+адмін'
    mod,_=moderation_match(raw)
    if mod: return mod
    key=aliases.get(first,first)
    normalized=raw.lstrip('!')
    if key in COMMAND_LEVELS and (first.startswith(('/','+','-')) or raw==first or key in ('найти','анрег','калл')): return key
    for k,values in FAMILY_ALIASES.items():
        if normalized in values: return k
    match=PATTERN.fullmatch(normalized)
    if match:
        for row in ACTIONS:
            if match.group(1) in row[:2]: return row[0]
    return None

# Preserve public functions that do not need Telegram administrator rights.
NO_BOT_ADMIN={'/maps','/start','/help','/limit','/ai_stats','/premium','/paysupport','/ads','бот','найти','/webapp','/myplaylist','/track','топ','/detect','хто ти','хто я','рег','анрег','/social','зп','баланс','!рп','!ігнор рп','!зняти ігнор рп',
              'шлюб','розлучення','мій шлюб','шлюби','усиновити','романтичне побачення'}

def needs_bot_admin(key):
    if key in NO_BOT_ADMIN:
        return False
    from nebulla_rp import ACTIONS
    return not any(key==row[0] for row in ACTIONS)

def quiet_social_text(text):
    """Bare RP phrases can be ordinary conversation, even in a reply."""
    from nebulla_rp import ALIASES
    raw=' '.join((text or '').casefold().split())
    return raw in ALIASES or any(raw in words for words in FAMILY_ALIASES.values())


# Only intentional game and administration commands may explain missing bot rights.
RIGHTS_NOTICE_SLASH = frozenset({
    '/game','/mafiagame','/mafiaprofile','/mafiabug','/mafiainvites','/gameinvites','/mafiasettings',
    '/whoami','/whoamisettings','/whoamistop','/dare','/dare_settings','/dare_stop',
    '/words','/words_settings','/words_stop','/stop','/leave','/extend','/lastword',
    '/info','/ai_on','/ai_off','/questions_on','/questions_off','/top_settings',
    '/morning_on','/morning_off','/smartmod_on','/smartmod_off','/smartmod_status',
    '/lockjoin','/unlockjoin','/raidstats','/lockstats','/aisettings_status',
})
_TARGET_MOD_COMMANDS = frozenset({'!мут','!розмут','!бан','!розбан','варн','-варн','!кік','!видалити','!закріпити','!відкріпити','!очистити варни','!репорт','!історія покарань'})

def rights_notice_command(text,key=None,has_reply=False):
    raw=' '.join((text or '').casefold().split())
    if not raw: return False
    first=raw.split(' ',1)[0].split('@',1)[0]
    if first in RIGHTS_NOTICE_SLASH: return True
    key=key or command_key(raw)
    if key in ('рег','анрег'): return False  # Personal preferences, never administrative actions.
    if key in ('panel','panel_only','+адмін','-адмін','калл','!стоп'): return True
    if key not in MOD_LEVELS or key=='!репорт': return False
    if raw.startswith(('!','/','+','-')): return True
    _,rest=moderation_match(raw)
    if key in _TARGET_MOD_COMMANDS:
        # Bare verbs and moderation words are often ordinary conversation,
        # even in replies. Require a clear target or command-shaped argument.
        return bool((rest and (NAME.fullmatch(rest.split()[0]) or (key=='!розбан' and rest.isdigit()))) or
                    (has_reply and (not rest or (key in ('!мут','!бан') and re.match(r'^\d',rest)))))
    # Public information words are not administration actions without a prefix.
    return MOD_LEVELS[key]>0 and not rest

def rights_notice_callback(data):
    return (data or '').startswith(('gamepick:','mafm:','mafcfg:','maft:','mafinvite:',
        'td:','words:','wa:','nhist:','ncall:','jstats:','joininfo:','guardstats:','aiset:','channelact:'))

async def bot_rights_error(bot,chat,key):
    try:
        member=await bot.get_chat_member(chat,bot.id)
    except Exception as exc:
        from nebulla_monitor_events import inaccessible_group_update
        if inaccessible_group_update(exc,chat): raise
        return '⚠️ Не вдалося перевірити права Nebulla в Telegram.'
    if member.status=='creator': return None
    if member.status!='administrator':
        if key=='panel':
            return ('⚠️ Для налаштувань призначте Nebulla адміністратором групи. '
                    'Потрібні дозволи видаляти повідомлення та обмежувати учасників. '
                    'Для закріплення повідомлень потрібен окремий дозвіл.')
        return '⚠️ Nebulla не має прав адміністратора. Спочатку призначте бота адміністратором групи.'
    rights={'!бан':'can_restrict_members','!розбан':'can_restrict_members','!мут':'can_restrict_members','!розмут':'can_restrict_members','!кік':'can_restrict_members','!видалити':'can_delete_messages','!закріпити':'can_pin_messages','!відкріпити':'can_pin_messages'}
    right=rights.get(key)
    if right and not getattr(member,right,False):
        return '⚠️ Nebulla бракує дозволу Telegram: '+{'can_restrict_members':'блокувати та обмежувати користувачів','can_delete_messages':'видаляти повідомлення','can_pin_messages':'закріплювати повідомлення'}[right]+'.'
    return None

async def command_gate(handler,event,data):
    if not enabled(event.chat.id) or event.chat.type not in ('group','supergroup') or not event.text: return await handler(event,data)
    key=command_key(event.text)
    if key is None: return await handler(event,data)
    if key not in ('panel','panel_only'):
        try:
            category=command_category(key)
            if category and category in category_disabled(event.chat.id):
                return  # A disabled section is silently ignored.
        except Exception:
            logging.warning('Nebulla command category check unavailable chat=%s command=%s',event.chat.id,key,exc_info=True)
    # SmartMod owns report commands, including when its report switch is off.
    if key=='!репорт': return await handler(event,data)
    if key in FAST_ACTIONS:
        # Bare moderation words can appear in ordinary conversation.
        if not rights_notice_command(event.text,key,bool(getattr(event,'reply_to_message',None))):
            if await bot_rights_error(event.bot,event.chat.id,key): return
        if event.sender_chat or not event.from_user:
            try:
                if command_levels(event.chat.id).get(key)==DISABLED_LEVEL: return
            except Exception:
                return  # Do not respond before the command state can be verified.
            return await event.reply('Виконай команду від свого імені.')
        from nebulla_test_moderation import handle
        return await handle(event)
    if key=='panel_only': return await event.reply('Ця функція доступна лише в налаштуваннях чату.')
    quiet=quiet_social_text(event.text)
    notify=rights_notice_command(event.text,key,bool(getattr(event,'reply_to_message',None)))
    try:
        required=5 if key=='panel' else command_levels(event.chat.id).get(key,0)
        if required==DISABLED_LEVEL:
            return  # Disabled commands are silently ignored.
        if needs_bot_admin(key):
            error=await bot_rights_error(event.bot,event.chat.id,key)
            if error:
                if not notify: return
                return await event.reply(error)
        if required and (event.sender_chat or not event.from_user or await user_level(event.bot,event.chat.id,event.from_user.id)<required):
            if quiet: return
            return await event.reply(f'⛔ Потрібен рівень {required} або вище.')
    except Exception as exc:
        from nebulla_monitor_events import inaccessible_group_update
        if inaccessible_group_update(exc,event.chat.id): raise
        logging.warning('Nebulla command permission check unavailable chat=%s command=%s',event.chat.id,key,exc_info=True)
        if quiet or not notify: return
        return await event.reply('Не вдалося перевірити права.')
    if key in MOD_LEVELS:
        from nebulla_test_moderation import handle
        return await handle(event)
    return await handler(event,data)

def register(dp):
    # Register before the generic socialtop handler; the socialtop prefix keeps
    # digest navigation public even when the bot is not a Telegram admin.
    from nebulla_group_digest import digest_page_callback, PAGE_PREFIX
    dp.callback_query.register(digest_page_callback,F.data.startswith(PAGE_PREFIX))
    from nebulla_test_moderation import history_callback
    dp.callback_query.register(history_callback,F.data.startswith('nhist:'))
    dp.message.outer_middleware(command_gate)
    dp.message.register(admin_levels_command,F.chat.type.in_({'group','supergroup'}),F.text.regexp(COMMAND),lambda m: enabled(m.chat.id))
