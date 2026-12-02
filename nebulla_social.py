"""Owner-only social beta. Uses existing authenticated Mini App events."""
from datetime import datetime, timezone
from aiohttp import web

TIERS = [('Бронза',50),('Срібло',150),('Золото',400),('Легендарне',1000),('Міфічне',2500)]
SHOP = {'shield':('🛡️ Космічний щит',400),'clown':('🤡 Клоун',250),'vip':('💎 VIP-значок',1000),'theme':('🎨 Космічна тема',500),'gift':('🎁 Подарунок',200),'mark':('☄️ Зоряне клеймо',250),'alarm':('⏰ Космічний будильник',100)}
async def social_api(app, uid, payload):
    if not app.owner_id or uid != app.owner_id:
        raise web.HTTPForbidden()
    if not isinstance(payload,dict):
        raise web.HTTPBadRequest()
    op, key = payload.get('op'), payload.get('id')
    if op not in ('view','claim','buy','daily') or (op in ('claim','buy') and not isinstance(key,str)):
        raise web.HTTPBadRequest()
    q=app.query
    await q("""CREATE TABLE IF NOT EXISTS social_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,
        ref TEXT, item TEXT, delta INTEGER NOT NULL, UNIQUE(uid,ref))""")
    now=datetime.now(timezone.utc)
    day=int(now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
    rows=await q("""SELECT kind, COUNT(*) AS n, COUNT(DISTINCT CAST(at/86400 AS INTEGER)) AS days,
        SUM(CASE WHEN at>=? THEN 1 ELSE 0 END) AS today
        FROM mini_events WHERE author=? GROUP BY kind""",(day,uid))
    counts={r['kind']:r['n'] for r in rows}
    total=sum(counts.values())
    today=sum(r['today'] or 0 for r in rows)
    days=(await q('SELECT COUNT(DISTINCT CAST(at/86400 AS INTEGER)) AS n FROM mini_events WHERE author=?',(uid,)))[0]['n']
    achievements=[]
    for category,name,value in [('audio','🎙️ Транскрипції',counts.get('audio',0)),('text','🤖 Запити ШІ',counts.get('text',0)),('all','🌌 Дії в Nebulla',total),('days','🔥 Активні дні',days)]:
        targets=[1,3,7,14,30,45,60,90,120,180] if category=='days' else [1,5,10,20,50,100,200,500,1000,2500]
        for idx,target in enumerate(targets):
            tier,reward=TIERS[idx//2]
            achievements.append(dict(id=f'{category}:{target}',name=f'{name} · {target}',progress=min(value,target),target=target,tier=tier,reward=reward))
    notice=''
    if op=='claim':
        a=next((a for a in achievements if a['id']==key),None)
        if not a or a['progress']<a['target']:
            raise web.HTTPBadRequest()
        await q('INSERT OR IGNORE INTO social_ledger(uid,ref,delta) VALUES (?,?,?)',(uid,'claim:'+key,a['reward']))
    elif op=='daily':
        if today<5:
            notice='Потрібно 5 дій за день.'
        else:
            await q('INSERT OR IGNORE INTO social_ledger(uid,ref,delta) VALUES (?,?,?)',(uid,'daily:'+str(day),25))
    elif op=='buy':
        if key not in SHOP:
            raise web.HTTPBadRequest()
        price=SHOP[key][1]
        rows=await q("""INSERT INTO social_ledger(uid,item,delta)
            SELECT ?,?,? WHERE (SELECT COALESCE(SUM(delta),0) FROM social_ledger WHERE uid=?)>=?
            RETURNING id""",(uid,key,-price,uid,price))
        notice='Придбано в тестовий інвентар.' if rows else 'Недостатньо N-Coins.'
    ledger=await q('SELECT ref,item,delta FROM social_ledger WHERE uid=?',(uid,))
    refs={r['ref'] for r in ledger}
    for a in achievements:
        a['claimed']='claim:'+a['id'] in refs
    inventory=[dict(name=name,count=sum(r['item']==key for r in ledger)) for key,(name,price) in SHOP.items() if any(r['item']==key for r in ledger)]
    return web.json_response(dict(balance=sum(r['delta'] for r in ledger),level=1+total//25,total=total,today=today,achievements=achievements,shop=[dict(id=k,name=v[0],price=v[1]) for k,v in SHOP.items()],inventory=inventory,season=now.strftime('%Y-%m'),notice=notice),headers={'Cache-Control':'no-store'})
