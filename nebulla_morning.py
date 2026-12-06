"""Owner-only pilot of daily morning greetings."""
import asyncio
import html
import logging
import re
import json
import time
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

    async def send(session, now):
        result = await content(session, now)
        if result is None:
            logging.warning('Morning greeting skipped: no sourced content')
            return False
        text, keyboard = result
        await bot.send_message(CHAT,text,parse_mode='HTML',reply_markup=keyboard)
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
