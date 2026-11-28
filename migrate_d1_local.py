"""Run once on stopped Azure bot, with its D1 environment loaded."""
import os, sqlite3, json, urllib.request, datetime
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()
account=os.getenv('CF_D1_ACCOUNT_ID') or os.getenv('CF_ACCOUNT_ID_1')
token=next((os.getenv(k,'').strip() for k in ('CF_D1_API_TOKEN','CF_D1_TOKEN','D1_API_TOKEN','CLOUDFLARE_D1_API_TOKEN') if os.getenv(k,'').strip()),'')
database=os.getenv('CF_D1_DATABASE_ID','1b287158-f5ab-4261-a4f3-539e015f434b')
if not account or not token: raise SystemExit('Missing D1 credentials')
def query(sql,params=()):
    req=urllib.request.Request(f'https://api.cloudflare.com/client/v4/accounts/{account}/d1/database/{database}/query',data=json.dumps({'sql':sql,'params':list(params)}).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=60) as response:
        data=json.load(response)
    if not data.get('success') or not all(r.get('success') for r in data['result']): raise RuntimeError(str(data.get('errors')))
    return data['result'][0]['results']
def ident(s): return '"'+s.replace('"','""')+'"'
stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
os.umask(0o077)
folder=Path('local_backups'); folder.mkdir(mode=0o700,exist_ok=True)
if not Path('state.db').is_file(): raise SystemExit('state.db missing')
db=sqlite3.connect('state.db')
backup=sqlite3.connect(folder/f'pre-d1-{stamp}.db')
db.backup(backup); backup.close()
export=sqlite3.connect(folder/f'd1-export-{stamp}.db')
tables=query("SELECT name,sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL ORDER BY name")
skip={'runtime_lease','runtime_preference','nebula_snapshot_chunks','nebula_snapshot_head','cloud_reservations','worker_results_v2','load_results'}
for table in tables:
    name=table['name']
    if name.startswith(('sqlite_','_cf_')): continue
    export.execute(table['sql'])
    offset=0
    while True:
        rows=query('SELECT * FROM '+ident(name)+' ORDER BY rowid LIMIT 100 OFFSET ?', (offset,))
        if not rows: break
        cols=list(rows[0])
        export.executemany('INSERT INTO '+ident(name)+' ('+','.join(map(ident,cols))+') VALUES ('+','.join('?' for _ in cols)+')',([r[c] for c in cols] for r in rows))
        offset+=len(rows)
    export.commit()
    print('Exported',name,offset,flush=True)
# Local records win; preserve the complete remote export for conflicts.
with db:
    for table in tables:
        name=table['name']
        if name in skip or name.startswith(('sqlite_','_cf_')): continue
        db.execute(table['sql'].replace('CREATE TABLE ','CREATE TABLE IF NOT EXISTS ',1) if 'IF NOT EXISTS' not in table['sql'].upper() else table['sql'])
        localcols={r[1] for r in db.execute('PRAGMA table_info('+ident(name)+')')}
        cols=[r[1] for r in export.execute('PRAGMA table_info('+ident(name)+')') if r[1] in localcols]
        if not cols: continue
        colsql=','.join(map(ident,cols))
        before=db.total_changes
        db.executemany('INSERT OR IGNORE INTO '+ident(name)+' ('+colsql+') VALUES ('+','.join('?' for _ in cols)+')',export.execute('SELECT '+colsql+' FROM '+ident(name)))
        print('Merged',name,db.total_changes-before,flush=True)
    if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise RuntimeError('Integrity check failed')
export.close(); db.close()
print('Migration complete. Backup and remote export:',folder)
