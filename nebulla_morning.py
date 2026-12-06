"""Owner-only pilot of daily morning greetings."""
import asyncio
import html
import logging
import re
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
    cache = {}

    async def content(session, now):
        day = now.date().isoformat()
        if day in cache:
            return cache[day]
        lines = ['☀️ <b>Доброго ранку, чате!</b>', '', f'📅 Сьогодні {DAYS[now.weekday()]}, {now.day} {MONTHS[now.month-1]}.']
        buttons = []
        try:
            url = f'https://date.nager.at/api/v3/PublicHolidays/{now.year}/UA'
            async with session.get(url, timeout=12) as response:
                response.raise_for_status()
                holidays = await response.json()
            names = list(dict.fromkeys(x['localName'] for x in holidays if x.get('date') == day and x.get('localName')))
            if names:
                lines += ['', '🇺🇦 <b>В Україні</b>'] + ['• '+html.escape(x) for x in names[:5]]
                buttons.append([InlineKeyboardButton(text='Календар свят', url='https://date.nager.at/')])
        except Exception:
            logging.warning('Morning holiday source unavailable', exc_info=True)
        try:
            title = f'{now.day}_{MONTHS[now.month-1]}'
            url = 'https://uk.wikipedia.org/w/api.php'
            async with session.get(url, params={'action':'parse','page':title,'prop':'sections','format':'json'}, headers={'User-Agent':'NebullaBot/1.0 (Telegram @Nebulavcbot)'}, timeout=12) as response:
                response.raise_for_status()
                sections = (await response.json())['parse']['sections']
            section = next(x['index'] for x in sections if x['line'].strip() == 'Події')
            async with session.get(url, params={'action':'parse','page':title,'section':section,'prop':'text','format':'json'}, headers={'User-Agent':'NebullaBot/1.0 (Telegram @Nebulavcbot)'}, timeout=12) as response:
                response.raise_for_status()
                raw = (await response.json())['parse']['text']['*']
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
            parser=Items(); parser.feed(raw)
            facts=[x for x in parser.items if re.match(r'^\d{3,4}\s*[—–-]',x) and len(x)<350]
            if facts:
                lines += ['', '💡 <b>Цей день в історії</b>', html.escape(facts[now.day % len(facts)])]
                buttons.append([InlineKeyboardButton(text='Історичне джерело',url='https://uk.wikipedia.org/wiki/'+title)])
        except Exception:
            logging.warning('Morning history source unavailable', exc_info=True)
        lines += ['', '<i>Гарного дня, тепла та спокою! 💜</i>']
        result = ('\n'.join(lines), InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None)
        if buttons:
            cache.clear(); cache[day]=result
        return result

    async def send(session, now):
        text, keyboard = await content(session, now)
        await bot.send_message(CHAT,text,parse_mode='HTML',reply_markup=keyboard)

    @dp.message(Command('morning','morning_on','morning_off','morning_test'), F.from_user.id==owner, F.chat.id.in_({owner,CHAT}))
    async def command(message):
        cmd=message.text.split()[0].split('@')[0]
        if cmd=='/morning_test':
            import aiohttp
            async with lock:
                async with aiohttp.ClientSession() as session:
                    await send(session,datetime.now(TZ))
            await message.answer('Тест надіслано в тестову групу.')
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
                        await send(session,now)
                        db.execute('UPDATE morning_pilot SET last_day=? WHERE id=1',(day,))
                        db.commit()
            except Exception:
                logging.exception('Morning pilot failed')
            await asyncio.sleep(30)
    return monitor
