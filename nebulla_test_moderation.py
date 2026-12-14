"""Test-only moderation commands. All member actions use live hierarchy checks."""
import logging
import html
import time
import sqlite3
from contextlib import closing
from aiogram.types import ChatPermissions, InlineKeyboardMarkup, InlineKeyboardButton
from datetime import datetime
from zoneinfo import ZoneInfo
from nebulla_admin_levels import enabled, MOD_LEVELS, command_key, command_levels, effective_level, schema, target_user, hierarchy_allows, LOCK, minimum_level, moderation_match, mention

def tables(db):
    schema(db)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS nebulla_mod_log(id INTEGER PRIMARY KEY,chat INTEGER,actor INTEGER,target INTEGER,command TEXT,reason TEXT,at INTEGER);
    CREATE TABLE IF NOT EXISTS nebulla_mod_warn(chat INTEGER,uid INTEGER,n INTEGER,PRIMARY KEY(chat,uid));
    CREATE TABLE IF NOT EXISTS nebulla_mod_state(chat INTEGER,uid INTEGER,kind TEXT,expires INTEGER,PRIMARY KEY(chat,uid,kind));
    CREATE TABLE IF NOT EXISTS nebulla_mod_rules(chat INTEGER PRIMARY KEY,body TEXT);
    """)
    if "duration_seconds" not in {row[1] for row in db.execute("PRAGMA table_info(nebulla_mod_log)")}:
        db.execute("ALTER TABLE nebulla_mod_log ADD COLUMN duration_seconds INTEGER")
    db.commit()

WARN_DEFAULTS={'threshold':3,'action':'ban','mute_minutes':10,'ban_days':30}
def warn_settings(chat):
    if not enabled(chat): raise ValueError('Недоступно.')
    with closing(sqlite3.connect('state.db',timeout=5)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS nebulla_warn_settings(chat INTEGER PRIMARY KEY,threshold INTEGER,action TEXT,mute_minutes INTEGER,ban_days INTEGER)')
        row=db.execute('SELECT threshold,action,mute_minutes,ban_days FROM nebulla_warn_settings WHERE chat=?',(chat,)).fetchone()
        return dict(zip(WARN_DEFAULTS,row)) if row else WARN_DEFAULTS.copy()

def set_warn_settings(value,chat):
    if not enabled(chat): raise ValueError('Недоступно.')
    if not isinstance(value,dict) or set(value)!=set(WARN_DEFAULTS): raise ValueError('Некоректні налаштування варнів.')
    if value['action'] not in ('none','mute','ban','kick'): raise ValueError('Некоректне покарання.')
    for key,lo,hi in [('threshold',1,100),('mute_minutes',1,43200),('ban_days',1,365)]:
        if type(value[key]) is not int or not lo<=value[key]<=hi: raise ValueError('Некоректне значення: '+key)
    warn_settings(chat)
    with closing(sqlite3.connect('state.db',timeout=5)) as db:
        with db: db.execute('INSERT OR REPLACE INTO nebulla_warn_settings VALUES (?,?,?,?,?)',(chat,*(value[k] for k in WARN_DEFAULTS)))

def duration(n,forms):
    i=2 if 11<=n%100<=14 else 0 if n%10==1 else 1 if 2<=n%10<=4 else 2
    return str(n)+' '+forms[i]

def punishment_label(cfg):
    return {'none':'без автоматичного покарання','mute':'мут на '+duration(cfg['mute_minutes'],('хвилину','хвилини','хвилин')),
            'ban':'бан на '+duration(cfg['ban_days'],('день','дні','днів')),'kick':'кік'}[cfg['action']]

def warning_text(name,n,cfg):
    if cfg['action']=='none':
        return f'⚠️ {name} отримав(-ла) попередження.\nВарнів: {n}\nАвтоматичне покарання вимкнено.'
    return f'⚠️ {name} отримав(-ла) попередження.\nВарнів: {n}/{cfg["threshold"]}\nДо покарання залишилося: {max(0,cfg["threshold"]-n)}\nПокарання: {punishment_label(cfg)}.'


HISTORY_PAGE_SIZE=5
HISTORY_LABELS={'!мут':'Мут','!бан':'Бан','!кік':'Кік','варн':'Попередження','+варн':'Попередження','-варн':'Зняття попередження','!очистити варни':'Очищення попереджень','!розмут':'Зняття муту','!розбан':'Розбан','auto:mute':'Автоматичний мут','auto:ban':'Автоматичний бан','auto:kick':'Автоматичний кік'}
async def history_name(bot,uid,chat):
    try:
        user=(await bot.get_chat_member(chat,uid)).user
        name=user.full_name
    except Exception:
        name=str(uid)
    return f'<a href="tg://user?id={uid}">{html.escape(name)}</a>'

async def history_view(bot,db,uid,requester,page,chat):
    keys=tuple(HISTORY_LABELS)
    condition='chat=? AND target=? AND command IN ('+','.join('?' for _ in keys)+')'
    args=(chat,uid,*keys)
    total=db.execute('SELECT COUNT(*) FROM nebulla_mod_log WHERE '+condition,args).fetchone()[0]
    pages=max(1,(total+HISTORY_PAGE_SIZE-1)//HISTORY_PAGE_SIZE)
    page=max(0,min(page,pages-1))
    rows=db.execute('SELECT actor,command,reason,at,duration_seconds FROM nebulla_mod_log WHERE '+condition+' ORDER BY id DESC LIMIT ? OFFSET ?',(*args,HISTORY_PAGE_SIZE,page*HISTORY_PAGE_SIZE)).fetchall()
    target=await history_name(bot,uid,chat)
    blocks=[]
    for i,(actor,key,reason,at,seconds) in enumerate(rows,page*HISTORY_PAGE_SIZE+1):
        label=HISTORY_LABELS[key]
        detail=reason or ''
        if key in ('!мут','!бан','auto:mute','auto:ban'):
            is_mute=key in ('!мут','auto:mute')
            bits=detail.split(maxsplit=1)
            if seconds is None and key=='!мут':
                seconds=(int(bits[0]) if bits and bits[0].isdigit() and len(bits[0])<=6 else 10)*60
            if seconds is not None:
                label+=(' назавжди' if seconds==0 else ' на '+duration(seconds//(60 if is_mute else 86400),('хвилину','хвилини','хвилин') if is_mute else ('день','дні','днів')))
            elif key=='!бан': label+=' назавжди'
            if key in ('!мут','!бан') and bits and bits[0].isdigit(): detail=bits[1] if len(bits)>1 else ''
        stamp=datetime.fromtimestamp(at,ZoneInfo('Europe/Kyiv')).strftime('%d.%m.%Y о %H:%M')
        admin=await history_name(bot,actor,chat)
        blocks.append(f'<b>{i}. {label}</b>\n📅 {stamp}\n👤 Адміністратор: {admin}\nПричина: {html.escape(detail[:300] or "Не вказана")}')
    body=f'📋 <b>Історія покарань</b>\nУчасник: {target}\nУсього записів: {total}\n\n<blockquote>'+('\n\n'.join(blocks) if blocks else 'Історія покарань порожня.')+'</blockquote>'
    keyboard=None
    if pages>1:
        row=[]
        if page>0: row.append(InlineKeyboardButton(text='◀',callback_data=f'nhist:{uid}:{requester}:{page-1}'))
        row.append(InlineKeyboardButton(text=f'{page+1}/{pages}',callback_data=f'nhist:{uid}:{requester}:{page}'))
        if page+1<pages: row.append(InlineKeyboardButton(text='▶',callback_data=f'nhist:{uid}:{requester}:{page+1}'))
        keyboard=InlineKeyboardMarkup(inline_keyboard=[row])
    return body,keyboard

async def history_callback(query):
    if not query.message or not enabled(query.message.chat.id):
        return await query.answer('Недоступно.',show_alert=True)
    chat=query.message.chat.id
    try:
        _,uid,requester,page=query.data.split(':')
        uid,requester,page=map(int,(uid,requester,page))
        if query.from_user.id!=requester:
            return await query.answer('Гортати може лише автор запиту.',show_alert=True)
        from nebulla_admin_levels import user_level
        if await user_level(query.bot,chat,requester)<max(minimum_level('!історія покарань'),command_levels(chat)['!історія покарань']):
            return await query.answer('Недостатньо прав.',show_alert=True)
        with closing(sqlite3.connect('state.db',timeout=5)) as db:
            tables(db)
            body,keyboard=await history_view(query.bot,db,uid,requester,page,chat)
        if query.message.html_text!=body or query.message.reply_markup!=keyboard:
            try: await query.message.edit_text(body,parse_mode='HTML',reply_markup=keyboard)
            except Exception as exc:
                if 'message is not modified' not in str(exc).lower(): raise
        await query.answer()
    except Exception:
        logging.exception('Punishment history pagination failed')
        await query.answer('Не вдалося завантажити історію.',show_alert=True)


async def prepare_admin_punishment(message, db, actor_id, uid, key):
    """Demote an editable Telegram admin only after live authorization checks."""
    bot, chat = message.bot, message.chat.id
    actor = await bot.get_chat_member(chat, actor_id)
    target = await bot.get_chat_member(chat, uid)
    if target.user.is_bot or not hierarchy_allows(db, actor, target, chat):
        return '⛔ Не можна покарати цього користувача: недостатній рівень або захищений учасник.'
    if effective_level(db, actor, chat) < max(minimum_level(key), command_levels(chat)[key]):
        return '⛔ Недостатньо прав для виконання команди.'
    if target.status != 'administrator':
        return None
    own = await bot.get_chat_member(chat, bot.id)
    if own.status != 'administrator' or not getattr(own, 'can_restrict_members', False):
        return '⚠️ Надайте Nebulla право «Блокувати користувачів».'
    if not getattr(own, 'can_promote_members', False):
        logging.info('Admin punishment blocked: missing promote right chat=%s actor=%s target=%s', chat, actor_id, uid)
        return ('⚠️ Цей користувач є адміністратором Telegram.\n\n'
                'Надайте мені право «Призначати адміністраторів», щоб я міг автоматично зняти його адміністративні права та застосувати покарання.\n\n'
                'Після надання права повторіть команду.')
    if not getattr(target, 'can_be_edited', False):
        logging.info('Admin punishment blocked: uneditable target chat=%s actor=%s target=%s', chat, actor_id, uid)
        return '⚠️ Telegram не дозволяє мені зняти права цього адміністратора. Попросіть власника групи зняти їх вручну та повторіть команду.'
    try:
        # Passing False for every administrator privilege demotes the member.
        ok = await bot.promote_chat_member(
            chat, uid, is_anonymous=False, can_manage_chat=False,
            can_delete_messages=False, can_manage_video_chats=False,
            can_restrict_members=False, can_promote_members=False,
            can_change_info=False, can_invite_users=False,
            can_post_stories=False, can_edit_stories=False, can_delete_stories=False,
            can_post_messages=False, can_edit_messages=False,
            can_pin_messages=False, can_manage_topics=False)
        if not ok:
            raise RuntimeError('Telegram did not confirm demotion')
        with db:
            db.execute('INSERT INTO nebulla_mod_log(chat,actor,target,command,reason,at) VALUES (?,?,?,?,?,?)',
                       (chat, actor_id, uid, 'auto:demote', 'Зняття прав Telegram перед '+key, int(time.time())))
        logging.info('Telegram admin demoted chat=%s actor=%s target=%s command=%s', chat, actor_id, uid, key)
        fresh = await bot.get_chat_member(chat, uid)
        if fresh.status in ('administrator', 'creator'):
            return '⚠️ Telegram не підтвердив зняття адміністративних прав. Покарання не виконано.'
    except Exception:
        logging.exception('Telegram admin demotion failed chat=%s actor=%s target=%s', chat, actor_id, uid)
        return '⚠️ Не вдалося підтвердити зняття прав адміністратора. Перевірте його статус вручну; покарання не виконано.'
    return None

async def handle(message):
    chat=message.chat.id
    if not enabled(chat) or not message.from_user or message.sender_chat: return
    key=command_key(message.text or '')
    if key not in MOD_LEVELS: return
    raw=' '.join(message.text.strip().split())
    _,rest=moderation_match(raw)
    bot=message.bot
    actor_id=message.from_user.id
    async with LOCK:
        try:
            with closing(sqlite3.connect('state.db',timeout=5)) as db:
                tables(db)
                actor=await bot.get_chat_member(chat,actor_id)
                rank=effective_level(db,actor,chat)
                if rank<max(minimum_level(key),command_levels(chat)[key]):
                    return await message.reply('Недостатньо прав.')
                if key=='!адміни':
                    admins=await bot.get_chat_administrators(chat)
                    known={member.user.id:member for member in admins if member.status=='creator'}
                    for (admin_id,) in db.execute('SELECT user_id FROM nebulla_admin_levels WHERE chat=?',(chat,)):
                        if admin_id in known: continue
                        try:
                            member=await bot.get_chat_member(chat,admin_id)
                            if effective_level(db,member,chat)>0: known[admin_id]=member
                        except Exception:
                            logging.warning('Cannot verify Nebulla admin %s',admin_id)
                    admins=list(known.values())
                    groups={level:[] for level in range(1,6)}
                    unassigned=[]
                    for member in admins:
                        if member.user.is_bot: continue
                        level=effective_level(db,member,chat)
                        user=member.user
                        name=user.full_name
                        label=f'<a href="tg://user?id={user.id}">{html.escape(name)}</a>'
                        if member.status=='creator': label+=' (власник)'
                        if level in groups: groups[level].append((member.status!='creator',name.casefold(),label))
                        else: unassigned.append(label)
                    blocks=[]
                    for level in range(5,0,-1):
                        names=[item[2] for item in sorted(groups[level])]
                        blocks.append(f'<b>{level} рівень:</b>\n'+('\n'.join(names) if names else '—'))
                    if unassigned: blocks.append('<b>Без рівня Nebulla:</b>\n'+'\n'.join(unassigned))
                    # Split on whole lines so Telegram HTML tags remain intact.
                    chunks=[]; body=''
                    for line in '\n\n'.join(blocks).split('\n'):
                        if len(body)+len(line)>3500:
                            chunks.append(body);body=''
                        body+=('\n' if body else '')+line
                    if body: chunks.append(body)
                    for chunk in chunks:
                        await message.reply('🛡 <b>Адміністрація чату</b>\n\n<blockquote>'+chunk+'</blockquote>',parse_mode='HTML')
                    return
                if key=='!правила':
                    row=db.execute('SELECT body FROM nebulla_mod_rules WHERE chat=?',(chat,)).fetchone()
                    return await message.reply(row[0] if row else 'Правила ще не встановлено.',parse_mode=None)
                if key=='!змінити правила':
                    if not rest or len(rest)>3000: return await message.reply('Формат: !змінити правила текст (до 3000 символів).')
                    with db: db.execute('INSERT OR REPLACE INTO nebulla_mod_rules VALUES (?,?)',(chat,rest))
                    return await message.reply('Правила збережено.')
                if key in ('!журнал','!статистика адмінів','!банлист','!мутлист','!неактив'):
                    if key=='!журнал':
                        rows=db.execute('SELECT actor,target,command,at FROM nebulla_mod_log WHERE chat=? ORDER BY id DESC LIMIT 20',(chat,)).fetchall()
                        lines=[f'{await history_name(bot,a,chat)} → {await history_name(bot,t,chat)}: {html.escape(c)}' for a,t,c,at in rows]
                    elif key=='!статистика адмінів':
                        rows=db.execute('SELECT actor,COUNT(*) FROM nebulla_mod_log WHERE chat=? GROUP BY actor ORDER BY COUNT(*) DESC LIMIT 30',(chat,)).fetchall()
                        lines=[f'{await history_name(bot,a,chat)}: {n} дій' for a,n in rows]
                    elif key=='!неактив':
                        rows=db.execute('SELECT user_id,name,last_seen FROM group_roster WHERE chat=? AND present=1 AND last_seen>0 AND last_seen<? ORDER BY last_seen LIMIT 40',(chat,int(time.time())-86400)).fetchall()
                        lines=[f'<a href="tg://user?id={u}">{html.escape(n or str(u))}</a>: {(int(time.time())-t)//86400} дн.' for u,n,t in rows]
                    else:
                        kind='ban' if key=='!банлист' else 'mute'
                        rows=db.execute('SELECT uid FROM nebulla_mod_state WHERE chat=? AND kind=? AND (expires=0 OR expires>?) LIMIT 50',(chat,kind,int(time.time()))).fetchall()
                        lines=[]
                        for (uid,) in rows:
                            try:
                                member=await bot.get_chat_member(chat,uid)
                                if (kind=='ban' and member.status=='kicked') or (kind=='mute' and member.status=='restricted' and not member.can_send_messages): lines.append(mention(member.user))
                            except Exception: continue
                    return await message.reply(('Записи (до 50):\n<blockquote>'+'\n'.join(lines[:20])+'</blockquote>') if lines else 'Немає записів.',parse_mode='HTML')
                parts=rest.split(maxsplit=1)
                arg=parts[0] if parts and parts[0].startswith('@') else ''
                reason=parts[1] if arg and len(parts)>1 else '' if arg else rest
                if key in ('!закріпити','!відкріпити','!видалити') and not message.reply_to_message:
                    return await message.reply('Відповідай на потрібне повідомлення.')
                if key in ('!рівень','!варни','!інфо') and not arg and not message.reply_to_message: target=actor
                elif key=='!розбан' and arg.isdigit(): target=await bot.get_chat_member(chat,int(arg))
                elif key=='!розбан' and rest.isdigit(): target=await bot.get_chat_member(chat,int(rest));reason=''
                else: target=await target_user(message,db,arg)
                uid=target.user.id
                if key in ('!рівень','!інфо','!варни','!історія покарань'):
                    n=db.execute('SELECT n FROM nebulla_mod_warn WHERE chat=? AND uid=?',(chat,uid)).fetchone()
                    if key=='!історія покарань':
                        body,keyboard=await history_view(bot,db,uid,actor_id,0,chat)
                        return await message.reply(body,parse_mode='HTML',reply_markup=keyboard)
                    return await message.reply(f'{mention(target.user)}\nРівень: {effective_level(db,target,chat)}/5\nПопередження: {n[0] if n else 0}',parse_mode='HTML')
                if key=='!репорт':
                    if uid==actor_id or target.user.is_bot: return await message.reply('Некоректний учасник.')
                    with db: db.execute('INSERT INTO nebulla_mod_log(chat,actor,target,command,reason,at) VALUES (?,?,?,?,?,?)',(chat,actor_id,uid,key,reason[:300],int(time.time())))
                    return await message.reply('Скаргу записано в журнал адміністрації.')
                if target.user.is_bot or not hierarchy_allows(db,actor,target,chat):
                    return await message.reply('Не можна виконати дію щодо себе, власника, бота або адміністратора рівного чи вищого рівня.')
                if key=='!бан' and target.status=='kicked':
                    return await message.reply('🚫 '+mention(target.user)+' вже заблокований у цій групі.',parse_mode='HTML')
                if key in ('!кік','!мут','!розмут','варн') and (target.status in ('left','kicked') or (target.status=='restricted' and not target.is_member)):
                    return await message.reply('Користувач зараз не є учасником групи.')
                now=int(time.time())
                kind=None;expires=0;response=None;demoted=False
                if key=='!видалити': ok=await bot.delete_message(chat,message.reply_to_message.message_id)
                elif key=='!закріпити': ok=await bot.pin_chat_message(chat,message.reply_to_message.message_id,disable_notification=True)
                elif key=='!відкріпити': ok=await bot.unpin_chat_message(chat,message.reply_to_message.message_id)
                elif key in ('!бан','!кік','!мут'):
                    if key=='!кік' and target.status in ('administrator','creator'):
                        return await message.reply('Telegram не дозволяє обмежувати чинного адміністратора. Спочатку окремо зніми його права.')
                    if key=='!мут':
                        bits=reason.split(maxsplit=1)
                        minutes=int(bits[0]) if bits and bits[0].isdigit() else None
                        if minutes is not None and not 1<=minutes<=43200: return await message.reply('Тривалість муту: 1–43200 хвилин.')
                        if target.status=='administrator':
                            error=await prepare_admin_punishment(message,db,actor_id,uid,key)
                            if error: return await message.reply(error)
                            demoted=True
                        expires=now+minutes*60 if minutes is not None else 0
                        kind='mute'
                        response='🔇 '+mention(target.user)+' тепер у муті '+('на '+duration(minutes,('хвилину','хвилини','хвилин')) if minutes is not None else 'назавжди')+'.'
                        ok=await bot.restrict_chat_member(chat,uid,ChatPermissions(can_send_messages=False,can_send_audios=False,can_send_documents=False,can_send_photos=False,can_send_videos=False,can_send_video_notes=False,can_send_voice_notes=False,can_send_polls=False,can_send_other_messages=False,can_add_web_page_previews=False),until_date=expires or None)
                    else:
                        bits=reason.split(maxsplit=1)
                        days=int(bits[0]) if key=='!бан' and bits and bits[0].isdigit() else None
                        if days is not None and not 1<=days<=365: return await message.reply('Тривалість бану: 1–365 днів.')
                        if key=='!бан' and target.status=='administrator':
                            error=await prepare_admin_punishment(message,db,actor_id,uid,key)
                            if error: return await message.reply(error)
                            demoted=True
                        expires=now+days*86400 if days is not None else 0
                        ok=await bot.ban_chat_member(chat,uid,revoke_messages=False,until_date=expires or None)
                        if ok and key=='!кік': ok=await bot.unban_chat_member(chat,uid,only_if_banned=True)
                        if key=='!бан':
                            kind='ban'
                            response='🚫 '+mention(target.user)+' заблоковано '+('на '+duration(days,('день','дні','днів')) if days is not None else 'назавжди')+'.'
                elif key=='!розбан': ok=await bot.unban_chat_member(chat,uid,only_if_banned=True)
                elif key=='!розмут':
                    group=await bot.get_chat(chat)
                    if group.permissions is None: return await message.reply('Не вдалося отримати стандартні дозволи групи.')
                    ok=await bot.restrict_chat_member(chat,uid,group.permissions)
                elif key in ('варн','-варн','!очистити варни'):
                    row=db.execute('SELECT n FROM nebulla_mod_warn WHERE chat=? AND uid=?',(chat,uid)).fetchone()
                    n=row[0] if row else 0
                    n=0 if key=='!очистити варни' else max(0,n+(1 if key=='варн' else -1))
                    with db: db.execute('INSERT OR REPLACE INTO nebulla_mod_warn VALUES (?,?,?)',(chat,uid,n))
                    ok=True
                    if key=='варн':
                        cfg=warn_settings(chat)
                        action=cfg['action']
                        response=warning_text(mention(target.user),n,cfg)
                        if n>=cfg['threshold'] and action!='none':
                            fresh_actor=await bot.get_chat_member(chat,actor_id)
                            fresh_target=await bot.get_chat_member(chat,uid)
                            if hierarchy_allows(db,fresh_actor,fresh_target,chat) and fresh_target.status not in ('administrator','creator'):
                                applied=False
                                try:
                                    if action=='mute':
                                        expires=now+cfg['mute_minutes']*60
                                        applied=await bot.restrict_chat_member(chat,uid,ChatPermissions(can_send_messages=False,can_send_audios=False,can_send_documents=False,can_send_photos=False,can_send_videos=False,can_send_video_notes=False,can_send_voice_notes=False,can_send_polls=False,can_send_other_messages=False,can_add_web_page_previews=False),until_date=expires)
                                        if applied: kind='mute'
                                    elif action=='ban':
                                        expires=now+cfg['ban_days']*86400
                                        applied=await bot.ban_chat_member(chat,uid,until_date=expires)
                                        if applied: kind='ban'
                                    elif action=='kick':
                                        applied=await bot.ban_chat_member(chat,uid)
                                        if applied: applied=await bot.unban_chat_member(chat,uid,only_if_banned=True)
                                except Exception:
                                    logging.exception('Automatic warning punishment failed')
                                if applied:
                                    with db:
                                        db.execute('UPDATE nebulla_mod_warn SET n=0 WHERE chat=? AND uid=?',(chat,uid))
                                        db.execute('INSERT INTO nebulla_mod_log(chat,actor,target,command,reason,at,duration_seconds) VALUES (?,?,?,?,?,?,?)',(chat,actor_id,uid,'auto:'+action,'Ліміт варнів',now,expires-now if expires else 0))
                                    response=warning_text(target.user.full_name,n,cfg)+'\n✅ Покарання застосовано: '+punishment_label(cfg)+'. Варни скинуто.'
                                else: response+='\n⚠️ Варн збережено, але автоматичне покарання не виконано.'
                            else: response+='\n⚠️ Автоматичне покарання недоступне щодо цього адміністратора.'
                else: return
                if not ok: return await message.reply('⚠️ Права Telegram знято, але покарання не підтверджено.' if demoted else 'Telegram не підтвердив дію.')
                with db:
                    if kind: db.execute('INSERT OR REPLACE INTO nebulla_mod_state VALUES (?,?,?,?)',(chat,uid,kind,expires))
                    if key in ('!розбан','!розмут'): db.execute('DELETE FROM nebulla_mod_state WHERE chat=? AND uid=? AND kind=?',(chat,uid,'ban' if key=='!розбан' else 'mute'))
                    db.execute('INSERT INTO nebulla_mod_log(chat,actor,target,command,reason,at,duration_seconds) VALUES (?,?,?,?,?,?,?)',(chat,actor_id,uid,key,reason[:300],now,(expires-now if expires else 0) if key in ('!мут','!бан') else None))
                await message.reply(response or ('✅ '+key+' — '+mention(target.user)),parse_mode='HTML')
        except ValueError as exc:
            await message.reply(str(exc),parse_mode=None)
        except Exception:
            logging.exception('Test moderation command failed')
            await message.reply('⚠️ Права Telegram знято, але покарання не підтверджено. Перевірте статус учасника.' if locals().get('demoted',False) else 'Не вдалося виконати дію. Перевір права бота та формат команди.')
