"""Non-notifying profile links; explicit mentions are reserved for actions."""
import html
import re
import sqlite3
from contextlib import closing
from pathlib import Path

def cached_username(uid):
    # Prefer the most recent observed group identity, including removed usernames.
    for path, query in (
        ('state.db', 'SELECT username FROM group_roster WHERE user_id=? ORDER BY COALESCE(last_seen,joined,first_seen) DESC LIMIT 1'),
        ('nebulla_rp.sqlite3', 'SELECT username FROM users WHERE id=?'),
    ):
        if not Path(path).is_file():
            continue
        try:
            with closing(sqlite3.connect(path, timeout=0.2)) as conn:
                row=conn.execute(query,(uid,)).fetchone()
            if row is not None:
                return row[0] or ''
        except sqlite3.Error:
            continue
    return ''

def profile_url(uid, username=None):
    uid=int(uid)
    username=cached_username(uid) if username is None else username
    username=str(username or '').lstrip('@')
    if re.fullmatch(r'[A-Za-z0-9_]+',username):
        return 'https://t.me/'+username
    return f'tg://openmessage?user_id={uid}'

def profile_link(uid, name, username=None, *, notify=False):
    label=html.escape(str(name))
    if not uid or int(uid)<=0:
        return label
    url=f'tg://user?id={int(uid)}' if notify else profile_url(uid,username)
    return f'<a href="{url}">{label}</a>'
