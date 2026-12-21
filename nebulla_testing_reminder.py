"""Persistent owner reminders for one activation of private testing mode."""
import re
import secrets
import time
from dataclasses import dataclass

INTERVAL = 300
RETRY = 30
MAX_SECONDS = 365 * 24 * 3600


@dataclass(frozen=True)
class Reminder:
    session: str
    next_at: float
    muted: bool
    awaiting: bool


def initialize(db):
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS testing_mode (id INTEGER PRIMARY KEY, enabled INTEGER)')
        db.execute('INSERT OR IGNORE INTO testing_mode VALUES (1,0)')
        db.execute('''CREATE TABLE IF NOT EXISTS testing_reminder (
            id INTEGER PRIMARY KEY CHECK(id=1), session TEXT NOT NULL,
            next_at REAL NOT NULL, muted INTEGER NOT NULL, awaiting INTEGER NOT NULL)''')


def _state(db):
    row = db.execute('SELECT session,next_at,muted,awaiting FROM testing_reminder WHERE id=1').fetchone()
    return Reminder(row[0], row[1], bool(row[2]), bool(row[3])) if row else None


def _enabled(db):
    return bool(db.execute('SELECT enabled FROM testing_mode WHERE id=1').fetchone()[0])


def _new(db, now):
    db.execute('INSERT INTO testing_reminder VALUES (1,?,?,0,0)', (secrets.token_hex(16), now + INTERVAL))
    return _state(db)


def sync(db, now=None):
    """Migrate an already-active mode; preserve snooze and mute across restarts."""
    now = time.time() if now is None else now
    state = _state(db)
    if not _enabled(db):
        if state:
            with db:
                db.execute('DELETE FROM testing_reminder WHERE id=1')
        return None
    if state is None:
        with db:
            return _new(db, now)
    return state


def set_enabled(db, enabled, now=None):
    now = time.time() if now is None else now
    initialize(db)
    with db:
        if _enabled(db) != bool(enabled):
            db.execute('UPDATE testing_mode SET enabled=? WHERE id=1', (int(bool(enabled)),))
            db.execute('DELETE FROM testing_reminder WHERE id=1')
            if enabled:
                return _new(db, now)
            return None
    return sync(db, now)


def parse_duration(text):
    match = re.fullmatch(r'\s*([0-9]{1,6})\s*(хв(?:илин[аи]?)?|год(?:ин[аи]?)?|min(?:ute)?s?|h(?:our)?s?)\.?\s*',
                         text or '', re.IGNORECASE)
    if not match:
        return None
    amount = int(match[1])
    unit = match[2].lower()
    seconds = amount * (60 if unit.startswith(('хв', 'min')) else 3600)
    return seconds if 0 < seconds <= MAX_SECONDS else None


def action(db, session, name, now=None, seconds=None):
    state = sync(db, now)
    if not state or state.session != session:
        return False
    now = time.time() if now is None else now
    with db:
        if name == 'mute':
            db.execute('UPDATE testing_reminder SET muted=1,awaiting=0 WHERE id=1')
        elif name == 'ask':
            db.execute('UPDATE testing_reminder SET awaiting=1 WHERE id=1')
        elif name == 'cancel':
            db.execute('UPDATE testing_reminder SET awaiting=0 WHERE id=1')
        elif name == 'snooze' and state.awaiting and seconds and 0 < seconds <= MAX_SECONDS:
            db.execute('UPDATE testing_reminder SET muted=0,awaiting=0,next_at=? WHERE id=1', (now+seconds,))
        else:
            return False
    return True


def claim_due(db, now=None):
    now = time.time() if now is None else now
    state = sync(db, now)
    if not state or state.muted or state.next_at > now:
        return None
    with db:
        db.execute('UPDATE testing_reminder SET next_at=? WHERE id=1', (now+INTERVAL,))
    return _state(db)


def retry(db, claim, now=None):
    now = time.time() if now is None else now
    with db:
        db.execute('''UPDATE testing_reminder SET next_at=? WHERE id=1 AND session=?
            AND next_at=? AND muted=0''', (now+RETRY, claim.session, claim.next_at))
