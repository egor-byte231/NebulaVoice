"""Conservative, persistent AetherComputee accounting shared across models."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
import json

IST = ZoneInfo('Asia/Kolkata')
WARSAW = ZoneInfo('Europe/Warsaw')
DAILY_LIMIT = 1_500_000  # base daily allocation
PROVIDER_DAILY_LIMIT = 5_000_000
MONTHLY_LIMIT = 46_500_000
FRONTIER_LIMIT = 900_000
FRONTIER_REQUESTS = 950
FRONTIER = {'AetherComputee GLM 5.4', 'AetherComputee Claude Fable 5.2'}
PORTAL = 'https://aethercomputee.com/'

class AetherBudgetExceeded(Exception):
    pass


class AetherTemporarilyUnavailable(Exception):
    """Local concurrency slot unavailable or provider cooldown active."""
    pass


def init(db):
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS aether_quota (day TEXT, route TEXT, tokens INTEGER NOT NULL, attempts INTEGER NOT NULL, PRIMARY KEY(day,route))')
        db.execute('CREATE TABLE IF NOT EXISTS aether_quota_start (id INTEGER PRIMARY KEY CHECK(id=1), day TEXT NOT NULL)')
        # Preserve already-accounted days when upgrading from the first version.
        db.execute('INSERT OR IGNORE INTO aether_quota_start SELECT 1, MIN(day) FROM aether_quota HAVING MIN(day) IS NOT NULL')


def provider_day(now=None):
    return (now or datetime.now(IST)).astimezone(IST).date().isoformat()


def totals(db, day):
    daily = db.execute('SELECT COALESCE(SUM(tokens),0) FROM aether_quota WHERE day=?', (day,)).fetchone()[0]
    monthly = db.execute('SELECT COALESCE(SUM(tokens),0) FROM aether_quota WHERE day LIKE ? AND day<=?', (day[:7]+'-%',day)).fetchone()[0]
    frontier, attempts = db.execute('SELECT COALESCE(SUM(tokens),0), COALESCE(SUM(attempts),0) FROM aether_quota WHERE day=? AND route IN (?,?)', (day,*sorted(FRONTIER))).fetchone()
    return daily, monthly, frontier, attempts


def start_account(db, day=None):
    day = day or provider_day()
    # Use first recorded day on upgrades; never grant a historical balance to
    # an account just configured partway through a month.
    with db:
        db.execute('INSERT OR IGNORE INTO aether_quota_start VALUES (1,COALESCE((SELECT MIN(day) FROM aether_quota),?))', (day,))


def snapshot(db, day=None):
    day = day or provider_day()
    today = date.fromisoformat(day)
    month_start = today.replace(day=1)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    row = db.execute('SELECT day FROM aether_quota_start WHERE id=1').fetchone()
    first = row[0] if row else db.execute('SELECT MIN(day) FROM aether_quota').fetchone()[0]
    start = max(month_start, min(today, date.fromisoformat(first) if first else today))
    days = (today-start).days+1
    daily, monthly, frontier, frontier_requests = totals(db, day)
    previous = monthly-daily
    past_budget = min(MONTHLY_LIMIT, (days-1)*DAILY_LIMIT)
    accrued = min(MONTHLY_LIMIT, days*DAILY_LIMIT)
    carry = max(0,past_budget-previous)
    balance_at_start = max(0,accrued-previous)
    limit = min(PROVIDER_DAILY_LIMIT,balance_at_start)
    bank_remaining = max(0,accrued-monthly)
    requests, month_requests = db.execute('SELECT COALESCE(SUM(CASE WHEN day=? THEN attempts ELSE 0 END),0),COALESCE(SUM(attempts),0) FROM aether_quota WHERE day LIKE ? AND day<=?', (day, day[:7]+'-%',day)).fetchone()
    last_day = today+timedelta(days=1)==next_month
    return dict(day=day, month=day[:7], start=start.isoformat(), base=DAILY_LIMIT,
                carry=carry, limit=limit, provider_daily=PROVIDER_DAILY_LIMIT,
                used=daily, remaining=max(0,limit-daily), bank_remaining=bank_remaining,
                carry_next=0 if last_day else bank_remaining,
                expiring=bank_remaining if last_day else 0,
                month_used=monthly, month_limit=MONTHLY_LIMIT, month_remaining=max(0,MONTHLY_LIMIT-monthly),
                provider_monthly=50_000_000, month_reset=next_month.isoformat(),
                requests=requests, month_requests=month_requests, frontier=frontier, frontier_requests=frontier_requests)


def panel_snapshot(db, day=None):
    current=snapshot(db,day)
    start,end=map(date.fromisoformat,(current['start'],current['day']))
    current['history']=[snapshot(db,(start+timedelta(days=i)).isoformat()) for i in range((end-start).days+1)]
    return current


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
        db.execute('INSERT OR IGNORE INTO aether_quota_start VALUES (1,(SELECT MIN(day) FROM aether_quota))')
        budget = snapshot(db, day)
        if (amount > budget['remaining'] or amount > budget['month_remaining'] or
            (route in FRONTIER and (budget['frontier']+amount > FRONTIER_LIMIT or budget['frontier_requests'] >= FRONTIER_REQUESTS))):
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
