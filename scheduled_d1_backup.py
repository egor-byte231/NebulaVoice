import asyncio, base64, datetime, json, logging, os, secrets, sqlite3, tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

HOURS=(6,12,15,19,23)
ZONE=ZoneInfo('Europe/Kyiv')
BUDGET=50000

async def monitor(db,session,bot,owner):
    db.execute('CREATE TABLE IF NOT EXISTS scheduled_backup_runs (slot TEXT PRIMARY KEY, status TEXT, detail TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS scheduled_backup_budget (day TEXT PRIMARY KEY, used INTEGER NOT NULL)')
    db.commit()
    async def query(sql,params=(),cost=0):
        account=os.getenv('CF_D1_ACCOUNT_ID') or os.getenv('CF_ACCOUNT_ID_1')
        token=next((os.getenv(k,'').strip() for k in ('CF_D1_API_TOKEN','CF_D1_TOKEN','D1_API_TOKEN','CLOUDFLARE_D1_API_TOKEN') if os.getenv(k,'').strip()),'')
        database=os.getenv('CF_D1_DATABASE_ID','1b287158-f5ab-4261-a4f3-539e015f434b')
        if not account or not token: raise RuntimeError('Missing D1 credentials')
        day=datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        with db:
            used=db.execute('SELECT used FROM scheduled_backup_budget WHERE day=?',(day,)).fetchone()
            if (used[0] if used else 0)+cost>BUDGET: raise RuntimeError('Local D1 backup write budget exceeded')
            if cost: db.execute('INSERT INTO scheduled_backup_budget VALUES (?,?) ON CONFLICT(day) DO UPDATE SET used=used+excluded.used',(day,cost))
        url=f'https://api.cloudflare.com/client/v4/accounts/{account}/d1/database/{database}/query'
        async with session.post(url,headers={'Authorization':'Bearer '+token},json={'sql':sql,'params':list(params)},allow_redirects=False) as response:
            data=await response.json()
            if response.status!=200 or not data.get('success') or not all(r.get('success') for r in data.get('result',[])):
                raise RuntimeError(f'D1 HTTP {response.status}: {data.get("errors") or data.get("result")}')
            return data['result'][0].get('results',[])
    async def upload():
        generation=secrets.token_hex(16)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'state.db'
            target=sqlite3.connect(path)
            try: db.backup(target)
            finally: target.close()
            await query('CREATE TABLE IF NOT EXISTS nebula_snapshot_chunks (generation TEXT, part INTEGER, data TEXT, PRIMARY KEY(generation,part))')
            await query('CREATE TABLE IF NOT EXISTS nebula_snapshot_head (id INTEGER PRIMARY KEY, generation TEXT, chunks INTEGER)')
            count=0
            with path.open('rb') as stream:
                while True:
                    chunk=stream.read(60000)
                    if not chunk: break
                    await query('INSERT INTO nebula_snapshot_chunks VALUES (?,?,?)',(generation,count,base64.b64encode(chunk).decode('ascii')),cost=2)
                    count+=1
            rows=await query('SELECT COUNT(*) AS n FROM nebula_snapshot_chunks WHERE generation=?',(generation,))
            if rows[0]['n']!=count: raise RuntimeError('Incomplete D1 snapshot')
            await query('INSERT INTO nebula_snapshot_head VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET generation=excluded.generation,chunks=excluded.chunks',(generation,count),cost=2)
            # Publish first; retain previous snapshot if cleanup fails.
            try:
                rows=await query('SELECT COUNT(*) AS n FROM nebula_snapshot_chunks WHERE generation<>?',(generation,))
                await query('DELETE FROM nebula_snapshot_chunks WHERE generation<>?',(generation,),cost=2*rows[0]['n'])
            except Exception as exc:
                return f'{count} частин; попередження очищення: {exc}'
            return f'{count} частин, {path.stat().st_size} байт'
    while True:
        now=datetime.datetime.now(ZONE)
        slot=now.strftime('%Y-%m-%d %H:00')
        if now.hour in HOURS and not db.execute('SELECT 1 FROM scheduled_backup_runs WHERE slot=?',(slot,)).fetchone():
            with db: db.execute('INSERT INTO scheduled_backup_runs VALUES (?,?,?)',(slot,'running',''))
            try:
                detail=await upload()
                status='ok'
                message='✅ Nebulla — резервну копію SQLite передано до Cloudflare D1.\\n'+detail
            except Exception as exc:
                status='error'
                detail=f'{type(exc).__name__}: {exc}'
                message='⚠️ Nebulla — помилка резервного копіювання.\\n'+detail+'\\nОсновний бот продовжує працювати.'
            with db: db.execute('UPDATE scheduled_backup_runs SET status=?,detail=? WHERE slot=?',(status,detail,slot))
            future=[f'{h:02d}:00' for h in HOURS if h>now.hour]+[f'{h:02d}:00 (завтра)' for h in HOURS if h<=now.hour]
            try: await bot.send_message(owner,message.replace('\\n','\n')+'\nНаступні копіювання (Київ): '+', '.join(future),parse_mode=None)
            except Exception: logging.exception('Backup owner notification failed')
        await asyncio.sleep(20)
