import ast
import os
import sqlite3
import re
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from nebulla_live_data import (WeatherRequest, WEATHER_SOURCE, WEATHER_ASK_CITY, WEATHER_URL, WEATHER_CURRENT_URL, weather_queries, SEARCH_URL, EXA_URL, SERPER_URL,
    weather_request, should_search, LiveData, LiveUnavailable, format_weather, search_context, search_sources, search_fallback, clean_search_reply, live_schema, live_api_rows, record_live_attempt, weather_city, recent_weather_city)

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
        self.assertIsNone(weather_request('Привіт',WEATHER_ASK_CITY))
        self.assertEqual(weather_request('Погода на завтра'),WeatherRequest('','tomorrow'))
        self.assertEqual(weather_request('Погода у Києві на 5 днів'),WeatherRequest('Kyiv, Ukraine','unsupported'))
        self.assertEqual(weather_request('погода в мене'),WeatherRequest(''))
    def test_khmelnytskyi_and_unknown_inflected_city(self):
        for question in ('Яка зрада погода в Хмельницькому','Погода в Хмельницькому','Погода в Хмельницком'):
            request=weather_request(question)
            self.assertEqual(request.city,'Khmelnytskyi, Ukraine')
            self.assertEqual(weather_queries(request.city)[0],'49.4184,26.9794')
        self.assertIn('чорноморський',weather_queries('Чорноморському'))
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
        self.assertIn('-2,5 °C',today)
        self.assertIn('1019 гПа',today)
        self.assertNotIn('2026-12-21 00:15',today)
        self.assertNotIn(WEATHER_SOURCE,today)
        self.assertIn('У Кракові зараз',today)
        self.assertNotIn('https://',today)
        tomorrow=format_weather(WEATHER,'tomorrow')
        self.assertIn('завтра буде',tomorrow)
        self.assertNotIn('Зараз:',tomorrow)
        self.assertNotIn('2026-12-23',tomorrow)
    def test_wiring(self):
        tree=ast.parse(Path(__file__).with_name('main.py').read_text())
        funcs={x.name:ast.unparse(x) for x in tree.body if isinstance(x,ast.AsyncFunctionDef)}
        handler=funcs['handle_ai_text'];generate=funcs['generate_text']
        self.assertLess(handler.index('weather_request(question'),handler.index('await classify_history'))
        self.assertLess(generate.index('await live_data.weather(weather)'),generate.index('for route in ordered'))
        self.assertLess(generate.index('await live_data.search(question)'),generate.index('for route in ordered'))
        self.assertIn('clean_search_reply(answer, web_results, question)',generate)
        self.assertNotIn('search_sources(web_results)',generate)
        self.assertIn('search_fallback(web_results, question)',generate)
        self.assertIn('Не буду видавати неперевірені дані за факти',generate)

class NewBehaviorTests(unittest.TestCase):
    def test_weather_metadata_and_followup(self):
        db=sqlite3.connect(':memory:')
        live_schema(db)
        db.execute('CREATE TABLE text_dialogue_turns (chat INTEGER,message_id INTEGER,answer TEXT)')
        db.execute("INSERT INTO text_dialogue_turns VALUES (1,5,'погода')")
        db.execute("INSERT INTO weather_dialogue VALUES (1,5,'Krakow, Poland')")
        self.assertEqual(weather_city(db,1,5),'Krakow, Poland')
        self.assertEqual(weather_request('А завтра?','У Кракові зараз тепло.',recent_weather_city(db,1,6)),WeatherRequest('Krakow, Poland','tomorrow'))
        db.execute("INSERT INTO text_dialogue_turns VALUES (1,6,'Привіт')")
        self.assertEqual(recent_weather_city(db,1,7),'')
    def test_owner_counter(self):
        db=sqlite3.connect(':memory:')
        live_schema(db)
        record_live_attempt(db,'Exa','ok',120,'2026-12-21')
        record_live_attempt(db,'Exa','http_429',800,'2026-12-21')
        record_live_attempt(db,'Exa','ok',50,'2026-11-30')
        rows={r['name']:r for r in live_api_rows(db,'2026-12-21',{'EXA_API_KEY':'secret'})}
        self.assertEqual(len(rows),4)
        self.assertEqual((rows['Exa']['attempts'],rows['Exa']['ok'],rows['Exa']['errors'],rows['Exa']['monthly_attempts'],rows['Exa']['total_attempts'],rows['Exa']['latency']),(2,1,1,2,3,120))
        self.assertEqual(rows['Exa']['state'],'configured')
        self.assertEqual(rows['Serper']['state'],'disabled')
        self.assertNotIn('secret',str(rows))
    def test_source_free_search(self):
        results=[dict(title='Title',url='https://example.com',content='Fact')]
        self.assertEqual(clean_search_reply('Факт [1].\nДжерела: https://example.com',results),'Факт.')
        self.assertIn('https://example.com',clean_search_reply('Ось що знайшла.',results,'Дай посилання'))

class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_khmelnytskyi_geocoding_and_current_fallback(self):
        request=AsyncMock(side_effect=[LiveUnavailable('http_403'),WEATHER])
        events=[]
        live=LiveData(request,on_event=lambda *event:events.append(event))
        with patch.dict(os.environ,{'WEATHERAPI_KEY':'fake'},clear=True):
            answer=await live.weather(weather_request('Яка зрада погода в Хмельницькому'))
        self.assertIn('У Хмельницькому зараз',answer)
        self.assertEqual([x.args[1] for x in request.await_args_list],[WEATHER_URL,WEATHER_CURRENT_URL])
        self.assertEqual(request.await_args_list[0].kwargs['params']['q'],'49.4184,26.9794')
        self.assertEqual([x[1] for x in events],['http_403','ok'])
    async def test_retry_location_variants(self):
        request=AsyncMock(side_effect=[LiveUnavailable('weather_location_not_found'),WEATHER])
        live=LiveData(request)
        with patch.dict(os.environ,{'WEATHERAPI_KEY':'fake'},clear=True):
            await live.weather(WeatherRequest('Чорноморському'))
        self.assertEqual([x.kwargs['params']['q'] for x in request.await_args_list],['Чорноморському','чорноморський'])
    async def test_real_calls_not_cache_hits_metered(self):
        events=[]
        live=LiveData(AsyncMock(return_value=WEATHER),on_event=lambda *event:events.append(event))
        with patch.dict(os.environ,{'WEATHERAPI_KEY':'fake'},clear=True):
            await live.weather(WeatherRequest('Krakow, Poland'))
            await live.weather(WeatherRequest('Krakow, Poland','tomorrow'))
        self.assertEqual(len(events),1)
        self.assertEqual(events[0][:2],('WeatherAPI.com','ok'))

    async def test_generate_text_weather_skips_model_and_quota(self):
        # Execute the actual function's weather branch without importing the bot.
        tree=ast.parse(Path(__file__).with_name('main.py').read_text())
        generator=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='generate_text')
        deliver=AsyncMock()
        weather=AsyncMock(return_value='У Кракові зараз прохолодно.')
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
        self.assertNotIn(WEATHER_SOURCE,deliver.call_args.args[2])
        self.assertEqual(diag['weather_city'],'Krakow, Poland')

    async def test_weather_direct_cached(self):
        request=AsyncMock(return_value=WEATHER)
        live=LiveData(request)
        with patch.dict(os.environ,{'WEATHERAPI_KEY':'fake'},clear=True):
            a=await live.weather(WeatherRequest('Krakow, Poland'))
            b=await live.weather(WeatherRequest('Krakow, Poland','tomorrow'))
            self.assertIn('-2,5 °C',a);self.assertIn('завтра буде',b)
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
        self.assertIn('[1]',search_context(out));self.assertNotIn(out[-1]['url'],search_fallback(out))
        self.assertIn(out[0]['url'],search_fallback(out,'дай посилання'))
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
