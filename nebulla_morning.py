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
    db.execute('CREATE TABLE IF NOT EXISTS morning_tts_usage (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, kind TEXT, model TEXT, chars INTEGER, credits INTEGER, status TEXT)')
    db.commit()
    def usage(kind, model, chars=0, credits=0, status='cache'):
        with db:
            return db.execute('INSERT INTO morning_tts_usage(day,kind,model,chars,credits,status) VALUES (?,?,?,?,?,?)',(datetime.now(TZ).date().isoformat(),kind,model,chars,credits,status)).lastrowid
    def usage_finish(row, status, credits=0):
        with db:
            db.execute('UPDATE morning_tts_usage SET status=?,credits=? WHERE id=?',(status,credits,row))
    lock = asyncio.Lock()
    db.execute('CREATE TABLE IF NOT EXISTS morning_progress (day TEXT, chat INTEGER, step TEXT, PRIMARY KEY(day,chat,step))')
    db.execute('CREATE TABLE IF NOT EXISTS morning_files (day TEXT, kind TEXT, file_id TEXT, PRIMARY KEY(day,kind))')
    db.execute('CREATE TABLE IF NOT EXISTS morning_attempts (day TEXT, chat INTEGER, count INTEGER, PRIMARY KEY(day,chat))')
    db.execute('CREATE TABLE IF NOT EXISTS morning_reports (day TEXT PRIMARY KEY, started REAL)')
    db.commit()
    upload_lock = asyncio.Lock()
    rate_lock = asyncio.Lock()
    last_send = 0.0
    async def paced(fn, *args, **kwargs):
        nonlocal last_send
        async with rate_lock:
            await asyncio.sleep(max(0, 0.12-(time.monotonic()-last_send)))
            last_send=time.monotonic()
        return await fn(*args, **kwargs)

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
            lines += ['', 'Нехай сьогодні буде добрий і спокійний день.']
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

    async def prepare_media(now, text, special=False):
        media_dir.mkdir(parents=True, exist_ok=True)
        day = now.date().isoformat() + ('-nicholas' if special else '')
        photo = media_dir / (day+'.jpg')
        plain = html.unescape(re.sub(r'<[^>]+>', '', text))
        plain = re.sub(r'[^\w\s.,!?;:—–’\u0027-]', '', plain)
        plain = speech_dates(plain)
        voice = media_dir / (day+'-daily.mp3')
        marker = media_dir / (day+'-eleven-attempt')
        script = media_dir / (day+'-daily.html')
        if not special and not photo.exists():
            try:
                photo.write_bytes(await asyncio.to_thread(render_card, now))
            except Exception:
                logging.exception('Morning image generation failed')
        kind = 'holiday' if special else 'daily'
        if voice.exists():
            usage(kind,'cache')
        if not voice.exists():
            import os
            import aiohttp
            key = os.getenv('ELEVENLABS_API_KEY', '').strip()
            voice_id = os.getenv('ELEVENLABS_VOICE_ID', 'JBFqnCBsd6RMkjVDRZzb').strip()
            tmp = voice.with_suffix('.tmp')
            if key and voice_id and not marker.exists():
                attempt = None
                try:
                    # Reserve the single paid attempt before sending, even on timeout or restart.
                    with marker.open('x') as f:
                        f.write('attempted')
                    attempt = usage(kind,'eleven_flash_v2_5',len(plain),0,'pending')
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as client:
                        async with client.post(
                            'https://api.elevenlabs.io/v1/text-to-speech/'+voice_id,
                            params={'output_format':'mp3_44100_128'},
                            headers={'xi-api-key':key,'Accept':'audio/mpeg'},
                            json={'text':plain,'model_id':'eleven_flash_v2_5', 'language_code':'uk',
                                  'voice_settings':{'stability':0.5}}
                        ) as response:
                            response.raise_for_status()
                            audio = await response.read()
                            raw_cost = response.headers.get('character-cost','')
                            cost = int(raw_cost) if raw_cost.isdigit() else (len(plain)+1)//2
                            if not audio or not response.headers.get('Content-Type','').startswith('audio/'):
                                raise ValueError('Invalid ElevenLabs audio')
                    tmp.write_bytes(audio)
                    script.write_text(text, encoding='utf-8')
                    tmp.replace(voice)
                    usage_finish(attempt,'success',cost)
                    logging.info('Morning voice generated by ElevenLabs')
                except Exception as exc:
                    if attempt is not None: usage_finish(attempt,'failed')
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
                    usage(kind,'edge',len(plain),0,'success')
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

    @dp.message(F.from_user.id==owner, F.chat.type=='private', F.photo, F.caption=='/nicholas_photo')
    async def nicholas_photo(message):
        if datetime.now(TZ).date().isoformat() != '2026-12-06':
            await message.answer('Святкова розсилка вже завершена.')
            return
        async with lock:
            media_dir.mkdir(parents=True, exist_ok=True)
            target=media_dir / '2026-12-06-nicholas.jpg'
            tmp=target.with_suffix('.upload')
            try:
                await bot.download(message.photo[-1], destination=tmp)
                from PIL import Image
                with Image.open(tmp) as im:
                    im.verify()
                tmp.replace(target)
                await message.answer('Фото святого Миколая збережено для розсилки о 08:10.')
            except Exception:
                logging.exception('Nicholas photo upload failed')
                await message.answer('Не вдалося зберегти фото.')
            finally:
                tmp.unlink(missing_ok=True)

    async def prepare_nicholas(now):
        special_text="🎁 <b>Вітаю всіх із Днем святого Миколая!</b>\n\nНехай це чудове свято наповнить ваші серця теплом, радістю та вірою в дива. Бажаю кожному міцного здоров'я, щирої любові, щастя та здійснення найзаповітніших мрій!\n\nНехай Святий Миколай принесе у ваші домівки затишок і добробут, а Україні — мир та спокій. 🇺🇦\n\nБережіть себе та своїх близьких, даруйте добро й ніколи не переставайте вірити в дива! ✨\n\nЗ любов'ю та найтеплішими побажаннями,\nваша Nebulla 💜"
        special_photo, special_voice=await prepare_media(now,special_text,special=True)
        return special_text,special_photo,special_voice

    @dp.message(Command('nicholas_test'), F.from_user.id==owner, F.chat.id.in_({owner,-1003926014033}))
    async def nicholas_test(message):
        try:
            async with lock:
                now=datetime.now(TZ)
                if now.date().isoformat() != '2026-12-06':
                    await message.answer('Тест доступний лише 6 грудня 2026 року.')
                    return
                payload=await prepare_nicholas(now)
                await deliver(-1003926014033,*payload)
            await message.answer('Тест святкового привітання надіслано в тестову групу.')
        except Exception:
            logging.exception('Nicholas test failed')
            await message.answer('Не вдалося надіслати тест. Перевірте логи.')

    @dp.message(Command('flash_test'), F.from_user.id==owner, F.chat.type=='private')
    async def flash_test(message):
        import os
        import aiohttp
        async with lock:
            media_dir.mkdir(parents=True, exist_ok=True)
            voice=media_dir / 'flash-v25-test.mp3'
            marker=media_dir / 'flash-v25-test-attempt'
            if not voice.exists():
                if marker.exists():
                    await message.answer('Тест Flash вже запускався, але аудіо відсутнє. Перевірте логи.')
                    return
                key=os.getenv('ELEVENLABS_API_KEY','').strip()
                voice_id=os.getenv('ELEVENLABS_VOICE_ID','JBFqnCBsd6RMkjVDRZzb').strip()
                if not key or not voice_id:
                    await message.answer('ElevenLabs не налаштовано.')
                    return
                try:
                    with marker.open('x') as f:
                        f.write('attempted')
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as client:
                        async with client.post(
                            'https://api.elevenlabs.io/v1/text-to-speech/'+voice_id,
                            params={'output_format':'mp3_44100_128'},
                            headers={'xi-api-key':key,'Accept':'audio/mpeg'},
                            json={'text':"Нехай це чудове свято наповнить ваші серця теплом, радістю та вірою в дива. Бажаю кожному міцного здоров'я, щирої любові, щастя та здійснення найзаповітніших мрій!",'model_id':'eleven_flash_v2_5','language_code':'uk','voice_settings':{'stability':0.5}}
                        ) as response:
                            response.raise_for_status()
                            audio=await response.read()
                            if not audio or not response.headers.get('Content-Type','').startswith('audio/'):
                                raise ValueError('Invalid Flash audio')
                    tmp=voice.with_suffix('.tmp')
                    tmp.write_bytes(audio)
                    tmp.replace(voice)
                except Exception as exc:
                    logging.warning('Flash test failed: %s status=%s',type(exc).__name__,getattr(exc,'status',None))
                    await message.answer('Не вдалося згенерувати Flash. Перевірте логи.')
                    return
            await message.answer_voice(BufferedInputFile(voice.read_bytes(),filename='flash-test.mp3'),caption='Eleven Flash v2.5 — тест української вимови')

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
            anonymous=bool(message.sender_chat and message.sender_chat.id==message.chat.id)
            if not anonymous:
                try:
                    member=await bot.get_chat_member(message.chat.id,message.from_user.id) if message.from_user and not message.sender_chat else None
                except Exception:
                    logging.exception('Morning admin check failed: chat=%s',message.chat.id)
                    return await message.answer('Не вдалося перевірити права адміністратора.')
                if not member or member.status not in ('creator','administrator'):
                    return await message.answer('Це налаштування доступне адміністраторам групи.')
            if cmd == '/morning_off':
                db.execute('INSERT OR IGNORE INTO morning_disabled VALUES (?)',(message.chat.id,))
            else:
                db.execute('DELETE FROM morning_disabled WHERE chat=?',(message.chat.id,))
            db.commit()
        disabled=db.execute('SELECT 1 FROM morning_disabled WHERE chat=?',(message.chat.id,)).fetchone()
        await message.answer(('Ранкові привітання: вимкнено' if disabled else 'Ранкові привітання: увімкнено')+'\n08:10 за Києвом\n/morning_on — увімкнути\n/morning_off — вимкнути')

    def candidates():
        chats={r[0] for r in db.execute('SELECT chat FROM publication_membership WHERE present=1 AND chat<0')}
        for table in ('text_groups','text_group_usage','group_overview_daily','broadcast_chats'):
            chats.update(r[0] for r in db.execute(f'SELECT DISTINCT chat FROM {table} WHERE chat<0'))
        chats.difference_update(r[0] for r in db.execute('SELECT chat FROM publication_membership WHERE present=0'))
        return chats

    async def scheduled_delivery(day, chat, payload):
        text, photo, voice = payload
        from nebulla_chat_flags import option
        topic=option(chat,'morning_topic',0)
        thread={'message_thread_id':topic} if topic else {}
        if not option(chat,'morning_photo',1): photo=None
        if not option(chat,'morning_voice',1): voice=None
        async def step(kind, file=None, caption=None):
            if db.execute('SELECT 1 FROM morning_progress WHERE day=? AND chat=? AND step=?',(day,chat,kind)).fetchone():
                return
            async def send_media():
                row=db.execute('SELECT file_id FROM morning_files WHERE day=? AND kind=?',(day,kind)).fetchone()
                fn=bot.send_photo if kind=='photo' else bot.send_voice
                kwargs={'caption':caption,'parse_mode':'HTML'} if caption else {}
                kwargs.update(thread)
                if row:
                    return await paced(fn,chat,row[0],**kwargs)
                async with upload_lock:
                    row=db.execute('SELECT file_id FROM morning_files WHERE day=? AND kind=?',(day,kind)).fetchone()
                    if row:
                        return await paced(fn,chat,row[0],**kwargs)
                    msg=await paced(fn,chat,BufferedInputFile(file.read_bytes(),filename='morning.jpg' if kind=='photo' else 'morning.mp3'),**kwargs)
                    fid=msg.photo[-1].file_id if kind=='photo' else msg.voice.file_id
                    db.execute('INSERT OR REPLACE INTO morning_files VALUES (?,?,?)',(day,kind,fid))
                    db.commit()
                    return msg
            if file:
                await send_media()
            else:
                await paced(bot.send_message,chat,text,parse_mode='HTML',**thread)
            db.execute('INSERT OR IGNORE INTO morning_progress VALUES (?,?,?)',(day,chat,kind))
            db.commit()
        if photo and photo.exists():
            await step('photo',photo)
        if voice and voice.exists():
            short=len(html.unescape(re.sub(r'<[^>]+>', '', text)).encode('utf-16-le'))//2<=1024
            await step('voice',voice,text if short else None)
            if short: return
        await step('text')

    async def monitor(session):
        prepared_day=None
        payload=None
        special_payload=None
        while True:
            try:
                now=datetime.now(TZ)
                day=now.date().isoformat()
                from nebulla_chat_flags import option
                custom=option(-1003926014033,'morning_time',490)
                minute=now.hour*60+now.minute
                if (now.hour==8 and now.minute>=5) or custom<=minute<custom+50:
                    async with lock:
                        if prepared_day!=day or payload is None:
                            payload=await prepare(session,now)
                            special_payload=None
                            if day=='2026-12-06':
                                special_payload=await prepare_nicholas(now)
                            prepared_day=day
                        now=datetime.now(TZ)
                        if now.hour==8 and now.minute<10:
                            await asyncio.sleep(max(0,min(5,(now.replace(hour=8,minute=10,second=0,microsecond=0)-now).total_seconds())))
                            continue
                        if payload:
                            all_chats=candidates()
                            disabled={r[0] for r in db.execute('SELECT chat FROM morning_disabled')}
                            done={r[0] for r in db.execute('SELECT chat FROM morning_delivery WHERE day=?',(day,))}
                            failed={r[0] for r in db.execute('SELECT chat FROM morning_attempts WHERE day=? AND count>=4',(day,))}
                            pending={chat for chat in all_chats-disabled-done-failed if (lambda t: t<=now.hour*60+now.minute<min(1440,t+50))(option(chat,'morning_time',490))}
                            if pending:
                                started=time.time()
                                sem=asyncio.Semaphore(4)
                                async def worker(chat):
                                    async with sem:
                                        if db.execute('SELECT 1 FROM morning_disabled WHERE chat=?',(chat,)).fetchone(): return
                                        for _ in range(4):
                                            row=db.execute('SELECT count FROM morning_attempts WHERE day=? AND chat=?',(day,chat)).fetchone()
                                            count=row[0] if row else 0
                                            if count>=4: return
                                            try:
                                                info=await bot.get_chat(chat)
                                                member=await bot.get_chat_member(chat,bot.id)
                                                if info.type not in ('group','supergroup') or member.status in ('left','kicked') or (member.status=='restricted' and not member.is_member):
                                                    db.execute('INSERT OR REPLACE INTO morning_attempts VALUES (?,?,4)',(day,chat))
                                                    db.commit()
                                                    return
                                                await scheduled_delivery(day,chat,payload)
                                                if special_payload:
                                                    await scheduled_delivery(day+'-nicholas',chat,special_payload)
                                                db.execute('INSERT OR IGNORE INTO morning_delivery VALUES (?,?)',(day,chat))
                                                db.commit()
                                                logging.info('Morning greeting delivered to %s',chat)
                                                return
                                            except (TelegramForbiddenError,TelegramBadRequest):
                                                logging.exception('Morning permanent delivery failure for %s',chat)
                                                count=3
                                                delay=0
                                            except TelegramRetryAfter as exc:
                                                delay=max(1,exc.retry_after)
                                            except Exception:
                                                logging.exception('Morning delivery failed for %s',chat)
                                                delay=2**count
                                            db.execute('INSERT OR REPLACE INTO morning_attempts VALUES (?,?,?)',(day,chat,count+1))
                                            db.commit()
                                            if count<3: await asyncio.sleep(delay)
                                await asyncio.gather(*(worker(chat) for chat in sorted(pending)))
                                if not db.execute('SELECT 1 FROM morning_reports WHERE day=?',(day,)).fetchone():
                                    ok=db.execute('SELECT COUNT(*) FROM morning_delivery WHERE day=?',(day,)).fetchone()[0]
                                    bad=db.execute('SELECT COUNT(*) FROM morning_attempts WHERE day=? AND count>=4 AND chat NOT IN (SELECT chat FROM morning_delivery WHERE day=?)',(day,day)).fetchone()[0]
                                    try:
                                        await paced(bot.send_message,owner,f'☀️ Звіт ранкової розсилки — {day}\nУспішно: {ok}\nПомилки: {bad}\nВимкнено: {len(all_chats & disabled)}\nТривалість поточного запуску: {time.time()-started:.1f} с')
                                        db.execute('INSERT OR IGNORE INTO morning_reports VALUES (?,?)',(day,started))
                                        db.commit()
                                    except Exception:
                                        logging.exception('Morning report failed')
            except Exception:
                logging.exception('Morning monitor failed')
            await asyncio.sleep(5 if datetime.now(TZ).hour==8 and 4<=datetime.now(TZ).minute<10 else 30)
    return monitor
