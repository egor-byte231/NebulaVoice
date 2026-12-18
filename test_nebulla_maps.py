import os
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import hashlib
import hmac
from nebulla_maps import (Quotas, Maps, ProviderUnavailable, issue_token, validate_token,
                          group_owner, here_result, motis_result, flexible_decode, point)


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

    def test_flexible_polyline(self):
        result=flexible_decode("BFoz5xJ67i1B1B7PzIhaxL7Y")
        self.assertAlmostEqual(result[0][0],50.10228,places=5)
        self.assertAlmostEqual(result[0][1],8.69821,places=5)

    def test_points(self):
        for p in ([float("nan"),1],[91,0],[1,181],["1",2],[True,1]):
            with self.assertRaises(ValueError): point(p)


class AsyncMapsTests(unittest.IsolatedAsyncioTestCase):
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
