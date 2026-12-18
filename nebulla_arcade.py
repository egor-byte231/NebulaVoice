"""Deterministic, free-to-play 3D arcade. Client sends inputs, never a score."""
import secrets
import time
from pathlib import Path
from aiohttp import web

STEPS=600
CAP=30
GAMES={'parkour','racing'}


def obstacle(seed, n):
    v=(seed ^ ((n+1)*2654435761)) & 0xffffffff
    v=((v ^ (v>>16))*2246822519)&0xffffffff
    v=((v ^ (v>>13))*3266489917)&0xffffffff
    v=(v ^ (v>>16))&0xffffffff
    return v%3-1, (v>>8)%3


def replay(game, seed, inputs):
    lane=0; height=0; pos=0; hits=0; passed=0; speed=10; prev=0
    for action in inputs:
        if action&1 and not prev&1: lane=max(-1,lane-1)
        if action&2 and not prev&2: lane=min(1,lane+1)
        if game=='parkour':
            if action&4 and not prev&4 and height==0: height=8
            speed=10
        else:
            speed=max(6,min(18,speed+(1 if action&4 else -2 if action&8 else (1 if speed<12 else -1 if speed>12 else 0))))
        before=pos; pos+=speed
        for n in range(before//300,pos//300):
            target,kind=obstacle(seed,n)
            if lane==target and (game=='racing' or height==0 or kind==2): hits+=1
            else: passed+=1
        height=max(0,height-1);prev=action
    return {'distance':pos,'passed':passed,'hits':hits,'score':max(0,passed*100-hits*75+pos//10)}


async def schema(q):
    await q('CREATE TABLE IF NOT EXISTS social_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, ref TEXT, item TEXT, delta INTEGER NOT NULL, UNIQUE(uid,ref))')
    await q('CREATE TABLE IF NOT EXISTS arcade_runs (token TEXT PRIMARY KEY, uid INTEGER NOT NULL, game TEXT NOT NULL, seed INTEGER NOT NULL, started INTEGER NOT NULL, finished INTEGER, score INTEGER, reward INTEGER)')
    await q('CREATE INDEX IF NOT EXISTS arcade_user ON arcade_runs(uid,started)')


def install_arcade_routes(app, mini):
    async def page(request):
        return web.FileResponse(Path(__file__).with_name('nebulla_arcade.html'),headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
    async def api(request):
        try:
            payload=await request.json(); user,_=mini.authenticate(payload['initData']); uid=int(user['id']); op=payload['op']
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
            raise web.HTTPUnauthorized() from None
        q=mini.query; await schema(q); now=int(time.time()); day=now//86400
        if op=='start':
            game=payload.get('game')
            if not isinstance(game,str) or game not in GAMES: raise web.HTTPBadRequest()
            token=secrets.token_urlsafe(24); seed=secrets.randbits(32)
            # Keep one start per 5 seconds and discard abandoned/old sessions.
            await q('DELETE FROM arcade_runs WHERE finished IS NULL AND score IS NULL AND started<?',(now-600,))
            rows=await q('''INSERT INTO arcade_runs(token,uid,game,seed,started)
                SELECT ?,?,?,?,? WHERE NOT EXISTS(SELECT 1 FROM arcade_runs WHERE uid=? AND started>?) RETURNING token''',(token,uid,game,seed,now,uid,now-5))
            if not rows: raise web.HTTPTooManyRequests()
            return web.json_response({'token':token,'seed':seed,'steps':STEPS})
        if op=='finish':
            token=payload.get('token'); raw=payload.get('inputs')
            if not isinstance(token,str) or len(token)>64 or not isinstance(raw,str) or len(raw)!=STEPS or any(c not in '0123456789abcdef' for c in raw): raise web.HTTPBadRequest()
            rows=await q('SELECT * FROM arcade_runs WHERE token=? AND uid=?',(token,uid))
            if not rows: raise web.HTTPNotFound()
            run=rows[0]; elapsed=now-run['started']; day=run['started']//86400
            if run['finished'] is None:
                if not 59<=elapsed<=300: raise web.HTTPBadRequest(text='Invalid run duration')
                if run['score'] is None:
                    result=replay(run['game'],run['seed'],[int(c,16) for c in raw])
                    amount=min(10,max(0,(result['passed']-result['hits'])//3))
                    await q('UPDATE arcade_runs SET score=?,reward=? WHERE token=? AND uid=? AND score IS NULL',(result['score'],amount,token,uid))
                run=(await q('SELECT * FROM arcade_runs WHERE token=? AND uid=?',(token,uid)))[0]
                score,amount=run['score'],run['reward']
                # Atomic daily allowance and unique ledger reference across retries.
                await q('''INSERT OR IGNORE INTO social_ledger(uid,ref,item,delta)
                    SELECT ?,?,'arcade:'||?,MAX(0,MIN(?,?-COALESCE((SELECT SUM(delta) FROM social_ledger WHERE uid=? AND ref LIKE ?),0)))''',
                    (uid,f'arcade:{day}:{token}',run['game'],amount,CAP,uid,f'arcade:{day}:%'))
                # Reference day is anchored to the run start, including midnight retries.
                reward=(await q('SELECT delta FROM social_ledger WHERE uid=? AND ref=?',(uid,f'arcade:{day}:{token}')))[0]['delta']
                await q('UPDATE arcade_runs SET finished=?,score=?,reward=? WHERE token=? AND uid=? AND finished IS NULL',(now,score,reward,token,uid))
            run=(await q('SELECT score,reward FROM arcade_runs WHERE token=? AND uid=?',(token,uid)))[0]
            return web.json_response(dict(run))
        if op=='view':
            balance=(await q('SELECT COALESCE(SUM(delta),0) AS n FROM social_ledger WHERE uid=?',(uid,)))[0]['n']
            earned=(await q('SELECT COALESCE(SUM(delta),0) AS n FROM social_ledger WHERE uid=? AND ref LIKE ?',(uid,f'arcade:{day}:%')))[0]['n']
            records=await q('SELECT game,MAX(score) AS score FROM arcade_runs WHERE uid=? AND finished IS NOT NULL GROUP BY game',(uid,))
            return web.json_response(dict(balance=balance,earned=earned,cap=CAP,records={r['game']:r['score'] for r in records}))
        raise web.HTTPBadRequest()
    app.router.add_get('/social/arcade',page)
    app.router.add_post('/social/arcade/api',api)
