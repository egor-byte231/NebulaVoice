import sqlite3

def allowed(chat,key):
    if chat != -1003926014033: return True
    with sqlite3.connect('state.db',timeout=5) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_manager_disabled'").fetchone(): return True
        return not bool(c.execute('SELECT 1 FROM chat_manager_disabled WHERE chat=? AND key=?',(chat,key)).fetchone())

def option(chat,key,default):
    if chat != -1003926014033: return default
    with sqlite3.connect('state.db',timeout=5) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_manager_options'").fetchone(): return default
        row=c.execute('SELECT value FROM chat_manager_options WHERE chat=? AND key=?',(chat,key)).fetchone()
        return type(default)(row[0]) if row else default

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
