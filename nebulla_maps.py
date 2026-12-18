"""Owner-only Nebulla Maps prototype: external routing, no local transit engine."""
import asyncio
import hmac
import os
import re
import sqlite3
from contextlib import closing
import time
from datetime import datetime
from pathlib import Path

import aiohttp
from aiohttp import web

LIMITS = {"HERE": 1000, "Transitous": 720}
HERE_MODES = {"tram": ("lightRail",), "bus": ("bus", "busRapid", "privateBus"),
              "metro": ("subway",), "train": ("highSpeedTrain", "intercityTrain",
              "interRegionalTrain", "regionalTrain", "cityTrain")}
MOTIS_MODES = {"tram": ("TRAM",), "bus": ("BUS", "COACH"), "metro": ("SUBWAY",),
               "train": ("HIGHSPEED_RAIL", "LONG_DISTANCE", "NIGHT_RAIL",
                         "REGIONAL_RAIL", "SUBURBAN")}
MODES = {"transit", *HERE_MODES}
WINDOW = 86400
TOKEN_RE = re.compile(r"maps_([1-9][0-9]{0,15})_([1-9][0-9]{0,15})_([0-9]{10})_([0-9a-f]{16})")


def enabled():
    return os.getenv("NEBULLA_MAPS_ENABLED", "0") == "1"


def contact():
    return os.getenv("NEBULLA_MAPS_TRANSITOUS_CONTACT", "").strip()


def configured(provider):
    if provider == "HERE":
        return bool(os.getenv("NEBULLA_MAPS_HERE_KEY"))
    # Light non-commercial prototype only; operator explicitly confirms usage policy.
    return os.getenv("NEBULLA_MAPS_TRANSITOUS_OPT_IN") == "1" and bool(contact())


def issue_token(mini, chat, uid, now=None):
    value = f"maps_{abs(chat)}_{uid}_{int(time.time() if now is None else now)}"
    token = f"{value}_{mini.sign(value)[:16]}"
    if len(token) > 64:
        raise ValueError("Telegram launch parameter too long")
    return token


def validate_token(mini, token, uid, now=None):
    m = TOKEN_RE.fullmatch(token) if isinstance(token, str) else None
    if not m or int(m[2]) != uid:
        return None
    age = (time.time() if now is None else now) - int(m[3])
    if not -30 <= age <= 3600:
        return None
    if not hmac.compare_digest(mini.sign(token.rsplit("_", 1)[0])[:16], m[4]):
        return None
    return -int(m[1])


async def group_owner(mini, chat, uid):
    try:
        # A regular administrator must not count as a group owner.
        return (await mini.bot.get_chat_member(chat, uid)).status == "creator"
    except Exception:
        return False


async def open_group_maps(message, mini):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    if not enabled() or message.chat.type not in ("group", "supergroup"):
        return
    user = message.from_user
    if not user or user.is_bot or message.sender_chat:
        return
    if not await group_owner(mini, message.chat.id, user.id):
        return
    if not mini.url or not mini.username:
        return await message.reply("Nebulla Maps ще не налаштовано.")
    token = issue_token(mini, message.chat.id, user.id)
    url = f"https://t.me/{mini.username}?start={token}"
    await message.reply("🗺 Nebulla Maps · тест для власника групи", reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Відкрити Nebulla Maps", url=url)]]))


async def open_private_maps(message, mini, token):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    if not enabled() or message.chat.type != "private" or not message.from_user:
        return
    uid = message.from_user.id
    chat = validate_token(mini, token, uid)
    if not chat or not await group_owner(mini, chat, uid) or not mini.url:
        return await message.answer("Доступ лише власнику групи. Відкрий Nebulla Maps з групи повторно.")
    await message.answer("🗺 Nebulla Maps", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Відкрити карту", web_app=WebAppInfo(url=f"{mini.url}/maps?launch={token}"))
    ]]))


class Quotas:
    """Persistent rolling 24-hour budgets, atomic reservation across restarts/processes."""
    def __init__(self, path=None):
        self.path = path or os.getenv("NEBULLA_MAPS_DB", "nebulla_maps.sqlite3")

    def connect(self):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.execute("CREATE TABLE IF NOT EXISTS maps_usage (provider TEXT, ts REAL, cost INTEGER)")
        conn.execute("CREATE INDEX IF NOT EXISTS maps_usage_ts ON maps_usage(provider,ts)")
        conn.execute("CREATE TABLE IF NOT EXISTS maps_block (provider TEXT PRIMARY KEY, until REAL)")
        return conn

    def reserve(self, provider, cost=1, now=None):
        now = time.time() if now is None else now
        with closing(self.connect()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("DELETE FROM maps_usage WHERE ts<=?", (now-WINDOW,))
            blocked = c.execute("SELECT until FROM maps_block WHERE provider=?", (provider,)).fetchone()
            used = c.execute("SELECT COALESCE(SUM(cost),0) FROM maps_usage WHERE provider=?", (provider,)).fetchone()[0]
            if (blocked and blocked[0] > now) or used+cost > LIMITS[provider]:
                return False
            c.execute("INSERT INTO maps_usage VALUES (?,?,?)", (provider, now, cost))
            return True

    def block(self, provider, delay):
        with closing(self.connect()) as c, c:
            c.execute("INSERT INTO maps_block VALUES (?,?) ON CONFLICT(provider) DO UPDATE SET until=MAX(until,excluded.until)",
                      (provider, time.time()+delay))

    def status(self, now=None):
        now = time.time() if now is None else now
        with closing(self.connect()) as c, c:
            return [{"name": p, "limit": cap, "configured": configured(p),
                     "used": c.execute("SELECT COALESCE(SUM(cost),0) FROM maps_usage WHERE provider=? AND ts>?",
                                       (p, now-WINDOW)).fetchone()[0],
                     "paused": bool(c.execute("SELECT 1 FROM maps_block WHERE provider=? AND until>?", (p, now)).fetchone())}
                    for p, cap in LIMITS.items()]


class ProviderUnavailable(Exception):
    pass


def point(value):
    if not isinstance(value, (tuple, list)) or len(value) != 2 or any(type(v) not in (int,float) for v in value):
        raise ValueError("invalid point")
    lat, lon = value
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("invalid point")
    return float(lat), float(lon)


def coordinates(value):
    a,b = point(value)
    return f"{a:.7f},{b:.7f}"


def flexible_decode(value):
    chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    vals, n, shift = [], 0, 0
    for ch in value:
        v = chars.index(ch)
        n |= (v & 31) << shift
        if v & 32:
            shift += 5
            if shift > 60: raise ValueError("polyline")
        else:
            vals.append(n)
            n = shift = 0
    if shift or len(vals)<2 or vals[0]!=1: raise ValueError("polyline")
    header=vals[1]
    scale=10**(header&15)
    dim=3 if (header>>4)&7 else 2
    coords=[0]*dim
    out=[]
    for i in range(2,len(vals),dim):
        if i+dim>len(vals): raise ValueError("polyline")
        for j in range(dim):
            v=vals[i+j]
            coords[j]+=~(v>>1) if v&1 else v>>1
        out.append([coords[0]/scale,coords[1]/scale])
    return out


def google_decode(value):
    pos=0
    last=[0,0]
    out=[]
    while pos<len(value):
        for j in range(2):
            shift=n=0
            while True:
                v=ord(value[pos])-63
                pos+=1
                if not 0<=v<=63 or shift>35: raise ValueError("polyline")
                n|=(v&31)<<shift
                shift+=5
                if v<32: break
            last[j]+=~(n>>1) if n&1 else n>>1
        out.append([last[0]/1e6,last[1]/1e6])
    return out


def geometry(decode, encoded):
    if not encoded:
        return []
    try:
        return [list(point(p)) for p in decode(encoded)]
    except (ValueError, IndexError, TypeError):
        return []


def time_duration(start,end):
    try:
        return max(0, int((datetime.fromisoformat(end.replace("Z","+00:00"))-
                          datetime.fromisoformat(start.replace("Z","+00:00"))).total_seconds()))
    except (TypeError, ValueError, AttributeError):
        return None


def here_result(data, mode):
    for route in data.get("routes", []):
        sections=route.get("sections",[])
        actual=[s.get("transport",{}).get("mode") for s in sections if s.get("type")=="transit"]
        if not actual or (mode!="transit" and not all(m in HERE_MODES[mode] for m in actual)):
            continue
        legs=[]
        for s in sections:
            departure,arrival=s.get("departure",{}),s.get("arrival",{})
            transport=s.get("transport",{})
            legs.append({"mode":transport.get("mode") or s.get("type"), "line":transport.get("name") or transport.get("shortName"),
                         "from":departure.get("place",{}).get("name"),"to":arrival.get("place",{}).get("name"),
                         "start":departure.get("time"),"end":arrival.get("time"),
                         "geometry":geometry(flexible_decode,s.get("polyline")),
                         "attribution":s.get("attributions",[])})
        return {"source":"HERE","legs":legs,"duration":time_duration(legs[0]["start"],legs[-1]["end"])}
    return None


def motis_result(data, mode):
    for journey in data.get("itineraries",[]):
        source=journey.get("legs",[])
        actual=[s.get("mode") for s in source if s.get("mode")!="WALK"]
        if not actual or (mode!="transit" and not all(m in MOTIS_MODES[mode] for m in actual)):
            continue
        legs=[{"mode":s.get("mode"),"line":s.get("displayName") or s.get("routeShortName") or s.get("routeLongName"),
               "from":s.get("from",{}).get("name"),"to":s.get("to",{}).get("name"),
               "start":s.get("startTime"),"end":s.get("endTime"),
               "geometry":geometry(google_decode,(s.get("legGeometry") or {}).get("points"))} for s in source]
        return {"source":"Transitous","legs":legs,"duration":journey.get("duration")}
    return None



class Maps:
    def __init__(self, mini):
        self.mini=mini
        self.quota=Quotas()
        self.lock=asyncio.Lock()
        self.last={}

    async def request(self, session, provider, url, params, cost=1):
        if not configured(provider):
            raise ProviderUnavailable()
        if not self.quota.reserve(provider,cost):
            raise ProviderUnavailable()
        headers={"User-Agent":f"NebullaMaps/0.1 ({contact()})"} if provider=="Transitous" else {}
        try:
            async with session.get(url,params=params,headers=headers,allow_redirects=False) as response:
                if response.status==429:
                    try: delay=max(60,min(WINDOW,int(response.headers.get("Retry-After",WINDOW))))
                    except ValueError: delay=WINDOW
                    self.quota.block(provider,delay)
                    raise ProviderUnavailable()
                if response.status in (401,403):
                    self.quota.block(provider,3600)
                if response.status!=200:
                    raise ProviderUnavailable()
                return await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            raise ProviderUnavailable() from None

    async def search(self, session, text):
        # No autocomplete polling. Only explicit search requests.
        for provider in ("HERE","Transitous"):
            try:
                if provider=="HERE":
                    d=await self.request(session,provider,"https://geocode.search.hereapi.com/v1/geocode",
                                         {"q":text,"limit":5,"apiKey":os.getenv("NEBULLA_MAPS_HERE_KEY")})
                    rows=[{"label":x.get("title"),"point":[x["position"]["lat"],x["position"]["lng"]],"source":provider} for x in d.get("items",[])]
                else:
                    d=await self.request(session,provider,"https://api.transitous.org/api/v1/geocode",
                                         {"text":text,"language":"uk,en","numResults":5})
                    rows=[{"label":", ".join(filter(None,[x.get("name"), x.get("country")])),
                           "point":[x["lat"],x["lon"]],"source":provider} for x in d]
                rows=[r for r in rows if r["label"] and point(r["point"])]
                if rows: return rows
            except (ProviderUnavailable, KeyError, TypeError, ValueError):
                continue
        return []

    async def route(self, session, a, b, mode):
        for provider in ("HERE","Transitous"):
            try:
                if provider=="HERE":
                    params={"origin":coordinates(a),"destination":coordinates(b),"return":"polyline,travelSummary",
                            "alternatives":2,"apiKey":os.getenv("NEBULLA_MAPS_HERE_KEY")}
                    if mode!="transit": params["modes"]=",".join(HERE_MODES[mode])
                    result=here_result(await self.request(session,provider,"https://transit.router.hereapi.com/v8/routes",params),mode)
                elif provider=="Transitous":
                    params={"fromPlace":coordinates(a),"toPlace":coordinates(b),"directModes":"","detailedLegs":"true"}
                    if mode!="transit": params["transitModes"]=",".join(MOTIS_MODES[mode])
                    result=motis_result(await self.request(session,provider,"https://api.transitous.org/api/v6/plan",params),mode)
                if result: return result
            except (ProviderUnavailable, KeyError, TypeError, ValueError, IndexError, AttributeError):
                continue
        return None

    async def page(self, request):
        if not enabled(): raise web.HTTPNotFound()
        return web.FileResponse(Path(__file__).with_name("nebulla_maps.html"),
                                headers={"Cache-Control":"no-store","Referrer-Policy":"strict-origin-when-cross-origin"})

    async def api(self, request):
        if not enabled(): raise web.HTTPNotFound()
        try:
            payload=await request.json()
            user,_=self.mini.authenticate(payload["initData"])
            uid=user["id"]
            chat=validate_token(self.mini,payload.get("launch"),uid)
        except Exception:
            raise web.HTTPUnauthorized() from None
        if not chat or not await group_owner(self.mini,chat,uid):
            raise web.HTTPForbidden()
        action=payload.get("action")
        if action=="status":
            return web.json_response({"providers":self.quota.status()})
        # Rate-limit the prototype and avoid uncontrolled concurrent provider requests.
        if self.lock.locked(): raise web.HTTPTooManyRequests()
        now=time.monotonic()
        if now-self.last.get(uid,-100)<1: raise web.HTTPTooManyRequests()
        self.last={u:t for u,t in self.last.items() if now-t<3600}
        self.last[uid]=now
        async with self.lock:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
                if action=="search":
                    q=payload.get("query")
                    if not isinstance(q,str) or not 3<=len(q.strip())<=200: raise web.HTTPBadRequest()
                    return web.json_response({"results":await self.search(session,q.strip())})
                if action=="route":
                    try:
                        a,b=point(payload.get("from")),point(payload.get("to"))
                        mode=payload.get("mode")
                        if mode not in MODES: raise ValueError()
                    except (ValueError,TypeError): raise web.HTTPBadRequest() from None
                    return web.json_response({"route":await self.route(session,a,b,mode),"providers":self.quota.status()})
                raise web.HTTPBadRequest()


def install_maps_routes(app, mini):
    service=Maps(mini)
    app.router.add_get("/maps",service.page)
    app.router.add_post("/maps/api",service.api)
