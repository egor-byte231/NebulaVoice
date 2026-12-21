"""Persistent, bounded health checks for unavailable text routes."""
from datetime import datetime, timezone, timedelta

BASE_DELAY=300
MAX_DELAY=3600
SCOPE_GAP=300
DAILY_PROBE_CAP=24


def init(db):
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS text_recovery (route TEXT PRIMARY KEY, attempts INTEGER NOT NULL, last_probe REAL NOT NULL, next_probe REAL NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS text_recovery_scope (scope TEXT PRIMARY KEY, day TEXT NOT NULL, probes INTEGER NOT NULL, last_probe REAL NOT NULL)')


def scope_ready(db,scope,now,day):
    row=db.execute('SELECT day,probes,last_probe FROM text_recovery_scope WHERE scope=?',(scope,)).fetchone()
    return not row or (now-row[2]>=SCOPE_GAP and (row[0]!=day or row[1]<DAILY_PROBE_CAP))


def due(db,name,now):
    row=db.execute('SELECT last_probe,next_probe FROM text_recovery WHERE route=?',(name,)).fetchone()
    last=db.execute('SELECT ts FROM text_last_status WHERE route=?',(name,)).fetchone()
    last_status=last[0] if last else 0
    next_probe=max(row[1] if row else 0,last_status+BASE_DELAY)
    return next_probe<=now, row[0] if row else 0


def claim(db,name,scope,now,day):
    # Record before sending; a restart never restarts the retry counter.
    with db:
        db.execute('INSERT INTO text_recovery VALUES (?,0,?,?) ON CONFLICT(route) DO UPDATE SET last_probe=excluded.last_probe,next_probe=excluded.next_probe',(name,now,now+BASE_DELAY))
        db.execute('INSERT INTO text_recovery_scope VALUES (?,?,1,?) ON CONFLICT(scope) DO UPDATE SET probes=CASE WHEN day=excluded.day THEN probes+1 ELSE 1 END,day=excluded.day,last_probe=excluded.last_probe',(scope,day,now))


def finish(db,name,now,result):
    with db:
        row=db.execute('SELECT attempts FROM text_recovery WHERE route=?',(name,)).fetchone()
        failures=row[0] if row else 0
        if result=='ok':
            failures=0
        elif result=='error':
            failures+=1
        delay=min(MAX_DELAY,BASE_DELAY*2**min(4,failures))
        db.execute('UPDATE text_recovery SET attempts=?,next_probe=? WHERE route=?',(failures,now+delay,name))


def reset_verified(db,name):
    if db.execute('SELECT 1 FROM text_recovery WHERE route=?',(name,)).fetchone():
        with db:
            db.execute('DELETE FROM text_recovery WHERE route=?',(name,))


def quota_room(db,scope,now):
    """Existing usage ledger is UTC; for Vaaya conservatively include overlapping UTC dates."""
    utc=datetime.fromtimestamp(now,timezone.utc)
    day=utc.date().isoformat()
    if scope=='SandBase':
        attempts=db.execute("SELECT COALESCE(SUM(attempts),0) FROM text_usage WHERE day=? AND route LIKE 'SandBase %'",(day,)).fetchone()[0]
        return attempts<199
    if scope=='Vaaya':
        ist=timezone(timedelta(hours=5,minutes=30))
        start=utc.astimezone(ist).replace(hour=0,minute=0,second=0,microsecond=0).astimezone(timezone.utc).date().isoformat()
        tokens=db.execute("SELECT COALESCE(SUM(tokens),0) FROM text_usage WHERE day BETWEEN ? AND ? AND route LIKE 'Vaaya %'",(start,day)).fetchone()[0]
        return tokens<198_000
    return True
