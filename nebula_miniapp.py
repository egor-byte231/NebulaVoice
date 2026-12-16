"""Telegram entry point and persistent storage for the Nebulla Mini App."""
import asyncio
from nebulla_profile_links import profile_link
import hashlib
import html
import hmac
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


PERSONAL_BONUS = 4000
GROUP_BONUS = 10000


class ChatOwnerCheckUnavailable(Exception):
    pass


class MiniApp:
    def __init__(self, bot, query, daily_usage, daily_limit):
        self.bot = bot
        self.query = query
        self.daily_usage = daily_usage
        self.daily_limit = daily_limit
        self.owner_id = int(os.getenv('OWNER_ID') or '0')
        self.url = os.getenv('NEBULA_MINIAPP_URL', '').rstrip('/')
        self.name = os.getenv('NEBULA_MINIAPP_SHORT_NAME', 'nebula')
        self.secret = hmac.digest(bot.token.encode(), b'nebula-miniapp-context-v1', 'sha256')
        self.username = None
        self.runner = None
        self.audience_open = None
        self.send_group_limit = None
        self.limit_posts = {}
        self.detector_upload = None
        self.detector_requests = {}
        self.marriage_lock = asyncio.Lock()
        self.rent_task = None
        self.marriage_batches = {}

    async def start(self):
        if not self.url:
            return
        if not self.url.startswith('https://') or not re.fullmatch(r'[A-Za-z0-9_]{3,30}', self.name):
            raise ValueError('Configure a public HTTPS Mini App URL and a valid BotFather short name')
        # Keep the old bonus table for rollback. The current campaign starts with an empty ledger.
        for statement in (
            'CREATE TABLE IF NOT EXISTS transcript_numbers (id INTEGER PRIMARY KEY AUTOINCREMENT, chat INTEGER NOT NULL, message_id INTEGER NOT NULL, UNIQUE(chat,message_id))',
            'CREATE TABLE IF NOT EXISTS transcript_diagnostics (number INTEGER PRIMARY KEY, data TEXT NOT NULL)',
            'CREATE TABLE IF NOT EXISTS runtime_results (chat INTEGER, message_id INTEGER, kind TEXT, role TEXT, completed INTEGER, PRIMARY KEY(chat,message_id,kind))',
            'CREATE TABLE IF NOT EXISTS text_diagnostics (number INTEGER PRIMARY KEY AUTOINCREMENT, chat INTEGER, message_id INTEGER, data TEXT NOT NULL, UNIQUE(chat,message_id))',
            'CREATE TABLE IF NOT EXISTS mini_write_prompt_results (user_id INTEGER PRIMARY KEY)',
            'CREATE TABLE IF NOT EXISTS mini_bonus_v2 (chat INTEGER PRIMARY KEY, balance INTEGER NOT NULL CHECK(balance>=0))',
            """CREATE TABLE IF NOT EXISTS mini_users (
                id INTEGER PRIMARY KEY, language TEXT NOT NULL DEFAULT 'auto',
                style TEXT NOT NULL DEFAULT 'default', notifications INTEGER NOT NULL DEFAULT 0,
                referred_by INTEGER, write_allowed INTEGER NOT NULL DEFAULT 0)""",
            """CREATE TABLE IF NOT EXISTS mini_events (
                chat INTEGER NOT NULL, message INTEGER NOT NULL, kind TEXT NOT NULL,
                author INTEGER NOT NULL, at INTEGER NOT NULL, body TEXT NOT NULL,
                tokens INTEGER NOT NULL, PRIMARY KEY(chat,message,kind))""",
            'CREATE INDEX IF NOT EXISTS mini_events_author ON mini_events(author,chat,at DESC)',
            'CREATE INDEX IF NOT EXISTS mini_users_referrer ON mini_users(referred_by)',
        ):
            await self.query(statement)
        columns = await self.query('PRAGMA table_info(mini_bonus_v2)')
        if not any(column['name'] == 'claim_details' for column in columns):
            try:
                await self.query('ALTER TABLE mini_bonus_v2 ADD COLUMN claim_details TEXT')
            except RuntimeError:
                columns = await self.query('PRAGMA table_info(mini_bonus_v2)')
                if not any(column['name'] == 'claim_details' for column in columns):
                    raise
        username = (await self.bot.get_me()).username
        app = web.Application(client_max_size=32 * 1024)
        from nebulla_music import install_music_routes
        install_music_routes(app, self)
        app.router.add_get('/', self.page)
        app.router.add_post('/api', self.api)
        app.router.add_get('/owner-panel', self.owner_panel_page)
        app.router.add_post('/owner-panel/api', self.owner_panel_api)
        app.router.add_get('/channel-posts', self.channel_posts_page)
        app.router.add_post('/channel-posts/api', self.channel_posts_api)
        app.router.add_get('/owner-chats', self.owner_chats_page)
        app.router.add_post('/owner-chats/api', self.owner_chats_api)
        app.router.add_get('/chat-manager', self.chat_manager_page)
        app.router.add_post('/chat-manager/api', self.chat_manager_api)
        app.router.add_get('/marriage', self.marriage_page)
        app.router.add_get('/marriage/photos/{sku}.webp', self.marriage_photo)
        app.router.add_post('/marriage/api', self.marriage_api)
        app.router.add_get('/social', self.social_page)
        app.router.add_get('/social/cupid/{sku}.webp', self.cupid_photo)
        app.router.add_get('/social/rp-photo/{filename}', self.social_rp_photo)
        app.router.add_post('/social/api', self.social_api)
        app.router.add_get('/detector', self.detector_page)
        app.router.add_post('/detector/check', self.detector_check)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner, '127.0.0.1', int(os.getenv('NEBULA_MINIAPP_PORT', '8780'))).start()
        except BaseException:
            await self.close()
            raise
        self.username = username
        self.rent_task = asyncio.create_task(self.rent_loop())

    async def close(self):
        batches=list(self.marriage_batches.values())
        self.marriage_batches.clear()
        for batch in batches:
            batch['task'].cancel()
        for batch in batches:
            await self.marriage_batch_send(batch)
        if self.rent_task:
            self.rent_task.cancel()
            await asyncio.gather(self.rent_task, return_exceptions=True)
            self.rent_task = None
        self.username = None
        if self.runner:
            await self.runner.cleanup()
            self.runner = None

    def sign(self, context):
        return hmac.new(self.secret, context.encode(), hashlib.sha256).hexdigest()[:24]

    def link(self, context, user_id=None):
        if context.startswith('g') and user_id:
            context += f'_u{user_id}_t{int(time.time())}'
        return f'https://t.me/{self.username}/{self.name}?startapp={context}_{self.sign(context)}'

    def keyboard(self, message):
        if not self.username:
            return None
        chat = message.chat.id
        context = f'g{abs(chat)}' if chat < 0 else 'private'
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text='🚀 Nebulla Mini App', url=self.link(context, message.from_user.id if message.from_user and not message.sender_chat else None))
        ]])

    def authenticate(self, data, max_age=3600):
        if not isinstance(data, str):
            raise web.HTTPUnauthorized()
        pairs = parse_qsl(data, keep_blank_values=True, max_num_fields=40)
        fields = dict(pairs)
        supplied = fields.pop('hash', '')
        if len(fields) != len(pairs) - 1 or not re.fullmatch('[0-9a-f]{64}', supplied):
            raise web.HTTPUnauthorized()
        check = '\n'.join(f'{key}={value}' for key, value in sorted(fields.items()))
        secret = hmac.digest(b'WebAppData', self.bot.token.encode(), 'sha256')
        if not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), supplied):
            raise web.HTTPUnauthorized()
        user = json.loads(fields['user'])
        age = time.time() - int(fields['auth_date'])
        if not -30 <= age <= max_age or type(user.get('id')) is not int or user['id'] <= 0:
            raise web.HTTPUnauthorized()
        return user, fields

    def launch_context(self, fields, launch_param=None):
        start_param = fields.get('start_param', '')
        fallback = not start_param and isinstance(launch_param, str) and bool(
            re.fullmatch(r'g[1-9][0-9]{0,15}(?:_u[1-9][0-9]{0,15}_t[0-9]{1,11})?_[a-f0-9]{24}', launch_param)
        )
        context, _, signature = (launch_param if fallback else start_param).rpartition('_')
        return context, signature, fallback

    async def scope(self, user_id, fields, launch_param=None):
        context, signature, fallback = self.launch_context(fields, launch_param)
        if not hmac.compare_digest(self.sign(context), signature):
            logging.info('Mini App group context unavailable: %s', 'invalid signature' if context else 'missing launch parameter')
            return user_id, False, None
        chat_type = fields.get('chat_type')
        if context == 'private':
            return user_id, chat_type in ('private', 'sender', 'bot'), None
        group = re.fullmatch(r'g([1-9][0-9]{0,15})(?:_u[1-9][0-9]{0,15}_t[0-9]{1,11})?', context)
        if group:
            chat = -int(group[1])
            if await self.is_group_member(chat, user_id):
                claim = not fallback and chat_type in ('group', 'supergroup') and bool(fields.get('chat_instance'))
                if not claim:
                    logging.info('Mini App group scope authorized by signed link and membership')
                return chat, claim, None
            logging.info('Mini App group scope denied: membership not verified')
        referral = re.fullmatch(r'r([1-9][0-9]{0,15})', context)
        if referral and int(referral[1]) != user_id:
            return user_id, False, int(referral[1])
        return user_id, False, None

    async def group_member(self, chat, user_id):
        try:
            return await self.bot.get_chat_member(chat, user_id)
        except (TelegramBadRequest, TelegramForbiddenError) as error:
            reason = re.sub(r'https?://\S+', '[URL]', error.message)
            logging.warning('Mini App group membership API rejected chat=%s: %s: %s',
                            chat, type(error).__name__, ' '.join(reason.split())[:240])
            return None

    async def is_group_member(self, chat, user_id):
        member = await self.group_member(chat, user_id)
        if member is None:
            return False
        allowed = member.status in ('member', 'administrator', 'creator') or (
            member.status == 'restricted' and member.is_member
        )
        if not allowed:
            logging.info('Mini App group membership status denied chat=%s status=%s is_member=%s',
                         chat, member.status, getattr(member, 'is_member', None))
        return allowed

    async def is_group_owner(self, chat, user_id):
        from nebulla_admin_levels import group_permission
        return await group_permission(self.bot,chat,user_id,owner_only=True)

    def bonus_link(self, chat, user_id):
        context = f'b{user_id}_g{abs(chat) if chat < 0 else 0}'
        return f'https://t.me/{self.username}?start={context}_{self.sign(context)}'

    async def redeem_start(self, message, parameter):
        context, _, signature = parameter.rpartition('_')
        grant = re.fullmatch(r'b([1-9][0-9]{0,15})_g(0|[1-9][0-9]{0,15})', context)
        if not self.username or not grant or not message.from_user or message.chat.type != 'private' or (
            not hmac.compare_digest(self.sign(context), signature) or int(grant[1]) != message.from_user.id
        ):
            return 'Це посилання на бонус недійсне. Відкрий Mini App і натисни «Написати боту».'
        user_id = message.from_user.id
        chat = -int(grant[2]) if grant[2] != '0' else user_id
        grants = [(user_id, PERSONAL_BONUS)]
        if chat < 0 and await self.is_group_owner(chat, user_id):
            grants.append((chat, GROUP_BONUS))
        details = json.dumps({
            'uid': user_id, 'username': getattr(message.from_user, 'username', None),
            'name': getattr(message.from_user, 'full_name', None),
            'at': int(time.time()),
        }, ensure_ascii=False)
        values = ','.join('(?,?,?)' for _ in grants)
        params = tuple(value for target, amount in grants for value in (target, amount, details))
        rows = await self.query(
            f'INSERT OR IGNORE INTO mini_bonus_v2(chat,balance,claim_details) VALUES {values} RETURNING chat,balance',
            params,
        )
        credited = {row['chat']: row['balance'] for row in rows}
        lines = []
        for target, label in ((user_id, 'особистий баланс'), (chat, 'баланс групи') if chat < 0 else (None, '')):
            if target in credited:
                amount = f"{credited[target]:,}".replace(',', ' ')
                lines.append(f'{amount} токенів на {label}.')
        if not lines:
            return 'Цей одноразовий бонус уже нараховано.'
        return '🎁 Ви отримали бонус!\n' + '\n'.join(lines)

    async def balance(self, chat):
        rows = await self.query('SELECT balance FROM mini_bonus_v2 WHERE chat=?', (chat,))
        return rows[0]['balance'] if rows else 0

    async def spend(self, chat, tokens):
        if tokens <= 0 or not self.username:
            return 0
        # The assignment and predicate are evaluated in one database write.
        rows = await self.query(
            'UPDATE mini_bonus_v2 SET balance=balance-? WHERE chat=? AND balance>=? RETURNING balance',
            (tokens, chat, tokens),
        )
        if rows:
            return tokens
        remaining = min(tokens, await self.balance(chat))
        if remaining and remaining < tokens:
            rows = await self.query(
                'UPDATE mini_bonus_v2 SET balance=0 WHERE chat=? AND balance=? RETURNING balance',
                (chat, remaining),
            )
            if rows:
                return remaining
        return 0

    async def record(self, message, kind, body='', tokens=0):
        if not self.username or not message.from_user or message.sender_chat:
            return
        try:
            await self.query(
                'INSERT OR IGNORE INTO mini_events VALUES (?,?,?,?,?,?,?)',
                (message.chat.id, message.message_id, kind, message.from_user.id,
                 int(message.date.timestamp()), body[:10000], tokens),
            )
        except Exception:
            logging.exception('Mini App event storage failed')

    async def preference(self, user_id):
        if not self.username:
            return ''
        try:
            rows = await self.query('SELECT language,style FROM mini_users WHERE id=?', (user_id,))
        except Exception:
            logging.exception('Mini App preference lookup failed')
            return ''
        if not rows:
            return ''
        row = rows[0]
        language = {'uk': 'Відповідай українською.', 'ru': 'Відповідай російською.'}.get(row['language'], '')
        style = 'Відповідай максимально стисло.' if row['style'] == 'short' else ''
        return ' '.join(filter(None, (language, style)))

    async def write_access(self, message):
        if self.username and message.from_user and message.chat.type == 'private':
            await self.query(
                'INSERT INTO mini_users(id,write_allowed) VALUES (?,1) ON CONFLICT(id) DO UPDATE SET write_allowed=1',
                (message.from_user.id,),
            )

    async def notify_limit(self, message, chat):
        if not self.username or chat < 0:
            return
        try:
            rows = await self.query(
                'SELECT 1 FROM mini_users WHERE id=? AND write_allowed=1 AND notifications=1', (chat,),
            )
            if rows:
                await self.bot.send_message(chat, '🔋 Добовий ліміт ШІ та бонусний баланс вичерпано.',
                                            reply_markup=self.keyboard(message))
        except (TelegramBadRequest, TelegramForbiddenError):
            await self.query('UPDATE mini_users SET write_allowed=0 WHERE id=?', (chat,))
        except Exception:
            logging.exception('Mini App notification failed')

    async def detector_page(self, request):
        return web.FileResponse(Path(__file__).with_name('nebula_detector.html'), headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

    async def detector_check(self, request):
        from aiogram.types import ReplyParameters
        from watermark_detector import MAX_BYTES
        try:
            user, fields = self.authenticate(request.headers.get('X-Telegram-Init-Data'))
        except (KeyError, ValueError, TypeError, OverflowError):
            raise web.HTTPUnauthorized() from None
        context, _, signature = fields.get('start_param','').rpartition('_')
        match = re.fullmatch(r'd(-?[1-9][0-9]{0,15})_m([1-9][0-9]{0,15})_u([1-9][0-9]{0,15})_t([0-9]{1,11})',context)
        if not match or not hmac.compare_digest(self.sign(context),signature):
            raise web.HTTPForbidden()
        chat, message, uid, issued = map(int,match.groups())
        now = time.time()
        if uid != user['id'] or not -30 <= now-issued <= 3600:
            raise web.HTTPForbidden()
        if self.detector_upload is None:
            raise web.HTTPServiceUnavailable()
        if request.content_length is not None and request.content_length > MAX_BYTES:
            raise web.HTTPRequestEntityTooLarge(max_size=MAX_BYTES,actual_size=request.content_length)
        self.detector_requests = {k:v for k,v in self.detector_requests.items() if v>now}
        if context in self.detector_requests or any(k.endswith(f'_u{uid}') for k in self.detector_requests):
            raise web.HTTPTooManyRequests()
        key = f'active_u{uid}'
        self.detector_requests[key] = now+3600
        try:
            data = bytearray()
            async for chunk in request.content.iter_chunked(65536):
                data.extend(chunk)
                if len(data)>MAX_BYTES:
                    raise web.HTTPRequestEntityTooLarge(max_size=MAX_BYTES,actual_size=len(data))
            try:
                result = await self.detector_upload(bytes(data))
            except RuntimeError as exc:
                if str(exc)=='busy':
                    raise web.HTTPTooManyRequests() from None
                raise
            except (ValueError,OSError):
                raise web.HTTPBadRequest(text='Не вдалося прочитати зображення.') from None
            self.detector_requests[context] = issued+3600
            sent = False
            try:
                await self.bot.send_message(chat,result,parse_mode=None,reply_parameters=ReplyParameters(message_id=message,allow_sending_without_reply=False))
                sent = True
            except TelegramAPIError:
                logging.warning('Detector result could not be posted to chat=%s',chat)
            return web.json_response({'result':result,'sent':sent},headers={'Cache-Control':'no-store'})
        finally:
            self.detector_requests.pop(key,None)

    async def social_rp_photo(self, request):
        from nebulla_rp import RP_PHOTOS, RP_PHOTO_DIR
        filename=request.match_info['filename']
        legendary=filename.startswith('legend-')
        if legendary: filename=filename[7:]
        if filename not in RP_PHOTOS.values(): raise web.HTTPNotFound()
        path=(RP_PHOTO_DIR / 'legendary' if legendary else RP_PHOTO_DIR) / filename
        if not path.is_file(): raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def cupid_photo(self, request):
        from zipfile import ZipFile, BadZipFile
        sku=request.match_info['sku']
        if sku not in {'free','romantic','silver','gold','diamond','legendary'}:
            raise web.HTTPNotFound()
        try:
            with ZipFile(Path(__file__).with_name('cupid_arrows_webp.zip')) as archive:
                data=archive.read(sku+'.webp')
        except (OSError, KeyError, BadZipFile):
            raise web.HTTPNotFound()
        return web.Response(body=data,content_type='image/webp',headers={'Cache-Control':'public, max-age=86400','X-Content-Type-Options':'nosniff'})

    async def marriage_photo(self, request):
        from zipfile import ZipFile, BadZipFile
        sku = request.match_info['sku']
        if sku not in {'hamster','cat','dog','parrot','husky','horse','golf','bmw','mercedes','porsche','lamborghini','bugatti','flat','house','villa','mansion','palace','boat','motor','super','mega'}:
            raise web.HTTPNotFound()
        try:
            with ZipFile(Path(__file__).with_name('family_shop_webp.zip')) as archive:
                data = archive.read(sku + '.webp')
        except (OSError, KeyError, BadZipFile):
            raise web.HTTPNotFound()
        return web.Response(body=data, content_type='image/webp', headers={'Cache-Control':'public, max-age=86400','X-Content-Type-Options':'nosniff'})

    async def chat_manager_allowed(self, uid, chat):
        if chat>=0: return False
        from nebulla_admin_levels import enabled, user_level
        if enabled(chat):
            try: return await user_level(self.bot,chat,uid)==5
            except Exception: raise ChatOwnerCheckUnavailable() from None
        try:
            member=await self.bot.get_chat_member(chat,uid)
            return member.status=='creator'
        except Exception:
            logging.exception('Chat Manager owner lookup failed: chat=%s uid=%s; checking administrator list',chat,uid)
        try:
            admins=await self.bot.get_chat_administrators(chat)
            return any(a.status=='creator' and a.user.id==uid for a in admins)
        except Exception:
            logging.exception('Chat Manager owner verification unavailable: chat=%s uid=%s',chat,uid)
            raise ChatOwnerCheckUnavailable() from None

    async def owner_panel_page(self, request):
        return web.Response(text="<!doctype html><html lang=\"uk\"><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><script src=\"https://telegram.org/js/telegram-web-app.js\"></script><style>:root{color-scheme:dark;--bg:#1b1529;--card:#1b1925;--border:#393047;--accent:#7951c4;--muted:#a9a0b6}*{box-sizing:border-box}body{margin:0;padding:16px 14px 40px;background:radial-gradient(ellipse at top,#2b1d42,var(--bg) 65%);color:#f5efff;font:16px system-ui;min-height:100vh}.hero{padding:22px;border:1px solid #514060;border-radius:25px;background:linear-gradient(130deg,#302044,#211a30);margin-bottom:16px}.brand{display:flex;align-items:center;gap:12px;letter-spacing:2px;font-weight:700}.logo{display:grid;place-items:center;width:44px;height:44px;border-radius:15px;background:linear-gradient(140deg,#b59aff,#6842c5);font-size:28px;letter-spacing:0}.brand small{display:block;font-size:10px;color:var(--muted)}h1{font-size:26px;margin:22px 0 6px}small,.hint{color:var(--muted)}nav{display:flex;gap:4px;padding:5px;border:1px solid var(--border);border-radius:18px;background:var(--card);margin-bottom:24px}nav button{flex:1;margin:0;padding:12px 4px;text-align:center;border:0;background:transparent;font-size:13px;color:var(--muted)}nav button.active{background:var(--accent);color:white}button{display:block;width:100%;padding:15px;margin:8px 0;border:1px solid var(--border);border-radius:16px;background:var(--card);color:inherit;text-align:left;font:inherit;cursor:pointer}button:active{transform:scale(.985)}button.primary{background:var(--accent);text-align:center;font-weight:600}.tile{display:flex;align-items:center;gap:13px;padding:17px 14px;min-height:78px}.tile .ico{display:grid;place-items:center;background:#342747;border-radius:14px;width:44px;height:44px;flex:none;font-size:23px}.tile .desc{display:block;color:var(--muted);font-size:12px;margin-top:5px}.tile .arrow{margin-left:auto;color:var(--muted)}#menu{animation:appear .2s ease}@keyframes appear{from{opacity:.3;transform:translateY(6px)}to{opacity:1;transform:none}}textarea,input,select{display:block;width:100%!important;padding:13px!important;margin:8px 0 15px!important;border:1px solid #514060!important;border-radius:13px!important;background:#241d33;color:#f5efff;font:inherit}textarea{resize:vertical;min-height:150px}input::file-selector-button{background:#7951c4;color:white;border:0;border-radius:8px;padding:9px;margin-right:8px}label{display:block;color:var(--muted);font-size:14px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.6 system-ui;background:var(--card);border:1px solid var(--border);border-radius:18px;padding:16px}pre:empty{display:none}details{background:var(--card);padding:16px;border-radius:16px}#status{color:var(--muted);font-size:13px}.section{border:1px solid var(--border);border-radius:20px;background:var(--card);margin:10px 0;overflow:hidden}.section.open{border-color:#655078}.section>.tile{margin:0;border:0;border-radius:0;background:transparent}.section.open>.tile .arrow{transform:rotate(180deg)}.sectionbody{padding:14px;border-top:1px solid var(--border);animation:appear .2s ease}.sectionbody[hidden]{display:none}.sectionbody pre{margin:0 0 12px;background:#241d33}.sectionbody button{background:#292039}.sectionbody button.primary{background:var(--accent)}.sectionbody input,.sectionbody textarea{margin-bottom:12px!important}*{-webkit-tap-highlight-color:transparent}button{touch-action:manipulation;-webkit-appearance:none;appearance:none;outline:none}button:focus:not(:focus-visible){outline:none}button:focus-visible{outline:2px solid #a88be8;outline-offset:-2px}button:active{transform:none;background:#35274a}nav button.active:active{background:var(--accent)}#menu,.sectionbody{animation:none}.sectionbody{display:grid;grid-template-rows:0fr;padding:0;border-top:0;transition:grid-template-rows 260ms cubic-bezier(.2,.7,.2,1);}.sectionbody[hidden]{display:grid;visibility:hidden;transition:grid-template-rows 260ms cubic-bezier(.2,.7,.2,1),visibility 0s 260ms}.section.open>.sectionbody{grid-template-rows:1fr;visibility:visible}.sectioninner{min-height:0;overflow:hidden}.sectioncontent{padding:14px;border-top:1px solid var(--border)}.arrow{transition:transform 260ms ease}@media(prefers-reduced-motion:reduce){.sectionbody,.arrow{transition:none}}</style><header class=\"hero\"><div class=\"brand\"><span class=\"logo\">N</span><div>NEBULLA<small>OWNER PANEL</small></div></div><h1>Панель власника</h1><small>Керування ботом · приватний доступ</small></header><nav id=\"tabs\"></nav><p id=\"status\"></p><div id=\"menu\"></div><pre id=\"result\"></pre><script>const tg=window.Telegram.WebApp;tg.ready();tg.expand();const rootMenu=document.getElementById('menu'),rootResult=document.getElementById('result');let menu=rootMenu,result=rootResult,activeSection=null;const status=document.getElementById('status');async function call(action,extra={}){const {file,...fields}=extra;const payload={initData:tg.initData,action,...fields};let opts={method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)};if(file){if(file.size>10485760)throw Error('Максимум 10 МБ');const form=new FormData();form.append('payload',JSON.stringify(payload));form.append('media',file);opts={method:'POST',body:form}}const r=await fetch('/owner-panel/api',opts);if(!r.ok)throw Error('HTTP '+r.status);return r.json()}let pollTimer=null,requestVersion=0,tab=0,homeButtons=[];const tabs=document.getElementById('tabs');const groups=[['owner:broadcast','owner:channel_posts','owner:questions','owner:toggle','invites'],['owner:stats','owner:ai','owner:smartmod','owner:drafts:0','owner:overview','owner:music:today','owner:tts'],['owner:server','owner:slots','owner:audiohost','owner:development','owner:testing','owner:reset_limit','owner:testmenu:audio','owner:testmenu:text','owner:load']];const descriptions={'owner:broadcast':'Глобальні повідомлення та медіа','owner:channel_posts':'Публікації в офіційному каналі','owner:questions':'Розклад автоматичних запитань','owner:toggle':'Доступність функцій бота','invites':'Автоматичні запрошення до гри','owner:stats':'Поточні показники бота','owner:ai':'Використання моделей та токенів','owner:overview':'Активність груп і користувачів','owner:server':'Ресурси та доступність серверів','owner:load':'Перевірка продуктивності API'};function drawTabs(){tabs.replaceChildren();['Управління','Аналітика','Система'].forEach((name,i)=>{const b=document.createElement('button');b.textContent=name;b.className=i===tab?'active':'';b.onclick=()=>{tab=i;activeSection=null;menu=rootMenu;result=rootResult;run('home')};tabs.append(b)})}drawTabs();async function run(action,extra={}){if(action==='home'){activeSection=null;menu=rootMenu;result=rootResult}clearTimeout(pollTimer);const version=++requestVersion;try{if(!activeSection)status.textContent='Завантаження…';const data=await call(action,extra);if(version!==requestVersion)return;status.textContent='';menu.replaceChildren();result.textContent=data.text||'';if(action==='home')drawTabs();if(action==='home'){homeButtons=data.buttons||[];result.textContent=''}for(const item of (action==='home'?homeButtons.filter(b=>groups[tab].includes(b.action)||(!groups.flat().includes(b.action)&&tab===2)):data.buttons||[])){const b=document.createElement('button');if(action==='home'){b.className='tile';const icon=document.createElement('span');icon.className='ico';const parts=item.label.split(' ');icon.textContent=parts.shift();const content=document.createElement('span');content.textContent=parts.join(' ');const desc=document.createElement('small');desc.className='desc';desc.textContent=descriptions[item.action]||'Перегляд та налаштування';content.append(desc);const arrow=document.createElement('span');arrow.className='arrow';arrow.textContent='⌄';b.append(icon,content,arrow)}else{b.textContent=item.label;if(item.action.startsWith('broadcast:confirm:'))b.className='primary'}if(action==='home'){const section=document.createElement('section');section.className='section';const panel=document.createElement('div');panel.className='sectionbody';panel.hidden=true;const output=document.createElement('pre');const controls=document.createElement('div');const inner=document.createElement('div');inner.className='sectioninner';const contentWrap=document.createElement('div');contentWrap.className='sectioncontent';contentWrap.append(output,controls);inner.append(contentWrap);panel.append(inner);section.append(b,panel);rootMenu.append(section);b.setAttribute('aria-expanded','false');b.onclick=()=>{if(item.action==='owner:channel_posts'){location.assign('/channel-posts');return}clearTimeout(pollTimer);++requestVersion;if(activeSection===section){panel.hidden=true;section.classList.remove('open');b.setAttribute('aria-expanded','false');activeSection=null;menu=rootMenu;result=rootResult;return}for(const old of rootMenu.querySelectorAll('.section.open')){old.classList.remove('open');old.querySelector('.sectionbody').hidden=true;old.querySelector('button').setAttribute('aria-expanded','false')}activeSection=section;section.classList.add('open');panel.hidden=false;b.setAttribute('aria-expanded','true');menu=controls;result=output;if(!output.textContent&&!controls.childNodes.length)output.textContent='Завантаження…';run(item.action)}}else if(item.action!=='home'&&item.action!=='owner:back'){b.onclick=()=>run(item.action);menu.append(b)}}if(data.load_count!==undefined){const n=document.createElement('input');n.type='number';n.min=1;n.max=1000;n.value=data.load_count;menu.append(n);const save=document.createElement('button');save.textContent='Зберегти кількість';save.onclick=()=>run('owner:load:count:'+n.value);save.className='primary';menu.append(save)}if(data.audio_upload){const f=document.createElement('input');f.type='file';f.accept='audio/*,.ogg,.opus,.m4a,.wav,.mp3';menu.append(f);const start=document.createElement('button');start.textContent='Завантажити та запустити тест';start.onclick=()=>{if(f.files[0])run('audio:upload',{file:f.files[0]})};menu.append(start)}if(data.broadcast_form){const body=document.createElement('textarea');body.placeholder='Текст оповіщення';body.maxLength=3700;body.style.cssText='width:95%;min-height:150px';menu.append(body);const kind=document.createElement('select');for(const [v,t] of [['photo','Фото'],['video','Відео'],['animation','GIF'],['audio','Аудіо']]){const o=document.createElement('option');o.value=v;o.textContent=t;kind.append(o)}const file=document.createElement('input');file.type='file';file.accept='image/*,video/*,audio/*';menu.append(kind,file);const hours=document.createElement('input');hours.type='number';hours.min=0;hours.max=720;hours.value=0;hours.placeholder='Години закріплення';const label=document.createElement('p');label.textContent='Закріплення (години, 0 — без закріплення)';menu.append(label,hours);const audience=document.createElement('select');for(const [v,t] of [['','Обери отримувачів'],['private','Лише ЛС'],['groups','Лише групи'],['both','ЛС та групи']]){const o=document.createElement('option');o.value=v;o.textContent=t;audience.append(o)}const al=document.createElement('p');al.textContent='Кому надіслати оповіщення?';menu.append(al,audience);audience.onchange=()=>{hours.disabled=audience.value==='private'};const preview=document.createElement('button');preview.textContent='Попередній перегляд';preview.onclick=()=>{if(!audience.value){status.textContent='Обери отримувачів.';return}run('broadcast:preview',{body:body.value,hours:hours.value,audience:audience.value,kind:kind.value,file:file.files[0]})};preview.className='primary';menu.append(preview)}if(data.question_values){const labels=['Початок ночі (Київ)','Кінець ночі (Київ)','Запитань за ніч','Мінімальний інтервал (хв)','Максимальний інтервал (хв)'];const fields=data.question_values.map((v,i)=>{const label=document.createElement('label');label.textContent=labels[i];const input=document.createElement('input');input.type=i<2?'time':'number';input.min=i<2?'00:00':'0';input.value=i<2?String(Math.floor(v/60)).padStart(2,'0')+':'+String(v%60).padStart(2,'0'):v;input.style.cssText='display:block;width:90%;padding:10px;margin:6px 0 12px;border-radius:8px';label.append(input);menu.append(label);return input});const save=document.createElement('button');save.textContent='Зберегти графік';save.onclick=()=>run('question:set:'+fields.map((f,i)=>i<2?Number(f.value.split(':')[0])*60+Number(f.value.split(':')[1]):f.value).join(':'));menu.append(save)}if(data.report){const details=document.createElement('details');const summary=document.createElement('summary');summary.textContent='Детальний звіт';const pre=document.createElement('pre');pre.textContent=data.report;details.append(summary,pre);menu.append(details)}if(data.poll)pollTimer=setTimeout(()=>run('owner:load'),5000);if(data.close)tg.close()}catch(e){if(version===requestVersion){if(activeSection)result.textContent='Помилка: '+e.message;else status.textContent='Помилка: '+e.message}}}run('home');</script></html>",content_type='text/html',headers={'Cache-Control':'no-store'})
    async def owner_panel_api(self, request):
        try:
            if request.content_type=='multipart/form-data':
                reader=await request.multipart()
                first=await reader.next()
                if first is None or first.name!='payload': raise ValueError()
                raw=await first.read_chunk(32768)
                if len(raw)>=32768 or await first.read_chunk(): raise ValueError()
                payload=json.loads(raw)
                user,_=self.authenticate(payload['initData'])
                if user['id']!=int(os.environ['OWNER_ID']): raise web.HTTPForbidden()
                if payload.get('action') not in ('broadcast:preview','audio:upload'): raise ValueError()
                part=await reader.next()
                if part is None or part.name!='media': raise ValueError()
                data=bytearray()
                while True:
                    chunk=await part.read_chunk(65536)
                    if not chunk: break
                    data.extend(chunk)
                    if len(data)>10*1024*1024: raise web.HTTPRequestEntityTooLarge(max_size=10*1024*1024,actual_size=len(data))
                payload['_media']=bytes(data)
                payload['_filename']=Path(part.filename or 'media').name[:120]
            else:
                payload=await request.json()
                payload.pop('_media',None)
                payload.pop('_filename',None)
            user,_=self.authenticate(payload['initData'])
        except Exception:
            raise web.HTTPUnauthorized()
        if user['id']!=int(os.environ['OWNER_ID']):
            raise web.HTTPForbidden()
        action=payload.get('action')
        if not isinstance(action,str) or len(action)>100:
            raise web.HTTPBadRequest()
        return web.json_response(await self.owner_panel_action(action,payload))

    async def channel_posts_page(self, request):
        return web.FileResponse(Path(__file__).with_name('nebulla_channel_posts.html'),headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

    async def channel_posts_api(self, request):
        from nebulla_channel_posts import handle
        return await handle(self,request)

    async def owner_chats_page(self, request):
        return web.FileResponse(Path(__file__).with_name('nebulla_owner_chats.html'),headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

    async def owner_chats_api(self, request):
        import asyncio
        import sqlite3
        from contextlib import closing
        try:
            payload=await request.json()
            user,_=self.authenticate(payload['initData'],max_age=12*3600)
        except Exception:
            raise web.HTTPUnauthorized() from None
        if user['id']!=self.owner_id:
            raise web.HTTPForbidden()
        with closing(sqlite3.connect('state.db',timeout=5)) as db:
            ids=[row[0] for row in db.execute('SELECT chat FROM publication_membership WHERE present=1 AND chat<0 ORDER BY chat')]
        sem=asyncio.Semaphore(5)
        async def group(chat):
            async with sem:
                try:
                    info=await asyncio.wait_for(self.bot.get_chat(chat),5)
                    if info.type not in ('group','supergroup'): return None
                    member=await asyncio.wait_for(self.bot.get_chat_member(chat,self.bot.id),5)
                    if member.status in ('left','kicked') or (member.status=='restricted' and not member.is_member): return None
                    count=await asyncio.wait_for(self.bot.get_chat_member_count(chat),5)
                    link='https://t.me/'+info.username if info.username else info.invite_link
                    if not link and str(chat).startswith('-100'):
                        link='https://t.me/c/'+str(chat)[4:]
                    return dict(id=str(chat),title=info.title or str(chat),count=count,link=link)
                except Exception:
                    return dict(id=str(chat),title=str(chat),count=None,link=None,unavailable=True)
        rows=[r for r in await asyncio.gather(*(group(chat) for chat in ids)) if r is not None]
        rows.sort(key=lambda r:r['title'].casefold())
        return web.json_response({'rows':rows},headers={'Cache-Control':'no-store'})

    async def chat_manager_page(self, request):
        return web.FileResponse(Path(__file__).with_name('nebulla_chat_manager.html'),headers={'Cache-Control':'no-store'})

    async def chat_manager_api(self, request):
        import sqlite3
        from nebulla_chat_migration import resolve_chat
        try:
            payload=await request.json()
            # Signed initData is still required; privileged membership is checked on every request.
            user,_=self.authenticate(payload['initData'], max_age=12*3600)
        except Exception:
            raise web.HTTPUnauthorized() from None
        uid=user['id']
        try: chat=resolve_chat(int(payload['chat']))
        except (ValueError,TypeError,KeyError): raise web.HTTPBadRequest()
        readonly = payload.get('view') == 1
        action=payload.get('action','get')
        if readonly:
            if uid != self.owner_id or action not in ('get','join_sync','join_history','join_photo') or chat>=0:
                raise web.HTTPForbidden()
            with sqlite3.connect('state.db',timeout=5) as conn:
                known=conn.execute('SELECT 1 FROM publication_membership WHERE chat=? AND present=1',(chat,)).fetchone()
            if not known: raise web.HTTPForbidden()
            member=await self.bot.get_chat_member(chat,self.bot.id)
            if member.status in ('left','kicked') or (member.status=='restricted' and not member.is_member):
                raise web.HTTPForbidden()
        try:
            if not readonly and not await self.chat_manager_allowed(uid,chat): raise web.HTTPForbidden()
        except ChatOwnerCheckUnavailable:
            return web.json_response({'error':'Telegram тимчасово не підтверджує права власника. Повторіть спробу.'},status=503)
        from nebulla_admin_levels import enabled, command_levels, command_defaults, command_categories, minimum_level, set_command_levels, command_variants
        if action in ('punishment_defaults','punishment_defaults_save'):
            if readonly or not enabled(chat): raise web.HTTPForbidden()
            from nebulla_test_moderation import punishment_defaults, set_punishment_defaults
            if action=='punishment_defaults_save':
                try: set_punishment_defaults(chat,payload.get('settings'))
                except ValueError as exc: return web.json_response({'error':str(exc)},status=400)
            return web.json_response({'settings':punishment_defaults(chat)})
        if action in ('warn_settings','warn_settings_save'):
            if readonly or not enabled(chat): raise web.HTTPForbidden()
            from nebulla_test_moderation import warn_settings, set_warn_settings
            if action=='warn_settings_save':
                try: set_warn_settings(payload.get('settings'),chat)
                except ValueError as exc: return web.json_response({'error':str(exc)},status=400)
            return web.json_response({'settings':warn_settings(chat)})
        if action in ('command_levels','command_level_set','command_levels_save'):
            if readonly or not enabled(chat): raise web.HTTPForbidden()
            if action!='command_levels':
                try:
                    changes=payload.get('changes') if action=='command_levels_save' else {payload.get('key'):payload.get('value')}
                    set_command_levels(uid,changes,chat)
                except (ValueError,TypeError) as exc: return web.json_response({'error':str(exc)},status=400)
            defaults=command_defaults()
            return web.json_response({'levels':command_levels(chat),'defaults':defaults,'categories':command_categories(),'variants':command_variants(),'minimums':{k:minimum_level(k) for k in defaults}})
        action=payload.get('action','get')
        key=payload.get('key')
        value=payload.get('value')
        import nebulla_join_protection as protection
        from smart_moderation import TEST_CHAT as SMART_CHAT, SMART_DEFAULTS
        if action=='set' and key in SMART_DEFAULTS:
            if readonly or chat!=SMART_CHAT: raise web.HTTPForbidden()
            if type(value) is not int or (key=='smartmod_action' and value not in (1,2,3)) or (key=='smartmod_minutes' and not 1<=value<=1440) or (key=='smartmod_threshold' and not 10<=value<=100): raise web.HTTPBadRequest()
        if action in ('join_sync', 'join_history', 'join_photo', 'join_preview', 'join_ban'):
            from nebulla_join_history import handle
            return await handle(self.bot, chat, payload, uid)
        if action in ('approve_all', 'decline_all'):
            try:
                result = await protection.process_requests(self.bot, chat, approve=action == 'approve_all')
            except PermissionError:
                return web.json_response({'error': 'Надайте боту право запрошувати користувачів.'}, status=409)
            return web.json_response(result)
        if action == 'set' and key in protection.DEFAULTS:
            bot_member = await self.bot.get_chat_member(chat, self.bot.id)
            if key == 'captcha' and value and (await self.bot.get_chat(chat)).type != 'supergroup':
                return web.json_response({'error': 'CAPTCHA з карантином доступна у супергрупах Telegram.'}, status=409)
            rights = {
                'raid_ban': ('can_restrict_members',),
                'lock_join': ('can_restrict_members',) if value else (),
                'restrict_approvals': ('can_invite_users', 'can_restrict_members'),
            }.get(key, ())
            if key == 'captcha' and value:
                rights = ('can_restrict_members',)
            if bot_member.status not in ('creator', 'administrator') or any(
                not protection.permitted(bot_member, right) for right in rights
            ):
                return web.json_response({'error': 'Надайте боту необхідні права адміністратора.'}, status=409)
            if key == 'approval_admins':
                if not isinstance(value, list) or len(value) > 50 or any(type(i) is not int for i in value):
                    raise web.HTTPBadRequest()
                admins = await self.bot.get_chat_administrators(chat)
                valid = {
                    item.user.id for item in admins
                    if not item.user.is_bot and item.status == 'administrator'
                    and protection.permitted(item, 'can_invite_users')
                }
                if not set(value) <= valid:
                    raise web.HTTPBadRequest()
                value = ','.join(map(str, sorted(set(value))))
            else:
                lo, hi = protection.RANGES[key]
                if type(value) is not int or not lo <= value <= hi:
                    raise web.HTTPBadRequest()
        if action=='set' and key in ('antispam','antiads','ad_platforms','spam_rate','spam_seconds','spam_mute_minutes','ads_warn_limit','ads_mute_minutes'):
            me=await self.bot.get_me()
            bot_member=await self.bot.get_chat_member(chat,me.id)
            missing=[]
            if bot_member.status!='creator':
                if bot_member.status!='administrator' or not getattr(bot_member,'can_delete_messages',False): missing.append('видаляти повідомлення')
                if bot_member.status!='administrator' or not getattr(bot_member,'can_restrict_members',False): missing.append('обмежувати учасників')
            if missing:
                return web.json_response({'error':'Надайте боту права адміністратора: '+', '.join(missing)+'. Після цього повторіть дію.'},status=409)
        if action=='set' and key=='welcome_photo' and value:
            import base64, io
            from PIL import Image
            try:
                raw=base64.b64decode(value,validate=True)
                if len(raw)>600000: raise ValueError()
                with Image.open(io.BytesIO(raw)) as im:
                    if im.width*im.height>20000000: raise ValueError()
                    im.thumbnail((1280,1280))
                    folder=Path('chat_manager_photos')
                    folder.mkdir(exist_ok=True)
                    im.convert('RGB').save(folder/(str(chat)+'.jpg'),format='JPEG',quality=85)
                value='local:photo'
            except Exception:
                raise web.HTTPBadRequest() from None
        with sqlite3.connect('state.db',timeout=10) as c:
            c.execute('CREATE TABLE IF NOT EXISTS social_top_disabled (chat INTEGER PRIMARY KEY)')
            c.execute('CREATE TABLE IF NOT EXISTS social_top_settings (chat INTEGER PRIMARY KEY,ttl INTEGER NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS icebreaker_settings (chat INTEGER PRIMARY KEY,enabled INTEGER NOT NULL,next_at REAL NOT NULL,last_question TEXT)')
            c.execute('CREATE TABLE IF NOT EXISTS chat_manager_log (id INTEGER PRIMARY KEY,chat INTEGER,uid INTEGER,key TEXT,value TEXT,at INTEGER)')
            c.execute('CREATE TABLE IF NOT EXISTS chat_manager_disabled (chat INTEGER,key TEXT,PRIMARY KEY(chat,key))')
            c.execute('CREATE TABLE IF NOT EXISTS morning_disabled (chat INTEGER PRIMARY KEY)')
            c.execute('CREATE TABLE IF NOT EXISTS text_trigger_settings (chat INTEGER,kind TEXT,PRIMARY KEY(chat,kind))')
            c.execute('CREATE TABLE IF NOT EXISTS chat_manager_options (chat INTEGER,key TEXT,value TEXT,PRIMARY KEY(chat,key))')
            if 'actor' not in {row[1] for row in c.execute('PRAGMA table_info(chat_manager_log)')}:
                c.execute('ALTER TABLE chat_manager_log ADD COLUMN actor TEXT')
            defaults={'welcome_enabled':1,'join_notice_enabled':1,'audio_min':0,'welcome_text':'','welcome_topic':0,'welcome_photo':'','welcome_button_text':'','welcome_button_url':'','antispam':0,'antiads':0,'ad_platforms':'telegram,discord','spam_rate':5,'spam_seconds':10,'spam_mute_minutes':1,'ads_warn_limit':3,'ads_mute_minutes':10}
            defaults.update(protection.DEFAULTS)
            if chat==SMART_CHAT: defaults.update(SMART_DEFAULTS)
            if action=='set':
                if key in SMART_DEFAULTS and chat==SMART_CHAT:
                    c.execute('INSERT OR REPLACE INTO chat_manager_options VALUES (?,?,?)',(chat,key,str(value)))
                elif key in protection.DEFAULTS:
                    c.execute('INSERT OR REPLACE INTO chat_manager_options VALUES (?,?,?)', (chat, key, str(value)))
                elif key in ('ai_reply','ai_voice') and type(value) is bool:
                    kind=key.removeprefix('ai_')
                    if value: c.execute('INSERT OR IGNORE INTO text_trigger_settings VALUES (?,?)',(chat,kind))
                    else: c.execute('DELETE FROM text_trigger_settings WHERE chat=? AND kind=?',(chat,kind))
                elif key=='ad_platforms':
                    from nebulla_chat_flags import AD_DOMAINS
                    if not isinstance(value,str) or len(value)>512 or any(k not in AD_DOMAINS and k!='all' for k in value.split(',') if k): raise web.HTTPBadRequest()
                    c.execute('INSERT OR REPLACE INTO chat_manager_options VALUES (?,?,?)',(chat,key,value))
                elif key in ('welcome_enabled','join_notice_enabled','welcome_topic','antispam','antiads','spam_rate','spam_seconds','spam_mute_minutes','ads_warn_limit','ads_mute_minutes','welcome_photo','welcome_button_text','welcome_button_url'):
                    ranges={'welcome_enabled':(0,1),'join_notice_enabled':(0,1),'welcome_topic':(0,2147483647),'antispam':(0,1),'antiads':(0,1),'spam_rate':(2,120),'spam_seconds':(1,60),'ads_warn_limit':(1,20),'spam_mute_minutes':(1,1440),'ads_mute_minutes':(1,1440)}
                    if key in ranges:
                        lo,hi=ranges[key]
                        if type(value) is not int or not lo<=value<=hi: raise web.HTTPBadRequest()
                    elif not isinstance(value,str) or len(value)>512: raise web.HTTPBadRequest()
                    elif key=='welcome_button_url' and value and not value.startswith('https://'): raise web.HTTPBadRequest()
                    c.execute('INSERT OR REPLACE INTO chat_manager_options VALUES (?,?,?)',(chat,key,str(value)))
                elif (key=='audio_min' and type(value) is int and 0<=value<=60) or (key=='welcome_text' and isinstance(value,str) and len(value)<=1000):
                    c.execute('INSERT OR REPLACE INTO chat_manager_options VALUES (?,?,?)',(chat,key,str(value)))
                elif key in ('voice','circle','mafia') and type(value) is bool:
                    if value: c.execute('DELETE FROM chat_manager_disabled WHERE chat=? AND key=?',(chat,key))
                    else: c.execute('INSERT OR IGNORE INTO chat_manager_disabled VALUES (?,?)',(chat,key))
                elif key=='rp' and type(value) is bool:
                    from nebulla_rp import put
                    put('disabled:'+str(chat),int(not value))
                elif key in ('ai','questions','top') and type(value) is bool:
                    if key=='ai':
                        if value:
                            c.execute('DELETE FROM text_disabled WHERE chat=?',(chat,))
                            c.execute('INSERT OR IGNORE INTO text_groups VALUES (?)',(chat,))
                            c.execute('INSERT OR IGNORE INTO text_notices VALUES (?)',(chat,))
                        else:
                            c.execute('INSERT OR IGNORE INTO text_disabled VALUES (?)',(chat,))
                            c.execute('DELETE FROM text_groups WHERE chat=?',(chat,))
                            for table in ('chat_history','text_dialogue_turns','icebreaker_turns'):
                                if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                                    c.execute(f'DELETE FROM {table} WHERE chat=?',(chat,))
                    elif key=='questions':
                        c.execute('INSERT INTO icebreaker_settings VALUES (?,?,?,NULL) ON CONFLICT(chat) DO UPDATE SET enabled=excluded.enabled,next_at=CASE WHEN icebreaker_settings.enabled=excluded.enabled THEN icebreaker_settings.next_at ELSE excluded.next_at END',(chat,int(value),time.time()+300))
                    elif value: c.execute('DELETE FROM social_top_disabled WHERE chat=?',(chat,))
                    else: c.execute('INSERT OR IGNORE INTO social_top_disabled VALUES (?)',(chat,))
                elif key=='top_ttl' and type(value) is int and (value==0 or 5<=value<=3600):
                    c.execute('INSERT INTO social_top_settings VALUES (?,?) ON CONFLICT(chat) DO UPDATE SET ttl=excluded.ttl',(chat,value))
                else: raise web.HTTPBadRequest()
                actor=('@'+user['username']) if user.get('username') else ' '.join(filter(None,[user.get('first_name'),user.get('last_name')]))
                c.execute('INSERT INTO chat_manager_log(chat,uid,key,value,at,actor) VALUES (?,?,?,?,?,?)',(chat,uid,key,str(value),int(time.time()),actor))
            elif action!='get': raise web.HTTPBadRequest()
            q=c.execute('SELECT enabled FROM icebreaker_settings WHERE chat=?',(chat,)).fetchone()
            ttl=c.execute('SELECT ttl FROM social_top_settings WHERE chat=?',(chat,)).fetchone()
            settings={'ai':not bool(c.execute('SELECT 1 FROM text_disabled WHERE chat=?',(chat,)).fetchone()),'questions':bool(q and q[0]),'top':not bool(c.execute('SELECT 1 FROM social_top_disabled WHERE chat=?',(chat,)).fetchone()),'top_ttl':ttl[0] if ttl else 20}
            from nebulla_rp import setting
            settings['rp']=not bool(setting('disabled:'+str(chat)))
            for k in ('voice','circle','mafia'):
                settings[k]=not bool(c.execute('SELECT 1 FROM chat_manager_disabled WHERE chat=? AND key=?',(chat,k)).fetchone())
            for k,v in defaults.items():
                row=c.execute('SELECT value FROM chat_manager_options WHERE chat=? AND key=?',(chat,k)).fetchone()
                settings[k]=(int(row[0]) if type(v) is int else row[0]) if row else v
            protection.normalize_modes(settings)
            for k in ('reply','voice'):
                settings['ai_'+k]=bool(c.execute('SELECT 1 FROM text_trigger_settings WHERE chat=? AND kind=?',(chat,k)).fetchone())
            logs=[dict(uid=x[0],key=x[1],value=x[2],at=x[3],actor=x[4]) for x in c.execute('SELECT uid,key,value,at,actor FROM chat_manager_log WHERE chat=? ORDER BY id DESC LIMIT 300',(chat,))]
        actors={}
        for entry in logs:
            if entry['actor']: continue
            who=entry['uid']
            if who not in actors:
                try:
                    u=(await self.bot.get_chat_member(chat,who)).user
                    actors[who]='@'+u.username if u.username else u.full_name
                except Exception:
                    actors[who]='Невідомий адміністратор'
            entry['actor']=actors[who]
        group=await self.bot.get_chat(chat)
        linked_id=getattr(group,'linked_chat_id',None) or 0
        linked_title=''
        if linked_id:
            try: linked_title=(await self.bot.get_chat(linked_id)).title or ''
            except Exception: pass
        me=await self.bot.get_me()
        member=await self.bot.get_chat_member(chat,me.id)
        permissions={k:bool(getattr(member,k,False)) or member.status=='creator' for k in ('can_delete_messages','can_restrict_members','can_manage_topics','can_pin_messages','can_invite_users')}
        from zoneinfo import ZoneInfo
        import datetime
        midnight=int(datetime.datetime.now(ZoneInfo('Europe/Kyiv')).replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
        with sqlite3.connect('state.db',timeout=5) as c:
            def metric(sql,params):
                try: return c.execute(sql,params).fetchone()[0]
                except sqlite3.OperationalError: return None
            stats={'active_all':metric('SELECT COUNT(DISTINCT author) FROM social_messages WHERE chat=?',(chat,)),'messages':metric('SELECT COUNT(*) FROM social_messages WHERE chat=? AND at>=?',(chat,midnight)),'audio':metric("SELECT COUNT(*) FROM mini_events WHERE chat=? AND at>=? AND kind='audio'",(chat,midnight))}
            today=datetime.datetime.now(ZoneInfo('Europe/Kyiv')).date()
            history=[]
            for offset in range(29,-1,-1):
                day=today-datetime.timedelta(days=offset)
                start=int(datetime.datetime.combine(day,datetime.time.min,ZoneInfo('Europe/Kyiv')).timestamp())
                end=int(datetime.datetime.combine(day+datetime.timedelta(days=1),datetime.time.min,ZoneInfo('Europe/Kyiv')).timestamp())
                history.append({'day':day.isoformat(),'messages':metric('SELECT COUNT(*) FROM social_messages WHERE chat=? AND at>=? AND at<?',(chat,start,end)),'active':metric('SELECT COUNT(DISTINCT author) FROM social_messages WHERE chat=? AND at>=? AND at<?',(chat,start,end)),'audio':metric("SELECT COUNT(*) FROM mini_events WHERE chat=? AND at>=? AND at<? AND kind='audio'",(chat,start,end))})
        stats['active_today']=history[-1]['active']
        stats['active_yesterday']=history[-2]['active']
        admins = []
        if settings['restrict_approvals'] and permissions['can_invite_users'] and permissions['can_restrict_members']:
            try:
                admins = [
                    {'id': item.user.id, 'name': item.user.full_name}
                    for item in await self.bot.get_chat_administrators(chat)
                    if not item.user.is_bot and item.status == 'administrator'
                    and protection.permitted(item, 'can_invite_users')
                ]
            except TelegramAPIError:
                logging.exception('Could not load approval administrators for chat %s', chat)
        join_protection = {'pending': protection.pending_count(chat), 'admins': admins, 'captcha_supported': group.type == 'supergroup'}
        return web.json_response({'command_levels_available':enabled(chat) and not readonly,'readonly':readonly,'title':group.title,'settings':settings,'logs':logs,'stats':stats,'history':history,'permissions':permissions,'bot_status':str(member.status),'join_protection':join_protection,'linked_channel':{'id':linked_id,'title':linked_title,'trusted_id':linked_id}},headers={'Cache-Control':'no-store'})

    async def marriage_page(self, request):
        return web.FileResponse(Path(__file__).with_name('nebulla_marriage.html'), headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

    async def marriage_api(self, request):
        from nebulla_rp import CHAT, db
        try:
            payload = await request.json()
            user, fields = self.authenticate(payload['initData'])
        except Exception:
            raise web.HTTPUnauthorized() from None
        uid = user['id']
        param=fields.get('start_param','')
        try:
            chat_id=CHAT if param=='marriage' else int(param.removeprefix('marriage_')) if param.startswith('marriage_') else 0
        except ValueError:
            raise web.HTTPForbidden()
        if chat_id>=0 or not await self.is_group_member(chat_id,uid):
            raise web.HTTPForbidden()
        return await self.marriage_action(uid, payload, chat_id)

    async def marriage_split(self,a,b,created):
        await self.marriage_order_schema()
        wallet=-int.from_bytes(hashlib.sha256(f'{a}:{b}:{created}'.encode()).digest()[:7],'big')-1
        ref=f'marriage-split:{wallet}'
        await self.query("""WITH funds AS MATERIALIZED (
            SELECT COALESCE(SUM(delta),0) AS n FROM social_ledger WHERE uid=?
        ), eligible AS MATERIALIZED (
            SELECT n FROM funds WHERE n>0 AND NOT EXISTS (SELECT 1 FROM social_ledger WHERE uid=? AND ref=?)
        ) INSERT INTO social_ledger(uid,ref,item,delta)
        SELECT ?,?,'marriage-split',-n FROM eligible
        UNION ALL SELECT ?,?,'marriage-split',n/2 FROM eligible
        UNION ALL SELECT ?,?,'marriage-split',n-n/2 FROM eligible""",(wallet,wallet,ref,wallet,ref,a,ref,b,ref))

    def marriage_chat(self,a,b,created=None):
        from nebulla_rp import db, CHAT
        with db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS marriage_chats (a INTEGER,b INTEGER,created INTEGER,chat_id INTEGER,PRIMARY KEY(a,b,created))')
            if created is None:
                row=c.execute('SELECT g.chat_id FROM marriage_chats g JOIN marriages m ON (g.a,g.b,g.created)=(m.a,m.b,m.created) WHERE g.a=? AND g.b=?',(a,b)).fetchone()
            else:
                row=c.execute('SELECT chat_id FROM marriage_chats WHERE a=? AND b=? AND created=?',(a,b,created)).fetchone()
        return row[0] if row else CHAT

    async def marriage_divorce(self,uid,created,announce=True,chat_id=None):
        from nebulla_rp import db, link, CHAT
        async with self.marriage_lock:
            with db() as c:
                row=c.execute('SELECT a,b,an,bn,created FROM marriages WHERE (a=? OR b=?) AND created=? AND chat_id=?',(uid,uid,created,chat_id)).fetchone()
            if not row: return False
            a,b,an,bn,created=row
            key=(a,b,created)
            await self.marriage_split(*key)
            with db() as c:
                c.execute('DELETE FROM marriages WHERE a=? AND b=? AND created=?',key)
                c.execute('CREATE TABLE IF NOT EXISTS marriage_meta (a INTEGER,b INTEGER,created INTEGER,xp INTEGER DEFAULT 0,va INTEGER DEFAULT 0,vb INTEGER DEFAULT 0,ba INTEGER DEFAULT -1,bb INTEGER DEFAULT -1,PRIMARY KEY(a,b,created))')
                c.execute('DELETE FROM marriage_meta WHERE a=? AND b=? AND created=?',key)
            actor=link(uid,an if uid==a else bn,notify=True)
            partner=link(b,bn,notify=True) if uid==a else link(a,an,notify=True)
            message=f'💔 <b>Історія кохання добігла кінця...</b>\n\nНа жаль, {actor} вирішив(-ла) подати на розлучення з {partner}.\n\n💍 Їхній шлюб офіційно розірвано.\n🪐 Спільний баланс розподілено навпіл.\n\nНехай кожен знайде своє щастя.'
        if announce:
            try:
                await self.bot.send_message(self.marriage_chat(a,b,created),message,parse_mode='HTML')
            except Exception:
                import logging
                logging.exception('Marriage divorce announcement failed')
        return message

    async def marriage_order_schema(self):
        await self.query('CREATE TABLE IF NOT EXISTS marriage_orders (payload TEXT PRIMARY KEY, buyer INTEGER, wallet INTEGER, stars INTEGER, coins INTEGER, created INTEGER, a INTEGER,b INTEGER,married INTEGER)')
        await self.query('CREATE TABLE IF NOT EXISTS social_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT,uid INTEGER NOT NULL,ref TEXT,item TEXT,delta INTEGER NOT NULL,UNIQUE(uid,ref))')

    async def marriage_checkout(self,q):
        from nebulla_rp import db
        await self.marriage_order_schema()
        rows=await self.query('SELECT * FROM marriage_orders WHERE payload=?',(q.invoice_payload,))
        o=rows[0] if rows else None
        ok=bool(o and o['buyer']==q.from_user.id and q.currency=='XTR' and q.total_amount==o['stars'] and time.time()-o['created']<86400)
        if ok:
            with db() as c:
                ok=bool(c.execute('SELECT 1 FROM marriages WHERE a=? AND b=? AND created=?',(o['a'],o['b'],o['married'])).fetchone())
        await q.answer(ok=ok,error_message=None if ok else 'Рахунок недійсний. Створи новий.')

    async def marriage_announce(self,a,b,an,bn,uid,detail,sku=None,*,created):
        from nebulla_rp import link
        key=(a,b,created)
        batch=self.marriage_batches.setdefault(key,{'lines':[],'photos':[],'task':None})
        batch['chat_id']=self.marriage_chat(a,b,created)
        batch['header']=f'💍 {link(a,an)} та {link(b,bn)}'
        batch['lines'].append((link(uid,an if uid==a else bn),detail))
        if sku: batch['photos'].append(sku)
        if batch['task']: batch['task'].cancel()
        batch['task']=asyncio.create_task(self.marriage_batch_wait(key,batch))

    async def marriage_batch_wait(self,key,batch):
        await asyncio.sleep(15)
        if self.marriage_batches.get(key) is batch:
            self.marriage_batches.pop(key)
            await self.marriage_batch_send(batch)

    async def marriage_batch_send(self,batch):
        from nebulla_rp import CHAT
        from aiogram.types import BufferedInputFile, InputMediaPhoto
        from zipfile import ZipFile
        from PIL import Image
        from io import BytesIO
        header=batch['header']
        chunks=[]
        groups={}
        for actor,detail in batch['lines']:
            detail=detail.replace(' Вітаємо з покупкою! 🎉','')
            for prefix,replacement in (
                ('Здано в оренду: ','здав(-ла) в оренду '),
                ('Оренда: ','здав(-ла) в оренду '),
                ('Оренду припинено: ','припинив(-ла) оренду: '),
            ):
                if detail.startswith(prefix):
                    detail=replacement+detail[len(prefix):]
                    break
            groups.setdefault(actor,[]).append(detail)
        current=header
        for actor,details in groups.items():
            heading=f'\n\n{actor} <b>виконав(-ла) такі дії:</b>\n'
            block=''
            for detail in details:
                line='• '+detail.rstrip('.')+'.\n'
                if len(current)+len(heading)+len(block)+len(line)>3400:
                    if block: current+=heading+'<blockquote>'+block.rstrip()+'</blockquote>'
                    chunks.append(current)
                    current=header
                    block=''
                block+=line
            if block: current+=heading+'<blockquote>'+block.rstrip()+'</blockquote>'
        chunks.append(current)
        photos=[]
        for sku in dict.fromkeys(batch['photos']):
            try:
                with ZipFile(Path(__file__).with_name('family_shop_webp.zip')) as archive:
                    data=archive.read(sku+'.webp')
                out=BytesIO()
                with Image.open(BytesIO(data)) as im:
                    im.convert('RGB').save(out,format='JPEG',quality=90)
                photos.append(BufferedInputFile(out.getvalue(),filename=sku+'.jpg'))
            except Exception:
                logging.exception('Marriage batch photo failed')
        try:
            caption=chunks[0] if len(chunks)==1 and len(chunks[0])<=950 else None
            if photos:
                for i in range(0,len(photos),10):
                    group=photos[i:i+10]
                    cap=caption if i==0 else None
                    if len(group)==1:
                        await self.bot.send_photo(batch['chat_id'],group[0],caption=cap,parse_mode='HTML')
                    else:
                        await self.bot.send_media_group(batch['chat_id'],[InputMediaPhoto(media=p,caption=cap if j==0 else None,parse_mode='HTML') for j,p in enumerate(group)])
            if not photos or caption is None:
                for chunk in chunks:
                    await self.bot.send_message(batch['chat_id'],chunk,parse_mode='HTML',disable_web_page_preview=True)
        except Exception:
            logging.exception('Marriage batch announcement failed')

    async def marriage_paid(self,m):
        from nebulla_rp import db
        p=m.successful_payment
        async with self.marriage_lock:
            await self.marriage_order_schema()
            rows=await self.query('SELECT * FROM marriage_orders WHERE payload=?',(p.invoice_payload,))
            o=rows[0] if rows else None
            if not o or not m.from_user or o['buyer']!=m.from_user.id or p.currency!='XTR' or p.total_amount!=o['stars']:
                return await m.answer('Не вдалося зіставити платіж. /paysupport')
            with db() as c:
                pair=c.execute('SELECT an,bn FROM marriages WHERE a=? AND b=? AND created=?',(o['a'],o['b'],o['married'])).fetchone()
                active=bool(pair)
            target=o['wallet'] if active else o['buyer']
            rows=await self.query("""INSERT INTO social_ledger(uid,ref,item,delta)
                SELECT ?,?,'marriage-stars',? WHERE NOT EXISTS (SELECT 1 FROM social_ledger WHERE ref=?) RETURNING id""",(target,'stars:'+p.telegram_payment_charge_id,o['coins'],'stars:'+p.telegram_payment_charge_id))
        if rows and active:
            await self.marriage_announce(o['a'],o['b'],pair[0],pair[1],o['buyer'],f"поповнив(-ла) баланс шлюбу на <b>{o['coins']} N-Coins</b> за {o['stars']} ⭐.",created=o['married'])
        if rows: await m.answer(f'⭐ Зараховано {o["coins"]} N-Coins '+('на баланс шлюбу.' if active else 'на особистий баланс: шлюб уже розірвано.'))

    RENT_RATES = {"golf":15,"bmw":45,"mercedes":80,"porsche":140,"lamborghini":300,"bugatti":600,"flat":35,"house":90,"villa":240,"mansion":500,"palace":1100,"boat":90,"motor":200,"super":650,"mega":1400}

    async def rent_schema(self):
        await self.query('CREATE TABLE IF NOT EXISTS marriage_rent (wallet INTEGER, sku TEXT, qty INTEGER NOT NULL, since INTEGER NOT NULL, PRIMARY KEY(wallet,sku))')

    async def rent_loop(self):
        from datetime import datetime, time as dt_time, timedelta
        from zoneinfo import ZoneInfo
        from nebulla_rp import db, CHAT, link
        zone=ZoneInfo('Europe/Kyiv')
        while True:
            try:
                now=datetime.now(zone)
                due=datetime.combine(now.date(),dt_time(12),zone)
                if now>=due:
                    async with self.marriage_lock:
                        await self.rent_schema()
                        with db() as conn:
                            pairs=conn.execute('SELECT a,b,an,bn,created FROM marriages').fetchall()
                        for a,b,an,bn,created in pairs:
                            wallet=-int.from_bytes(hashlib.sha256(f'{a}:{b}:{created}'.encode()).digest()[:7],'big')-1
                            rents=await self.query('SELECT sku,qty FROM marriage_rent WHERE wallet=? AND since<=?',(wallet,int(due.timestamp())))
                            total=sum(self.RENT_RATES.get(x['sku'],0)*x['qty'] for x in rents)
                            if total<=0: continue
                            rows=await self.query("INSERT OR IGNORE INTO social_ledger(uid,ref,item,delta) VALUES (?,?,'marriage-rent',?) RETURNING id",(wallet,'rent:'+now.date().isoformat(),total))
                            if rows:
                                try:
                                    await self.bot.send_message(self.marriage_chat(a,b,created),f'🏠 {link(a,an)} та {link(b,bn)} отримали <b>{total} N-Coins</b> від оренди майна на баланс шлюбу.',parse_mode='HTML',disable_web_page_preview=True)
                                except Exception:
                                    logging.exception('Rent notification failed')
            except Exception:
                logging.exception('Marriage rent payout failed')
            await asyncio.sleep(20)

    async def marriage_action(self, uid, payload, chat_id):
        from nebulla_rp import db
        action=payload.get('action','get')
        catalog={'pets':('Домашня тварина',100),'children':('Віртуальна дитина',200),'cars':('Автомобіль',500),'homes':('Будинок',1000),'yachts':('Яхта',2500)}
        products={
            'hamster':('pets','🐹 Хом’як',100,0),'cat':('pets','🐈 Кіт',250,0),'dog':('pets','🐕 Собака',350,1),'parrot':('pets','🦜 Папуга',500,2),'husky':('pets','🐕 Хаскі',900,4),'horse':('pets','🐎 Кінь',2000,8),
            'golf':('cars','🚗 Volkswagen Golf',500,1),'bmw':('cars','🚙 BMW M5',1500,3),'mercedes':('cars','🚘 Mercedes S-Class',2500,4),'porsche':('cars','🏎️ Porsche 911',4000,6),'lamborghini':('cars','🏎️ Lamborghini',8000,8),'bugatti':('cars','🏎️ Bugatti Chiron',15000,10),
            'flat':('homes','🏢 Квартира',1000,1),'house':('homes','🏠 Будинок',2500,3),'villa':('homes','🏡 Вілла',6000,5),'mansion':('homes','🏰 Особняк',12000,8),'palace':('homes','🏰 Палац',25000,10),
            'boat':('yachts','⛵ Вітрильна яхта',2500,5),'motor':('yachts','🛥️ Моторна яхта',5000,7),'super':('yachts','🛳️ Суперяхта',15000,9),'mega':('yachts','🛳️ Мегаяхта',30000,10)}
        capacities=[(1,0,0,0,0),(2,1,1,1,0),(3,2,1,1,0),(4,2,2,1,0),(5,3,3,2,0),(6,3,4,2,1),(7,4,5,3,1),(8,4,6,3,2),(10,5,8,4,3),(12,6,10,5,4),(15,8,15,7,5)]
        if action not in ('get','show','hide','boost','paid_boost','divorce','buy','deposit','invoice','rent'):
            raise web.HTTPBadRequest()
        now=int(time.time())
        cooldown=39600
        notice=''
        await self.query('CREATE TABLE IF NOT EXISTS social_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, ref TEXT, item TEXT, delta INTEGER NOT NULL, UNIQUE(uid,ref))')
        with db() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS marriage_meta (a INTEGER,b INTEGER,created INTEGER,xp INTEGER DEFAULT 0,va INTEGER DEFAULT 0,vb INTEGER DEFAULT 0,ba INTEGER DEFAULT -1,bb INTEGER DEFAULT -1,PRIMARY KEY(a,b,created))')
            row=conn.execute('SELECT a,b,an,bn,created FROM marriages WHERE chat_id=? AND (a=? OR b=?)',(chat_id,uid,uid)).fetchone()
            if not row: return web.json_response({'message':'Ти не перебуваєш у шлюбі.'})
            a,b,an,bn,created=row
            key=(a,b,created)
            where=' WHERE a=? AND b=? AND created=?'
            conn.execute('INSERT OR IGNORE INTO marriage_meta(a,b,created) VALUES (?,?,?)',key)

            vcol,bcol=('va','ba') if uid==a else ('vb','bb')
            if action in ('show','hide'):
                conn.execute('UPDATE marriage_meta SET '+vcol+'=?'+where,(int(action=='show'),*key))
            xp,va,vb,ba,bb=conn.execute('SELECT xp,va,vb,ba,bb FROM marriage_meta'+where,key).fetchone()
        if action=='divorce':
            changed=await self.marriage_divorce(uid,created,chat_id=chat_id)
            return web.json_response({'message':'Шлюб розірвано. Баланс розподілено навпіл.' if changed else 'Шлюб уже не існує.'})
        # A negative synthetic ledger owner isolates each marriage from personal balances.
        import hashlib
        wallet=-int.from_bytes(hashlib.sha256(f'{a}:{b}:{created}'.encode()).digest()[:7],'big')-1
        if action=='invoice':
            from aiogram.types import LabeledPrice
            import secrets
            packages={10:100,45:500,80:1000,175:2500,320:5000,600:10000}
            stars=payload.get('amount')
            if type(stars) is not int or stars not in packages: raise web.HTTPBadRequest()
            token='marriage:'+secrets.token_hex(16)
            await self.marriage_order_schema()
            await self.query('INSERT INTO marriage_orders VALUES (?,?,?,?,?,?,?,?,?)',(token,uid,wallet,stars,packages[stars],now,a,b,created))
            url=await self.bot.create_invoice_link(title='Nebulla Family',description=f'{packages[stars]} N-Coins для шлюбу',payload=token,currency='XTR',prices=[LabeledPrice(label='N-Coins',amount=stars)],provider_token='')
            return web.json_response({'invoice':url})
        if action=='deposit':
            amount=payload.get('amount')
            nonce=payload.get('nonce','')
            if type(amount) is not int or not 1<=amount<=1000000 or not isinstance(nonce,str) or not re.fullmatch('[a-f0-9-]{16,64}',nonce): raise web.HTTPBadRequest()
            ref=f'marriage-deposit:{wallet}:{uid}:{nonce}'
            rows=await self.query("""WITH eligible AS MATERIALIZED (
                SELECT 1 WHERE (SELECT COALESCE(SUM(delta),0) FROM social_ledger WHERE uid=?)>=?
                AND NOT EXISTS (SELECT 1 FROM social_ledger WHERE uid=? AND ref=?)
            ) INSERT INTO social_ledger(uid,ref,item,delta)
            SELECT ?,?,'marriage-deposit',-? FROM eligible
            UNION ALL SELECT ?,?,'marriage-deposit',? FROM eligible RETURNING id""",(uid,amount,uid,ref,uid,ref,amount,wallet,ref,amount))
            notice='Баланс шлюбу поповнено.' if rows else 'Недостатній особистий баланс або переказ уже виконано.'
            if rows: await self.marriage_announce(a,b,an,bn,uid,f'поповнив(-ла) баланс шлюбу на <b>{amount} N-Coins</b>.',created=created)
        item=f'marriage-boost:{a}:{b}:{created}'
        prefix=f'marriage-property:{a}:{b}:{created}:'
        paid=(await self.query('SELECT COUNT(*) AS n FROM social_ledger WHERE item=? AND delta=-100',(item,)))[0]['n']
        last=ba if uid==a else bb
        if 0<=last<1000000: last*=86400
        if action in ('boost','paid_boost'):
            if xp+paid>=100: notice='Максимальний рівень уже досягнуто.'
            elif action=='boost' and now>=last+cooldown:
                with db() as conn:
                    conn.execute('UPDATE marriage_meta SET xp=xp+1,'+bcol+'=?'+where,(now,*key))
                xp+=1
                last=now
                notice='Отримано +1 XP.'
                await self.marriage_announce(a,b,an,bn,uid,'безкоштовно підвищив(-ла) досвід стосунків на <b>1 XP</b>.',created=created)
            elif action=='boost':
                notice='Безкоштовний буст ще недоступний.'
            else:
                nonce=payload.get('nonce','')
                if not isinstance(nonce,str) or not re.fullmatch('[a-f0-9-]{16,64}',nonce): raise web.HTTPBadRequest()
                count=payload.get('amount')
                if count is None: count=1
                if type(count) is not int or not 1<=count<=100: raise web.HTTPBadRequest()
                if count>100-xp-paid:
                    notice='Кількість бустів перевищує максимальний рівень.'
                else:
                    cost=count*100
                    rows=await self.query("""WITH RECURSIVE seq(n) AS (
                        SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<?
                    ), eligible AS MATERIALIZED (
                        SELECT 1 WHERE (SELECT COALESCE(SUM(delta),0) FROM social_ledger WHERE uid=?)>=?
                        AND NOT EXISTS (SELECT 1 FROM social_ledger WHERE uid=? AND ref=?)
                    ) INSERT INTO social_ledger(uid,ref,item,delta)
                    SELECT ?,?||':'||n,?,-100 FROM seq CROSS JOIN eligible RETURNING id""",
                    (count,wallet,cost,wallet,item+':'+nonce+':1',wallet,item+':'+nonce,item))
                    paid+=len(rows)
                    notice=f'Отримано +{count} XP за {cost} N-Coins.' if rows else 'Недостатній баланс шлюбу або буст уже оброблено.'
                    if rows: await self.marriage_announce(a,b,an,bn,uid,f'придбав(-ла) {count} бустів шлюбу за <b>{cost} N-Coins</b> та підвищив(-ла) досвід стосунків на <b>{count} XP</b>.',created=created)
        xp=min(100,xp+paid)
        level=xp//10
        limits=dict(zip(catalog,capacities[level]))
        if level>=1:
            for partner in (a,b):
                await self.query("INSERT OR IGNORE INTO social_ledger(uid,ref,delta) VALUES (?,?,50)",(partner,'marriage:level1:reward'))
        if action=='buy':
            sku=payload.get('kind')
            if not isinstance(sku,str) or sku not in products: raise web.HTTPBadRequest()
            kind,name,price,required=products[sku]
            if level<required: return web.json_response({'message':f'Потрібен рівень шлюбу {required}.'},status=400)
            nonce=payload.get('nonce','')
            if kind=='children' or kind not in catalog or not isinstance(nonce,str) or not re.fullmatch('[a-f0-9-]{16,64}',nonce): raise web.HTTPBadRequest()
            prop=prefix+kind+':'+sku
            rows=await self.query("""INSERT OR IGNORE INTO social_ledger(uid,ref,item,delta)
                SELECT ?,?,?,? WHERE (SELECT COALESCE(SUM(delta),0) FROM social_ledger WHERE uid=?)>=?
                AND (SELECT COUNT(*) FROM social_ledger WHERE uid=? AND (item=? OR item LIKE ?) AND delta<0)<? RETURNING id""",(wallet,prop+':'+nonce,prop,-price,wallet,price,wallet,prefix+kind,prefix+kind+':%',limits[kind]))
            used=(await self.query('SELECT COUNT(*) AS n FROM social_ledger WHERE uid=? AND (item=? OR item LIKE ?) AND delta<0',(wallet,prefix+kind,prefix+kind+':%')))[0]['n']
            notice='Придбано: '+name if rows else (f'Спільний ліміт категорії вичерпано: {used}/{limits[kind]}.' if used>=limits[kind] else 'Недостатній баланс шлюбу або покупку вже оброблено.')
            if rows:
                await self.marriage_announce(a,b,an,bn,uid,f'придбав(-ла) <b>{html.escape(name)}</b> за <b>{price} N-Coins</b>. Вітаємо з покупкою! 🎉',sku,created=created)
        await self.rent_schema()
        if action=='rent':
            sku=payload.get('kind')
            qty=payload.get('amount')
            if not isinstance(sku,str) or sku not in self.RENT_RATES or type(qty) is not int or qty<0:
                raise web.HTTPBadRequest()
            kind,name,price,required=products[sku]
            count=(await self.query('SELECT COUNT(*) AS n FROM social_ledger WHERE uid=? AND item=? AND delta<0',(wallet,prefix+kind+':'+sku)))[0]['n']
            if qty>count: raise web.HTTPBadRequest()
            await self.query('INSERT INTO marriage_rent(wallet,sku,qty,since) VALUES (?,?,?,?) ON CONFLICT(wallet,sku) DO UPDATE SET qty=excluded.qty,since=excluded.since',(wallet,sku,qty,now))
            notice=(f'Здано в оренду: {name} × {qty} · {qty*self.RENT_RATES[sku]} N-Coins/день' if qty else f'Оренду припинено: {name}')
            await self.marriage_announce(a,b,an,bn,uid,html.escape(notice),created=created)
        rents=await self.query('SELECT sku,qty FROM marriage_rent WHERE wallet=?',(wallet,))
        inventory={}
        for kind in catalog:
            inventory[kind]=(await self.query('SELECT COUNT(*) AS n FROM social_ledger WHERE uid=? AND (item=? OR item LIKE ?) AND delta<0',(wallet,prefix+kind,prefix+kind+':%')))[0]['n']
        with db() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS marriage_children (child INTEGER PRIMARY KEY,name TEXT,a INTEGER,b INTEGER,created INTEGER)')
            children=[{'id':i,'name':n} for i,n in conn.execute('SELECT child,name FROM marriage_children WHERE a=? AND b=? AND created=?',key)]
        inventory['children']=len(children)
        catalog['children']=('Усиновлення через !усиновити',0)
        balance=(await self.query('SELECT COALESCE(SUM(delta),0) AS n FROM social_ledger WHERE uid=?',(uid,)))[0]['n']
        owned=await self.query('SELECT item,COUNT(*) AS n FROM social_ledger WHERE uid=? AND item LIKE ? AND delta<0 GROUP BY item',(wallet,prefix+'%'))
        personal_balance=balance
        balance=(await self.query('SELECT COALESCE(SUM(delta),0) AS n FROM social_ledger WHERE uid=?',(wallet,)))[0]['n']
        return web.json_response({'message':notice,'marriage':{'a':an,'b':bn,'days':max(0,(now-created)//86400),'xp':xp,'level':level,'limits':limits,'inventory':inventory,'children':children,'catalog':catalog,'products':products,'rent_rates':self.RENT_RATES,'rents':{r['sku']:r['qty'] for r in rents},'owned':[{'sku':r['item'].split(':')[-1],'count':r['n']} for r in owned],'visible':bool(va if uid==a else vb),'public':bool(va and vb),'remaining':max(0,last+cooldown-now),'balance':balance,'personal_balance':personal_balance}},headers={'Cache-Control':'no-store'})

    async def social_page(self, _request):
        return web.FileResponse(Path(__file__).with_name('nebulla_social.html'),
                                headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

    async def social_api(self, request):
        from nebulla_social import social_api
        try:
            payload = await request.json()
            user, _ = self.authenticate(payload['initData'])
        except (AttributeError, KeyError, ValueError, TypeError, OverflowError):
            raise web.HTTPUnauthorized() from None
        return await social_api(self, user['id'], payload.get('social'))

    async def page(self, _request):
        return web.FileResponse(Path(__file__).with_name('nebula_miniapp.html'),
                                headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})

    def account_quota(self, scope):
        limit = self.daily_limit(scope)
        free_limit = 10000 if scope > 0 else 40000
        return {'limit': limit, 'remaining': max(0, limit - self.daily_usage(scope)),
                'plan': 'Premium' if limit > free_limit else 'Free'}

    async def admin_chat_labels(self, ids):
        semaphore = asyncio.Semaphore(8)

        async def lookup(chat_id):
            try:
                async with asyncio.timeout(5):
                    async with semaphore:
                        chat = await self.bot.get_chat(chat_id)
            except (TelegramAPIError, TimeoutError):
                return chat_id, {}
            name = chat.title or ' '.join(filter(None, (chat.first_name, chat.last_name)))
            return chat_id, {'name': name, 'username': chat.username}

        return dict(await asyncio.gather(*(lookup(chat_id) for chat_id in ids)))

    async def admin_profile_link(self, owner, target):
        if owner != self.owner_id:
            raise web.HTTPForbidden()
        if not isinstance(target, str) or not re.fullmatch(r'[1-9][0-9]{0,15}', target):
            raise web.HTTPBadRequest()
        uid = int(target)
        rows = await self.query(
            """SELECT claim_details FROM mini_bonus_v2
               WHERE chat=? OR json_extract(claim_details,'$.uid')=? LIMIT 1""", (uid, uid),
        )
        if not rows:
            raise web.HTTPNotFound()
        live = (await self.admin_chat_labels({uid}))[uid]
        saved = json.loads(rows[0]['claim_details']) if rows[0]['claim_details'] else {}
        label = html.escape(live.get('name') or saved.get('name') or f'Користувач {uid}')
        try:
            await self.bot.send_message(owner, f'{profile_link(uid,live.get("name") or saved.get("name") or f"Користувач {uid}")} · ID {uid}', parse_mode='HTML',disable_web_page_preview=True)
        except TelegramAPIError:
            raise web.HTTPBadGateway() from None
        return web.json_response({'url': f'https://t.me/{self.username}'}, headers={'Cache-Control': 'no-store'})

    async def admin_bonus_claims(self, uid, offset):
        if uid != self.owner_id:
            raise web.HTTPForbidden()
        if type(offset) is not int or offset < 0:
            raise web.HTTPBadRequest()
        rows = await self.query(
            """WITH claims AS (
                SELECT chat,balance,claim_details,
                    COALESCE(json_extract(claim_details,'$.uid'),CASE WHEN chat>0 THEN chat END) AS claimant
                FROM mini_bonus_v2
            )
            SELECT claims.*,COALESCE(personal.balance,0) AS personal_bonus
            FROM claims LEFT JOIN mini_bonus_v2 personal ON personal.chat=claims.claimant
            ORDER BY COALESCE(json_extract(claims.claim_details,'$.at'),0) DESC, claims.chat DESC
            LIMIT 51 OFFSET ?""", (offset,),
        )
        page = rows[:50]
        ids = {row['claimant'] for row in page if row['claimant'] is not None}
        ids.update(row['chat'] for row in page if row['chat'] < 0)
        labels = await self.admin_chat_labels(ids)
        entries = []
        for row in page:
            details = json.loads(row['claim_details']) if row['claim_details'] else {}
            claimant = row['claimant']
            personal = self.account_quota(claimant) if claimant is not None else None
            if personal is not None:
                personal['bonus'] = row['personal_bonus']
                personal['total'] = personal['remaining'] + personal['bonus']
            group = self.account_quota(row['chat']) if row['chat'] < 0 else None
            if group is not None:
                group['bonus'] = row['balance']
                group['total'] = group['remaining'] + group['bonus']
            user_label = labels.get(claimant) or {}
            group_label = labels.get(row['chat']) or {} if group else {}
            entries.append({
                'uid': str(claimant) if claimant is not None else None,
                'username': user_label.get('username') if user_label else details.get('username'),
                'name': user_label.get('name') or details.get('name'), 'at': details.get('at'),
                'groupName': group_label.get('name'), 'groupUsername': group_label.get('username'),
                'groupId': str(row['chat']) if group else None, 'group': group, 'personal': personal,
            })
        return web.json_response({'claims': entries, 'nextOffset': offset + 50 if len(rows) > 50 else None},
                                 headers={'Cache-Control': 'no-store'})

    def group_limit_destination(self, uid, fields, launch_param):
        context, signature, _ = self.launch_context(fields, launch_param)
        group = re.fullmatch(r'g([1-9][0-9]{0,15})(?:_u([1-9][0-9]{0,15})_t([0-9]{1,11}))?', context)
        if not group or not hmac.compare_digest(self.sign(context), signature):
            return None, False
        chat = -int(group[1])
        now = time.time()
        # A fresh link issued in response to this group member's Telegram update also proves the destination.
        bound = group[2] is not None and int(group[2]) == uid and -30 <= now - int(group[3]) <= 3600
        return chat, bound

    async def post_group_limit(self, user, fields, launch_param):
        uid = user['id']
        chat, bound = self.group_limit_destination(uid, fields, launch_param)
        if chat is None:
            raise web.HTTPForbidden()
        if not bound and not await self.is_group_member(chat, uid):
            raise web.HTTPForbidden()
        if self.send_group_limit is None:
            raise web.HTTPServiceUnavailable()
        clock = time.monotonic()
        self.limit_posts = {key: value for key, value in self.limit_posts.items() if value > clock}
        key = (chat, uid)
        if key in self.limit_posts:
            raise web.HTTPTooManyRequests()
        self.limit_posts[key] = clock + 15
        try:
            await self.send_group_limit(chat, user)
        except (TelegramAPIError, asyncio.TimeoutError):
            self.limit_posts.pop(key, None)
            logging.warning('Mini App could not post /limit to group chat=%s', chat)
            raise web.HTTPBadGateway() from None
        return web.json_response({'sent': True})

    async def api(self, request):
        try:
            payload = await request.json()
            user, fields = self.authenticate(payload['initData'])
        except (AttributeError, KeyError, ValueError, TypeError, OverflowError):
            raise web.HTTPUnauthorized() from None
        uid = user['id']
        if payload.get('postGroupLimit') is True:
            return await self.post_group_limit(user, fields, payload.get('launchParam'))
        if self.audience_open is not None and not user.get('is_bot'):
            self.audience_open(uid)
        if 'adminProfileId' in payload:
            return await self.admin_profile_link(uid, payload['adminProfileId'])
        if 'adminBonusOffset' in payload:
            return await self.admin_bonus_claims(uid, payload['adminBonusOffset'])
        launch_param = payload.get('launchParam')
        chat, claim, referral = await self.scope(uid, fields, launch_param)
        group_chat, bound = self.group_limit_destination(uid, fields, launch_param)
        group_title = None
        if group_chat is not None and (bound or chat == group_chat):
            labels = await self.admin_chat_labels([group_chat])
            group_title = labels.get(group_chat, {}).get('name') or None
        await self.query(
            'INSERT OR IGNORE INTO mini_users(id,referred_by,write_allowed) VALUES (?,(SELECT id FROM mini_users WHERE id=?),?)',
            (uid, referral, int(user.get('allows_write_to_pm') is True)),
        )
        if user.get('allows_write_to_pm') is True:
            await self.query('UPDATE mini_users SET write_allowed=1 WHERE id=?', (uid,))
        settings = payload.get('settings')
        if settings is not None:
            if not isinstance(settings, dict):
                raise web.HTTPBadRequest()
            language, style, notifications = (settings.get(key) for key in ('language', 'style', 'notifications'))
            if language not in ('auto', 'uk', 'ru') or style not in ('default', 'short') or type(notifications) is not bool:
                raise web.HTTPBadRequest()
            await self.query('UPDATE mini_users SET language=?,style=?,notifications=? WHERE id=?',
                             (language, style, int(notifications), uid))
        profile = (await self.query('SELECT language,style,notifications,write_allowed FROM mini_users WHERE id=?', (uid,)))[0]
        bonus = await self.query('SELECT chat,balance FROM mini_bonus_v2 WHERE chat IN (?,?)', (uid, chat))
        balances = {str(row['chat']): row['balance'] for row in bonus}
        group_bonus_available = (
            claim and chat < 0 and str(chat) not in balances and await self.is_group_owner(chat, uid)
        )
        personal_bonus_available = claim and str(uid) not in balances
        bonus_url = self.bonus_link(chat if group_bonus_available else uid, uid) if (
            group_bonus_available or personal_bonus_available
        ) else None
        if payload.get('writePromptFinished') is True:
            await self.query('INSERT OR IGNORE INTO mini_write_prompt_results VALUES (?)', (uid,))
        prompt_write_access = False
        if payload.get('checkWritePrompt') is True and user.get('allows_write_to_pm') is not True:
            prompt_write_access = not await self.query(
                'SELECT 1 FROM mini_write_prompt_results WHERE user_id=?', (uid,)
            )
        quotas = {str(scope): self.account_quota(scope) for scope in {uid, chat}}
        history = await self.query(
            """WITH entries AS (
                SELECT message,at,body FROM mini_events
                WHERE author=? AND chat=? AND kind='audio'
                UNION ALL
                SELECT n.message_id,COALESCE(r.completed,
                    CAST(CASE WHEN json_valid(d.data) THEN json_extract(d.data,'$.queued') END AS INTEGER)),NULL
                FROM transcript_numbers n
                LEFT JOIN transcript_diagnostics d ON d.number=n.id
                LEFT JOIN (SELECT message_id,MAX(completed) AS completed FROM runtime_results
                           WHERE chat=? AND kind IN ('audio','video') GROUP BY message_id) r
                    ON r.message_id=n.message_id
                WHERE n.chat=? AND n.chat>0 AND NOT EXISTS (
                    SELECT 1 FROM mini_events e WHERE e.chat=n.chat AND e.message=n.message_id AND e.kind='audio')
            )
            SELECT entries.*,n.id AS number FROM entries
            LEFT JOIN transcript_numbers n ON n.chat=? AND n.message_id=entries.message
            ORDER BY entries.message DESC LIMIT 50""",
            (uid, chat, chat, chat, chat),
        )
        stats = await self.query(
            """WITH audio AS (
                SELECT message_id FROM transcript_numbers WHERE chat=?
                UNION SELECT message_id FROM runtime_results WHERE chat=? AND kind IN ('audio','video')
                UNION SELECT message FROM mini_events WHERE chat=? AND kind='audio'
            ), answers AS (
                SELECT message_id FROM runtime_results WHERE chat=? AND kind='text'
                UNION SELECT message_id FROM text_diagnostics WHERE chat=? AND
                    CASE WHEN json_valid(data) THEN json_extract(data,'$.selected') END IS NOT NULL
                UNION SELECT message FROM mini_events WHERE chat=? AND kind='text'
            ), token_records AS (
                SELECT message_id, CAST(CASE WHEN json_valid(data) THEN json_extract(data,'$.user_tokens') END AS INTEGER) AS tokens
                FROM text_diagnostics WHERE chat=?
                UNION ALL SELECT message,tokens FROM mini_events WHERE chat=? AND kind='text'
            )
            SELECT 'audio' AS kind,COUNT(*) AS count,0 AS tokens FROM audio
            UNION ALL SELECT 'text',COUNT(*),COALESCE((
                SELECT SUM(tokens) FROM (SELECT MAX(tokens) AS tokens FROM token_records GROUP BY message_id)
            ),0) FROM answers""",
            (chat,) * 8,
        )
        referrals = await self.query('SELECT COUNT(*) AS count FROM mini_users WHERE referred_by=?', (uid,))
        return web.json_response({
            'isOwner': uid == self.owner_id,
            'name': user.get('first_name') or 'друже',
            'settings': profile, 'bonus': balances,
            'uid': str(uid), 'chat': str(chat), 'history': history, 'stats': stats,
            'quotas': quotas, 'groupTitle': group_title, 'bonusStartUrl': bonus_url,
            'bonusOffer': {'personal': PERSONAL_BONUS if personal_bonus_available else 0,
                           'group': GROUP_BONUS if group_bonus_available else 0}, 'promptWriteAccess': prompt_write_access,
            'dailyUsed': self.daily_usage(chat), 'dailyLimit': self.daily_limit(chat),
            'referrals': referrals[0]['count'], 'referralUrl': self.link(f'r{uid}'),
            'addUrl': f'https://t.me/{self.username}?startgroup=nebula',
            'privateUrl': f'https://t.me/{self.username}',
        }, headers={'Cache-Control': 'no-store'})
