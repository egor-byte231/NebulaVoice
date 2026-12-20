import os
import tempfile
import unittest
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
import hashlib
import hmac
from nebulla_maps import (Quotas, Maps, ProviderUnavailable, issue_token, validate_token,
                          group_owner, here_result, motis_result, motis_results, route_options, localized_time, flexible_decode, point)


class Mini:
    def sign(self, value):
        return hmac.new(b"test", value.encode(), hashlib.sha256).hexdigest()[:24]


class MapsTests(unittest.TestCase):
    def test_signed_link(self):
        mini=Mini()
        token=issue_token(mini,-1001234567890,876543210,1800000000)
        self.assertLessEqual(len(token),64)
        self.assertEqual(validate_token(mini,token,876543210,1800000010),-1001234567890)
        self.assertIsNone(validate_token(mini,token,876543211,1800000010))
        self.assertIsNone(validate_token(mini,token,876543210,1800005000))
        self.assertIsNone(validate_token(mini,token[:-1]+("1" if token[-1]!="1" else "0"),876543210,1800000010))

    def test_private_token_is_signed_uid_bound_and_expiring(self):
        mini=Mini()
        token=issue_token(mini,0,123,1800000000)
        self.assertEqual(validate_token(mini,token,123,1800000001),0)
        self.assertIsNone(validate_token(mini,token,124,1800000001))
        self.assertIsNone(validate_token(mini,token,123,1800003601))
        self.assertIsNone(validate_token(mini,token[:-1]+("1" if token[-1]!="1" else "0"),123,1800000001))

    def test_maps_command_aliases(self):
        from nebulla_maps import maps_command_text
        for text in ("Небулла мапс","!небула мапс","  NEBULLA   MAPS  ","nebula maps"):
            self.assertTrue(maps_command_text(text))
        self.assertFalse(maps_command_text("небулла мапс що це"))
        self.assertFalse(maps_command_text(None))

    def test_persistent_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=os.path.join(tmp,"usage.sqlite3")
            q=Quotas(p)
            self.assertTrue(q.reserve("HERE",999,100000))
            self.assertTrue(Quotas(p).reserve("HERE",1,100001))
            self.assertFalse(Quotas(p).reserve("HERE",1,100002))
            self.assertTrue(q.reserve("HERE",999,186400))
            self.assertFalse(q.reserve("HERE",1,186400))
            self.assertTrue(q.reserve("HERE",1,186401))
            self.assertTrue(q.reserve("Transitous",720,186401))

    def test_strict_filter(self):
        route=lambda mode: {"routes":[{"sections":[{"type":"transit","transport":{"mode":mode}}]}]}
        self.assertIsNone(here_result(route("bus"),"tram"))
        self.assertEqual(here_result(route("lightRail"),"tram")["source"],"HERE")
        self.assertIsNone(motis_result({"itineraries":[{"legs":[{"mode":"BUS"}]}]},"tram"))
        self.assertEqual(motis_result({"itineraries":[{"legs":[{"mode":"TRAM"}]}]},"tram")["source"],"Transitous")

    def test_direct_and_alternatives(self):
        walk={"legs":[{"mode":"WALK"}],"duration":100}
        car={"legs":[{"mode":"CAR"}],"duration":50}
        data={"direct":[walk,car],"itineraries":[{"legs":[{"mode":"TRAM"}]}]}
        self.assertEqual(motis_results(data,"walk")[0]["duration"],100)
        self.assertEqual(motis_results(data,"car")[0]["duration"],50)
        self.assertFalse(motis_results(data,"bike"))
        data={"itineraries":[{"legs":[{"mode":"BUS"}]},{"legs":[{"mode":"TRAM"}],"transfers":1},
                             {"legs":[{"mode":"TRAM"}],"transfers":0}]}
        self.assertEqual(len(motis_results(data,"tram")),2)
        self.assertEqual(len(motis_results(data,"tram",{"maxTransfers":0})),1)

    def test_route_options_and_timezone(self):
        from datetime import datetime, timezone
        stamp=datetime.now(timezone.utc).isoformat()
        opts=route_options({"time":stamp,"arriveBy":True,"maxTransfers":0})
        self.assertEqual(opts["maxTransfers"],0)
        self.assertTrue(opts["arriveBy"])
        for p in ({"time":"2026-01-01"},{"maxTransfers":-1},{"maxTransfers":True},
                  {"time":stamp,"arriveBy":"true"}):
            with self.assertRaises(ValueError): route_options(p)
        self.assertEqual(localized_time("2026-12-18T10:00:00Z","Europe/Warsaw"),
                         "2026-12-18T11:00:00+01:00")

    def test_flexible_polyline(self):
        result=flexible_decode("BFoz5xJ67i1B1B7PzIhaxL7Y")
        self.assertAlmostEqual(result[0][0],50.10228,places=5)
        self.assertAlmostEqual(result[0][1],8.69821,places=5)

    def test_points(self):
        for p in ([float("nan"),1],[91,0],[1,181],["1",2],[True,1]):
            with self.assertRaises(ValueError): point(p)


class AsyncMapsTests(unittest.IsolatedAsyncioTestCase):
    async def test_bot_owner_private_and_group_authorization(self):
        from nebulla_maps import authorized_launch
        get=AsyncMock(return_value=SimpleNamespace(status="creator"))
        mini=SimpleNamespace(owner_id=123,bot=SimpleNamespace(get_chat_member=get))
        self.assertTrue(await authorized_launch(mini,0,123))
        self.assertFalse(await authorized_launch(mini,0,124))
        self.assertFalse(await authorized_launch(mini,None,123))
        self.assertFalse(await authorized_launch(mini,42,123))
        get.assert_not_awaited()
        self.assertTrue(await authorized_launch(mini,-1234,124))
        get.assert_awaited_once_with(-1234,124)
        get.return_value=SimpleNamespace(status="administrator")
        self.assertFalse(await authorized_launch(mini,-1234,124))
        get.side_effect=RuntimeError("Telegram unavailable")
        self.assertFalse(await authorized_launch(mini,-1234,124))

    async def test_private_api_checks_owner_even_with_valid_token(self):
        from aiohttp import web
        mini=Mini()
        mini.owner_id=123
        mini.authenticate=lambda data: ({"id":123},None)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{"NEBULLA_MAPS_ENABLED":"1","NEBULLA_MAPS_DB":os.path.join(tmp,"usage.db")}):
            maps=Maps(mini)
            request=SimpleNamespace(json=AsyncMock(return_value={"initData":"stub","launch":issue_token(mini,0,123),"action":"status"}))
            self.assertEqual((await maps.api(request)).status,200)
            mini.owner_id=456
            with self.assertRaises(web.HTTPForbidden):
                await maps.api(request)

    async def test_only_creator(self):
        for status in ("creator","administrator","member"):
            async def get(*args): return SimpleNamespace(status=status)
            mini=SimpleNamespace(bot=SimpleNamespace(get_chat_member=get))
            self.assertEqual(await group_owner(mini,-100,1),status=="creator")

    async def test_failover_and_no_geo_for_tram(self):
        maps=Maps(None)
        calls=[]
        async def request(session,provider,url,params,cost=1):
            calls.append(provider)
            if provider=="HERE": raise ProviderUnavailable()
            if provider=="Transitous":
                self.assertEqual(params["transitModes"],"TRAM")
                self.assertEqual(params["numItineraries"],"3")
                self.assertLessEqual(int(params["numItineraries"]),int(params["maxItineraries"]))
                return {"itineraries":[{"legs":[{"mode":"TRAM"}]}]}
            self.fail("unfiltered routing")
        maps.request=request
        r=await maps.route(None,[50,19],[50.1,19.1],"tram")
        self.assertEqual(r["source"],"Transitous")
        self.assertEqual(calls,["HERE","Transitous"])
        async def all_fail(session,provider,url,params,cost=1):
            self.assertIn(provider,("HERE","Transitous"))
            raise ProviderUnavailable()
        maps.request=all_fail
        self.assertIsNone(await maps.route(None,[50,19],[50.1,19.1],"tram"))

    async def test_direct_request(self):
        maps=Maps(None)
        async def request(session,provider,url,params,cost=1):
            self.assertEqual(provider,"Transitous")
            self.assertEqual(params["transitModes"],"")
            self.assertEqual(params["directModes"],"BIKE")
            self.assertLessEqual(int(params["numItineraries"]),int(params["maxItineraries"]))
            return {"direct":[{"legs":[{"mode":"BIKE"}],"duration":300}]}
        maps.request=request
        r=await maps.route(None,[50,19],[50.1,19.1],"bike")
        self.assertEqual(r["duration"],300)

    async def test_train_access_and_leg_metadata(self):
        maps=Maps(None)
        async def request(session,provider,url,params,cost=1):
            if provider=="HERE": raise ProviderUnavailable("not_configured")
            self.assertEqual(params["maxPreTransitTime"],"900")
            self.assertEqual(params["maxPostTransitTime"],"900")
            self.assertIn("HIGHSPEED_RAIL",params["transitModes"])
            self.assertIn("TRAM",params["transitModes"])
            self.assertIn("BUS",params["transitModes"])
            return {"itineraries":[{"legs":[{"mode":"WALK","duration":120},
                {"mode":"TRAM","duration":600},{"mode":"HIGHSPEED_RAIL","duration":7200,"from":{"lat":50,"lon":19}}]}]}
        maps.request=request
        r=await maps.route(None,[50,19],[52,21],"train")
        self.assertEqual(r["legs"][0]["duration"],120)
        self.assertEqual(r["legs"][2]["fromPoint"],[50,19])

    async def test_overview_mixed_and_direct_one_request(self):
        maps=Maps(None)
        calls=[]
        async def request(session,provider,url,params,cost=1):
            calls.append(provider)
            self.assertEqual(params["directModes"],"WALK,BIKE,CAR")
            self.assertEqual(params["maxPreTransitTime"],"900")
            return {"itineraries":[{"duration":400,"legs":[{"mode":"BUS"},{"mode":"HIGHSPEED_RAIL"}]}],
                    "direct":[{"duration":100,"legs":[{"mode":"CAR"}]},
                              {"duration":800,"legs":[{"mode":"WALK"}]}]}
        maps.request=request
        r=await maps.route(None,[50,19],[52,21],"overview")
        self.assertEqual(calls,["Transitous"])
        self.assertEqual([x["mode"] for x in r["legs"]],["BUS","HIGHSPEED_RAIL"])
        self.assertEqual({x["legs"][0]["mode"] for x in r["alternatives"]},{"CAR","WALK"})

    def test_train_requires_rail_and_allows_feeders(self):
        data={"itineraries":[{"legs":[{"mode":"BUS"}]},
              {"legs":[{"mode":"TRAM"},{"mode":"WALK"},{"mode":"HIGHSPEED_RAIL"},{"mode":"BUS"}]}]}
        self.assertEqual(len(motis_results(data,"train")),1)
        self.assertEqual(len(motis_results(data,"tram")),0)

    def test_kyiv_departure_input(self):
        from datetime import datetime, timezone, timedelta
        from zoneinfo import ZoneInfo
        dt=(datetime.now(timezone.utc)+timedelta(days=1)).replace(second=0,microsecond=0)
        local=dt.astimezone(ZoneInfo("Europe/Kyiv")).strftime("%Y-%m-%dT%H:%M")
        self.assertEqual(route_options({"localTime":local,"arriveBy":True})["time"],dt.isoformat())

    async def test_route_error_not_hidden_as_no_route(self):
        maps=Maps(None)
        errors=[]
        async def request(session,provider,url,params,cost=1):
            if provider=="HERE": raise ProviderUnavailable("not_configured")
            raise ProviderUnavailable("bad_request",400)
        maps.request=request
        self.assertIsNone(await maps.route(None,[50,19],[50.1,19.1],"tram",diagnostics=errors))
        self.assertIn({"provider":"Transitous","code":"bad_request","status":400},errors)
        errors=[]
        async def empty(session,provider,url,params,cost=1):
            if provider=="HERE": raise ProviderUnavailable("not_configured")
            return {"itineraries":[]}
        maps.request=empty
        self.assertIsNone(await maps.route(None,[50,19],[50.1,19.1],"tram",diagnostics=errors))
        self.assertIn({"provider":"Transitous","code":"no_route"},errors)

    async def test_intercity_car_request(self):
        maps=Maps(None)
        async def request(session,provider,url,params,cost=1):
            self.assertEqual(provider,"Transitous")
            self.assertEqual(params["directModes"],"CAR")
            self.assertEqual(params["transitModes"],"")
            self.assertGreaterEqual(int(params["maxDirectTime"]),14400)
            self.assertLessEqual(int(params["numItineraries"]),int(params["maxItineraries"]))
            return {"direct":[{"legs":[{"mode":"CAR"}],"duration":9500}]}
        maps.request=request
        r=await maps.route(None,[50,19],[52,21],"car")
        self.assertEqual(r["duration"],9500)

    async def test_ferry_and_flight_require_requested_leg(self):
        maps=Maps(None)
        for category,vehicle in (("ferry","FERRY"),("flight","AIRPLANE")):
            calls=[]
            async def request(session,provider,url,params,cost=1):
                calls.append((provider,params))
                self.assertIn(vehicle,params["transitModes"])
                if len(calls)==1:
                    self.assertIn("BUS",params["transitModes"])
                    return {"itineraries":[{"legs":[{"mode":"BUS"}]}]}
                self.assertEqual(params["transitModes"],vehicle)
                return {"itineraries":[{"legs":[{"mode":vehicle,"from":{"lat":50,"lon":19},"to":{"lat":52,"lon":21}}]}]}
            maps.request=request
            r=await maps.route(None,[50,19],[52,21],category)
            self.assertEqual(len(calls),2)
            self.assertTrue(r["legs"][0]["schematic"])
            self.assertEqual(r["legs"][0]["geometry"],[[50,19],[52,21]])

    def test_exact_trip_segments_only_requested_service(self):
        from nebulla_maps import exact_trip_segments,utc_epoch,trip_ids
        st={"name":"A","lat":50.0,"lon":19.0,"departure":"2026-12-18T12:00:00Z"}
        mid={"name":"B","lat":50.01,"lon":19.01,"arrival":"2026-12-18T12:04:00Z","departure":"2026-12-18T12:05:00Z","scheduledArrival":"2026-12-18T12:02:00Z"}
        end={"name":"C","lat":50.02,"lon":19.02,"arrival":"2026-12-18T12:10:00Z","scheduledArrival":"2026-12-18T12:08:00Z"}
        leg={"tripId":"wanted","mode":"TRAM","displayName":"8","startTime":st["departure"],"endTime":end["arrival"],"from":st,"to":end,"intermediateStops":[mid],"realTime":True}
        n=utc_epoch("2026-12-18T12:03:00Z")
        data={"legs":[{**leg,"tripId":"other-direction"},leg]}
        r=exact_trip_segments(data,"wanted",n,n+155)
        self.assertEqual(r["state"],"active")
        self.assertTrue(r["segments"])
        self.assertTrue(all(s["trips"][0]["id"]=="wanted" for s in r["segments"]))
        self.assertEqual(r["segments"][0]["delay"],2)
        self.assertEqual(exact_trip_segments(data,"unknown",n,n+155)["state"],"unavailable")
        self.assertEqual(trip_ids({"tripIds":["a","a","b"]}),["a","b"])
        with self.assertRaises(ValueError): trip_ids({"tripIds":["a","b","c","d"]})

    async def test_route_fleet_matches_all_boarding_and_exit_services(self):
        from nebulla_maps import fleet_targets, fleet_board_matches
        from datetime import datetime, timezone
        from unittest.mock import patch
        now=1766059200.0
        stamp=lambda n:datetime.fromtimestamp(n,timezone.utc).isoformat()
        target=fleet_targets({"targets":[{"tripId":"recommended","routeId":"tram-route","directionId":"1","mode":"TRAM",
            "fromStopId":"A","toStopId":"B","fromPoint":[50,19],"start":stamp(now+300),"end":stamp(now+1200),"line":"8","stop":"A"}]})[0]
        def trip(tid,**kw):
            return {"tripId":tid,"routeId":"tram-route","directionId":"1","mode":"TRAM","realTime":True,
                    "place":{"stopId":"A","name":"Board","departure":stamp(now+300),"scheduledDeparture":stamp(now+180)},
                    "nextStops":[{"stopId":"B"}],**kw}
        rows=[trip("recommended"),*[trip("alt-"+str(i)) for i in range(12)],
              trip("reverse",directionId="0"),trip("same-number-other-line",routeId="different"),
              trip("short-turn",nextStops=[{"stopId":"C"}]),trip("cancelled",tripCancelled=True)]
        board={"stopTimes":rows}
        matched=fleet_board_matches(board,target,now)
        self.assertEqual(len(matched),13)
        self.assertTrue(matched["recommended"]["recommended"])
        self.assertEqual(matched["alt-0"]["boardingDelay"],2)
        raw={"mode":"TRAM","departure":stamp(now-10),"arrival":stamp(now+120),"polyline":"_p~iF~ps|U_ulLnnqC_mqNvxq`@"}
        map_data=[{**raw,"trips":[{"tripId":t["tripId"],"displayName":"8"}]} for t in rows]
        maps=Maps(None);calls=[]
        async def request(session,provider,url,params,cost=1):
            calls.append(url)
            return board if url.endswith("/stoptimes") else map_data
        maps.request=request
        with patch("nebulla_maps.time.time",return_value=now):
            out=await maps.route_fleet(None,[target],1)
        self.assertEqual(len(calls),2)
        self.assertEqual(len(out["segments"]),13)
        self.assertEqual({t["id"] for seg in out["segments"] for t in seg["trips"]},set(matched))

    async def test_selected_route_trip_cache(self):
        maps=Maps(None)
        calls=[]
        async def request(session,provider,url,params,cost=1):
            calls.append(params)
            self.assertTrue(url.endswith("/api/v6/trip"))
            return {"legs":[]}
        maps.request=request
        out=await maps.route_live(None,["chosen-trip"],1)
        self.assertEqual(out["trips"][0]["state"],"unavailable")
        self.assertEqual(calls[0]["tripId"],"chosen-trip")
        await maps.route_live(None,["chosen-trip"],1)
        self.assertEqual(len(calls),1)

    async def test_live_request_cache_and_timeframe(self):
        from nebulla_maps import live_bounds
        maps=Maps(None)
        calls=[]
        async def request(session,provider,url,params,cost=1):
            calls.append(params)
            self.assertTrue(url.endswith("/api/v6/map/trips"))
            self.assertEqual(params["precision"],"5")
            self.assertTrue(params["startTime"].endswith("Z"))
            return []
        maps.request=request
        box=live_bounds({"min":[50.05,19.92],"max":[50.08,19.96],"zoom":15})
        first=await maps.live_trips(None,*box,uid=42)
        again=await maps.live_trips(None,*box,uid=42)
        self.assertEqual(first,again)
        self.assertEqual(len(calls),1)
        self.assertEqual(first["positionKind"],"estimated")
        for payload in ({"min":[0,0],"max":[1,1],"zoom":15},{"min":[50,19],"max":[50.02,19.02],"zoom":8}):
            with self.assertRaises(ValueError): live_bounds(payload)

    def test_live_segments_skip_stale_and_decode_precision(self):
        from nebulla_maps import normalize_live_segments,utc_epoch
        raw={"mode":"TRAM","departure":"2026-12-18T12:00:00Z","arrival":"2026-12-18T12:10:00Z",
             "scheduledArrival":"2026-12-18T12:06:00Z","realTime":True,
             "trips":[{"tripId":"tram1","displayName":"8"}],
             "polyline":"_p~iF~ps|U_ulLnnqC_mqNvxq`@"}
        start=utc_epoch("2026-12-18T12:04:00Z")
        data=normalize_live_segments([raw,{**raw,"departure":"2026-12-16T12:00:00Z","arrival":"2026-12-16T12:10:00Z"}],start,start+155)
        self.assertEqual(len(data),1)
        self.assertEqual(data[0]["delay"],4)
        self.assertEqual(data[0]["geometry"][0],[38.5,-120.2])

    def test_live_quota_is_part_of_total(self):
        from nebulla_maps import LIVE_CAP
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            q=Quotas(d+"/quota.sqlite3")
            self.assertTrue(q.reserve("Transitous",LIVE_CAP,now=1000,live=True))
            self.assertFalse(q.reserve("Transitous",1,now=1001,live=True))
            self.assertTrue(q.reserve("Transitous",720-LIVE_CAP,now=1002))
            self.assertFalse(q.reserve("Transitous",1,now=1003))

    async def test_departures_board_and_realtime_fields(self):
        maps=Maps(None)
        calls=[]
        async def request(session,provider,url,params,cost=1):
            calls.append((provider,url,params))
            return {"place":{"name":"Stop"},"stopTimes":[{"mode":"TRAM","displayName":"8","headsign":"Station","realTime":True,
                "place":{"name":"Stop","departure":"2026-12-18T12:05:00Z","scheduledDeparture":"2026-12-18T12:00:00Z","stopCode":"01"}},
                {"mode":"BUS","tripCancelled":True,"place":{"departure":"2026-12-18T12:10:00Z"}}]}
        maps.request=request
        board=await maps.departures(None,"stop-123")
        self.assertEqual(calls[0][0],"Transitous")
        self.assertEqual(calls[0][2],{"n":"12","stopId":"stop-123"})
        self.assertEqual(board["name"],"Stop")
        self.assertEqual(board["departures"][0]["scheduled"],"2026-12-18T12:00:00Z")
        self.assertTrue(board["departures"][0]["realtime"])
        self.assertTrue(board["departures"][1]["cancelled"])
        await maps.departures(None,near=[50,19])
        self.assertEqual(calls[-1][2]["center"],"50.0000000,19.0000000")
        self.assertEqual(calls[-1][2]["radius"],"100")

    def test_leg_realtime_and_stop_ids(self):
        result=motis_results({"itineraries":[{"legs":[{"mode":"TRAM","from":{"stopId":"a"},
            "to":{"stopId":"b"},"realTime":True,"scheduledStartTime":"2026-12-18T12:00:00Z",
            "agencyName":"Transit","wheelchairAccessible":"ACCESSIBLE","bikesAllowed":True,
            "intermediateStops":[{"name":"stop","stopId":"c"}]}]}]},"tram")[0]
        leg=result["legs"][0]
        self.assertEqual(leg["fromStopId"],"a")
        self.assertEqual(leg["stops"][0]["stopId"],"c")
        self.assertEqual(leg["scheduledStart"],"2026-12-18T12:00:00Z")
        self.assertEqual(leg["wheelchair"],"ACCESSIBLE")

    async def test_stop_search(self):
        maps=Maps(None)
        async def request(session,provider,url,params,cost=1):
            self.assertEqual(provider,"Transitous")
            self.assertEqual(params["type"],"STOP")
            self.assertIn("place",params)
            return [{"name":"Stop","lat":50.1,"lon":19.1}]
        maps.request=request
        self.assertEqual((await maps.search(None,"Stop",[50,19],True))[0]["label"],"Stop")

    async def test_search_fallback(self):
        maps=Maps(None)
        async def request(session,provider,url,params,cost=1):
            if provider=="HERE": raise ProviderUnavailable()
            return [{"name":"Kraków", "country":"PL","lat":50.06,"lon":19.94}]
        maps.request=request
        r=await maps.search(None,"Kraków")
        self.assertEqual(r[0]["source"],"Transitous")
        self.assertEqual(r[0]["point"],[50.06,19.94])


if __name__=="__main__":
    unittest.main()
