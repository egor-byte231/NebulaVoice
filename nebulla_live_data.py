"""Bounded, opt-in live data lookups. No network or AI calls for ordinary chat.

Only the current explicit query goes to the search provider, never chat history.
Weather is formatted directly from the provider's JSON, without an LLM.
"""
from collections import OrderedDict
from dataclasses import dataclass
import asyncio
import datetime
import logging
import math
import os
import re
import time
from urllib.parse import urlsplit

import aiohttp
from nebulla_conversation import conversational_intent

WEATHER_SOURCE = 'Джерело: WeatherAPI.com (https://www.weatherapi.com/)'
WEATHER_ASK_CITY = 'А в якому місті?'
_LEGACY_WEATHER_ASK = 'У якому місті перевірити погоду? Напиши назву міста.'
WEATHER_URL = 'https://api.weatherapi.com/v1/forecast.json'
WEATHER_CURRENT_URL = 'https://api.weatherapi.com/v1/current.json'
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
    'хмельницький': 'Khmelnytskyi, Ukraine', 'хмельницькому': 'Khmelnytskyi, Ukraine', 'хмельницького': 'Khmelnytskyi, Ukraine',
    'хмельницькім': 'Khmelnytskyi, Ukraine', 'хмельницкий': 'Khmelnytskyi, Ukraine', 'хмельницком': 'Khmelnytskyi, Ukraine',
    'хмельницкого': 'Khmelnytskyi, Ukraine', 'khmelnytskyi': 'Khmelnytskyi, Ukraine', 'khmelnitsky': 'Khmelnytskyi, Ukraine',
    'харків': 'Kharkiv, Ukraine', 'харкові': 'Kharkiv, Ukraine', 'харькове': 'Kharkiv, Ukraine', 'харьков': 'Kharkiv, Ukraine',
    'париж': 'Paris, France', 'парижі': 'Paris, France', 'париже': 'Paris, France',
    'лондон': 'London, United Kingdom', 'лондоні': 'London, United Kingdom', 'лондоне': 'London, United Kingdom',
    'берлін': 'Berlin, Germany', 'берліні': 'Berlin, Germany', 'берлине': 'Berlin, Germany', 'берлин': 'Berlin, Germany',
    'вроцлав': 'Wroclaw, Poland', 'вроцлаві': 'Wroclaw, Poland', 'вроцлаве': 'Wroclaw, Poland',
}
# Use city-centre coordinates for this ambiguous/inflected name instead of
# relying on the provider's spelling (GeoNames 706369, rounded to 4 decimals).
_CITY_COORDS = {'khmelnytskyi, ukraine': '49.4184,26.9794'}
_UK_LATIN = str.maketrans({'а':'a','б':'b','в':'v','г':'h','ґ':'g','д':'d','е':'e','є':'ie',
    'ж':'zh','з':'z','и':'y','і':'i','ї':'i','й':'i','к':'k','л':'l','м':'m','н':'n','о':'o',
    'п':'p','р':'r','с':'s','т':'t','у':'u','ф':'f','х':'kh','ц':'ts','ч':'ch','ш':'sh',
    'щ':'shch','ь':'','ю':'iu','я':'ia','’':'',"'":''})


def canonical_weather_city(city):
    name = city.casefold()
    if name in _CITY_NAMES:
        return _CITY_NAMES[name]
    # Preserve an explicitly different country, but normalize Ukrainian city
    # forms followed by the country in either language.
    short = re.sub(r'(?:,\s*|\s+)(?:україна|украина|ukraine)$', '', name).strip()
    known = _CITY_NAMES.get(short)
    return known if known and known.endswith(', Ukraine') else city


def weather_queries(city):
    canonical = canonical_weather_city(city)
    coords = _CITY_COORDS.get(canonical.casefold())
    if coords:
        return [coords, canonical]
    name = canonical.casefold()
    # Ukrainian adjectival city names are often sent in the locative case.
    nominal = re.sub(r'(ськ|цьк|зьк)(?:ому|ім|ого)(?=,|$)', r'\1ий', name)
    candidates = [canonical]
    if nominal != name:
        candidates.append(nominal)
    if re.search(r'[а-яіїєґ]', nominal):
        candidates.append(nominal.translate(_UK_LATIN))
    return list(dict.fromkeys(candidates))[:3]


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


def weather_request(question, previous_answer='', previous_city=''):
    q = clean_text(question, 500).strip(' ?!.,…')
    # Only use a previous *bot* reply provided by the caller. Never guess based
    # on the VPS IP or send the user's location implicitly.
    prior = re.search(r'^Погода: ([^\n]+)$', previous_answer or '', re.M)
    prior_city = previous_city or (prior.group(1).strip() if prior and WEATHER_SOURCE in previous_answer else '')
    explicit = bool(_WEATHER.search(q)) and not _NON_WEATHER.search(q)
    city_reply = previous_answer.strip() in (WEATHER_ASK_CITY,_LEGACY_WEATHER_ASK) and bool(re.fullmatch(r"[\w’' .,-]{1,80}",q)) and not re.search(r'\d',q) and not _WEATHER.search(q) and conversational_intent(q) is None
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
    city = canonical_weather_city(city) if city else prior_city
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
    def __init__(self, requester=None, clock=time.monotonic, on_event=None):
        self._requester = requester or self._http
        self._clock = clock
        self._cache = OrderedDict()
        self._slots = asyncio.Semaphore(3)
        self._search_cooldowns = {}
        self.on_event = on_event

    async def _http(self, method, url, *, params=None, headers=None, payload=None):
        # Do not log request errors (weather key is in the query string).
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=7,connect=3)) as session:
            async with session.request(method,url,params=params,headers=headers,json=payload,allow_redirects=False) as response:
                if response.status != 200:
                    if url in (WEATHER_URL,WEATHER_CURRENT_URL):
                        try:
                            code=(await response.json()).get('error',{}).get('code')
                            if code==1006:
                                raise LiveUnavailable('weather_location_not_found')
                            if isinstance(code,int):
                                raise LiveUnavailable('weather_api_'+str(code))
                        except LiveUnavailable:
                            raise
                        except (ValueError,TypeError,AttributeError,aiohttp.ClientError):
                            pass
                    raise LiveUnavailable('http_'+str(response.status))
                return await response.json()

    async def _tracked(self, provider, call):
        start=self._clock()
        status='cancelled'
        try:
            result=await call()
            status='ok'
            return result
        except LiveUnavailable as exc:
            status=str(exc)
            raise
        except Exception:
            status='provider_unavailable'
            raise
        finally:
            if self.on_event:
                try:
                    self.on_event(provider,status,max(0,int((self._clock()-start)*1000)))
                except Exception:
                    logging.exception("Live API metrics write failed")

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
            return 'Маю прогноз лише на три дні: сьогодні, завтра й післязавтра.'
        key=os.getenv('WEATHERAPI_KEY','').strip()
        if not key:
            raise LiveUnavailable('weather_not_configured')

        async def fetch(url, query):
            params={'key':key,'q':query,'lang':'uk','aqi':'no'}
            if url==WEATHER_URL:
                params.update(days=3,alerts='no')
            raw=await self._requester('GET',url,params=params)
            if not isinstance(raw,dict) or not isinstance(raw.get('location'),dict) or not isinstance(raw.get('current'),dict):
                raise LiveUnavailable('weather_invalid_response')
            forecast=raw.get('forecast') or {}
            if not isinstance(forecast,dict):
                raise LiveUnavailable('weather_invalid_response')
            day_items=forecast.get('forecastday') or []
            if not isinstance(day_items,list):
                raise LiveUnavailable('weather_invalid_response')
            result={'location':dict(raw['location']),'current':raw['current'],'forecast':{'forecastday':[{'date':item.get('date'),'day':item.get('day')} for item in day_items[:3] if isinstance(item,dict)]}}
            if query==_CITY_COORDS.get(canonical_weather_city(request.city).casefold()):
                # Coordinates resolve the city directly, even if the vendor uses
                # a nearby district or a different romanization as its label.
                result['location'].update(name='Khmelnytskyi',country='Ukraine')
            return result

        async def lookup(url):
            queries=weather_queries(request.city)
            for i,query in enumerate(queries):
                try:
                    return await self._tracked('WeatherAPI.com',lambda:fetch(url,query))
                except LiveUnavailable as exc:
                    # Only retry name variants when the server rejects the location.
                    if str(exc) not in ('http_400','weather_location_not_found') or i+1==len(queries):
                        raise

        try:
            raw=await self._cached(('weather',request.city.casefold()),lambda:lookup(WEATHER_URL),timeout=14)
            return format_weather(raw,request.day)
        except (AttributeError, TypeError, ValueError, KeyError):
            failure=LiveUnavailable('weather_invalid_response')
        except LiveUnavailable as exc:
            failure=exc
        # Current conditions are a separate endpoint. A forecast failure must
        # not prevent a current weather answer if that endpoint still works.
        if request.day=='today' and str(failure) not in ('http_401','http_429','http_400','weather_location_not_found','weather_api_1002','weather_api_2006','weather_api_2007','weather_api_2008'):
            raw=await self._cached(('weather-current',request.city.casefold()),lambda:lookup(WEATHER_CURRENT_URL),timeout=9)
            try:
                return format_weather(raw,'today')
            except (AttributeError, TypeError, ValueError, KeyError):
                raise LiveUnavailable('weather_invalid_response') from None
        raise failure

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
                    return await self._tracked(name,lambda:fetch_provider(name,key))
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


def _temp(value):
    return ('+' if value>0 else '')+_number(value).replace('.',',')

def format_weather(raw,day):
    loc=raw.get('location') or {}
    current=raw.get('current') or {}
    name=clean_text(loc.get('name'),90)
    country=clean_text(loc.get('country'),90)
    if not name or not country:
        raise LiveUnavailable('weather_location_missing')
    names={'krakow':'Кракові','kraków':'Кракові','warsaw':'Варшаві','kyiv':'Києві','kiev':'Києві',
           'khmelnytskyi':'Хмельницькому',"khmel'nyts'kyy":'Хмельницькому','khmelnitsky':'Хмельницькому','lviv':'Львові','odesa':'Одесі','odessa':'Одесі','dnipro':'Дніпрі','kharkiv':'Харкові',
           'paris':'Парижі','london':'Лондоні','berlin':'Берліні','wroclaw':'Вроцлаві','wrocław':'Вроцлаві'}
    where='У '+names.get(name.casefold(),'місті '+name+' ('+country+')')
    lines=[]
    forecast=((raw.get('forecast') or {}).get('forecastday') or [])
    if day=='today':
        if _number(current.get('temp_c'))=='н/д' or not current.get('last_updated'):
            raise LiveUnavailable('weather_current_missing')
        condition=clean_text((current.get('condition') or {}).get('text'),100).lower()
        msg=f"{where} зараз {_temp(current['temp_c'])} °C"+(" і "+condition if condition else "")+"."
        details=[]
        if _number(current.get('feelslike_c'))!='н/д':
            details.append(f"відчувається як {_temp(current['feelslike_c'])} °C")
        for field,label,unit in [('wind_kph','вітер',' км/год'),('humidity','вологість','%'),('pressure_mb','тиск',' гПа')]:
            if _number(current.get(field))!='н/д':
                details.append(label+' — '+_number(current[field]).replace('.',',')+unit)
        if details:
            msg+=' '+details[0].capitalize()+(', '+', '.join(details[1:]) if len(details)>1 else '')+'.'
        lines.append(msg)
        selected=list(enumerate(forecast[:1]))
    elif day=='tomorrow':
        selected=list(enumerate(forecast[1:2],1))
    elif day=='next':
        selected=list(enumerate(forecast[2:3],2))
    else:
        selected=list(enumerate(forecast[:3]))
    for index,item in selected:
        data=item.get('day') or {}
        if _number(data.get('mintemp_c'))=='н/д' or _number(data.get('maxtemp_c'))=='н/д':
            continue
        label=('Сьогодні','Завтра','Післязавтра')[index]
        if not lines:
            label=where+' '+label.lower()
        msg=f"{label} буде від {_temp(data['mintemp_c'])} до {_temp(data['maxtemp_c'])} °C"
        condition=clean_text((data.get('condition') or {}).get('text'),100).lower()
        if condition and day!='today':
            msg+=', '+condition
        if _number(data.get('daily_chance_of_rain'))!='н/д':
            msg+=', ймовірність дощу — '+_number(data['daily_chance_of_rain'])+'%'
        lines.append(msg+'.')
    if not lines:
        raise LiveUnavailable('weather_forecast_missing')
    return ' '.join(lines)


def search_context(results):
    return '\n'.join(f"[{i}] {r['title']}\n{r['content']}" for i,r in enumerate(results,1))


def search_sources(results):
    return 'Джерела:\n'+'\n'.join(f"[{i}] {r['url']}" for i,r in enumerate(results,1))


def wants_links(question):
    return bool(re.search(r"(?i)\b(?:посилання|ссилк\w*|силк\w*|ссылк\w*|links?|url)\b",question))

def clean_search_reply(answer, results, question=""):
    # Sources remain available for internal diagnostics, not routine chat.
    answer=re.split(r"(?im)^\s*(?:[#*]+\s*)?(?:джерел[оа]|джерела|источник[и]?|sources?|references)(?:\s*[*#]+)?\s*(?::|$)",answer,maxsplit=1)[0]
    answer=re.sub(r"\[(?:\d+[,;–-]?\s*)+\]","",answer)
    answer=re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)",r"\1",answer)
    answer=re.sub(r"https?://[^\s]+","",answer).strip()
    answer=re.sub(r"[ \t]+([.,!?;:])",r"\1",answer)
    if wants_links(question):
        return (answer+"\n\n" if answer else "")+"\n".join(r["title"]+" — "+r["url"] for r in results[:3])
    return answer

def search_fallback(results,question=""):
    if wants_links(question):
        return clean_search_reply("",results,question)
    return "Інформацію знайшла, але зараз не виходить нормально її узагальнити."

LIVE_PROVIDERS = {"WeatherAPI.com":("WEATHERAPI_KEY","Прогноз погоди"),"Exa":("EXA_API_KEY","Вебпошук"),"Serper":("SERPER_API_KEY","Вебпошук"),"Tavily":("TAVILY_API_KEY","Вебпошук")}

def live_schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS weather_dialogue (chat INTEGER, message_id INTEGER, city TEXT NOT NULL, PRIMARY KEY(chat,message_id))")
    db.execute("CREATE TABLE IF NOT EXISTS live_api_daily (day TEXT, provider TEXT, attempts INTEGER, ok INTEGER, errors INTEGER, ms INTEGER, last_status TEXT, PRIMARY KEY(day,provider))")

def weather_city(db,chat,message_id):
    row=db.execute("SELECT city FROM weather_dialogue WHERE chat=? AND message_id=?",(chat,message_id)).fetchone()
    return row[0] if row else ""

def recent_weather_city(db,chat,message_id):
    row=db.execute("SELECT w.city FROM text_dialogue_turns t LEFT JOIN weather_dialogue w ON w.chat=t.chat AND w.message_id=t.message_id WHERE t.chat=? AND t.message_id<? AND t.message_id>=? ORDER BY t.message_id DESC LIMIT 1",(chat,message_id,max(0,message_id-60))).fetchone()
    return (row[0] or "") if row else ""

def record_live_attempt(db,provider,status,ms,day=None):
    if provider not in LIVE_PROVIDERS:
        return
    day=day or datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    ok=int(status=="ok")
    # Never store URL, credentials, query, or provider response.
    status=status if re.fullmatch(r"(?:ok|cancelled|http_\d{3}|(?:weather|search)_\w+|provider_unavailable)",status) else "provider_error"
    with db:
        db.execute("INSERT INTO live_api_daily VALUES (?,?,?,?,?,?,?) ON CONFLICT(day,provider) DO UPDATE SET attempts=attempts+1,ok=ok+excluded.ok,errors=errors+excluded.errors,ms=ms+excluded.ms,last_status=excluded.last_status",(day,provider,1,ok,1-ok,ms if ok else 0,status))

def live_api_rows(db,day,env=None):
    env=os.environ if env is None else env
    rows=[]
    for provider,(key,kind) in LIVE_PROVIDERS.items():
        attempts,ok,errors,ms,last=db.execute("SELECT attempts,ok,errors,ms,last_status FROM live_api_daily WHERE day=? AND provider=?",(day,provider)).fetchone() or (0,0,0,0,None)
        month,total=db.execute("SELECT COALESCE(SUM(CASE WHEN substr(day,1,7)=? THEN attempts ELSE 0 END),0),COALESCE(SUM(attempts),0) FROM live_api_daily WHERE provider=?",(day[:7],provider)).fetchone()
        rows.append(dict(name=provider,provider=provider,priority=None,model=kind,kind="external",state="configured" if env.get(key,"").strip() else "disabled",cooldown=0,tokens=0,attempts=attempts,ok=ok,errors=errors,rate=round(100*ok/attempts,1) if attempts else None,latency=round(ms/ok) if ok else None,quota="Квота акаунта; облік лише запитів Nebulla",shared=None,slots=None,last=last,monthly_attempts=month,total_attempts=total))
    return rows

live_data=LiveData()
