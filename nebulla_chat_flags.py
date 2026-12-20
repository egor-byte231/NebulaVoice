import sqlite3

AUDIO_KEYS=('voice','circle')

def initialize_group_audio(c,chat):
    """Set defaults once, preserving known groups and later user choices."""
    if chat>=0: return
    c.execute('CREATE TABLE IF NOT EXISTS chat_audio_initialized (chat INTEGER PRIMARY KEY)')
    if c.execute('SELECT 1 FROM chat_audio_initialized WHERE chat=?',(chat,)).fetchone(): return
    # Acquire the write lock before inspecting state and seeding both switches.
    if not c.execute('INSERT OR IGNORE INTO chat_audio_initialized VALUES (?)',(chat,)).rowcount: return
    c.execute('CREATE TABLE IF NOT EXISTS chat_manager_disabled (chat INTEGER,key TEXT,PRIMARY KEY(chat,key))')
    known=c.execute('SELECT 1 FROM chat_manager_disabled WHERE chat=? AND key IN (?,?)',(chat,*AUDIO_KEYS)).fetchone()
    for table,where,args in (
        ('publication_membership','chat=?',(chat,)),
        ('chat_manager_log','chat=? AND key IN (?,?)',(chat,*AUDIO_KEYS)),
    ):
        if not known and c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
            known=c.execute(f'SELECT 1 FROM {table} WHERE {where} LIMIT 1',args).fetchone()
    if not known:
        c.executemany('INSERT OR IGNORE INTO chat_manager_disabled VALUES (?,?)',((chat,key) for key in AUDIO_KEYS))

def allowed(chat,key):
    with sqlite3.connect('state.db',timeout=5) as c:
        if chat<0 and key in AUDIO_KEYS: initialize_group_audio(c,chat)
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_manager_disabled'").fetchone(): return True
        return not bool(c.execute('SELECT 1 FROM chat_manager_disabled WHERE chat=? AND key=?',(chat,key)).fetchone())

def option(chat,key,default):
    with sqlite3.connect('state.db',timeout=5) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_manager_options'").fetchone(): return default
        row=c.execute('SELECT value FROM chat_manager_options WHERE chat=? AND key=?',(chat,key)).fetchone()
        return type(default)(row[0]) if row else default


async def trusted_linked_sender(message):
    """Only manually sent messages from the currently linked discussion channel."""
    sender=getattr(message,'sender_chat',None)
    if not sender or message.chat.type not in ('group','supergroup') or sender.type!='channel' or getattr(message,'is_automatic_forward',False):
        return False
    try:
        group=await message.bot.get_chat(message.chat.id)
        return group.type=='supergroup' and getattr(group,'linked_chat_id',None)==sender.id
    except Exception:
        import logging
        logging.warning('Trusted linked channel verification failed: chat=%s',message.chat.id,exc_info=True)
        return False

async def group_sender_admin(message):
    sender=getattr(message,'sender_chat',None)
    if not sender or message.chat.type not in ('group','supergroup') or getattr(message,'is_automatic_forward',False):
        return False
    return sender.id==message.chat.id or await trusted_linked_sender(message)

AD_DOMAINS={
 'telegram':('t.me','telegram.me','telegram.org'),
 'discord':('discord.gg','discord.com','discordapp.com'),
 'instagram':('instagram.com','instagr.am'),
 'tiktok':('tiktok.com',),
 'youtube':('youtube.com','youtu.be'),
 'facebook':('facebook.com','fb.com','fb.me'),
 'x':('x.com','twitter.com','t.co'),
 'twitch':('twitch.tv',),
 'whatsapp':('whatsapp.com','wa.me'),
 'reddit':('reddit.com','redd.it'),
 'snapchat':('snapchat.com',),
 'viber':('viber.com',),
 'vk':('vk.com','vk.ru'),
 'threads':('threads.net','threads.com'),
 'kick':('kick.com',),
 'shorteners':('bit.ly','tinyurl.com','cutt.ly','t.ly','is.gd','linktr.ee')
}

def advertising_link(message, selected):
    import re
    from urllib.parse import urlsplit
    raw=message.text or message.caption or ''
    urls=[]
    for entity in (message.entities or message.caption_entities or []):
        if entity.type=='text_link': urls.append(entity.url or '')
        elif entity.type=='url':
            urls.append(raw.encode('utf-16-le')[entity.offset*2:(entity.offset+entity.length)*2].decode('utf-16-le',errors='ignore'))
    urls.extend(re.findall(r'(?:https?://|www\.)[^\s<>]+|(?<![@\w])(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s<>]*)?',raw,re.I))
    for url in urls:
        try: host=(urlsplit(url if '://' in url else 'https://'+url).hostname or '').lower().rstrip('.')
        except ValueError: continue
        if not host: continue
        if 'all' in selected: return True
        if any(host==d or host.endswith('.'+d) for k in selected for d in AD_DOMAINS.get(k,())): return True
    return False
