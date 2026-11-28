import sqlite3, base64, datetime, os, argparse
from pathlib import Path
p=argparse.ArgumentParser()
p.add_argument('--export',type=Path)
args=p.parse_args()
os.umask(0o077)
folder=Path('local_backups')
exports=sorted(folder.glob('d1-export-*.db'))
source=args.export or (exports[-1] if exports else None)
if source is None: raise SystemExit('No original D1 export found')
remote=sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True)
head=remote.execute('SELECT generation,chunks FROM nebula_snapshot_head WHERE id=1').fetchone()
if not head: raise SystemExit('No snapshot head')
rows=remote.execute('SELECT * FROM nebula_snapshot_chunks WHERE generation=? ORDER BY 2',(head[0],)).fetchall()
if len(rows)!=head[1] or [r[1] for r in rows]!=list(range(head[1])): raise SystemExit('Incomplete snapshot')
stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
path=folder/f'recovered-original-{stamp}.db'
with path.open('xb') as f:
    for row in rows: f.write(base64.b64decode(row[2],validate=True))
old=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
if old.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise SystemExit('Snapshot integrity failed')
local=sqlite3.connect(Path('state.db').resolve().as_uri()+'?mode=ro',uri=True)
print('Original snapshot recovered:',path)
for name,conn in [('D1 snapshot',old),('VPS current',local)]:
    print(name)
    for table,sql in [('overview_daily','SELECT day,scope,voices,circles FROM overview_daily ORDER BY day,scope'),('usage_daily','SELECT day,SUM(successes) FROM usage_daily GROUP BY day ORDER BY day')]:
        print(table)
        try:
            for row in conn.execute(sql): print(row)
        except sqlite3.Error as exc: print(exc)
print('No live data changed. Compare historical counters before merging overlapping days.')
