"""Independent UTC daily group moderation and report budgets."""
import datetime

LIMITS={"free":{"auto":30000,"report":10000},"premium":{"auto":50000,"report":20000}}

def day():
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()

def snapshot(db,chat,premium=False,date=None):
    date=date or day()
    db.execute("CREATE TABLE IF NOT EXISTS smartmod_group_usage (day TEXT,chat INTEGER,kind TEXT,tokens INTEGER NOT NULL,PRIMARY KEY(day,chat,kind))")
    rows=dict(db.execute("SELECT kind,tokens FROM smartmod_group_usage WHERE day=? AND chat=?",(date,chat)))
    return {k:{"limit":v,"used":rows.get(k,0),"remaining":max(0,v-rows.get(k,0))} for k,v in LIMITS["premium" if premium else "free"].items()}

def charge(db,chat,kind,tokens,date=None):
    if kind not in ("auto","report"): raise ValueError("Invalid budget")
    snapshot(db,chat,date=date)
    db.execute("INSERT INTO smartmod_group_usage VALUES (?,?,?,?) ON CONFLICT(day,chat,kind) DO UPDATE SET tokens=tokens+excluded.tokens",(date or day(),chat,kind,max(0,int(tokens))))
    db.commit()
