"""Persistent per-model quota; retain reservations if upstream usage is unknown."""
from datetime import datetime, timezone, timedelta
from nebulla_text_providers import MUNITO_MODELS
from nebulla_aether_quota import estimate


class MunitoBudgetExceeded(Exception):
    pass


def day(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date().isoformat()


def reset_seconds(now=None):
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)-now).total_seconds()


def init(db):
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS munito_quota (day TEXT, route TEXT, tokens INTEGER NOT NULL, PRIMARY KEY(day,route))')


def used(db, route, date=None):
    row = db.execute('SELECT tokens FROM munito_quota WHERE day=? AND route=?', (date or day(), route)).fetchone()
    return row[0] if row else 0


def remaining(db, route):
    return max(0, MUNITO_MODELS[route][1]-used(db,route))


def reserve(db, route, payload, now=None):
    date, amount = day(now), estimate(payload)
    limit = MUNITO_MODELS[route][1]
    with db:
        db.execute('INSERT OR IGNORE INTO munito_quota VALUES (?,?,0)', (date,route))
        cur = db.execute('UPDATE munito_quota SET tokens=tokens+? WHERE day=? AND route=? AND tokens+?<=?', (amount,date,route,amount,limit))
        if cur.rowcount != 1:
            raise MunitoBudgetExceeded('Munito local daily quota exhausted')
    return date, amount


def settle(db, route, reservation, usage):
    actual = (usage or {}).get('total_tokens')
    if type(actual) is not int or actual < 0:
        return
    date, amount = reservation
    with db:
        db.execute('UPDATE munito_quota SET tokens=MAX(0,tokens+?) WHERE day=? AND route=?', (actual-amount,date,route))


def mark_exhausted(db, route, date):
    with db:
        db.execute('INSERT INTO munito_quota VALUES (?,?,?) ON CONFLICT(day,route) DO UPDATE SET tokens=MAX(tokens,excluded.tokens)', (date,route,MUNITO_MODELS[route][1]))
