"""Migrate group configuration when Telegram upgrades a group to a supergroup."""
import logging
import sqlite3
import shutil
from pathlib import Path

# Only configuration and roster rows; message IDs must not be copied between chats.
CONFIG = {
    'chat_manager_options': 'chat',
    'chat_manager_disabled': 'chat',
    'chat_manager_log': 'chat',
    'text_groups': 'chat',
    'text_disabled': 'chat',
    'text_notices': 'chat',
    'text_trigger_settings': 'chat',
    'icebreaker_settings': 'chat',
    'icebreaker_history': 'chat',
    'icebreaker_user_history': 'chat',
    'social_top_disabled': 'chat',
    'social_top_settings': 'chat',
    'morning_disabled': 'chat',
    'morning_delivery': 'chat',
    'morning_progress': 'chat',
    'morning_attempts': 'chat',
    'nebulla_call_settings': 'chat_id',
    'nebulla_call_optout': 'chat_id',
    'nebulla_call_activity': 'chat_id',
    'nebulla_call_cooldown': 'chat_id',
    'group_roster': 'chat',
    'broadcast_chats': 'chat',
    'owner_ignore': 'chat',
    'ignore_pending': 'chat',
    'ignore_group_users': 'chat',
}

def resolve_chat(chat):
    with sqlite3.connect('state.db', timeout=5) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_migrations'").fetchone():
            return chat
        seen = set()
        while chat not in seen:
            seen.add(chat)
            row = conn.execute('SELECT new_chat FROM chat_migrations WHERE old_chat=?', (chat,)).fetchone()
            if not row:
                return chat
            chat = row[0]
        raise ValueError('Cyclic chat migration')

def migrate_chat(conn, old, new):
    if old >= 0 or new >= 0 or old == new:
        return False
    conn.execute('CREATE TABLE IF NOT EXISTS chat_migrations (old_chat INTEGER PRIMARY KEY, new_chat INTEGER NOT NULL)')
    if conn.execute('SELECT 1 FROM chat_migrations WHERE old_chat=?', (old,)).fetchone():
        return False
    # RP settings use their own database. Copy before committing the migration marker.
    rp = Path('nebulla_rp.sqlite3')
    if rp.exists():
        with sqlite3.connect(rp, timeout=5) as r:
            if r.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
                row = r.execute('SELECT value FROM settings WHERE key=?', ('disabled:'+str(old),)).fetchone()
                if row:
                    r.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('disabled:'+str(new), row[0]))
    folder = Path('chat_manager_photos')
    photo = folder / (str(old)+'.jpg')
    if photo.exists():
        shutil.copyfile(photo, folder / (str(new)+'.jpg'))
    with conn:
        for table, column in CONFIG.items():
            cols = [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]
            if column not in cols:
                continue
            # Existing explicit old settings replace defaults created in the new chat.
            # History/log rows with globally unique IDs can be updated in place.
            if table in ('chat_manager_log','icebreaker_history','icebreaker_user_history'):
                conn.execute(f'UPDATE "{table}" SET "{column}"=? WHERE "{column}"=?', (new, old))
                continue
            names = ','.join('"'+c+'"' for c in cols)
            projection = ','.join('?' if c == column else '"'+c+'"' for c in cols)
            conn.execute(f'INSERT OR REPLACE INTO "{table}" ({names}) SELECT {projection} FROM "{table}" WHERE "{column}"=?', (new, old))
            conn.execute(f'DELETE FROM "{table}" WHERE "{column}"=?', (old,))
        # Explicit disabled flags must survive even if the new chat was pre-registered.
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_membership'").fetchone():
            conn.execute('INSERT OR REPLACE INTO publication_membership VALUES (?,0)', (old,))
            conn.execute('INSERT OR REPLACE INTO publication_membership VALUES (?,1)', (new,))
        conn.execute('INSERT INTO chat_migrations VALUES (?,?)', (old,new))
    logging.info('Group settings migrated: %s -> %s', old, new)
    return True
