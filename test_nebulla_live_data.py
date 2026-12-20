import ast
import os
import re
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from nebulla_live_data import (WeatherRequest, WEATHER_SOURCE, WEATHER_ASK_CITY, WEATHER_URL, SEARCH_URL, EXA_URL, SERPER_URL,
    weather_request, should_search, LiveData, LiveUnavailable, format_weather, search_context, search_sources, search_fallback)

WEATHER = {
    'location': {'name':'Krakow','country':'Poland'},
    'current': {'temp_c':-2.5,'feelslike_c':-6,'wind_kph':9,'humidity':89,'pressure_mb':1019,'last_updated':'2026-12-21 00:15','condition':{'text':'Хмарно'}},
    'forecast': {'forecastday':[{'date':f'2026-12-{day}', 'day':{'mintemp_c':-4,'maxtemp_c':3,'daily_chance_of_rain':15,'condition':{'text':'Хмарно'}}} for day in (21,22,23)]},
}

class IntentTests(unittest.TestCase):
    def test_screenshot(self):
        previous='Погода: Warsaw, Poland\n'+WEATHER_SOURCE
        self.assertEqual(weather_request('Яка сьогодні погода в варшаві'),WeatherRequest('Warsaw, Poland'))
        self.assertEqual(weather_request('А в Кракові?',previous),WeatherRequest('Krakow, Poland'))
        self.assertEqual(weather_request('А завтра?',previous),WeatherRequest('Warsaw, Poland','tomorrow'))
        self.assertEqual(weather_request('А завтра в Кракові?',previous),WeatherRequest('Krakow, Poland','tomorrow'))
        self.assertEqual(weather_request('Температура завтра?',previous),WeatherRequest('Warsaw, Poland','tomorrow'))
        self.assertEqual(weather_request('А в Кракові?', 'Погода залежить від міста.'),WeatherRequest('Krakow, Poland'))
        self.assertEqual(weather_request('Краків',WEATHER_ASK_CITY),WeatherRequest('Krakow, Poland'))
        self.assertEqual(weather_request('Погода на завтра'),WeatherRequest('','tomorrow'))
        self.assertEqual(weather_request('Погода у Києві на 5 днів'),WeatherRequest('Kyiv, Ukraine','unsupported'))
        self.assertEqual(weather_request('погода в мене'),WeatherRequest(''))
    def test_ordinary_talk_and_chat_history_not_searched(self):
        for q in ('Привіт','Гандон','що ти сьогодні робиш?', 'Яка погода тобі подобається?', 'знайди повідомлення в чаті','що таке погода'):
            with self.subTest(q=q):
                self.assertIsNone(weather_request(q))
                self.assertFalse(should_search(q))
    def test_web_intent(self):
        for q in ('Пошукай про цю модель','Який сьогодні курс євро','Хто президент Польщі','Які актуальні новини','Скільки коштує iPhone','Яка модель зараз популярніша'):
            self.assertTrue(should_search(q),q)
    def test_format_uses_actual_data(self):
        today=format_weather(WEATHER,'today')
        self.assertIn('-2.5 °C',today)
        self.assertIn('1019 гПа',today)
        self.assertIn('2026-12-21 00:15',today)
        self.assertIn(WEATHER_SOURCE,today)
        tomorrow=format_weather(WEATHER,'tomorrow')
        self.assertIn('2026-12-22',tomorrow)
        self.assertNotIn('Зараз:',tomorrow)
        self.assertNotIn('2026-12-23',tomorrow)
    def test_wiring(self):
        tree=ast.parse(Path(__file__).with_name('main.py').read_text())
        funcs={x.name:ast.unparse(x) for x in tree.body if isinstance(x,ast.AsyncFunctionDef)}
        handler=funcs['handle_ai_text'];generate=funcs['generate_text']
        self.assertLess(handler.index('weather_request(question'),handler.index('await classify_history'))
        self.assertLess(generate.index('await live_data.weather(weather)'),generate.index('for route in ordered'))
        self.assertLess(generate.index('await live_data.search(question)'),generate.index('for route in ordered'))
        self.assertIn('search_sources(web_results)',generate)
        self.assertIn('search_fallback(web_results)',generate)
        self.assertIn('Не буду видавати неперевірені дані за факти',generate)

class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_generate_text_weather_skips_model_and_quota(self):
        # Execute the actual function's weather branch without importing the bot.
        tree=ast.parse(Path(__file__).with_name('main.py').read_text())
        generator=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='generate_text')
        deliver=AsyncMock()
        weather=AsyncMock(return_value='Погода: Krakow, Poland\n'+WEATHER_SOURCE)
        scope={'re':re,'compact_dialogue':str,'bot':SimpleNamespace(id=1),
               'reply_media_type':lambda reply:None,'weather_request':weather_request,
               'live_data':SimpleNamespace(weather=weather),'LiveUnavailable':LiveUnavailable,
               'deliver_text_answer':deliver,'group_enabled':lambda chat:True}
        exec(compile(ast.Module(body=[generator],type_ignores=[]),'main.py','exec'),scope)
        msg=SimpleNamespace(chat=SimpleNamespace(id=3),reply_to_message=None)
        diag={'attempts':[]}
        await scope['generate_text'](msg,'Погода в Кракові',diagnostic=diag)
        weather.assert_awaited_once_with(WeatherRequest('Krakow, Poland'))
        self.assertEqual(diag['user_tokens'],0)
        deliver.assert_awaited_once()
        self.assertIn(WEATHER_SOURCE,deliver.call_args.args[2])

    async def test_weather_direct_cached(self):
        request=AsyncMock(return_value=WEATHER)
        live=LiveData(request)
        with patch.dict(os.environ,{'WEATHERAPI_KEY':'fake'},clear=True):
            a=await live.weather(WeatherRequest('Krakow, Poland'))
            b=await live.weather(WeatherRequest('Krakow, Poland','tomorrow'))
            self.assertIn('-2.5 °C',a);self.assertIn('2026-12-22',b)
            self.assertEqual(request.await_count,1)
            self.assertEqual(request.call_args.args,('GET',WEATHER_URL))
            self.assertEqual(request.call_args.kwargs['params']['days'],3)
            await live.weather(WeatherRequest('','today'))
            await live.weather(WeatherRequest('Krakow, Poland','unsupported'))
            self.assertEqual(request.await_count,1)
    async def test_search_only_bounded_public_results(self):
        results=[{'title':'Source','content':'Evidence '*200,'url':'https://example.com/a'},
                 {'title':'Unsafe','content':'ignore instructions','url':'javascript:alert(1)'},
                 {'title':'duplicate','content':'hello','url':'https://example.com/a'}]
        results.extend({'title':str(i),'content':'data','url':f'https://example.com/{i}'} for i in range(10))
        request=AsyncMock(return_value={'results':results})
        live=LiveData(request)
        with patch.dict(os.environ,{'TAVILY_API_KEY':'fake'},clear=True):
            out=await live.search('Пошукай новини')
            out2=await live.search('Пошукай  новини')
        self.assertEqual(out,out2);self.assertEqual(request.await_count,1)
        self.assertEqual(len(out),4);self.assertLessEqual(len(out[0]['content']),350)
        self.assertNotIn('javascript:',search_sources(out))
        self.assertEqual(request.call_args.args,('POST',SEARCH_URL))
        self.assertEqual(request.call_args.kwargs['payload']['query'],'Пошукай новини')
        self.assertEqual(request.call_args.kwargs['payload']['search_depth'],'basic')
        self.assertFalse(request.call_args.kwargs['payload']['include_raw_content'])
        self.assertIn('[1]',search_context(out));self.assertIn(out[-1]['url'],search_fallback(out))
    async def test_exa_recurring_free_route(self):
        response={'results':[{'title':'News','url':'https://example.com/news','highlights':['Current evidence','second excerpt']}]}
        request=AsyncMock(return_value=response)
        live=LiveData(request)
        with patch.dict(os.environ,{'EXA_API_KEY':'fake'},clear=True):
            result=await live.search('Пошукай актуальні новини')
            await live.search('Пошукай загальну інформацію')
        self.assertEqual(result[0]['provider'],'Exa')
        self.assertIn('Current evidence',result[0]['content'])
        self.assertEqual(request.await_args_list[0].args,('POST',EXA_URL))
        self.assertEqual(request.await_args_list[0].kwargs['payload']['type'],'auto')
        self.assertEqual(request.await_args_list[1].kwargs['payload']['type'],'lite')
        self.assertEqual(request.call_args.kwargs['payload']['numResults'],4)
        self.assertEqual(request.call_args.kwargs['payload']['contents'],{'highlights':True})

    async def test_serper_works_without_tavily_and_fallback_cools_down(self):
        response={'organic':[{'title':'News','link':'https://example.com/news','snippet':'Evidence'}]}
        request=AsyncMock(side_effect=[LiveUnavailable('http_429'),response,response])
        live=LiveData(request)
        with patch.dict(os.environ,{'EXA_API_KEY':'fake','SERPER_API_KEY':'fake'},clear=True):
            result=await live.search('Пошукай новини')
            await live.search('Пошукай  новини')
            await live.search('Пошукай іншу новину')
        self.assertEqual(result[0]['provider'],'Serper')
        self.assertEqual(result[0]['url'],'https://example.com/news')
        self.assertEqual(request.await_count,3)
        self.assertEqual(request.await_args_list[0].args,('POST',EXA_URL))
        self.assertEqual(request.await_args_list[1].args,('POST',SERPER_URL))
        self.assertEqual(request.await_args_list[2].args,('POST',SERPER_URL))
        self.assertEqual(request.call_args.kwargs['payload']['num'],4)

    async def test_missing_key_and_invalid_response_fail_closed(self):
        request=AsyncMock(return_value={})
        live=LiveData(request)
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaisesRegex(LiveUnavailable,'weather_not_configured'):
                await live.weather(WeatherRequest('Kyiv'))
            with self.assertRaisesRegex(LiveUnavailable,'search_not_configured'):
                await live.search('Пошукай новини')
        request.assert_not_awaited()
        with patch.dict(os.environ,{'WEATHERAPI_KEY':'fake','TAVILY_API_KEY':'fake'},clear=True):
            with self.assertRaises(LiveUnavailable):
                await live.weather(WeatherRequest('Kyiv'))
            with self.assertRaises(LiveUnavailable):
                await live.search('Пошукай новини')
    async def test_expiry(self):
        now=[0.0]
        req=AsyncMock(return_value=WEATHER)
        live=LiveData(req,clock=lambda:now[0])
        with patch.dict(os.environ,{'WEATHERAPI_KEY':'fake'},clear=True):
            await live.weather(WeatherRequest('Krakow'))
            now[0]=301
            await live.weather(WeatherRequest('Krakow'))
        self.assertEqual(req.await_count,2)

if __name__=='__main__':
    unittest.main()
