"""Conservative, persistent AetherComputee accounting shared across models."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
import json

IST = ZoneInfo('Asia/Kolkata')
WARSAW = ZoneInfo('Europe/Warsaw')
DAILY_LIMIT = 1_500_000
MONTHLY_LIMIT = 46_500_000
FRONTIER_LIMIT = 900_000
FRONTIER_REQUESTS = 950
FRONTIER = {'AetherComputee GLM 5.4', 'AetherComputee Claude Fable 5.2'}
PORTAL = 'https://aethercomputee.com/'

class AetherBudgetExceeded(Exception):
    pass


def init(db):
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS aether_quota (day TEXT, route TEXT, tokens INTEGER NOT NULL, attempts INTEGER NOT NULL, PRIMARY KEY(day,route))')


def provider_day(now=None):
    return (now or datetime.now(IST)).astimezone(IST).date().isoformat()


def totals(db, day):
    daily = db.execute('SELECT COALESCE(SUM(tokens),0) FROM aether_quota WHERE day=?', (day,)).fetchone()[0]
    monthly = db.execute('SELECT COALESCE(SUM(tokens),0) FROM aether_quota WHERE day LIKE ?', (day[:7]+'-%',)).fetchone()[0]
    frontier, attempts = db.execute('SELECT COALESCE(SUM(tokens),0), COALESCE(SUM(attempts),0) FROM aether_quota WHERE day=? AND route IN (?,?)', (day,*sorted(FRONTIER))).fetchone()
    return daily, monthly, frontier, attempts


def estimate(payload):
    # UTF-8 bytes conservatively bound ordinary text token counts, plus framing
    # and the full requested completion (including reasoning).
    return len(json.dumps(payload.get('messages', []), ensure_ascii=False).encode('utf-8')) + 256 + int(payload['max_tokens'])


def reserve(db, route, payload, now=None):
    day = provider_day(now)
    amount = estimate(payload)
    with db:
        # Acquire a SQLite write lock before reading shared usage. Reservations
        # survive restarts, including requests whose outcome is unknown.
        db.execute('INSERT OR IGNORE INTO aether_quota VALUES (?,?,0,0)', (day,route))
        daily, monthly, frontier, attempts = totals(db, day)
        if (daily+amount > DAILY_LIMIT or monthly+amount > MONTHLY_LIMIT or
            (route in FRONTIER and (frontier+amount > FRONTIER_LIMIT or attempts >= FRONTIER_REQUESTS))):
            raise AetherBudgetExceeded('AetherComputee local quota exhausted')
        db.execute('UPDATE aether_quota SET tokens=tokens+?, attempts=attempts+1 WHERE day=? AND route=?', (amount, day, route))
    return day, amount


def settle(db, route, reservation, usage):
    # No reliable usage? Keep full reservation rather than undercount a timeout,
    # failed reply, cancellation or upstream response without token metadata.
    actual = (usage or {}).get('total_tokens')
    if type(actual) is not int or actual <= 0:
        return
    day, amount = reservation
    with db:
        db.execute('UPDATE aether_quota SET tokens=tokens+? WHERE day=? AND route=?', (actual-amount,day,route))


def reminder(now=None):
    local = (now or datetime.now(WARSAW)).astimezone(WARSAW)
    if local.time() < time(19,30):
        return None
    # The reminder is fixed at 19:30 Warsaw as requested. In summer the
    # provider's midnight IST is 20:30 Warsaw, so state the actual reset time.
    scan = local.astimezone(IST)
    reset = datetime.combine(scan.date(), time(), IST).astimezone(WARSAW)
    if reset.date() != local.date():
        reset = (datetime.combine(scan.date()+timedelta(days=1), time(), IST)).astimezone(WARSAW)
    return local.date().isoformat(), reset.strftime('%H:%M'), local >= reset
