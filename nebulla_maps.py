"""Owner-only Nebulla Maps prototype: external routing, no local transit engine."""
import asyncio
import hmac
import logging
import os
import re
import sqlite3
from contextlib import closing
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp
from aiohttp import web

LOG = logging.getLogger(__name__)
LIMITS = {"HERE": 1000, "Transitous": 720}
LIVE_CAP = 120
LIVE_REFRESH_SECONDS = 120
HERE_MODES = {"tram": ("lightRail",), "bus": ("bus", "busRapid", "privateBus"),
              "metro": ("subway",), "train": ("highSpeedTrain", "intercityTrain",
              "interRegionalTrain", "regionalTrain", "cityTrain")}
MOTIS_MODES = {"tram": ("TRAM",), "bus": ("BUS", "COACH"), "metro": ("SUBWAY",),
               "train": ("HIGHSPEED_RAIL", "LONG_DISTANCE", "NIGHT_RAIL",
                         "REGIONAL_RAIL", "REGIONAL_FAST_RAIL", "SUBURBAN", "RAIL"),
               "ferry": ("FERRY",), "flight": ("AIRPLANE",)}
DIRECT_MODES = {"walk": "WALK", "bike": "BIKE", "car": "CAR"}
MODES = {"overview", "transit", *MOTIS_MODES, *DIRECT_MODES}
REQUIRED_TRANSIT_MODES = {"train","ferry","flight"}
URBAN_FEEDERS = tuple(dict.fromkeys(m for k in ("tram","bus","metro","train") for m in MOTIS_MODES[k]))
WINDOW = 86400
TOKEN_RE = re.compile(r"maps_(0|[1-9][0-9]{0,15})_([1-9][0-9]{0,15})_([0-9]{10})_([0-9a-f]{16})")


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
    return -int(m[1])  # 0 is an authenticated bot-owner private launch, never a group.


def bot_owner(mini, uid):
    return type(uid) is int and uid > 0 and uid == getattr(mini, "owner_id", None)


async def group_owner(mini, chat, uid):
    try:
        # A regular administrator must not count as a group owner.
        return (await asyncio.wait_for(mini.bot.get_chat_member(chat, uid), 8)).status == "creator"
    except Exception as exc:
        LOG.warning("Nebulla Maps ownership check unavailable chat=%s uid=%s error=%s", chat, uid, type(exc).__name__)
        return False


async def authorized_launch(mini, chat, uid):
    if chat is None:
        return False
    if chat == 0:
        return bot_owner(mini, uid)
    return chat < 0 and await group_owner(mini, chat, uid)


def maps_command_text(text):
    return isinstance(text, str) and " ".join(text.strip().casefold().lstrip("!").split()) in (
        "небулла мапс", "небула мапс", "nebulla maps", "nebula maps"
    )


async def open_group_maps(message, mini):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    chat = message.chat.id
    user = message.from_user
    if message.chat.type not in ("group", "supergroup"):
        return
    if not user or user.is_bot or message.sender_chat:
        LOG.info("Nebulla Maps launch refused chat=%s reason=anonymous_or_channel", chat)
        return
    if not await group_owner(mini, chat, user.id):
        LOG.info("Nebulla Maps launch refused chat=%s uid=%s reason=not_verified_creator", chat, user.id)
        if bot_owner(mini, user.id):
            return await message.reply("Відкрий Nebulla Maps командою /maps в особистих повідомленнях бота.")
        return
    if not enabled():
        LOG.warning("Nebulla Maps launch disabled chat=%s reason=feature_flag", chat)
        return await message.reply("Nebulla Maps вимкнено в налаштуваннях сервера.")
    if not mini.url or not mini.username:
        LOG.warning("Nebulla Maps launch unavailable chat=%s reason=miniapp_not_configured", chat)
        return await message.reply("Nebulla Maps ще не налаштовано.")
    token = issue_token(mini, chat, user.id)
    url = f"https://t.me/{mini.username}?start={token}"
    await message.reply("🗺 Nebulla Maps · тест для власника групи", reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Відкрити Nebulla Maps", url=url)]]))
    LOG.info("Nebulla Maps group launch issued chat=%s uid=%s", chat, user.id)


async def open_private_maps(message, mini, token=None):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    if message.chat.type != "private" or not message.from_user or message.from_user.is_bot:
        return
    uid = message.from_user.id
    if token is None:
        if not bot_owner(mini, uid):
            LOG.info("Nebulla Maps direct private launch refused uid=%s reason=not_bot_owner", uid)
            return await message.answer("Відкрий /maps у групі, власником якої ти є.")
        token = issue_token(mini, 0, uid)
    chat = validate_token(mini, token, uid)
    if not await authorized_launch(mini, chat, uid):
        LOG.info("Nebulla Maps private launch refused uid=%s reason=invalid_or_unauthorized_context", uid)
        return await message.answer("Доступ лише власнику бота або власнику групи. Відкрий Nebulla Maps повторно.")
    if not enabled():
        LOG.warning("Nebulla Maps private launch disabled uid=%s reason=feature_flag", uid)
        return await message.answer("Nebulla Maps вимкнено в налаштуваннях сервера (NEBULLA_MAPS_ENABLED).")
    if not mini.url:
        LOG.warning("Nebulla Maps private launch unavailable uid=%s reason=miniapp_not_configured", uid)
        return await message.answer("Nebulla Maps ще не налаштовано.")
    await message.answer("🗺 Nebulla Maps", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Відкрити карту", web_app=WebAppInfo(url=f"{mini.url}/maps?launch={token}"))
    ]]))
    LOG.info("Nebulla Maps private launch issued uid=%s chat=%s", uid, chat)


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

    def reserve(self, provider, cost=1, now=None, live=False):
        now = time.time() if now is None else now
        with closing(self.connect()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("DELETE FROM maps_usage WHERE ts<=?", (now-WINDOW,))
            blocked = c.execute("SELECT until FROM maps_block WHERE provider=?", (provider,)).fetchone()
            used = c.execute("SELECT COALESCE(SUM(cost),0) FROM maps_usage WHERE provider=?", (provider,)).fetchone()[0]
            if (blocked and blocked[0] > now) or used+cost > LIMITS[provider]:
                return False
            if live:
                live_used=c.execute("SELECT COALESCE(SUM(cost),0) FROM maps_usage WHERE provider='TransitousLive'").fetchone()[0]
                if provider!="Transitous" or live_used+cost>LIVE_CAP:
                    return False
                c.execute("INSERT INTO maps_usage VALUES (?,?,?)", ("TransitousLive",now,cost))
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
    def __init__(self, code="unavailable", status=None):
        super().__init__(code)
        self.code = code
        self.status = status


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


def google_decode(value, precision=6):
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
        out.append([last[0]/10**precision,last[1]/10**precision])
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
                         "duration":s.get("travelSummary",{}).get("duration") or time_duration(departure.get("time"),arrival.get("time")),
                         "attribution":s.get("attributions",[])})
        return {"source":"HERE","legs":legs,"duration":time_duration(legs[0]["start"],legs[-1]["end"])}
    return None


def route_options(payload):
    options = {}
    value = payload.get("time")
    local = payload.get("localTime")
    if local is not None:
        if value is not None or not isinstance(local,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}",local):
            raise ValueError("invalid Kyiv time")
        naive=datetime.fromisoformat(local)
        kyiv=ZoneInfo("Europe/Kyiv")
        dt=naive.replace(tzinfo=kyiv)
        if dt.astimezone(timezone.utc).astimezone(kyiv).replace(tzinfo=None)!=naive:
            raise ValueError("nonexistent Kyiv time")
        value=dt.isoformat()
    if value is not None:
        if not isinstance(value, str) or len(value) > 40:
            raise ValueError("invalid trip time")
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone required")
        now = datetime.now(timezone.utc)
        if not now-timedelta(days=1) <= parsed <= now+timedelta(days=90):
            raise ValueError("trip time outside supported window")
        options["time"] = parsed.astimezone(timezone.utc).isoformat()
        if type(payload.get("arriveBy", False)) is not bool:
            raise ValueError("invalid arrival setting")
        options["arriveBy"] = payload.get("arriveBy", False)
    transfers = payload.get("maxTransfers")
    if transfers is not None:
        if type(transfers) is not int or not 0 <= transfers <= 5:
            raise ValueError("invalid transfers")
        options["maxTransfers"] = transfers
    return options


def localized_time(value, zone):
    if not value or not zone:
        return value
    try:
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        if dt.tzinfo is None:
            return value
        return dt.astimezone(ZoneInfo(zone)).isoformat()
    except (ValueError,TypeError,AttributeError,ZoneInfoNotFoundError):
        return value


def motis_results(data, mode, options=None):
    results=[]
    direct=mode in DIRECT_MODES
    for journey in data.get("direct" if direct else "itineraries", []) or []:
        source=journey.get("legs",[]) or []
        if not source:
            continue
        actual=[s.get("mode") for s in source if s.get("mode")!="WALK"]
        if direct:
            target=DIRECT_MODES[mode]
            if not any(s.get("mode")==target for s in source) or any(
                s.get("mode") not in (target,"WALK") for s in source
            ):
                continue
        elif not actual or (mode in REQUIRED_TRANSIT_MODES and not any(m in MOTIS_MODES[mode] for m in actual)) or (
                mode not in ({"transit"} | REQUIRED_TRANSIT_MODES) and not all(m in MOTIS_MODES[mode] for m in actual)):
            continue
        transfers=journey.get("transfers")
        if (options or {}).get("maxTransfers") is not None and not direct:
            max_transfers=options["maxTransfers"]
            if transfers is None or transfers > max_transfers:
                continue
        legs=[]
        for s in source:
            stops=[{"name":st.get("name"),"time":localized_time(st.get("departure") or st.get("arrival"),st.get("tz")),
                    "point":[st.get("lat"),st.get("lon")],"stopId":st.get("stopId"),"cancelled":st.get("cancelled") is True}
                   for st in (s.get("intermediateStops") or [])[:100]]
            steps=[{"name":st.get("streetName") or st.get("name"),
                    "direction":st.get("relativeDirection"),"distance":st.get("distance")}
                   for st in (s.get("steps") or [])[:100]]
            legs.append({"mode":s.get("mode"),"line":s.get("displayName") or s.get("routeShortName") or s.get("routeLongName"),
                         "from":s.get("from",{}).get("name"),"to":s.get("to",{}).get("name"),
                         "start":localized_time(s.get("startTime"),s.get("from",{}).get("tz")),
                         "end":localized_time(s.get("endTime"),s.get("to",{}).get("tz")),
                         "geometry":geometry(google_decode,(s.get("legGeometry") or {}).get("points")),
                         "duration":s.get("duration"),"distance":s.get("distance"),"headsign":s.get("headsign"),"realtime":s.get("realTime"),
                         "fromPoint":[s.get("from",{}).get("lat"),s.get("from",{}).get("lon")],
                         "toPoint":[s.get("to",{}).get("lat"),s.get("to",{}).get("lon")],
                         "interline":s.get("interlineWithPreviousLeg") is True,
                         "routeId":s.get("routeId"),"directionId":s.get("directionId"),"tripId":s.get("tripId") if isinstance(s.get("tripId"),str) else None,"fromStopId":s.get("from",{}).get("stopId"),"toStopId":s.get("to",{}).get("stopId"),
                         "scheduledStart":s.get("scheduledStartTime"),"scheduledEnd":s.get("scheduledEndTime"),
                         "cancelled":s.get("cancelled") is True,"agency":s.get("agencyName"),
                         "wheelchair":s.get("wheelchairAccessible"),"bikes":s.get("bikesAllowed"),
                         "platform":s.get("from",{}).get("track") or s.get("from",{}).get("scheduledTrack"),
                         "stops":stops,"steps":steps})
            leg=legs[-1]
            if not leg["geometry"] and leg["mode"] in ("AIRPLANE","FERRY"):
                try:
                    a,b=point(leg["fromPoint"]),point(leg["toPoint"])
                    if a!=b:
                        leg["geometry"]=[list(a),list(b)]
                        leg["schematic"]=True
                except (ValueError,TypeError):
                    pass
        results.append({"source":"Transitous","legs":legs,"duration":journey.get("duration"),
                        "start":legs[0]["start"] or journey.get("startTime"),
                        "end":legs[-1]["end"] or journey.get("endTime"),
                        "transfers":transfers})
        if len(results)>=6:
            break
    return results


def motis_result(data, mode):
    results=motis_results(data,mode)
    return results[0] if results else None



def live_bounds(payload):
    sw,ne=point(payload.get("min")),point(payload.get("max"))
    zoom=payload.get("zoom")
    if type(zoom) not in (int,float) or not 13<=zoom<=19:
        raise ValueError("zoom")
    if not (0<ne[0]-sw[0]<=.12 and 0<ne[1]-sw[1]<=.18):
        raise ValueError("bounds")
    return sw,ne,int(zoom)


def utc_epoch(value):
    dt=datetime.fromisoformat(value.replace("Z","+00:00"))
    if dt.tzinfo is None: raise ValueError("timezone")
    return dt.timestamp()


def normalize_live_segments(data, start, end, wanted=None):
    if not isinstance(data,list):
        raise ValueError("invalid trips response")
    segments=[]
    for raw in data[:10000 if wanted is not None else 2000]:
        try:
            a,b=utc_epoch(raw["departure"]),utc_epoch(raw["arrival"])
            if b<=a or b<start or a>end: continue
            mode=raw.get("mode")
            if mode not in {*URBAN_FEEDERS,"FERRY","AIRPLANE","FUNICULAR","AERIAL_LIFT","CABLE_CAR"}: continue
            if wanted is not None and not any(t.get("tripId") in wanted for t in (raw.get("trips") or [])): continue
            encoded=raw.get("polyline")
            if not isinstance(encoded,str) or not 0<len(encoded)<=60000: continue
            pts=geometry(lambda v:google_decode(v,5),encoded)
            if len(pts)<2: continue
            if len(pts)>90:
                pts=[pts[round(i*(len(pts)-1)/89)] for i in range(90)]
            realtime=raw.get("realTime") is True
            delay=None
            if realtime:
                try: delay=round((b-utc_epoch(raw["scheduledArrival"]))/60)
                except (KeyError,ValueError,TypeError,AttributeError): pass
            trips=[]
            for t in (raw.get("trips") or [])[:100 if wanted is not None else 8]:
                if isinstance(t.get("tripId"),str) and t["tripId"] and (wanted is None or t["tripId"] in wanted):
                    trips.append({"id":t["tripId"][:300],"line":str(t.get("displayName") or "")[:100],**(wanted[t["tripId"]] if wanted is not None else {})})
            if not trips: continue
            segments.append({"mode":mode,"departure":a*1000,"arrival":b*1000,"geometry":pts,
                             "realtime":realtime,"delay":delay,"trips":trips,
                             "from":str((raw.get("from") or {}).get("name") or "")[:200],
                             "to":str((raw.get("to") or {}).get("name") or "")[:200]})
        except (KeyError,ValueError,TypeError,AttributeError,OverflowError): continue
    segments.sort(key=lambda s:(s["departure"]>start*1000, abs(s["departure"]-start*1000)))
    return segments[:600 if wanted is not None else 180]


def trip_ids(payload):
    rows=payload.get("tripIds")
    if not isinstance(rows,list) or not 1<=len(rows)<=3 or any(not isinstance(x,str) or not 1<=len(x)<=300 or any(ord(c)<32 for c in x) for x in rows):
        raise ValueError("trip ids")
    return list(dict.fromkeys(rows))


def fleet_targets(payload):
    rows=payload.get("targets")
    if not isinstance(rows,list) or not 1<=len(rows)<=12: raise ValueError("fleet targets")
    result=[]
    for row in rows:
        def field(key,required=False):
            v=row.get(key)
            if v is None and not required: return None
            if not isinstance(v,str) or not 1<=len(v)<=300 or any(ord(c)<32 for c in v): raise ValueError(key)
            return v
        mode=field("mode",True)
        if mode not in {*URBAN_FEEDERS,"FERRY","AIRPLANE","FUNICULAR","AERIAL_LIFT","CABLE_CAR"}: raise ValueError("mode")
        direction=row.get("directionId")
        if direction is not None and not isinstance(direction,(str,int)): raise ValueError("direction")
        start=field("start",True); end=field("end",True)
        if utc_epoch(end)<utc_epoch(start): raise ValueError("time")
        result.append(dict(tripId=field("tripId",True),routeId=field("routeId"),directionId=None if direction is None else str(direction),
                           fromStopId=field("fromStopId"),toStopId=field("toStopId"),fromPoint=list(point(row["fromPoint"])),
                           mode=mode,start=start,end=end,line=field("line"),headsign=field("headsign"),stop=field("stop")))
    return result


def fleet_board_matches(data,target,now):
    """Only matching line, direction and verified exit stop; never match by number alone."""
    rows={}
    for item in (data.get("stopTimes") or [])[:1000]:
        p=item.get("place") or {}
        trip=item.get("tripId")
        if not isinstance(trip,str) or not trip or len(trip)>300: continue
        if any(x is True for x in (item.get("cancelled"),item.get("tripCancelled"),p.get("cancelled"))): continue
        selected=trip==target["tripId"]
        if not selected:
            if not target["routeId"] or item.get("routeId")!=target["routeId"] or item.get("mode")!=target["mode"]: continue
            if target["directionId"] is not None and str(item.get("directionId"))!=target["directionId"]: continue
            if p.get("stopId")!=target["fromStopId"]: continue
            if not target["toStopId"] or not any(st.get("stopId")==target["toStopId"] and not st.get("cancelled") and st.get("dropoffType")!="NOT_ALLOWED" for st in (item.get("nextStops") or [])): continue
            if p.get("pickupType")=="NOT_ALLOWED": continue
        try: departure=utc_epoch(p["departure"])
        except (KeyError,ValueError,TypeError,AttributeError): continue
        if not now-5400<=departure<=now+5400: continue
        delay=None
        if item.get("realTime") is True:
            try: delay=round((departure-utc_epoch(p["scheduledDeparture"]))/60)
            except (KeyError,ValueError,TypeError,AttributeError): pass
        rows[trip]={"recommended":selected,"boardingTime":departure*1000,"boardingStop":p.get("name") or target["stop"],
                    "boardingDelay":delay,"boardingRealtime":item.get("realTime") is True,"headsign":item.get("headsign") or target["headsign"]}
    return rows


def exact_trip_segments(data, trip_id, now, end):
    """Match the requested service instance, not the whole block or line."""
    result={"id":trip_id,"state":"unavailable","segments":[]}
    if not isinstance(data,dict): return result
    for leg in data.get("legs",[]) or []:
        if leg.get("tripId")!=trip_id: continue
        result["line"]=str(leg.get("displayName") or leg.get("routeShortName") or "")[:100]
        result["mode"]=leg.get("mode")
        if leg.get("cancelled") is True:
            result["state"]="cancelled"; return result
        try: start,finish=utc_epoch(leg["startTime"]),utc_epoch(leg["endTime"])
        except (ValueError,TypeError,KeyError,AttributeError): continue
        result["state"]="waiting" if now<start else "finished" if now>finish else "active"
        result.update(start=start*1000,end=finish*1000)
        if finish<now-20 or start>end: continue
        raw_stops=[leg.get("from") or {},*(leg.get("intermediateStops") or [])[:200],leg.get("to") or {}]
        shape=geometry(google_decode,(leg.get("legGeometry") or {}).get("points"))
        if len(shape)>12000: shape=shape[::max(1,len(shape)//12000)]
        stops=[]
        index=0
        for i,st in enumerate(raw_stops):
            try:
                p=list(point([st.get("lat"),st.get("lon")]))
                if 0<i<len(raw_stops)-1 and not (st.get("arrival") or st.get("departure")): continue
                arr=utc_epoch(st.get("arrival") or st.get("departure") or (leg["startTime"] if i==0 else leg["endTime"]))
                dep=utc_epoch(st.get("departure") or st.get("arrival") or (leg["startTime"] if i==0 else leg["endTime"]))
                if shape:
                    best=index; best_dist=float("inf")
                    for j in range(index,len(shape)):
                        d=(p[0]-shape[j][0])**2+(p[1]-shape[j][1])**2
                        if d<best_dist: best,best_dist=j,d
                        if d<.00008**2: break
                    index=best
                stops.append((p,arr,max(arr,dep),st,index))
            except (ValueError,TypeError,KeyError,AttributeError): continue
        realtime=leg.get("realTime") is True
        def append_segment(a,b,pts,origin,dest,scheduled,schematic=False):
            if b<=a or b<now-20 or a>end: return
            delay=None
            if realtime:
                try: delay=round((b-utc_epoch(scheduled))/60)
                except (ValueError,TypeError,AttributeError): pass
            if len(pts)>100: pts=[pts[round(i*(len(pts)-1)/99)] for i in range(100)]
            result["segments"].append({"mode":leg.get("mode"),"departure":a*1000,"arrival":b*1000,
                "geometry":pts,"realtime":realtime,"delay":delay,"schematic":schematic,
                "trips":[{"id":trip_id,"line":result["line"]}],"from":origin,"to":dest})
        for i,(p,arr,dep,st,idx) in enumerate(stops):
            if dep>arr: append_segment(arr,dep,[p,p],st.get("name"),st.get("name"),st.get("scheduledDeparture"))
            if i+1==len(stops): break
            q,narr,ndep,nst,nidx=stops[i+1]
            path=[p,*shape[idx:nidx+1],q] if shape and nidx>idx else [p,q]
            append_segment(dep,narr,path,st.get("name"),nst.get("name"),nst.get("scheduledArrival"),len(path)==2)
        return result
    return result


class Maps:
    def __init__(self, mini):
        self.mini=mini
        self.quota=Quotas()
        self.lock=asyncio.Lock()
        self.last={}
        self.live_last={}
        self.live_cache={}
        self.trip_cache={}
        self.trip_last={}
        self.fleet_board_cache={}
        self.fleet_last={}

    async def request(self, session, provider, url, params, cost=1):
        if not configured(provider):
            raise ProviderUnavailable("not_configured")
        if not self.quota.reserve(provider,cost,live=url.endswith("/map/trips") or url.endswith("/v6/trip") or (url.endswith("/stoptimes") and params.get("fetchStops")=="true")):
            raise ProviderUnavailable("quota")
        operation=url.rsplit("/",1)[-1]
        headers={"User-Agent":f"NebullaMaps/0.10 ({contact()})"} if provider=="Transitous" else {}
        try:
            async with session.get(url,params=params,headers=headers,allow_redirects=False) as response:
                status=response.status
                if status!=200:
                    # Do not log addresses, coordinates, keys, or upstream response bodies.
                    LOG.warning("Nebulla Maps upstream provider=%s operation=%s HTTP=%s",provider,operation,status)
                    if status==429:
                        try: delay=max(60,min(WINDOW,int(response.headers.get("Retry-After",WINDOW))))
                        except ValueError: delay=WINDOW
                        self.quota.block(provider,delay)
                        raise ProviderUnavailable("quota",status)
                    if status in (401,403):
                        self.quota.block(provider,3600)
                        raise ProviderUnavailable("denied",status)
                    if status in (400,422):
                        raise ProviderUnavailable("bad_request",status)
                    raise ProviderUnavailable("upstream",status)
                return await response.json()
        except asyncio.TimeoutError:
            LOG.warning("Nebulla Maps upstream timeout provider=%s operation=%s",provider,operation)
            raise ProviderUnavailable("timeout") from None
        except (aiohttp.ContentTypeError, ValueError):
            LOG.warning("Nebulla Maps invalid response provider=%s operation=%s",provider,operation)
            raise ProviderUnavailable("bad_response") from None
        except aiohttp.ClientError:
            LOG.warning("Nebulla Maps upstream network error provider=%s operation=%s",provider,operation)
            raise ProviderUnavailable("network") from None

    async def search(self, session, text, near=None, stops=False):
        # No autocomplete polling. Only explicit search requests.
        for provider in ("HERE","Transitous"):
            try:
                if provider=="HERE":
                    if stops: continue
                    d=await self.request(session,provider,"https://geocode.search.hereapi.com/v1/geocode",
                                         {"q":text,"limit":5,"apiKey":os.getenv("NEBULLA_MAPS_HERE_KEY")})
                    rows=[{"label":x.get("title"),"point":[x["position"]["lat"],x["position"]["lng"]],"source":provider} for x in d.get("items",[])]
                else:
                    d=await self.request(session,provider,"https://api.transitous.org/api/v1/geocode",
                                         {"text":text,"language":"uk,en","numResults":5,**({"place":coordinates(near)} if near else {}),**({"type":"STOP"} if stops else {})})
                    rows=[{"label":", ".join(dict.fromkeys(filter(None,[x.get("name"), *[a.get("name") for a in (x.get("areas") or []) if a.get("default") or a.get("unique")], x.get("country")]))),
                           "point":[x["lat"],x["lon"]],"source":provider,
                           "isStop":bool(stops or x.get("type")=="STOP" or x.get("stopId")),
                           "stopId":x.get("stopId") if isinstance(x.get("stopId"),str) else None} for x in d]
                rows=[r for r in rows if r["label"] and point(r["point"])]
                if rows: return rows
            except (ProviderUnavailable, KeyError, TypeError, ValueError):
                continue
        return []

    async def route_live(self,session,ids,uid):
        now=time.time()
        key=(uid,tuple(ids))
        self.trip_last={k:t for k,t in self.trip_last.items() if now-t<3600}
        if now-self.trip_last.get(key,-100)<45 and not all((t in self.trip_cache and now-self.trip_cache[t][0]<90) for t in ids):
            raise ProviderUnavailable("live_cooldown")
        self.trip_last[key]=now
        rows=[]
        for trip_id in ids:
            cached=self.trip_cache.get(trip_id)
            if cached and now-cached[0]<90:
                rows.append(cached[1]); continue
            try:
                data=await self.request(session,"Transitous","https://api.transitous.org/api/v6/trip",
                    {"tripId":trip_id,"detailedLegs":"true","joinInterlinedLegs":"false"})
                row=exact_trip_segments(data,trip_id,now,now+155)
            except ProviderUnavailable as error:
                if error.code=="quota": raise
                row={"id":trip_id,"state":"unavailable","segments":[]}
            if len(self.trip_cache)>=48: self.trip_cache.pop(next(iter(self.trip_cache)))
            self.trip_cache[trip_id]=(now,row)
            rows.append(row)
        return {"trips":rows,"segments":[s for row in rows for s in row["segments"]],
                "fetchedAt":now*1000,"validUntil":(now+155)*1000,"positionKind":"estimated","refreshSeconds":120}

    async def route_fleet(self,session,targets,uid):
        now=time.time(); stamp=lambda t:datetime.fromtimestamp(t,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.fleet_last={u:t for u,t in self.fleet_last.items() if now-t<3600}
        if now-self.fleet_last.get(uid,-100)<45: raise ProviderUnavailable("live_cooldown")
        self.fleet_last[uid]=now
        wanted={}; boxes=[]; missing=0; cancelled=set()
        for target in targets:
            tid=target["tripId"]
            if utc_epoch(target["end"])<now-60 or utc_epoch(target["start"])>now+5400: continue
            wanted[tid]={"recommended":True,"boardingTime":utc_epoch(target["start"])*1000,"boardingStop":target["stop"],"headsign":target["headsign"]}
            if target["fromStopId"] and target["routeId"]:
                key=tuple(target[k] for k in ("fromStopId","toStopId","routeId","directionId","mode","tripId"))
                cached=self.fleet_board_cache.get(key)
                if cached and now-cached[0]<180:
                    rows,removed=cached[1:]
                else:
                    try:
                        data=await self.request(session,"Transitous","https://api.transitous.org/api/v6/stoptimes",
                            {"stopId":target["fromStopId"],"mode":target["mode"],"time":stamp(now-5400),"window":"10800","n":"20","fetchStops":"true","withAlerts":"false"})
                        rows=fleet_board_matches(data,target,now)
                        removed={x.get("tripId") for x in data.get("stopTimes",[]) if x.get("tripCancelled") is True or x.get("cancelled") is True or (x.get("place") or {}).get("cancelled") is True}
                        if len(self.fleet_board_cache)>=20: self.fleet_board_cache.pop(next(iter(self.fleet_board_cache)))
                        self.fleet_board_cache[key]=(now,rows,removed)
                    except ProviderUnavailable as error:
                        if error.code=="quota": raise
                        rows,removed={},set();missing+=1
                cancelled.update(removed)
                for trip,row in rows.items():
                    old=wanted.get(trip)
                    if old is None or row["recommended"] or (not old["recommended"] and row["boardingTime"]<old["boardingTime"]): wanted[trip]=row
            else: missing+=1
            lat,lon=target["fromPoint"]
            # Fixed geographical search area, independent of the visible map or zoom.
            # Nearby boarding stops share a box when there is room on all sides.
            if not any(abs(lat-a)<.035 and abs(lon-b)<.05 for a,b in boxes): boxes.append((lat,lon))
        for tid in cancelled: wanted.pop(tid,None)
        segments=[]
        for lat,lon in boxes:
            if not wanted: break
            sw=(max(-90,lat-.06),max(-180,lon-.09));ne=(min(90,lat+.06),min(180,lon+.09))
            try:
                raw=await self.request(session,"Transitous","https://api.transitous.org/api/v6/map/trips",
                    {"min":coordinates(sw),"max":coordinates(ne),"zoom":"15","precision":"5",
                     "startTime":stamp(now-20),"endTime":stamp(now+155)})
                segments.extend(normalize_live_segments(raw,now-20,now+155,wanted))
            except ProviderUnavailable as error:
                if error.code=="quota": raise
                missing+=1
        # A recommended vehicle may be well outside the boarding-area box (e.g. a train).
        # Preserve its exact-trip tracking without making per-vehicle requests for alternatives.
        covered={t["id"] for segment in segments for t in segment["trips"]}
        for target in targets:
            tid=target["tripId"]
            if tid not in wanted or tid in covered or utc_epoch(target["start"])>now+1800: continue
            try:
                raw=await self.request(session,"Transitous","https://api.transitous.org/api/v6/trip",
                    {"tripId":tid,"detailedLegs":"true","joinInterlinedLegs":"false"})
                row=exact_trip_segments(raw,tid,now,now+155)
                if row["state"]=="cancelled":
                    cancelled.add(tid); wanted.pop(tid,None); continue
                for segment in row["segments"]:
                    for t in segment["trips"]: t.update(wanted[tid])
                    segments.append(segment)
            except ProviderUnavailable as error:
                if error.code=="quota": raise
                missing+=1
        unique={}
        for segment in segments:
            key=(segment["departure"],segment["arrival"],tuple(t["id"] for t in segment["trips"]))
            unique[key]=segment
        return {"segments":list(unique.values()),"trips":[{"id":tid,**row} for tid,row in wanted.items()],
                "fetchedAt":now*1000,"validUntil":(now+155)*1000,"positionKind":"estimated","refreshSeconds":120,
                "cancelled":len(cancelled & {t["tripId"] for t in targets}),"partial":bool(missing)}

    async def live_trips(self, session, sw, ne, zoom, uid):
        now=time.time()
        key=(tuple(round(x,3) for x in sw),tuple(round(x,3) for x in ne),zoom)
        cached=self.live_cache.get(key)
        if cached and now-cached[0]<90:
            return cached[1]
        self.live_last={u:t for u,t in self.live_last.items() if now-t<3600}
        if now-self.live_last.get(uid,-100)<60:
            raise ProviderUnavailable("live_cooldown")
        self.live_last[uid]=now
        start,end=now-20,now+LIVE_REFRESH_SECONDS+35
        stamp=lambda value:datetime.fromtimestamp(value,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        data=await self.request(session,"Transitous","https://api.transitous.org/api/v6/map/trips",
                                {"min":coordinates(sw),"max":coordinates(ne),"zoom":str(zoom),"precision":"5",
                                 "startTime":stamp(start),"endTime":stamp(end)})
        segments=normalize_live_segments(data,start,end)
        result={"segments":segments,"fetchedAt":now*1000,"validUntil":end*1000,
                "positionKind":"estimated","refreshSeconds":LIVE_REFRESH_SECONDS}
        if len(self.live_cache)>=16: self.live_cache.pop(next(iter(self.live_cache)))
        self.live_cache[key]=(now,result)
        return result

    async def departures(self, session, stop_id=None, near=None):
        params={"n":"12"}
        if stop_id: params["stopId"]=stop_id
        if near: params.update(center=coordinates(near),radius="100",exactRadius="true")
        data=await self.request(session,"Transitous","https://api.transitous.org/api/v6/stoptimes",params)
        place=data.get("place") or {}
        rows=[]
        for item in (data.get("stopTimes") or [])[:20]:
            stop=item.get("place") or {}
            when=stop.get("departure")
            if not when: continue
            rows.append({"mode":item.get("mode"),"line":item.get("displayName") or item.get("routeShortName") or item.get("routeLongName"),
                         "headsign":item.get("headsign"),"time":when,"scheduled":stop.get("scheduledDeparture"),
                         "realtime":item.get("realTime") is True,"cancelled":any(x is True for x in (item.get("cancelled"),item.get("tripCancelled"),stop.get("cancelled"))),
                         "platform":stop.get("track") or stop.get("scheduledTrack") or stop.get("stopCode"),
                         "stop":stop.get("name"),"agency":item.get("agencyName")})
        return {"name":place.get("name"),"departures":rows,"fetchedAt":datetime.now(timezone.utc).isoformat()}

    async def route(self, session, a, b, mode, options=None, diagnostics=None):
        options=options or {}
        for provider in ("HERE","Transitous"):
            try:
                if provider=="HERE":
                    # Preserve strict options: never silently ignore a scheduled trip or switch mode.
                    if mode in DIRECT_MODES or mode=="overview" or mode in REQUIRED_TRANSIT_MODES or options:
                        continue
                    params={"origin":coordinates(a),"destination":coordinates(b),"return":"polyline,travelSummary",
                            "alternatives":2,"apiKey":os.getenv("NEBULLA_MAPS_HERE_KEY")}
                    if mode!="transit": params["modes"]=",".join(HERE_MODES[mode])
                    result=here_result(await self.request(session,provider,"https://transit.router.hereapi.com/v8/routes",params),mode)
                elif provider=="Transitous":
                    params={"fromPlace":coordinates(a),"toPlace":coordinates(b),"directModes":"","detailedLegs":"true",
                            "numItineraries":"3","maxItineraries":"4"}
                    if mode=="overview":
                        params.update(directModes="WALK,BIKE,CAR",maxDirectTime="18000",maxPreTransitTime="900",maxPostTransitTime="900",numItineraries="4",maxItineraries="6",detailedTransfers="true")
                    elif mode in DIRECT_MODES:
                        params.update(transitModes="",directModes=DIRECT_MODES[mode],maxDirectTime={"car":"18000","bike":"21600","walk":"10800"}[mode])
                    elif mode!="transit":
                        # For rail, allow urban feeders but require a rail leg in the normalized result.
                        allowed=tuple(dict.fromkeys((*URBAN_FEEDERS,*MOTIS_MODES[mode]))) if mode in REQUIRED_TRANSIT_MODES else MOTIS_MODES[mode]
                        params["transitModes"]=",".join(allowed)
                        access="900" if mode=="train" else "1800"
                        params.update(maxPreTransitTime=access,maxPostTransitTime=access,detailedTransfers="true")
                    else:
                        params.update(maxPreTransitTime="900",maxPostTransitTime="900",detailedTransfers="true")
                    for k,v in options.items():
                        params[k]=str(v).lower() if isinstance(v,bool) else str(v)
                    data=await self.request(session,provider,"https://api.transitous.org/api/v6/plan",params)
                    if mode=="overview":
                        routes=motis_results(data,"transit",options)
                        for direct_mode in DIRECT_MODES:
                            routes.extend(motis_results(data,direct_mode,options))
                    else:
                        routes=motis_results(data,mode,options)
                        if mode in REQUIRED_TRANSIT_MODES and not routes:
                            # If a faster land route hides the requested transport, try that mode alone.
                            strict_params={**params,"transitModes":",".join(MOTIS_MODES[mode])}
                            routes=motis_results(await self.request(session,provider,"https://api.transitous.org/api/v6/plan",strict_params),mode,options)
                    result={**routes[0],"alternatives":routes[1:]} if routes else None
                if result: return result
                if diagnostics is not None:
                    diagnostics.append({"provider":provider,"code":"no_route"})
            except ProviderUnavailable as error:
                if diagnostics is not None:
                    diagnostics.append({"provider":provider,"code":error.code,"status":error.status})
                continue
            except (KeyError, TypeError, ValueError, IndexError, AttributeError) as error:
                LOG.warning("Nebulla Maps response parsing failed provider=%s type=%s",provider,type(error).__name__)
                if diagnostics is not None:
                    diagnostics.append({"provider":provider,"code":"bad_response"})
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
        if not await authorized_launch(self.mini,chat,uid):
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
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25 if action=="route" else 12)) as session:
                if action=="search":
                    q=payload.get("query")
                    if not isinstance(q,str) or not 3<=len(q.strip())<=200: raise web.HTTPBadRequest()
                    try:
                        near=point(payload["near"]) if payload.get("near") is not None else None
                    except (ValueError,TypeError): raise web.HTTPBadRequest() from None
                    stops=payload.get("stops",False)
                    if type(stops) is not bool: raise web.HTTPBadRequest()
                    return web.json_response({"results":await self.search(session,q.strip(),near,stops)})
                if action=="route_fleet":
                    try: targets=fleet_targets(payload)
                    except (ValueError,TypeError,KeyError,AttributeError): raise web.HTTPBadRequest() from None
                    try:
                        live=await self.route_fleet(session,targets,uid)
                        return web.json_response({"live":live,"providers":self.quota.status()})
                    except ProviderUnavailable as error:
                        return web.json_response({"error":{"provider":"Transitous","code":error.code,"status":error.status},"providers":self.quota.status()})
                    except (KeyError,TypeError,AttributeError,ValueError): 
                        return web.json_response({"error":{"provider":"Transitous","code":"bad_response"},"providers":self.quota.status()})
                if action=="route_live":
                    try: ids=trip_ids(payload)
                    except (ValueError,TypeError): raise web.HTTPBadRequest() from None
                    try:
                        live=await self.route_live(session,ids,uid)
                        return web.json_response({"live":live,"providers":self.quota.status()})
                    except ProviderUnavailable as error:
                        return web.json_response({"error":{"provider":"Transitous","code":error.code,"status":error.status},"providers":self.quota.status()})
                    except (KeyError,TypeError,AttributeError,ValueError):
                        return web.json_response({"error":{"provider":"Transitous","code":"bad_response"},"providers":self.quota.status()})
                if action=="live_trips":
                    try:
                        sw,ne,zoom=live_bounds(payload)
                    except (ValueError,TypeError): raise web.HTTPBadRequest() from None
                    try:
                        live=await self.live_trips(session,sw,ne,zoom,uid)
                        return web.json_response({"live":live,"providers":self.quota.status()})
                    except ProviderUnavailable as error:
                        return web.json_response({"error":{"provider":"Transitous","code":error.code,"status":error.status},"providers":self.quota.status()})
                    except (KeyError,TypeError,AttributeError,ValueError):
                        return web.json_response({"error":{"provider":"Transitous","code":"bad_response"},"providers":self.quota.status()})
                if action=="departures":
                    stop_id=payload.get("stopId")
                    try:
                        near=point(payload["near"]) if payload.get("near") is not None else None
                        if stop_id is not None and (not isinstance(stop_id,str) or not 1<=len(stop_id)<=300 or any(ord(c)<32 for c in stop_id)):
                            raise ValueError()
                        if not stop_id and not near: raise ValueError()
                    except (ValueError,TypeError): raise web.HTTPBadRequest() from None
                    try:
                        board=await self.departures(session,stop_id,near)
                        return web.json_response({"board":board,"providers":self.quota.status()})
                    except ProviderUnavailable as error:
                        return web.json_response({"error":{"provider":"Transitous","code":error.code,"status":error.status},"providers":self.quota.status()})
                    except (KeyError,TypeError,AttributeError,ValueError):
                        return web.json_response({"error":{"provider":"Transitous","code":"bad_response"},"providers":self.quota.status()})
                if action=="route":
                    try:
                        a,b=point(payload.get("from")),point(payload.get("to"))
                        mode=payload.get("mode")
                        if mode not in MODES: raise ValueError()
                        options=route_options(payload)
                    except (ValueError,TypeError): raise web.HTTPBadRequest() from None
                    diagnostics=[]
                    route=await self.route(session,a,b,mode,options,diagnostics)
                    # Prefer the actually configured provider's error over an intentionally disabled fallback.
                    relevant=[d for d in diagnostics if d["code"]!="not_configured"]
                    error=next((d for d in relevant if d["code"]!="no_route"),None)
                    if not error and relevant: error=relevant[-1]
                    if not error and diagnostics: error=diagnostics[-1]
                    return web.json_response({"route":route,"providers":self.quota.status(),"error":error if not route else None})
                raise web.HTTPBadRequest()


def install_maps_routes(app, mini):
    service=Maps(mini)
    app.router.add_get("/maps",service.page)
    app.router.add_post("/maps/api",service.api)
