"""Owner-only social beta. Uses existing authenticated Mini App events."""
from datetime import datetime, timezone, timedelta
import asyncio
import logging
import time
import random
import secrets
import json
from zoneinfo import ZoneInfo
from aiogram.exceptions import TelegramAPIError
from aiohttp import web

from nebulla_rp import RP_PHOTOS, rp_photo_path, RP_PHOTO_DIR, category as rp_category

_rp_query = None

def bind_rp_query(query):
    global _rp_query
    _rp_query = query

async def rp_photo_owned(uid,name):
    if _rp_query is None: return False
    rows=await _rp_query('SELECT 1 FROM social_ledger WHERE uid=? AND item=? AND delta<0 LIMIT 1',(uid,'rp:'+name))
    return bool(rows)

def rp_shop_fields(key):
    if not key.startswith(('rp:','legend:')): return {}
    prefix,name=key.split(':',1)
    return dict(subcategory='Легендарні' if prefix=='legend' else 'Звичайні',description='Фото для RP-команди «'+name+'». Назавжди.',image='/social/rp-photo/'+('legend-' if prefix=='legend' else '')+RP_PHOTOS[name])

RP_ROULETTES = {f'rp-wheel:{i+1}': list(RP_PHOTOS)[i*16:(i+1)*16] for i in range(4)}
LEGEND_ROULETTES = {'legend-wheel:1': ["обійняти","поцілувати","фліртувати","спокусити","засосати","подарувати квіти","воскресити","привіт","пригорнутися","посидіти під пледом","випити","добраніч"], 'legend-wheel:2': ["вбити","отруїти","викрасти","проклясти","заморозити","спалити","застрелити","покарати","зв'язати","вкусити","заплакати"]}
LEGEND_NAMES = set(sum(LEGEND_ROULETTES.values(), []))
def item_path(key):
    prefix,name=key.split(':',1)
    return RP_PHOTO_DIR / 'legendary' / RP_PHOTOS[name] if prefix=='legend' else rp_photo_path(name)

async def selected_rp_photo(uid,name):
    if _rp_query is None: return None
    try:
        rows=await _rp_query('SELECT item FROM social_rp_selection WHERE uid=? AND name=?',(uid,name))
    except Exception:
        rows=[]
    keys=([rows[0]['item']] if rows else [])+['legend:'+name,'rp:'+name]
    for key in keys:
        if key.startswith('legend:') and name not in LEGEND_NAMES: continue
        if await _rp_query('SELECT 1 FROM social_ledger WHERE uid=? AND item=? AND delta<0 LIMIT 1',(uid,key)):
            path=item_path(key)
            if path.is_file(): return path
    return None

from nebulla_group_digest import TIERS, achievement_list
SHOP = {'shield':('🛡️ Космічний щит',400),'clown':('🤡 Клоун',250),'vip':('💎 VIP-значок',1000),'theme':('🎨 Космічна тема',500),'gift':('🎁 Подарунок',200),'mark':('☄️ Зоряне клеймо',250),'alarm':('⏰ Космічний будильник',100)}
SHOP.update({"blackhole":("🕳️ Чорна діра",500),"mirror":("🪞 Дзеркало",600),"ghost":("👻 Привид",350),"cupid":("💘 Стріла Купідона",500),"freeze":("🧊 Заморозка",400),"crown":("👑 Корона",800),"antidote":("🧪 Антидот",450),"ufo":("🛸 НЛО",200),"mask":("🎭 Маска",300),"boost":("🚀 Прискорювач",750),"battery":("🔋 Батарея ШІ",500),"mic":("🎙️ Золотий мікрофон",1500),"musicpass":("🎵 Музичний пропуск",600),"planet":("🪐 Власна планета",3000),"aura":("🌈 Аура",2000),"title":("📜 Власний титул",2500),"rose":("🌹 Троянда",100),"bear":("🧸 Ведмедик",350),"ring":("💍 Обручка",2000),"star":("⭐ Іменна зірка",5000),"galaxy":("🌌 Галактика",10000),"trophy":("🏆 Золотий кубок",15000)})
SHOP_CATEGORIES = {"shield":"Захист","clown":"Інтерактив","vip":"Персоналізація","theme":"Персоналізація","gift":"Подарунки","mark":"Інтерактив","alarm":"Інтерактив","blackhole":"Захист","mirror":"Захист","ghost":"Персоналізація","cupid":"Інтерактив","freeze":"Інтерактив","crown":"Персоналізація","antidote":"Захист","ufo":"Інтерактив","mask":"Персоналізація","boost":"Бонуси","battery":"Бонуси","mic":"Персоналізація","musicpass":"Бонуси","planet":"Персоналізація","aura":"Персоналізація","title":"Персоналізація","rose":"Подарунки","bear":"Подарунки","ring":"Подарунки","star":"Подарунки","galaxy":"Подарунки","trophy":"Подарунки"}
# Retired items remain in the ledger for historical accounting.
for retired in ["musicpass","freeze","boost","shield","blackhole","mirror","antidote"]:
    SHOP.pop(retired,None)
    SHOP_CATEGORIES.pop(retired,None)
def shop_rarity(price):
    return 'Міфічний' if price>=15000 else 'Легендарний' if price>=3000 else 'Епічний' if price>=800 else 'Рідкісний' if price>=350 else 'Звичайний'
async def message_schema(q):
    await q('CREATE TABLE IF NOT EXISTS social_messages (chat INTEGER NOT NULL, message INTEGER NOT NULL, author INTEGER NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(chat,message))')
    await q('CREATE INDEX IF NOT EXISTS social_messages_at ON social_messages(at)')
    await q('CREATE TABLE IF NOT EXISTS social_active_days (author INTEGER NOT NULL, day INTEGER NOT NULL, PRIMARY KEY(author,day))')
    await q('CREATE TABLE IF NOT EXISTS social_message_names (id INTEGER PRIMARY KEY, name TEXT NOT NULL)')
async def record_group_message(app,event):
    q=app.query
    if not getattr(app,'_social_message_schema',False):
        await message_schema(q)
        app._social_message_schema=True
    stamp=int(event.date.timestamp())
    before=None
    if event.chat.type in ('group','supergroup') and getattr(app,'group_digest_task',None):
        try:
            from nebulla_group_digest import day_before
            before=await day_before(q,event.from_user.id,stamp)
        except Exception:
            logging.exception('Social achievement precheck failed')
    await q('INSERT OR IGNORE INTO social_active_days VALUES (?,?)',(event.from_user.id,stamp//86400))
    if event.chat.type=='private':
        return
    inserted=await q('INSERT OR IGNORE INTO social_messages VALUES (?,?,?,?) RETURNING author',(event.chat.id,event.message_id,event.from_user.id,stamp))
    await q('INSERT INTO social_message_names VALUES (?,?),(?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name',(event.from_user.id,event.from_user.full_name,event.chat.id,event.chat.title or 'Група'))
    if inserted and before and before[1]:
        try:
            from nebulla_group_digest import completed
            await completed(q,event,before)
        except Exception:
            logging.exception('Social achievement announcement failed')
_rank_names={}
_rank_lock=asyncio.Lock()
async def rank_names(app, ids):
    async with _rank_lock:
        now=time.monotonic()
        missing=[i for i in ids if i not in _rank_names or _rank_names[i][0]<now]
        sem=asyncio.Semaphore(8)
        async def lookup(i):
            name=None
            try:
                async with sem:
                    async with asyncio.timeout(3):
                        chat=await app.bot.get_chat(i)
                        name=chat.title or ' '.join(filter(None,(chat.first_name,chat.last_name)))
            except (TelegramAPIError,TimeoutError):
                if i>0:
                    try:
                        async with sem:
                            async with asyncio.timeout(3):
                                rows=await app.query('SELECT chat FROM mini_events WHERE author=? AND chat<0 ORDER BY at DESC LIMIT 1',(i,))
                                if rows:
                                    member=await app.bot.get_chat_member(rows[0]['chat'],i)
                                    name=member.user.full_name
                    except (TelegramAPIError,TimeoutError):
                        pass
            if name:
                _rank_names[i]=(time.monotonic()+3600,name)
            else:
                _rank_names[i]=(time.monotonic()+300,_rank_names.get(i,(0,None))[1])
        # Bound total lookup time; subsequent requests fill remaining names.
        try:
            async with asyncio.timeout(8):
                await asyncio.gather(*(lookup(i) for i in missing[:60]))
        except TimeoutError:
            pass
        return {i:_rank_names.get(i,(0,None))[1] for i in ids}
DAILY_POOL = ['обійняти','цьом','погладити','поцілувати','потиснути руку','подарувати квіти','привіт','дякую','послати','полоскотати','вкусити','дати пять','добраніч','добрий ранок','лайкнути','потанцювати','прогулятися','нагодувати']
def daily_date():
    return datetime.now(ZoneInfo('Europe/Kyiv')).date().isoformat()
def weekly_date():
    today=datetime.now(ZoneInfo('Europe/Kyiv')).date()
    return 'week:'+(today-timedelta(days=today.weekday())).isoformat()
def task_reward(day):
    return 125 if day.startswith('week:') else 50
def task_target(day):
    return 5 if day.startswith('week:') else 1
async def task_schema(q):
    await q("""CREATE TABLE IF NOT EXISTS social_daily_rp (uid INTEGER, day TEXT, slot INTEGER, action TEXT NOT NULL, swaps INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(uid,day,slot), UNIQUE(uid,day,action))""")
async def daily_tasks(q,uid,day):
    await task_schema(q)
    existing=await q('SELECT * FROM social_daily_rp WHERE uid=? AND day=? ORDER BY slot',(uid,day))
    if not existing:
        weekly=day.startswith('week:')
        previous=(datetime.fromisoformat(day[5:] if weekly else day).date()-timedelta(days=7 if weekly else 1)).isoformat()
        if weekly: previous='week:'+previous
        old=await q('SELECT action FROM social_daily_rp WHERE uid=? AND day=?',(uid,previous))
        excluded={row['action'] for row in old}
        actions=random.sample([action for action in DAILY_POOL if action not in excluded],3)
        await q('INSERT OR IGNORE INTO social_daily_rp(uid,day,slot,action) VALUES (?,?,?,?),(?,?,?,?),(?,?,?,?)',tuple(v for i,a in enumerate(actions) for v in (uid,day,i,a)))
    return await q('SELECT * FROM social_daily_rp WHERE uid=? AND day=? ORDER BY slot',(uid,day))
async def social_task_monitor(q):
    completed=None
    while True:
        try:
            periods=(daily_date(),weekly_date())
            if periods!=completed:
                await task_schema(q)
                users=await q('SELECT DISTINCT uid FROM social_daily_rp WHERE uid>0')
                for row in users:
                    for period in periods:
                        await daily_tasks(q,row['uid'],period)
                    await asyncio.sleep(0)
                completed=periods
                logging.info('Social tasks prepared for %s users: %s',len(users),periods)
        except Exception:
            logging.exception('Social task background refresh failed')
        await asyncio.sleep(5)

async def record_daily_rp(uid,action):
    if _rp_query is None: return
    for day in (daily_date(),weekly_date()):
        await daily_tasks(_rp_query,uid,day)
        await _rp_query('UPDATE social_daily_rp SET done=done+1 WHERE uid=? AND day=? AND action=? AND done<?',(uid,day,action,task_target(day)))

CUPID_ARROWS={'cupid:romantic':('💘 Романтична стріла',250,3),'cupid:silver':('🥈 Срібна стріла',500,5),'cupid:gold':('🥇 Золота стріла',1000,10),'cupid:diamond':('💎 Діамантова стріла',2500,20),'cupid:legendary':('🌌 Легендарна стріла',5000,30)}
SHOP.update({k:(v[0],v[1]) for k,v in CUPID_ARROWS.items()})

# Percent of rolls, payout in multiples of half the regular case price.
COIN_TIERS = ((12, 1), (6, 2), (2, 4))
SKIN_CHANCE = 100 - sum(weight for weight, _ in COIN_TIERS)


def coin_prizes(price):
    return [dict(chance=weight, coins=price * halves // 2) for weight, halves in COIN_TIERS]


def draw_case(pool, price):
    roll = secrets.randbelow(100)
    for prize in coin_prizes(price):
        if roll < prize['chance']:
            return {'coins': prize['coins']}
        roll -= prize['chance']
    return {'item': secrets.choice(pool)}


async def spin_cases(q, uid, pool, price, bulk):
    count = 10 if bulk else 1
    cost = price * 9 // 10 if bulk else price
    draws = [draw_case(pool, price) for _ in range(count)]
    ref = 'case:' + secrets.token_hex(16) + ':'
    # Every draw costs coins, even when the item was already owned. Only
    # the first occurrence of a new item grants ownership. Credits cannot
    # finance the purchase itself. One SQLite statement commits all or none.
    rows = await q("""
        WITH draws AS MATERIALIZED (
            SELECT key AS pos, json_extract(value,'$.item') AS skin,
                   json_extract(value,'$.coins') AS coins
            FROM json_each(?)
        ), entries AS MATERIALIZED (
            SELECT 'spin:'||d.pos AS suffix,
                CASE WHEN NOT EXISTS (
                    SELECT 1 FROM draws e WHERE e.pos<d.pos AND e.skin=d.skin
                ) AND NOT EXISTS (
                    SELECT 1 FROM social_ledger WHERE uid=? AND item=d.skin AND delta<0
                ) THEN d.skin END AS item, ? AS delta
            FROM draws d
            UNION ALL
            SELECT 'coins:'||pos, NULL, coins FROM draws WHERE coins IS NOT NULL
        )
        INSERT INTO social_ledger(uid, ref, item, delta)
        SELECT ?, ?||suffix, item, delta FROM entries
        WHERE (SELECT COALESCE(SUM(delta),0) FROM social_ledger WHERE uid=?) >= ?
        RETURNING ref, item
    """, (json.dumps(draws, ensure_ascii=False), uid, -cost, uid, ref, uid, cost * count))
    if not rows:
        return []
    granted = {row['ref'] for row in rows if row['item'] is not None}
    for pos, draw in enumerate(draws):
        if 'item' in draw:
            draw['repeat'] = ref + 'spin:' + str(pos) not in granted
    return draws


async def social_api(app, uid, payload):
    if not isinstance(payload,dict):
        raise web.HTTPBadRequest()
    for name in RP_PHOTOS:
        k='rp:'+name
        if rp_photo_path(name).is_file():
            SHOP[k]=(name.capitalize(),100)
            SHOP_CATEGORIES[k]='RP-команди'
    for name in LEGEND_NAMES:
        k='legend:'+name
        if item_path(k).is_file():
            SHOP[k]=(name.capitalize()+' · Легендарне',500)
            SHOP_CATEGORIES[k]='RP-команди'
    op, key = payload.get('op'), payload.get('id')
    if op not in ('view','claim','claim_all','buy','buy_bulk','daily','daily_swap','activate','select_rp','select_cupid') or (op in ('claim','buy','buy_bulk','activate','select_rp') and not isinstance(key,str)):
        raise web.HTTPBadRequest()
    q=app.query
    await q("""CREATE TABLE IF NOT EXISTS social_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,
        ref TEXT, item TEXT, delta INTEGER NOT NULL, UNIQUE(uid,ref))""")
    await q('CREATE TABLE IF NOT EXISTS social_activations (purchase_id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, item TEXT NOT NULL, expires INTEGER NOT NULL)')
    await q('CREATE TABLE IF NOT EXISTS social_release (id INTEGER PRIMARY KEY, started INTEGER NOT NULL)')
    await q('INSERT OR IGNORE INTO social_release VALUES (1,?)',(int(time.time()),))
    release=(await q('SELECT started FROM social_release WHERE id=1'))[0]['started']
    await q('CREATE TABLE IF NOT EXISTS social_rp_selection (uid INTEGER NOT NULL,name TEXT NOT NULL,item TEXT NOT NULL,PRIMARY KEY(uid,name))')
    await q('CREATE TABLE IF NOT EXISTS social_rp_priority_migration (uid INTEGER PRIMARY KEY)')
    await q("""INSERT INTO social_rp_selection(uid,name,item)
        SELECT DISTINCT uid,substr(item,8),item FROM social_ledger
        WHERE uid=? AND item LIKE 'legend:%' AND delta<0
        AND NOT EXISTS (SELECT 1 FROM social_rp_priority_migration WHERE uid=?)
        ON CONFLICT(uid,name) DO UPDATE SET item=excluded.item""",(uid,uid))
    await q('INSERT OR IGNORE INTO social_rp_priority_migration VALUES (?)',(uid,))
    now=datetime.now(timezone.utc)
    ts=int(now.timestamp())
    day=int(now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
    rows=await q("""SELECT kind, COUNT(*) AS n, COUNT(DISTINCT CAST(at/86400 AS INTEGER)) AS days,
        SUM(CASE WHEN at>=? THEN 1 ELSE 0 END) AS today
        FROM mini_events WHERE author=? AND at>=? GROUP BY kind""",(day,uid,release))
    counts={r['kind']:r['n'] for r in rows}
    total=sum(counts.values())
    today=sum(r['today'] or 0 for r in rows)
    await message_schema(q)
    days=(await q("""SELECT COUNT(*) AS n FROM (
        SELECT CAST(at/86400 AS INTEGER) AS day FROM mini_events WHERE author=? AND at>=?
        UNION SELECT CAST(at/86400 AS INTEGER) FROM social_messages WHERE author=? AND at>=?
        UNION SELECT day FROM social_active_days WHERE author=? AND day>?
    )""",(uid,release,uid,release,uid,release//86400)))[0]['n']
    achievements=achievement_list(counts,days)
    task_day=weekly_date() if payload.get('period')=='weekly' else daily_date()
    target=task_target(task_day)
    tasks=await daily_tasks(q,uid,task_day)
    notice=''
    reward=None
    draws=[]
    if op=='claim':
        a=next((a for a in achievements if a['id']==key),None)
        if not a or a['progress']<a['target']:
            raise web.HTTPBadRequest()
        await q('INSERT OR IGNORE INTO social_ledger(uid,ref,delta) VALUES (?,?,?)',(uid,'release1:claim:'+key,a['reward']))
    elif op=='claim_all':
        eligible=[a for a in achievements if a['progress']>=a['target']]
        if eligible:
            placeholders=','.join(['(?,?,?)']*len(eligible))
            params=tuple(v for a in eligible for v in (uid,'release1:claim:'+a['id'],a['reward']))
            awarded=await q('INSERT OR IGNORE INTO social_ledger(uid,ref,delta) VALUES '+placeholders+' RETURNING delta',params)
            notice=f'Отримано {sum(r["delta"] for r in awarded)} N-Coins.'
        else:
            notice='Немає доступних нагород.'
    elif op in ('daily','daily_swap'):
        task=next((t for t in tasks if str(t['slot'])==str(key)),None)
        if task is None: raise web.HTTPBadRequest()
        slot=task['slot']
        ref=f'daily-rp:{task_day}:{slot}'
        if op=='daily':
            awarded=await q("""INSERT OR IGNORE INTO social_ledger(uid,ref,delta)
                SELECT uid,?,? FROM social_daily_rp WHERE uid=? AND day=? AND slot=? AND done>=? RETURNING delta""",(ref,task_reward(task_day),uid,task_day,slot,target))
            notice=f'Отримано {task_reward(task_day)} N-Coins.' if awarded else 'Завдання не виконано або нагороду вже отримано.'
        else:
            pool=[a for a in DAILY_POOL if a not in {t['action'] for t in tasks}]
            changed=await q("""UPDATE social_daily_rp SET action=?,swaps=swaps+1,done=0
                WHERE uid=? AND day=? AND slot=? AND done<? AND swaps<3 AND swaps=? RETURNING slot""",(random.choice(pool),uid,task_day,slot,target,task['swaps']))
            notice='Завдання замінено.' if changed else 'Заміна недоступна.'
        tasks=await daily_tasks(q,uid,task_day)
    elif op=='buy' and key in CUPID_ARROWS:
        price=CUPID_ARROWS[key][1]
        rows=await q("""INSERT INTO social_ledger(uid,ref,item,delta)
            SELECT ?,?,? ,? WHERE (SELECT COALESCE(SUM(delta),0) FROM social_ledger WHERE uid=?)>=?
            RETURNING id""",(uid,'cupid:'+__import__('uuid').uuid4().hex,key,-price,uid,price))
        notice='Стрілу придбано.' if rows else 'Недостатньо N-Coins.'
    elif op in ('buy','buy_bulk'):
        if key in RP_ROULETTES or key in LEGEND_ROULETTES:
            legendary=key in LEGEND_ROULETTES
            price=500 if legendary else 100
            pool=[('legend:' if legendary else 'rp:')+n for n in (LEGEND_ROULETTES if legendary else RP_ROULETTES)[key]]
            if not all(item_path(n).is_file() for n in pool):
                raise web.HTTPBadRequest(text='Фото ще не завантажені')
            draws=await spin_cases(q,uid,pool,price,op=='buy_bulk')
            if not draws:
                notice='Недостатньо N-Coins.'
            else:
                coins=sum(d.get('coins',0) for d in draws)
                repeats=sum(bool(d.get('repeat')) for d in draws)
                new=sum('item' in d and not d['repeat'] for d in draws)
                spent=price*9 if op=='buy_bulk' else price
                notice=f'Витрачено {spent} N-Coins · Нових скінів {new} · Повторів {repeats} · Виграш +{coins} N-Coins'
                if op=='buy':
                    reward=draws[0].get('item')
                if legendary:
                    for draw in draws:
                        if 'item' in draw and not draw['repeat']:
                            item=draw['item']
                            await q('INSERT INTO social_rp_selection VALUES (?,?,?) ON CONFLICT(uid,name) DO UPDATE SET item=excluded.item',(uid,item.split(':',1)[1],item))
        else:
            raise web.HTTPBadRequest()
    elif op=='select_cupid':
        if key!='cupid:free' and (key not in CUPID_ARROWS or not await q('SELECT 1 FROM social_ledger WHERE uid=? AND item=? AND delta<0 AND NOT EXISTS (SELECT 1 FROM social_activations WHERE purchase_id=social_ledger.id)',(uid,key))):
            raise web.HTTPBadRequest()
        await q('INSERT INTO social_rp_selection VALUES (?,?,?) ON CONFLICT(uid,name) DO UPDATE SET item=excluded.item',(uid,'cupid',key))
        notice='Стрілу обрано.'
    elif op=='select_rp':
        if not key.startswith(('rp:','legend:')) or key not in SHOP or not await q('SELECT 1 FROM social_ledger WHERE uid=? AND item=? AND delta<0',(uid,key)):
            raise web.HTTPBadRequest()
        await q('INSERT INTO social_rp_selection VALUES (?,?,?) ON CONFLICT(uid,name) DO UPDATE SET item=excluded.item',(uid,key.split(':',1)[1],key))
        notice='Фото активовано.'
    elif op=='activate':
        raise web.HTTPBadRequest(text='Послуга недоступна')
        durations={'vip':0,'theme':0}
        if key not in durations:
            raise web.HTTPBadRequest()
        expires=ts+durations[key] if durations[key] else 0
        activated=await q("""INSERT OR IGNORE INTO social_activations(purchase_id,uid,item,expires)
            SELECT l.id,l.uid,l.item,? FROM social_ledger l
            WHERE l.uid=? AND l.item=? AND NOT EXISTS
            (SELECT 1 FROM social_activations a WHERE a.purchase_id=l.id)
            AND NOT EXISTS (SELECT 1 FROM social_activations a WHERE a.uid=l.uid AND a.item=l.item AND (a.expires=0 OR a.expires>?))
            ORDER BY l.id LIMIT 1 RETURNING purchase_id""",(expires,uid,key,ts))
        notice='Предмет активовано у профілі.' if activated else 'Немає доступного предмета або він уже активний.'
    used=await q('SELECT item, COUNT(*) AS n FROM social_activations WHERE uid=? GROUP BY item',(uid,))
    consumed={r['item']:r['n'] for r in used}
    active=await q('SELECT item,expires FROM social_activations WHERE uid=? AND (expires=0 OR expires>?)',(uid,ts))
    ledger=await q('SELECT ref,item,delta FROM social_ledger WHERE uid=?',(uid,))
    refs={r['ref'] for r in ledger}
    for a in achievements:
        a['claimed']='release1:claim:'+a['id'] in refs
    inventory=[dict(id=key,name=name,count=sum(r['item']==key for r in ledger)-consumed.get(key,0),activatable=key in ('vip','theme')) for key,(name,price) in SHOP.items() if any(r['item']==key for r in ledger)]
    await message_schema(q)
    periods={'all':0,'week':ts-7*86400,'month':ts-30*86400}
    rankings={}
    for period,since in periods.items():
        users=await q("""SELECT author AS id,COUNT(*) AS n FROM social_messages
            WHERE author>0 AND at>=? GROUP BY author ORDER BY n DESC,author ASC LIMIT 50""",(since,))
        groups=await q("""SELECT chat AS id,COUNT(*) AS n FROM social_messages
            WHERE chat<0 AND at>=? GROUP BY chat ORDER BY n DESC,chat ASC LIMIT 50""",(since,))
        rankings[period]={'users':[dict(id=str(r['id']),name='Ти' if r['id']==uid else 'Учасник '+str(r['id']),total=r['n']) for r in users],
                          'groups':[dict(id=str(r['id']),name='Група '+str(r['id']),total=r['n']) for r in groups]}
    if uid != app.owner_id:
        for period in rankings.values():
            period['users']=period['users'][:10]
            period['groups']=period['groups'][:5]
    ids=list(dict.fromkeys(int(r['id']) for period in rankings.values() for rows in period.values() for r in rows))
    names={}
    if ids:
        saved=await q('SELECT id,name FROM social_message_names WHERE id IN ('+','.join('?' for _ in ids)+')',tuple(ids))
        names={r['id']:r['name'] for r in saved}
    for period in rankings.values():
        for kind,rows in period.items():
            for r in rows:
                i=int(r['id'])
                r['name']=names.get(i) or ('Ти' if i==uid else 'Невідома група' if kind=='groups' else 'Невідомий учасник')
                r['isMe']=i==uid
    selections={r['name']:r['item'] for r in await q('SELECT name,item FROM social_rp_selection WHERE uid=?',(uid,))}
    owned={r['item'] for r in ledger if r['delta']<0}
    wheels=[]
    for legendary,groups in [(False,RP_ROULETTES),(True,LEGEND_ROULETTES)]:
        for i,(k,names) in enumerate(groups.items(),1):
            keys=[('legend:' if legendary else 'rp:')+n for n in names]
            wheels.append(dict(id=k,skinChance=SKIN_CHANCE,coinPrizes=coin_prizes(500 if legendary else 100),name=('Легендарна рулетка №' if legendary else 'Рулетка №')+str(i),price=500 if legendary else 100,subcategory='Легендарні' if legendary else 'Звичайні',ready=all(item_path(x).is_file() for x in keys),items=[dict(id=x,name=n.capitalize(),**rp_shop_fields(x),owned=x in owned,rp_category=rp_category(n),action=n,selected=selections.get(n,'legend:'+n if 'legend:'+n in owned else 'rp:'+n)==x) for x,n in zip(keys,names)]))
    daily_views={}
    for period,period_day in [('daily',daily_date()),('weekly',weekly_date())]:
        goal=task_target(period_day)
        daily_views[period]=[dict(id=str(t['slot']),action=t['action'],done=t['done']>=goal,progress=min(t['done'],goal),target=goal,swaps_left=3-t['swaps'],reward=task_reward(period_day),claimed=f"daily-rp:{period_day}:{t['slot']}" in refs) for t in await daily_tasks(q,uid,period_day)]
    return web.json_response(dict(isOwner=app.owner_id > 0 and uid == app.owner_id,rankings=rankings,balance=sum(r['delta'] for r in ledger),level=1+total//25,total=total,today=today,daily_tasks=daily_views['daily'],weekly_tasks=daily_views['weekly'],achievements=achievements,roulette_reward=reward,case_draws=draws,roulettes=wheels,shop=[dict(id=k,name=v[0],price=v[1],category='Стріли Купідона',description=f'+{v[2]} XP після укладення шлюбу',selected=selections.get('cupid','cupid:free')==k) for k,v in {'cupid:free':('🏹 Звичайна стріла',0,0),**CUPID_ARROWS}.items()],inventory=inventory,active=[dict(id=r['item'],name=SHOP[r['item']][0],expires=r['expires']) for r in active if r['item'] in SHOP],season=now.strftime('%Y-%m'),notice=notice),headers={'Cache-Control':'no-store'})
