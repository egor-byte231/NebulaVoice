"""Experimental native administrator hierarchy, confined to the test supergroup."""
import asyncio
import html
import logging
import re
import sqlite3
import time
from contextlib import closing
from aiogram import F
from aiogram.methods import PromoteChatMember

TEST_CHAT=-1005816672951
LOCK=asyncio.Lock()
COMMAND=re.compile(r'^[+-]адм[іи]н(?:\s|$)',re.I)
NAME=re.compile(r'^@[A-Za-z0-9_]{5,32}$')
# Cumulative rights; promotion itself is mediated by the bot, not delegated natively.
RIGHTS={
    1: {'can_delete_messages'},
    2: {'can_delete_messages','can_restrict_members'},
    3: {'can_delete_messages','can_restrict_members','can_pin_messages','can_invite_users'},
    4: {'can_delete_messages','can_restrict_members','can_pin_messages','can_invite_users','can_manage_video_chats','can_manage_topics'},
    5: {'can_delete_messages','can_restrict_members','can_pin_messages','can_invite_users','can_manage_video_chats','can_manage_topics','can_change_info'},
}
FIELDS=set(PromoteChatMember.model_fields)
def schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS nebulla_admin_levels(chat INTEGER NOT NULL,user_id INTEGER NOT NULL,level INTEGER NOT NULL CHECK(level BETWEEN 1 AND 5),updated INTEGER NOT NULL,PRIMARY KEY(chat,user_id))')
    db.execute('CREATE TABLE IF NOT EXISTS nebulla_admin_level_log(id INTEGER PRIMARY KEY,chat INTEGER,actor INTEGER,target INTEGER,old_level INTEGER,new_level INTEGER,created INTEGER)')
    db.commit()

def stored(db,uid):
    row=db.execute('SELECT level FROM nebulla_admin_levels WHERE chat=? AND user_id=?',(TEST_CHAT,uid)).fetchone()
    return row[0] if row else 0

def effective_level(db, member):
    # The current Telegram owner is always level 5, never a stored rank.
    if member.status == 'creator':
        return 5
    if member.status == 'administrator':
        return stored(db, member.user.id)
    return 0

def hierarchy_allows(db, actor, target):
    if target.status == 'creator' or actor.user.id == target.user.id:
        return False
    if actor.status == 'creator':
        return True
    rank = effective_level(db, actor)
    if target.status == 'administrator' and not effective_level(db, target):
        return False
    return rank > effective_level(db, target)

async def can_punish(bot, chat_id, actor_id, target_id):
    """Test-group hierarchy guard for administrator-issued punishments."""
    if chat_id != TEST_CHAT:
        return True
    try:
        actor = await bot.get_chat_member(chat_id, actor_id)
        target = await bot.get_chat_member(chat_id, target_id)
        with closing(sqlite3.connect('state.db', timeout=5)) as db:
            schema(db)
            return hierarchy_allows(db, actor, target)
    except Exception:
        logging.exception('Unable to verify test-group moderation hierarchy')
        return False

def mention(user):
    return '<a href="tg://user?id='+str(user.id)+'">'+html.escape(user.full_name)+'</a>'

async def target_user(message, db, arg):
    if arg:
        if not NAME.fullmatch(arg): raise ValueError('Вкажи @username або відповідай на повідомлення.')
        try:
            rows=db.execute('SELECT DISTINCT user_id FROM group_roster WHERE chat=? AND lower(username)=? AND present=1',(TEST_CHAT,arg[1:].lower())).fetchall()
        except sqlite3.OperationalError:
            rows=[]
        ids={row[0] for row in rows}
        # Check administrators as well, even if they have not spoken recently.
        ids.update(m.user.id for m in await message.bot.get_chat_administrators(TEST_CHAT) if (m.user.username or '').lower()==arg[1:].lower())
        matches=[]
        for uid in ids:
            try: member=await message.bot.get_chat_member(TEST_CHAT,uid)
            except Exception: continue
            if (member.user.username or '').lower()==arg[1:].lower() and member.status not in ('left','kicked'):
                matches.append(member)
        if len(matches)!=1: raise ValueError('Не вдалося однозначно знайти користувача. Скористайся reply.')
        return matches[0]
    original=message.reply_to_message
    if not original or not original.from_user or original.sender_chat: raise ValueError('Відповідай на повідомлення користувача або вкажи @username.')
    return await message.bot.get_chat_member(TEST_CHAT,original.from_user.id)

async def admin_levels_command(message):
    if message.chat.id!=TEST_CHAT or message.chat.type!='supergroup': return
    if not message.from_user or message.sender_chat: return await message.reply('Використай особистий акаунт, не анонімний режим.')
    text=(message.text or '').strip()
    parts=text.split()
    add=parts[0].startswith('+')
    level=0; arg=''
    if add:
        numbers=[x for x in parts[1:] if x in ('1','2','3','4','5')]
        names=[x for x in parts[1:] if x.startswith('@')]
        if len(numbers)!=1 or len(names)>1 or len(parts)!=1+len(numbers)+len(names):
            return await message.reply('Формат: +админ 1–5 (reply) або +админ 3 @username.')
        level=int(numbers[0]);arg=names[0] if names else ''
    else:
        if len(parts)>2: return await message.reply('Формат: -админ (reply) або -админ @username.')
        arg=parts[1] if len(parts)==2 else ''
    async with LOCK:
        try:
            with closing(sqlite3.connect('state.db',timeout=5)) as db:
                schema(db)
                actor=await message.bot.get_chat_member(TEST_CHAT,message.from_user.id)
                owner=actor.status=='creator'
                rank=effective_level(db,actor)
                if not rank: return await message.reply('Недостатньо прав. Потрібен рівень адміністратора Nebulla.')
                target=await target_user(message,db,arg)
                uid=target.user.id
                if uid==actor.user.id or target.user.is_bot or target.status=='creator':
                    return await message.reply('Не можна змінювати власний рівень, власника групи або ботів.')
                if target.status in ('left','kicked','restricted'):
                    return await message.reply('Користувач має бути звичайним учасником або адміністратором групи без обмежень.')
                old=effective_level(db,target)
                if target.status=='administrator' and not getattr(target,'can_be_edited',False):
                    return await message.reply('Telegram не дозволяє боту змінювати права цього адміністратора.')
                if target.status=='administrator' and not old and not owner:
                    return await message.reply('Адміністратора без рівня може налаштувати лише власник групи.')
                if not hierarchy_allows(db, actor, target) or (not owner and rank<=level):
                    return await message.reply('Можна керувати лише адміністраторами нижчого рівня та призначати рівень нижче свого.')
                if not add and target.status!='administrator':
                    return await message.reply('Цей користувач не є адміністратором.')
                me=await message.bot.get_chat_member(TEST_CHAT,message.bot.id)
                if me.status!='administrator' or not me.can_promote_members:
                    return await message.reply('Надай Nebulla право призначати адміністраторів.')
                rights=RIGHTS[level].copy() if level else set()
                if not getattr(message.chat,'is_forum',False): rights.discard('can_manage_topics')
                if level: rights.add('can_manage_chat')
                missing=[k for k in rights if k not in FIELDS or not getattr(me,k,False)]
                if missing: return await message.reply('Боту бракує прав для цього рівня: '+', '.join(sorted(missing)))
                kwargs={k:k in rights for k in FIELDS if k.startswith('can_')}
                if 'is_anonymous' in FIELDS: kwargs['is_anonymous']=False
                ok=await message.bot(PromoteChatMember(chat_id=TEST_CHAT,user_id=uid,**kwargs))
                if not ok: return await message.reply('Telegram не підтвердив зміну прав.')
                with db:
                    if level:
                        db.execute('INSERT OR REPLACE INTO nebulla_admin_levels VALUES (?,?,?,?)',(TEST_CHAT,uid,level,int(time.time())))
                    else:
                        db.execute('DELETE FROM nebulla_admin_levels WHERE chat=? AND user_id=?',(TEST_CHAT,uid))
                    db.execute('INSERT INTO nebulla_admin_level_log(chat,actor,target,old_level,new_level,created) VALUES (?,?,?,?,?,?)',(TEST_CHAT,actor.user.id,uid,old,level,int(time.time())))
                title_failed=False
                if level:
                    try: await message.bot.set_chat_administrator_custom_title(TEST_CHAT,uid,'Адмін '+str(level))
                    except Exception: title_failed=True
                result=('🛡 <b>Адміністратора призначено</b>\n' if level else '✅ <b>Адмінку знято</b>\n')+mention(target.user)+'\n'+('Рівень: '+str(level)+'/5' if level else 'Права адміністратора видалено.')+'\nІніціатор: '+mention(actor.user)
                if title_failed: result+='\n⚠️ Telegram не дозволив встановити підпис рівня.'
                await message.reply(result,parse_mode='HTML')
        except ValueError as e:
            await message.reply(str(e),parse_mode=None)
        except Exception:
            logging.exception('Test admin hierarchy failed')
            await message.reply('Не вдалося завершити операцію. Перевір поточні права учасника перед повтором.')

def register(dp):
    dp.message.register(admin_levels_command,F.chat.id==TEST_CHAT,F.chat.type=='supergroup',F.text.regexp(COMMAND))
