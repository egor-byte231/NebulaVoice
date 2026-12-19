"""Nebulla Social board game rooms and skill-based reward ledger."""
import asyncio, json, secrets, time
from pathlib import Path
from aiohttp import web
from nebulla_board_rules import GAMES,new,act,bot,public
from nebulla_avatar_assets import AVATAR_FILES, VISITOR_FILES, CLUB_ANIMATIONS_FILE

CAP=30
WIN_REWARD=3

async def schema(q):
    await q('''CREATE TABLE IF NOT EXISTS nebulla_board_rooms (code TEXT PRIMARY KEY, game TEXT NOT NULL, host INTEGER NOT NULL, guest INTEGER NOT NULL DEFAULT 0, mode TEXT NOT NULL, is_public INTEGER NOT NULL, state TEXT NOT NULL, rev INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL, updated INTEGER NOT NULL)''')
    await q('CREATE INDEX IF NOT EXISTS nebulla_board_host ON nebulla_board_rooms(host,updated)')
    await q('CREATE INDEX IF NOT EXISTS nebulla_board_guest ON nebulla_board_rooms(guest,updated)')
    await q('CREATE TABLE IF NOT EXISTS social_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, ref TEXT, item TEXT, delta INTEGER NOT NULL, UNIQUE(uid,ref))')


def install_board_routes(app,mini):
    lock=asyncio.Lock(); initialized=False
    def reply(data):return web.json_response(data,headers={'Cache-Control':'no-store'})
    async def page(_):return web.FileResponse(Path(__file__).with_name('nebulla_board.html'),headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
    async def get(q,code):
        rows=await q('SELECT * FROM nebulla_board_rooms WHERE code=?',(code,));return rows[0] if rows else None
    async def balance(q,uid):
        day=int(time.time())//86400
        n=(await q('SELECT COALESCE(SUM(delta),0) AS n FROM social_ledger WHERE uid=?',(uid,)))[0]['n'];e=(await q('SELECT COALESCE(SUM(delta),0) AS n FROM social_ledger WHERE uid=? AND ref LIKE ?',(uid,f'arcade:{day}:%')))[0]['n']
        return {'balance':n,'earned':e,'cap':CAP}
    async def result(q,r,uid):
        s=json.loads(r['state']);p=0 if r['host']==uid else 1
        v=public(s,p);waiting=r['mode']=='online' and not r['guest'];v.update(code=r['code'],mode=r['mode'],waiting=waiting,rev=r['rev'],is_public=bool(r['is_public']),reward=0)
        if waiting:v['legal']=[]
        if s['winner']==p and r['mode']=='bot':
            # Fixed reward only for completed wins against the server bot. No stakes.
            # Day anchored to room creation; old matches expire for rewards after 24 hours.
            day=r['created']//86400; ref=f'arcade:{day}:board:{r["code"]}'
            if int(time.time())-r['created']<86400:
                await q('''INSERT OR IGNORE INTO social_ledger(uid,ref,item,delta)
                    SELECT ?,?,?,MAX(0,MIN(?,?-COALESCE((SELECT SUM(delta) FROM social_ledger WHERE uid=? AND ref LIKE ?),0)))''',(uid,ref,'board:'+r['game'],WIN_REWARD,CAP,uid,f'arcade:{day}:%'))
            credits=await q('SELECT delta FROM social_ledger WHERE uid=? AND ref=?',(uid,ref));v['reward']=credits[0]['delta'] if credits else 0
        return v
    def run_bot(s):
        for _ in range(120):
            if s['winner'] is not None or s['turn']!=1:return
            bot(s)
        # The next poll continues an unusually long bot turn.
    async def save(q,r,s,now):
        await q('UPDATE nebulla_board_rooms SET state=?,rev=rev+1,updated=? WHERE code=?',(json.dumps(s,separators=(',',':')),now,r['code']))
        return await get(q,r['code'])
    async def api(request):
        nonlocal initialized
        try:
            data=await request.json();user,_=mini.authenticate(data['initData']); uid=int(user['id']);op=data['op']
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):raise web.HTTPUnauthorized() from None
        # Board games are an owner-only preview until explicitly released.
        if mini.owner_id <= 0 or uid != mini.owner_id:
            raise web.HTTPForbidden(text='Ігри поки доступні лише власнику бота.')
        q=mini.query; now=int(time.time())
        async with lock:
            if not initialized:await schema(q);initialized=True
            if op=='lobby':
                rooms=await q("SELECT code,game FROM nebulla_board_rooms WHERE mode='online' AND is_public=1 AND guest=0 AND host<>? AND updated>? ORDER BY updated DESC LIMIT 20",(uid,now-3600))
                recent=await q('SELECT code,game,mode,state,updated FROM nebulla_board_rooms WHERE host=? OR guest=? ORDER BY updated DESC LIMIT 12',(uid,uid)); matches=[]
                for r in recent:
                    s=json.loads(r['state']);matches.append(dict(code=r['code'],game=r['game'],mode=r['mode'],finished=s['winner'] is not None,updated=r['updated']))
                return reply(dict(**(await balance(q,uid)),rooms=[dict(r) for r in rooms],matches=matches))
            if op=='create':
                game=data.get('game');mode=data.get('mode');variant=data.get('variant','classic')
                if not isinstance(game,str) or game not in GAMES or mode not in ('bot','online') or variant not in ('classic','transfer','long') or variant=='transfer' and game!='durak' or variant=='long' and game!='backgammon' or game=='blackjack' and mode=='online':raise web.HTTPBadRequest()
                # Avoid database flooding by duplicate taps and rapid room creation.
                recent=await q('SELECT COUNT(*) AS n FROM nebulla_board_rooms WHERE host=? AND created>?',(uid,now-60))
                if recent[0]['n']>=8:raise web.HTTPTooManyRequests(text='Зачекай хвилину перед створенням нової гри.')
                code=secrets.token_hex(5).upper();s=new(game,variant)
                if mode=='bot':run_bot(s)
                await q('INSERT INTO nebulla_board_rooms(code,game,host,mode,is_public,state,created,updated) VALUES (?,?,?,?,?,?,?,?)',(code,game,uid,mode,int(mode=='online' and data.get('public') is True),json.dumps(s,separators=(',',':')),now,now))
                return reply(await result(q,await get(q,code),uid))
            code=data.get('code')
            if not isinstance(code,str) or len(code)!=10:raise web.HTTPBadRequest()
            r=await get(q,code.upper())
            if not r:raise web.HTTPNotFound(text='Стіл не знайдено.')
            if op=='join':
                if r['mode']!='online' or now-r['updated']>3600 and not r['guest']:raise web.HTTPNotFound(text='Стіл закритий.')
                if uid not in (r['host'],r['guest']):
                    if r['guest']:raise web.HTTPConflict(text='Стіл вже зайнятий.')
                    await q('UPDATE nebulla_board_rooms SET guest=?,rev=rev+1,updated=? WHERE code=? AND guest=0',(uid,now,r['code']));r=await get(q,r['code'])
            if uid not in (r['host'],r['guest']):raise web.HTTPForbidden()
            s=json.loads(r['state']);p=0 if uid==r['host'] else 1
            if op=='move':
                aid=data.get('action');rev=data.get('rev')
                if type(rev) is not int or rev!=r['rev']:raise web.HTTPConflict(text='Стан гри змінився. Онови хід.')
                if not isinstance(aid,str) or len(aid)>40 or s['turn']!=p or s['winner'] is not None or r['mode']=='online' and not r['guest']:raise web.HTTPBadRequest(text='Зараз не твій хід.')
                try:act(s,aid)
                except ValueError:raise web.HTTPBadRequest(text='Недоступний хід.') from None
                if r['mode']=='bot':run_bot(s)
                r=await save(q,r,s,now)
            elif op not in ('join','view'):raise web.HTTPBadRequest()
            elif r['mode']=='bot' and s['winner'] is None and s['turn']==1:
                run_bot(s);r=await save(q,r,s,now)
            return reply(await result(q,r,uid))
    async def poker_asset(request):
        name=request.match_info['name']
        if name in {'nebulla_poker3d.js','nebulla_club.js','nebulla_motion.js'}:
            path=Path(__file__).with_name(name)
        elif name in {'table-wood.jpg','table-wood-normal.jpg','table-wood-rough.jpg','table-floor.jpg','table-floor-normal.jpg','table-floor-rough.jpg','table-wall.jpg','table-leather.jpg','table-leather-normal.jpg','table-felt.jpg','table-felt-normal.jpg','table-velvet.jpg','table-carpet.jpg'}:
            path=Path(__file__).with_name('nebulla_table_textures')/name.removeprefix('table-')
        elif name == 'table-textures.txt':
            path=Path(__file__).with_name('nebulla_table_textures')/'NOTICE.txt'
        elif name in AVATAR_FILES or name in VISITOR_FILES or name in {CLUB_ANIMATIONS_FILE,'three.module.min.js','three.core.min.js','GLTFLoader.js','BufferGeometryUtils.js','SkeletonUtils.js','daniel.glb','NOTICE.txt'}:
            path=Path(__file__).with_name('nebulla_3d_assets')/name
        else:raise web.HTTPNotFound()
        if not path.is_file():raise web.HTTPNotFound()
        return web.FileResponse(path,headers={'Cache-Control':'public, max-age=86400' if name not in {'nebulla_poker3d.js','nebulla_club.js','nebulla_motion.js'} else 'no-cache','X-Content-Type-Options':'nosniff'})
    app.router.add_get('/social/board/3d/{name}',poker_asset)
    app.router.add_get('/social/board',page)
    app.router.add_post('/social/board/api',api)
