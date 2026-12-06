"""Owner-only pilot of daily morning greetings."""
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
from aiogram import F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

CHAT = -1003926014033
TZ = ZoneInfo('Europe/Kyiv')
DAYS = 'понеділок вівторок середа четвер п’ятниця субота неділя'.split()
MONTHS = 'січня лютого березня квітня травня червня липня серпня вересня жовтня листопада грудня'.split()

def install(dp, db, bot, owner):
    db.execute('CREATE TABLE IF NOT EXISTS morning_pilot (id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, last_day TEXT)')
    db.execute('INSERT OR IGNORE INTO morning_pilot VALUES (1,0,NULL)')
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

    async def prepare_media(now, text):
        media_dir.mkdir(parents=True, exist_ok=True)
        day = now.date().isoformat()
        photo = media_dir / (day+'.jpg')
        plain = html.unescape(re.sub(r'<[^>]+>', '', text))
        plain = re.sub(r'[^\w\s.,!?;:—–’\u0027-]', '', plain)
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
                            json={'text':plain,'model_id':'eleven_multilingual_v2',
                                  'voice_settings':{'stability':0.65,'similarity_boost':0.75,'style':0.0}}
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

    async def send(session, now):
        day = now.date().isoformat()
        saved = media_dir / (day+'-daily.html')
        audio = media_dir / (day+'-daily.mp3')
        result = (saved.read_text(encoding='utf-8'), None) if saved.exists() and audio.exists() else await content(session, now)
        if result is None:
            logging.warning('Morning greeting skipped: no sourced content')
            return False
        text, keyboard = result
        try:
            photo, voice = await prepare_media(now, text)
        except Exception:
            logging.exception('Morning media preparation failed')
            photo = voice = None
        if photo and photo.exists():
            try:
                await bot.send_photo(CHAT, BufferedInputFile(photo.read_bytes(), filename='morning.jpg'))
            except Exception:
                logging.exception('Morning photo delivery failed')
        if voice and voice.exists():
            try:
                if len(html.unescape(re.sub(r'<[^>]+>', '', text)).encode('utf-16-le')) // 2 <= 1024:
                    await bot.send_voice(CHAT, BufferedInputFile(voice.read_bytes(), filename='morning.mp3'), caption=text, parse_mode='HTML')
                    return True
                await bot.send_voice(CHAT, BufferedInputFile(voice.read_bytes(), filename='morning.mp3'))
            except Exception:
                logging.exception('Morning voice delivery failed')
        await bot.send_message(CHAT,text,parse_mode='HTML')
        return True

    @dp.message(Command('morning','morning_on','morning_off','morning_test'), F.from_user.id==owner, F.chat.id.in_({owner,CHAT}))
    async def command(message):
        cmd=message.text.split()[0].split('@')[0]
        if cmd=='/morning_test':
            import aiohttp
            async with lock:
                async with aiohttp.ClientSession() as session:
                    sent = await send(session,datetime.now(TZ))
            await message.answer('Тест надіслано в тестову групу.' if sent else 'Немає доступних даних із джерел. Привітання не надіслано.')
            return
        if cmd in ('/morning_on','/morning_off'):
            db.execute('UPDATE morning_pilot SET enabled=? WHERE id=1',(int(cmd=='/morning_on'),))
            db.commit()
        enabled=db.execute('SELECT enabled FROM morning_pilot WHERE id=1').fetchone()[0]
        await message.answer(('Ранкові привітання: увімкнено' if enabled else 'Ранкові привітання: вимкнено')+'\n07:00 за Києвом\n/morning_on — увімкнути\n/morning_off — вимкнути\n/morning_test — тест')

    async def monitor(session):
        while True:
            try:
                now=datetime.now(TZ)
                day=now.date().isoformat()
                async with lock:
                    enabled,last=db.execute('SELECT enabled,last_day FROM morning_pilot WHERE id=1').fetchone()
                    if enabled and now.hour==7 and last!=day:
                        if not await send(session,now):
                            await asyncio.sleep(30)
                            continue
                        db.execute('UPDATE morning_pilot SET last_day=? WHERE id=1',(day,))
                        db.commit()
            except Exception:
                logging.exception('Morning pilot failed')
            await asyncio.sleep(30)
    return monitor
