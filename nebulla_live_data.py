"""Bounded, opt-in live data lookups. No network or AI calls for ordinary chat.

Only the current explicit query goes to the search provider, never chat history.
Weather is formatted directly from the provider's JSON, without an LLM.
"""
from collections import OrderedDict
from dataclasses import dataclass
import asyncio
import math
import os
import re
import time
from urllib.parse import urlsplit

import aiohttp

WEATHER_SOURCE = 'Джерело: WeatherAPI.com (https://www.weatherapi.com/)'
WEATHER_ASK_CITY = 'У якому місті перевірити погоду? Напиши назву міста.'
WEATHER_URL = 'https://api.weatherapi.com/v1/forecast.json'
SEARCH_URL = 'https://api.tavily.com/search'
EXA_URL = 'https://api.exa.ai/search'
SERPER_URL = 'https://google.serper.dev/search'

# Properly handle common inflected names in Ukrainian/Russian, including the
# reported Krakow/Warsaw exchange. All other names are passed to the geocoder.
_CITY_NAMES = {
    'краків': 'Krakow, Poland', 'кракові': 'Krakow, Poland', 'кракова': 'Krakow, Poland', 'краков': 'Krakow, Poland', 'кракове': 'Krakow, Poland',
    'варшава': 'Warsaw, Poland', 'варшаві': 'Warsaw, Poland', 'варшаве': 'Warsaw, Poland', 'варшави': 'Warsaw, Poland',
    'київ': 'Kyiv, Ukraine', 'києві': 'Kyiv, Ukraine', 'киев': 'Kyiv, Ukraine', 'киеве': 'Kyiv, Ukraine',
    'львів': 'Lviv, Ukraine', 'львові': 'Lviv, Ukraine', 'львове': 'Lviv, Ukraine', 'львов': 'Lviv, Ukraine',
    'одеса': 'Odesa, Ukraine', 'одесі': 'Odesa, Ukraine', 'одессе': 'Odesa, Ukraine', 'одесса': 'Odesa, Ukraine',
    'дніпро': 'Dnipro, Ukraine', 'дніпрі': 'Dnipro, Ukraine', 'днепр': 'Dnipro, Ukraine', 'днепре': 'Dnipro, Ukraine',
    'харків': 'Kharkiv, Ukraine', 'харкові': 'Kharkiv, Ukraine', 'харькове': 'Kharkiv, Ukraine', 'харьков': 'Kharkiv, Ukraine',
    'париж': 'Paris, France', 'парижі': 'Paris, France', 'париже': 'Paris, France',
    'лондон': 'London, United Kingdom', 'лондоні': 'London, United Kingdom', 'лондоне': 'London, United Kingdom',
    'берлін': 'Berlin, Germany', 'берліні': 'Berlin, Germany', 'берлине': 'Berlin, Germany', 'берлин': 'Berlin, Germany',
    'вроцлав': 'Wroclaw, Poland', 'вроцлаві': 'Wroclaw, Poland', 'вроцлаве': 'Wroclaw, Poland',
}
_SPACE = re.compile(r'\s+')
_WEATHER = re.compile(r'\b(?:погод\w*|weather|pogod\w*|прогноз\s+погод\w*|чи\s+(?:буде|піде)\s+(?:дощ|сніг)|будет\s+ли\s+(?:дождь|снег)|яка\s+температура\s+(?:в|у)|какая\s+температура\s+в)\b', re.I)
_NON_WEATHER = re.compile(r'\b(?:що таке|что такое|що означає|що значить|як працює|как работает|подобається|нравится|улюблен\w*|гіпотетично|если бы|якби|напиши (?:вірш|твір|код|програму)|поясни (?:поняття|слово))\b', re.I)
_WEATHER_FOLLOW = re.compile(r'^(?:а\s+)?(?:(?:(?:на\s+)?(?:завтра|сьогодні|післязавтра|сегодня|послезавтра)\s+)?(?:в|у|во|in|w|we|для)\s+[^?!.]+|(?:(?:яка\s+буде\s+)?температура\s+)?(?:на\s+)?(?:сьогодні|завтра|післязавтра|послезавтра|сегодня|tomorrow|today|наступні\s+\d+\s+дн\w*|\d+\s+дн\w*|тиждень|неделю))(?:[?!.…\s]*)$', re.I)
_PREPOSITION = re.compile(r'\b(?:в|у|во|для|in|w|we)\s+(.+)$', re.I)
_TIME_TAIL = re.compile(r'\s+(?:(?:на\s+)?(?:сьогодні|сегодня|завтра|післязавтра|послезавтра|today|tomorrow|now|зараз|сейчас|цієї ночі|на тиждень|на неделю)|(?:на\s+)?(?:\d+|три|два)\s+дн\w*|будь ласка|пожалуйста)(?:\s.*)?$', re.I)


@dataclass(frozen=True)
class WeatherRequest:
    city: str
    day: str = 'today'  # today, tomorrow, next, forecast, unsupported


def clean_text(value, size=600):
    return _SPACE.sub(' ', str(value or '')).strip()[:size]


def weather_request(question, previous_answer=''):
    q = clean_text(question, 500).strip(' ?!.,…')
    # Only use a previous *bot* reply provided by the caller. Never guess based
    # on the VPS IP or send the user's location implicitly.
    prior = re.search(r'^Погода: ([^\n]+)$', previous_answer or '', re.M)
    prior_city = prior.group(1).strip() if prior and WEATHER_SOURCE in previous_answer else ''
    explicit = bool(_WEATHER.search(q)) and not _NON_WEATHER.search(q)
    city_reply = previous_answer.strip()==WEATHER_ASK_CITY and bool(re.fullmatch(r"[\w’' .,-]{1,80}",q)) and not re.search(r'\d',q) and not _WEATHER.search(q)
    if not explicit and not city_reply and not ((prior_city or _WEATHER.search(previous_answer or '')) and _WEATHER_FOLLOW.fullmatch(q)):
        return None
    loc = _PREPOSITION.search(q)
    city = loc.group(1) if loc else q if city_reply else ''
    if not city and explicit:
        # "Погода Краків" / "weather Krakow" / "погода на завтра Краків".
        trailing = re.match(r'^(?:погода|weather|pogoda)(?:\s+(?:сьогодні|сегодня|завтра|today|tomorrow|зараз|сейчас|на завтра))?\s+(.+)$', q, re.I)
        city = trailing.group(1) if trailing else ''
    city = _TIME_TAIL.sub('', city).strip(' ?!.,…')
    if city.casefold() in {'мене', 'меня', 'нас', 'тут', 'тебе', 'тебя', 'сьогодні', 'сегодня', 'завтра', 'зараз', 'сейчас', 'на завтра', 'на тиждень', 'на', 'на сьогодні', 'не знаю', 'хз', 'так', 'ні', 'нет', 'now', 'today', 'tomorrow'}:
        city = ''
    if city.startswith('@') or '://' in city or len(city)>100 or re.search(r'\d',city):
        city = ''
    city = _CITY_NAMES.get(city.casefold(), city) if city else prior_city
    # The free plan offers today + two further days. Report the limitation
    # instead of silently calling a paid plan or inventing a longer forecast.
    if re.search(r'\b(?:тиждень|недел\w*|місяць|месяц|week)\b', q, re.I) or any(int(n)>3 for n in re.findall(r'\b(\d+)\s+(?:дн\w*|days?)\b',q,re.I)):
        day = 'unsupported'
    elif re.search(r'\b(?:післязавтра|послезавтра)\b',q,re.I):
        day = 'next'
    elif re.search(r'\b(?:завтра|tomorrow)\b',q,re.I):
        day = 'tomorrow'
    elif re.search(r'\b(?:прогноз|на\s+(?:\d+|два|три|кілька|несколько)\s+дн\w*|forecast)\b',q,re.I):
        day = 'forecast'
    else:
        day = 'today'
    return WeatherRequest(city,day)


_CHAT_ONLY = re.compile(r'\b(?:в (?:цьому |нашому )?чаті|у (?:цій |нашій )?групі|в (?:этом |нашем )?чате|історі\w+ (?:чату|групи)|переписк\w*|серед учасників|у повідомленнях|в сообщениях|по чату|в моїх повідомленнях)\b',re.I)
_EXPLICIT_SEARCH = re.compile(r'\b(?:пошукай|поищи|знайди|найди|знайти|погугли|загугли|гугли|search (?:for|the web)|look up|пошук в інтернеті|(?:перевір|проверь|дізнайся|узнай)\s+(?:в|у|через)\s+(?:інтернеті|интернете|гугл\w*|мережі))\b',re.I)
_CURRENT = re.compile(r'\b(?:зараз|сьогодні|сегодня|сейчас|актуальн\w*|останн[ієя]\w*|последн\w*|current|latest|today|now|станом на|на даний момент|цього року|в этом году|202[6-9])\b',re.I)
_FACT_TOPIC = re.compile(r'\b(?:новин\w*|новост\w*|погод\w*|популярн\w*|рейтинг\w*|ц[іе]н\w*|кошту\w*|стоим\w*|курс\w*|валют\w*|долар\w*|доллар\w*|євро|евро|матч\w*|рахунок|результат\w*|розклад\w*|расписани\w*|квит\w*|билет\w*|відкрит\w*|відчинен\w*|работает|працю\w*|президент\w*|прем[’\']?єр\w*|міністр\w*|министр\w*|вийш\w*|выш\w*|випуск\w*|реліз\w*|релиз\w*|верс[іи]\w*|лідер\w*|лидер\w*|підписник\w*|перегляд\w*|населен\w*|ринок|рынок|ставк\w*|вибор\w*|вибір|виборах|выбор\w*|закон\w*|price|news|score|release|president|exchange rate)\b',re.I)
_ALWAYS_LIVE = re.compile(r'\b(?:курс (?:долара|доллара|євро|евро|валют)|останні новини|последние новости|що нового у світі|який рахунок|результат матчу|коли (?:наступний|найближчий) матч|скільки (?:коштує|стоит)|скільки зараз|яка зараз ціна|хто (?:президент|прем[’\']?єр|міністр)|кто (?:президент|премьер|министр)|поточний курс|коли вийде|когда выйдет|хто популярніший|кто популярнее|скільки (?:населення|користувачів|підписників|переглядів)|сколько (?:населения|пользователей|подписчиков|просмотров)|погода сьогодні|weather today)\b',re.I)


def should_search(question):
    q = clean_text(question, 600)
    if _CHAT_ONLY.search(q) or _NON_WEATHER.search(q) and not _EXPLICIT_SEARCH.search(q):
        return False
    return bool(_EXPLICIT_SEARCH.search(q) or _ALWAYS_LIVE.search(q) or (_CURRENT.search(q) and _FACT_TOPIC.search(q)))


class LiveUnavailable(Exception):
    pass


class LiveData:
    """One small, bounded TTL cache and a concurrency limit for both providers."""
    def __init__(self, requester=None, clock=time.monotonic):
        self._requester = requester or self._http
        self._clock = clock
        self._cache = OrderedDict()
        self._slots = asyncio.Semaphore(3)
        self._search_cooldowns = {}

    async def _http(self, method, url, *, params=None, headers=None, payload=None):
        # Do not log request errors (weather key is in the query string).
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=7,connect=3)) as session:
            async with session.request(method,url,params=params,headers=headers,json=payload,allow_redirects=False) as response:
                if response.status != 200:
                    raise LiveUnavailable('http_'+str(response.status))
                return await response.json()

    async def _cached(self,key,call,ttl=300,timeout=9):
        item=self._cache.get(key)
        if item and self._clock()-item[0]<ttl:
            self._cache.move_to_end(key)
            return item[1]
        if item:
            self._cache.pop(key,None)
        async def run():
            async with self._slots:
                # Recheck after waiting for a slot.
                value=self._cache.get(key)
                if value and self._clock()-value[0]<ttl:
                    return value[1]
                result=await call()
                self._cache[key]=(self._clock(),result)
                self._cache.move_to_end(key)
                while len(self._cache)>128:
                    self._cache.popitem(last=False)
                return result
        try:
            return await asyncio.wait_for(run(),timeout=timeout)
        except LiveUnavailable:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError):
            raise LiveUnavailable('provider_unavailable') from None

    async def weather(self, request):
        if not request.city:
            return WEATHER_ASK_CITY
        if request.day=='unsupported':
            return 'Безкоштовний прогноз доступний на сьогодні та два наступні дні. На довший період не буду вигадувати дані.'
        key=os.getenv('WEATHERAPI_KEY','').strip()
        if not key:
            raise LiveUnavailable('weather_not_configured')
        async def fetch():
            raw=await self._requester('GET',WEATHER_URL,params={'key':key,'q':request.city,'days':3,'lang':'uk','aqi':'no','alerts':'no'})
            if not isinstance(raw,dict) or not isinstance(raw.get('location'),dict) or not isinstance(raw.get('current'),dict):
                raise LiveUnavailable('weather_invalid_response')
            # Keep only useful display fields, not the hourly/astronomy data.
            forecast=raw.get('forecast') or {}
            if not isinstance(forecast,dict):
                raise LiveUnavailable('weather_invalid_response')
            day_items=forecast.get('forecastday') or []
            if not isinstance(day_items,list):
                raise LiveUnavailable('weather_invalid_response')
            return {'location':raw['location'],'current':raw['current'],'forecast':{'forecastday':[{'date':item.get('date'),'day':item.get('day')} for item in day_items[:3] if isinstance(item,dict)]}}
        raw=await self._cached(('weather',request.city.casefold()),fetch)
        try:
            return format_weather(raw,request.day)
        except (AttributeError, TypeError, ValueError, KeyError):
            raise LiveUnavailable('weather_invalid_response') from None

    async def search(self, question):
        # Prefer the recurring free Exa tier; Serper and Tavily are optional.
        providers=[(name,os.getenv(env,'').strip()) for name,env in (
            ('Exa','EXA_API_KEY'),('Serper','SERPER_API_KEY'),('Tavily','TAVILY_API_KEY'))]
        providers=[(name,key) for name,key in providers if key]
        if not providers:
            raise LiveUnavailable('search_not_configured')
        # Only the current search query is sent, never archived chat history.
        query=clean_text(question,500)

        async def fetch_provider(name,key):
            if name=='Exa':
                # Auto for time-sensitive requests, low-cost Lite for other searches.
                is_current=bool(_CURRENT.search(query) or _ALWAYS_LIVE.search(query) or re.search(r'\b(?:новин\w*|новост\w*|news)\b',query,re.I))
                raw=await self._requester('POST',EXA_URL,headers={'x-api-key':key},payload={
                    'query':query,'type':'auto' if is_current else 'lite','numResults':4,
                    'contents':{'highlights':True}})
            elif name=='Serper':
                raw=await self._requester('POST',SERPER_URL,headers={'X-API-KEY':key},payload={
                    'q':query,'num':4,'hl':'uk' if re.search(r'[а-яіїєґё]',query,re.I) else 'en'})
            else:
                raw=await self._requester('POST',SEARCH_URL,headers={'Authorization':'Bearer '+key},payload={
                    'query':query,'search_depth':'basic','max_results':4,'include_answer':False,
                    'include_raw_content':False,'include_images':False})
            if not isinstance(raw,dict):
                raise LiveUnavailable('search_invalid_response')
            items=raw.get('organic' if name=='Serper' else 'results')
            results=[]
            for result in items if isinstance(items,list) else []:
                if not isinstance(result,dict):
                    continue
                url=str(result.get('link' if name=='Serper' else 'url') or '')
                try:
                    p=urlsplit(url)
                    valid=p.scheme in ('http','https') and p.hostname and not p.username and not p.password
                except ValueError:
                    valid=False
                if name=='Exa':
                    highlights=result.get('highlights')
                    body=' '.join(s for s in highlights if isinstance(s,str)) if isinstance(highlights,list) else ''
                    if not body:
                        body=result.get('text') or ''
                else:
                    body=result.get('snippet' if name=='Serper' else 'content')
                snippet=clean_text(body,350)
                if valid and len(url)<300 and not re.search(r'\s',url) and snippet and all(r['url']!=url for r in results):
                    results.append({'title':clean_text(result.get('title'),100) or p.hostname,'url':url,'content':snippet,'provider':name})
                if len(results)>=4:
                    break
            if not results:
                raise LiveUnavailable('search_no_results')
            return results

        async def fetch():
            last_error='search_providers_cooldown'
            for name,key in providers:
                if self._search_cooldowns.get(name,0)>self._clock():
                    continue
                try:
                    return await fetch_provider(name,key)
                except LiveUnavailable as exc:
                    # No more requests to an exhausted/unauthorized provider for five minutes.
                    last_error=str(exc)
                    cooldown=300 if last_error in ('http_401','http_402','http_403','http_429') else 30
                except (aiohttp.ClientError,asyncio.TimeoutError,TypeError,ValueError):
                    last_error='provider_unavailable'
                    cooldown=30
                self._search_cooldowns[name]=self._clock()+cooldown
            raise LiveUnavailable(last_error)

        return await self._cached(('search',tuple(name for name,key in providers),query.casefold()),fetch,timeout=12)


def _number(value):
    if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value):
        return f'{value:g}'
    return 'н/д'


def format_weather(raw,day):
    loc=raw.get('location') or {}
    current=raw.get('current') or {}
    name=clean_text(loc.get('name'),90)
    country=clean_text(loc.get('country'),90)
    if not name or not country:
        raise LiveUnavailable('weather_location_missing')
    lines=['Погода: '+name+', '+country]
    forecast=((raw.get('forecast') or {}).get('forecastday') or [])
    if day=='today':
        if _number(current.get('temp_c'))=='н/д' or not current.get('last_updated'):
            raise LiveUnavailable('weather_current_missing')
        lines.extend([f"Зараз: {_number(current.get('temp_c'))} °C, {clean_text((current.get('condition') or {}).get('text'),100)}",
                      f"Відчувається: {_number(current.get('feelslike_c'))} °C",
                      f"Вітер: {_number(current.get('wind_kph'))} км/год · вологість: {_number(current.get('humidity'))}%",
                      f"Тиск: {_number(current.get('pressure_mb'))} гПа",
                      'Оновлено: '+clean_text(current.get('last_updated'),30)+' (місцевий час)'])
        selected=forecast[:1]
    elif day=='tomorrow':
        selected=forecast[1:2]
    elif day=='next':
        selected=forecast[2:3]
    else:
        selected=forecast[:3]
    if not selected and day!='today':
        raise LiveUnavailable('weather_forecast_missing')
    for item in selected:
        data=item.get('day') or {}
        if not item.get('date') or _number(data.get('mintemp_c'))=='н/д' or _number(data.get('maxtemp_c'))=='н/д':
            continue
        lines.append(f"{clean_text(item['date'],20)}: від {_number(data.get('mintemp_c'))} до {_number(data.get('maxtemp_c'))} °C · {clean_text((data.get('condition') or {}).get('text'),100)} · дощ {_number(data.get('daily_chance_of_rain'))}%")
    if len(lines)==1:
        raise LiveUnavailable('weather_forecast_missing')
    return '\n'.join(lines+['',WEATHER_SOURCE])


def search_context(results):
    return '\n'.join(f"[{i}] {r['title']}\n{r['content']}" for i,r in enumerate(results,1))


def search_sources(results):
    return 'Джерела:\n'+'\n'.join(f"[{i}] {r['url']}" for i,r in enumerate(results,1))


def search_fallback(results):
    return 'Ось результати пошуку (без узагальнення ШІ):\n'+search_context(results)+'\n\n'+search_sources(results)


live_data=LiveData()
