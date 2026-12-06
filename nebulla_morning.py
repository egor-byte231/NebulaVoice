"""Daily morning greetings for active groups."""
import asyncio
import html
import logging
import re
import json
import time
import io
import hashlib
import random
from pathlib import Path
from aiogram.types import BufferedInputFile
from email.utils import parsedate_to_datetime
from datetime import datetime
from zoneinfo import ZoneInfo
from aiogram.exceptions import TelegramRetryAfter, TelegramForbiddenError, TelegramBadRequest
from aiogram import F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

TZ = ZoneInfo('Europe/Kyiv')
DAYS = 'понеділок вівторок середа четвер п’ятниця субота неділя'.split()
MONTHS = 'січня лютого березня квітня травня червня липня серпня вересня жовтня листопада грудня'.split()

def install(dp, db, bot, owner):
    db.execute('CREATE TABLE IF NOT EXISTS morning_delivery (day TEXT, chat INTEGER, PRIMARY KEY(day,chat))')
    db.execute('CREATE TABLE IF NOT EXISTS morning_disabled (chat INTEGER PRIMARY KEY)')
    db.commit()
    lock = asyncio.Lock()
    db.execute('CREATE TABLE IF NOT EXISTS morning_source_cache (key TEXT PRIMARY KEY, payload TEXT NOT NULL, expires REAL NOT NULL)')
    db.commit()

    async def get_json(session, key, url, ttl, **kwargs):
        row = db.execute('SELECT payload,expires FROM morning_source_cache WHERE key=?',(key,)).fetchone()
        if row and row[1] > time.time():
            return json.loads(row[0])
        async with session.get(url, timeout=12, **kwargs) as response:
            if response.status == 429:
                retry = response.headers.get('Retry-After','3600')
                try:
                    delay = float(retry)
                except ValueError:
                    try: delay = parsedate_to_datetime(retry).timestamp()-time.time()
                    except Exception: delay = 3600
                db.execute('INSERT OR REPLACE INTO morning_source_cache VALUES (?,?,?)',(key,'null',time.time()+max(3600,delay)))
                db.commit()
                logging.warning('Morning source rate limited: %s',key)
                return None
            response.raise_for_status()
            data = await response.json()
        db.execute('INSERT OR REPLACE INTO morning_source_cache VALUES (?,?,?)',(key,json.dumps(data,ensure_ascii=False),time.time()+ttl))
        db.commit()
        return data

    async def content(session, now):
        day = now.date().isoformat()
        lines = ['☀️ <b>Доброго ранку, чате!</b>', '', f'📅 Сьогодні {DAYS[now.weekday()]}, {now.day} {MONTHS[now.month-1]}.']
        buttons = []
        try:
            url = f'https://date.nager.at/api/v3/PublicHolidays/{now.year}/UA'
            holidays = await get_json(session, f'ua-{now.year}', url, 86400*7) or []
            names = list(dict.fromkeys(x['localName'] for x in holidays if x.get('date') == day and x.get('localName')))
            if names:
                lines += ['', '🇺🇦 <b>В Україні</b>'] + ['• '+html.escape(x) for x in names[:5]]
                buttons.append([InlineKeyboardButton(text='Календар свят', url='https://date.nager.at/')])
        except Exception:
            logging.warning('Morning holiday source unavailable', exc_info=True)
        # Curated fixed-date observances with official references.
        fixed = {
            '12-06': [('🇺🇦 <b>В Україні</b>', 'День Збройних Сил України', 'https://zakon.rada.gov.ua/laws/show/3528-12#Text'), ('🌍 <b>У світі</b>', 'День незалежності Фінляндії (1917 року проголошено незалежність)', 'https://finland.fi/'), ('🌍 <b>У світі</b>', 'Національний день пам’яті та протидії насильству щодо жінок у Канаді', 'https://www.canada.ca/en/women-gender-equality/commemorations-celebrations/16-days/national-day-remembrance.html'), ('⛪ <b>Церковний календар</b>', 'День святого Миколая (новоюліанський календар)', 'https://www.pomisna.info/')],
            '12-05': [('🌍 <b>У світі</b>', 'Міжнародний день волонтерів', 'https://www.un.org/en/observances/volunteer-day')],
            '12-10': [('🌍 <b>У світі</b>', 'День прав людини', 'https://www.un.org/en/observances/human-rights-day')],
        }
        grouped = {}
        for heading, name, source in fixed.get(day[5:], []):
            grouped.setdefault(heading, []).append(name)
            buttons.append([InlineKeyboardButton(text=name[:64], url=source)])
        for heading, names in grouped.items():
            lines += ['', heading] + ['• '+html.escape(name) for name in names]
        history_added = False
        try:
            title = f'{now.day}_{MONTHS[now.month-1]}'
            url = 'https://uk.wikipedia.org/w/api.php'
            data = await get_json(session, 'wiki-'+day, url, 86400, params={'action':'parse','page':title,'prop':'text','format':'json'}, headers={'User-Agent':'NebullaBot/1.1 (https://t.me/Nebulavcbot)'})
            if not data:
                raise RuntimeError('History source cooling down')
            raw = data['parse']['text']['*']
            from html.parser import HTMLParser
            class Items(HTMLParser):
                def __init__(self):
                    super().__init__(); self.depth=0; self.buf=[]; self.items=[]
                def handle_starttag(self, tag, attrs):
                    if tag=='li':
                        self.depth+=1
                        if self.depth==1: self.buf=[]
                def handle_endtag(self, tag):
                    if tag=='li' and self.depth:
                        self.depth-=1
                        if not self.depth: self.items.append(' '.join(''.join(self.buf).split()))
                def handle_data(self, data):
                    if self.depth: self.buf.append(data)
            # Limit extraction to the historical events section, not births or deaths.
            headings = list(re.finditer(r'<h[2-6]\b[^>]*>.*?</h[2-6]>', raw, re.S|re.I))
            for i, heading in enumerate(headings):
                label = html.unescape(re.sub(r'<[^>]+>', '', heading.group())).strip()
                if label.startswith('Події'):
                    raw = raw[heading.end():headings[i+1].start() if i+1<len(headings) else len(raw)]
                    break
            else:
                raw = ''
            parser=Items(); parser.feed(raw)
            facts=[x for x in parser.items if re.match(r'^\d{3,4}\s*[—–-]',x) and len(x)<350]
            if facts:
                lines += ['', '💡 <b>Цей день в історії</b>', '\n'.join('• '+html.escape(fact) for fact in list(dict.fromkeys(facts))[:5])]
                buttons.append([InlineKeyboardButton(text='Історичне джерело',url='https://uk.wikipedia.org/wiki/'+title)])
                history_added = True
        except Exception:
            logging.warning('Morning history source unavailable', exc_info=True)
        if not history_added:
            fallback = {'12-06': ('1917 року Фінляндія проголосила незалежність.', 'https://finland.fi/')}
            if day[5:] in fallback:
                fact, source = fallback[day[5:]]
                lines += ['', '💡 <b>Цей день в історії</b>', html.escape(fact)]
                buttons.append([InlineKeyboardButton(text='Історичне джерело',url=source)])
        if not buttons:
            return None
        # Keep the greeting and date visible, with all informational sections in one expandable quote.
        lines = lines[:3] + ['', '<blockquote expandable>'+ '\n'.join(lines[3:]).strip() + '</blockquote>', '', '<i>Гарного дня, тепла та спокою! 💜</i>']
        result = ('\n'.join(lines), InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None)
        return result

    media_dir = Path.home() / '.cache' / 'nebulla-morning'

    def render_card(now):
        from PIL import Image, ImageDraw, ImageFont
        rng = random.Random(now.date().isoformat())
        w, h = 1000, 560
        winter = now.month in (12, 1, 2)
        top, bottom = ((24, 34, 73), (239, 157, 125)) if winter else ((32, 54, 91), (250, 188, 104))
        im = Image.new('RGB', (w, h))
        d = ImageDraw.Draw(im)
        for y in range(h):
            t = y / h
            d.line((0,y,w,y), fill=tuple(int(a+(b-a)*t) for a,b in zip(top,bottom)))
        d.ellipse((690,75,850,235), fill=(255,220,160))
        for base, color in [(390,(88,99,132)),(460,(49,66,95)),(530,(24,39,65))]:
            points = [(0,h),(0,base)] + [(x,base-rng.randint(10,110)) for x in range(0,w+100,100)] + [(w,h)]
            d.polygon(points, fill=color)
        if winter:
            for _ in range(100):
                x,y = rng.randrange(w),rng.randrange(h)
                d.ellipse((x,y,x+2,y+2),fill=(230,235,245))
        overlay = Image.new('RGBA', im.size)
        od = ImageDraw.Draw(overlay)
        od.rounded_rectangle((45,280,955,525),radius=30,fill=(10,18,40,180))
        im = Image.alpha_composite(im.convert('RGBA'),overlay).convert('RGB')
        d = ImageDraw.Draw(im)
        font = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
        bold = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
        d.text((80,305),DAYS[now.weekday()].capitalize(),font=ImageFont.truetype(bold,72),fill='white')
        d.text((84,400),f'{now.day} {MONTHS[now.month-1]}',font=ImageFont.truetype(font,42),fill='white')
        d.text((84,475),'NEBULLA',font=ImageFont.truetype(bold,20),fill=(195,183,255))
        out = io.BytesIO()
        im.save(out,format='JPEG',quality=90)
        return out.getvalue()

    def speech_dates(text):
        units = ['', 'один', 'два', 'три', 'чотири', 'п’ять', 'шість', 'сім', 'вісім', 'дев’ять']
        teens = ['десять','одинадцять','дванадцять','тринадцять','чотирнадцять','п’ятнадцять','шістнадцять','сімнадцять','вісімнадцять','дев’ятнадцять']
        tens = ['', '', 'двадцять','тридцять','сорок','п’ятдесят','шістдесят','сімдесят','вісімдесят','дев’яносто']
        hundreds = ['', 'сто','двісті','триста','чотириста','п’ятсот','шістсот','сімсот','вісімсот','дев’ятсот']
        ords = ['', 'перш','друг','трет','четверт','п’ят','шост','сьом','восьм','дев’ят','десят','одинадцят','дванадцят','тринадцят','чотирнадцят','п’ятнадцят','шістнадцят','сімнадцят','вісімнадцят','дев’ятнадцят']
        def ordinal(n, case):
            parts=[]
            k,n=divmod(n,1000)
            if k:
                if not n:
                    stem={1:'тисячн',2:'двохтисячн',3:'трьохтисячн'}.get(k)
                    if stem: return stem+case
                parts.append({1:'тисяча',2:'дві тисячі',3:'три тисячі'}.get(k,str(k)+' тисяч'))
            h,n=divmod(n,100)
            if h:
                if not n:
                    parts.append(['','сот','двохсот','трьохсот','чотирьохсот','п’ятисот','шестисот','семисот','восьмисот','дев’ятисот'][h]+case)
                    return ' '.join(parts)
                parts.append(hundreds[h])
            if n>=20:
                t,n=divmod(n,10)
                if not n:
                    parts.append(['','','двадцят','тридцят','сороков','п’ятдесят','шістдесят','сімдесят','вісімдесят','дев’яност'][t]+case)
                    return ' '.join(parts)
                parts.append(tens[t])
            if n:
                parts.append(ords[n]+({'ого':'ього','ому':'ьому','ий':'ій','е':'є'}.get(case,case) if n==3 else case))
            return ' '.join(parts)
        text=re.sub(r'(?m)^\s*[•]?\s*(\d{3,4})\s*[—–-]\s*',lambda m:'У '+ordinal(int(m[1]),'ому')+' році — ',text)
        text=re.sub(r'\b(\d{3,4})\s+(року|році|рік)\b',lambda m:ordinal(int(m[1]),{'року':'ого','році':'ому','рік':'ий'}[m[2]])+' '+m[2],text)
        text=re.sub(r'\b([1-9]|[12]\d|3[01])\s+('+'|'.join(MONTHS)+r')\b',lambda m:ordinal(int(m[1]),'е')+' '+m[2],text)
        return text

    async def prepare_media(now, text):
        media_dir.mkdir(parents=True, exist_ok=True)
        day = now.date().isoformat()
        photo = media_dir / (day+'.jpg')
        plain = html.unescape(re.sub(r'<[^>]+>', '', text))
        plain = re.sub(r'[^\w\s.,!?;:—–’\u0027-]', '', plain)
        plain = plain.replace('Доброго ранку, чате!', 'Добрий ранок, друзі!', 1)
        plain = speech_dates(plain)
        voice = media_dir / (day+'-daily.mp3')
        marker = media_dir / (day+'-eleven-attempt')
        script = media_dir / (day+'-daily.html')
        if not photo.exists():
            try:
                photo.write_bytes(await asyncio.to_thread(render_card, now))
            except Exception:
                logging.exception('Morning image generation failed')
        if not voice.exists():
            import os
            import aiohttp
            key = os.getenv('ELEVENLABS_API_KEY', '').strip()
            voice_id = os.getenv('ELEVENLABS_VOICE_ID', 'JBFqnCBsd6RMkjVDRZzb').strip()
            tmp = voice.with_suffix('.tmp')
            if key and voice_id and not marker.exists():
                try:
                    # Reserve the single paid attempt before sending, even on timeout or restart.
                    with marker.open('x') as f:
                        f.write('attempted')
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as client:
                        async with client.post(
                            'https://api.elevenlabs.io/v1/text-to-speech/'+voice_id,
                            params={'output_format':'mp3_44100_128'},
                            headers={'xi-api-key':key,'Accept':'audio/mpeg'},
                            json={'text':plain,'model_id':'eleven_v3',
                                  'voice_settings':{'stability':0.5}}
                        ) as response:
                            response.raise_for_status()
                            audio = await response.read()
                            if not audio or not response.headers.get('Content-Type','').startswith('audio/'):
                                raise ValueError('Invalid ElevenLabs audio')
                    tmp.write_bytes(audio)
                    script.write_text(text, encoding='utf-8')
                    tmp.replace(voice)
                    logging.info('Morning voice generated by ElevenLabs')
                except Exception as exc:
                    logging.warning('Morning ElevenLabs failed: %s status=%s',type(exc).__name__,getattr(exc,'status',None))
                finally:
                    tmp.unlink(missing_ok=True)
            if not voice.exists():
                try:
                    import edge_tts
                    await asyncio.wait_for(edge_tts.Communicate(plain, 'uk-UA-OstapNeural', rate='+5%', pitch='-8Hz').save(str(tmp)), timeout=45)
                    if tmp.stat().st_size == 0:
                        raise ValueError('Empty TTS audio')
                    script.write_text(text, encoding='utf-8')
                    tmp.replace(voice)
                    logging.info('Morning voice generated by Edge TTS fallback')
                except Exception:
                    logging.exception('Morning fallback voice generation failed')
                finally:
                    tmp.unlink(missing_ok=True)
        for p in media_dir.iterdir():
            if p.is_file() and time.time()-p.stat().st_mtime > 7*86400:
                p.unlink(missing_ok=True)
        return photo, voice

    async def prepare(session, now):
        day = now.date().isoformat()
        saved = media_dir / (day+'-daily.html')
        audio = media_dir / (day+'-daily.mp3')
        result = (saved.read_text(encoding='utf-8'), None) if saved.exists() and audio.exists() else await content(session, now)
        if result is None:
            logging.warning('Morning greeting skipped: no sourced content')
            return None
        text, keyboard = result
        try:
            photo, voice = await prepare_media(now, text)
        except Exception:
            logging.exception('Morning media preparation failed')
            photo = voice = None
        return text, photo, voice

    async def deliver(chat, text, photo, voice):
        if photo and photo.exists():
            await bot.send_photo(chat, BufferedInputFile(photo.read_bytes(), filename='morning.jpg'))
        if voice and voice.exists():
            if len(html.unescape(re.sub(r'<[^>]+>', '', text)).encode('utf-16-le')) // 2 <= 1024:
                await bot.send_voice(chat, BufferedInputFile(voice.read_bytes(), filename='morning.mp3'), caption=text, parse_mode='HTML')
                return
            await bot.send_voice(chat, BufferedInputFile(voice.read_bytes(), filename='morning.mp3'))
        await bot.send_message(chat,text,parse_mode='HTML')

    @dp.message(Command('morning_test'), F.from_user.id==owner, F.chat.id.in_({owner,-1003926014033}))
    async def test_command(message):
        import aiohttp
        try:
            async with lock:
                async with aiohttp.ClientSession() as session:
                    payload=await prepare(session,datetime.now(TZ))
                if not payload:
                    await message.answer('Немає доступних даних із джерел.')
                    return
                await deliver(-1003926014033,*payload)
            await message.answer('Тест надіслано в тестову групу.')
        except Exception:
            logging.exception('Morning test failed')
            await message.answer('Не вдалося надіслати тест. Перевірте логи.')

    @dp.message(Command('morning','morning_on','morning_off'), F.chat.type.in_({'group','supergroup'}))
    async def command(message):
        cmd=message.text.split()[0].split('@')[0]
        if cmd != '/morning':
            member = await bot.get_chat_member(message.chat.id,message.from_user.id)
            if member.status not in ('creator','administrator'):
                await message.answer('Це налаштування доступне адміністраторам групи.')
                return
            if cmd == '/morning_off':
                db.execute('INSERT OR IGNORE INTO morning_disabled VALUES (?)',(message.chat.id,))
            else:
                db.execute('DELETE FROM morning_disabled WHERE chat=?',(message.chat.id,))
            db.commit()
        disabled=db.execute('SELECT 1 FROM morning_disabled WHERE chat=?',(message.chat.id,)).fetchone()
        await message.answer(('Ранкові привітання: вимкнено' if disabled else 'Ранкові привітання: увімкнено')+'\n08:00 за Києвом\n/morning_on — увімкнути\n/morning_off — вимкнути')

    async def monitor(session):
        while True:
            try:
                now=datetime.now(TZ)
                day=now.date().isoformat()
                if now.hour==8:
                    async with lock:
                        candidates={r[0] for r in db.execute('SELECT chat FROM publication_membership WHERE present=1 AND chat<0')}
                        for table in ('text_groups','text_group_usage','group_overview_daily','broadcast_chats'):
                            candidates.update(r[0] for r in db.execute(f'SELECT DISTINCT chat FROM {table} WHERE chat<0'))
                        candidates.difference_update(r[0] for r in db.execute('SELECT chat FROM publication_membership WHERE present=0'))
                        candidates.difference_update(r[0] for r in db.execute('SELECT chat FROM morning_disabled'))
                        candidates.difference_update(r[0] for r in db.execute('SELECT chat FROM morning_delivery WHERE day=?',(day,)))
                        if candidates:
                            payload=await prepare(session,now)
                            if payload:
                                for chat in sorted(candidates):
                                    try:
                                        info=await bot.get_chat(chat)
                                        if info.type not in ('group','supergroup'):
                                            continue
                                        member=await bot.get_chat_member(chat,bot.id)
                                        if member.status in ('left','kicked'):
                                            continue
                                        if db.execute('SELECT 1 FROM morning_disabled WHERE chat=?',(chat,)).fetchone():
                                            continue
                                        # Reserve before delivery to prevent duplicate partial greetings on restart.
                                        db.execute('INSERT OR IGNORE INTO morning_delivery VALUES (?,?)',(day,chat))
                                        db.commit()
                                        await deliver(chat,*payload)
                                        logging.info('Morning greeting delivered to %s',chat)
                                    except TelegramRetryAfter as exc:
                                        await asyncio.sleep(max(1,exc.retry_after))
                                        logging.warning('Morning delivery rate limited for %s',chat)
                                    except (TelegramForbiddenError,TelegramBadRequest):
                                        logging.warning('Morning delivery unavailable for %s',chat)
                                    except Exception:
                                        logging.exception('Morning delivery failed for %s',chat)
                                    await asyncio.sleep(0.25)
            except Exception:
                logging.exception('Morning monitor failed')
            await asyncio.sleep(30)
    return monitor
