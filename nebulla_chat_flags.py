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
