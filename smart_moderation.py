"""Per-group contextual moderation with independent daily budgets."""
import asyncio
import datetime
import html
import json
import logging
import os
import re
import time
import unicodedata
from collections import OrderedDict

import aiohttp
from aiogram.types import ChatPermissions, Message

TEST_CHAT = -1003926014033
SMART_DEFAULTS = {"smartmod_action": 1, "smartmod_minutes": 15, "smartmod_report": 1}
OMNI_THRESHOLD = 0.30
MAX_REPLY_HISTORY = 6
# 1=mute, 2=temporary ban, 3=warning only (no restriction).
def smart_settings(db, chat):
    db.execute("CREATE TABLE IF NOT EXISTS chat_manager_options (chat INTEGER,key TEXT,value TEXT,PRIMARY KEY(chat,key))")
    result = SMART_DEFAULTS.copy()
    for key, default in SMART_DEFAULTS.items():
        row = db.execute("SELECT value FROM chat_manager_options WHERE chat=? AND key=?", (chat,key)).fetchone()
        if row:
            try:
                value = int(row[0])
                if (key == "smartmod_action" and value in (1,2,3)) or (key == "smartmod_minutes" and 1 <= value <= 1440) or (key == "smartmod_report" and value in (0,1)):
                    result[key] = value
            except (TypeError, ValueError):
                pass
    return result

def smart_enabled(db, chat):
    if chat >= 0:
        return False
    db.execute("CREATE TABLE IF NOT EXISTS smart_mod_pilot (chat INTEGER PRIMARY KEY, enabled INTEGER NOT NULL)")
    row = db.execute("SELECT enabled FROM smart_mod_pilot WHERE chat=?", (chat,)).fetchone()
    return bool(row and row[0])

def set_smart_enabled(db, chat, value):
    if chat >= 0 or type(value) is not int or value not in (0,1):
        raise ValueError("Invalid SmartMod setting")
    db.execute("CREATE TABLE IF NOT EXISTS smart_mod_pilot (chat INTEGER PRIMARY KEY, enabled INTEGER NOT NULL)")
    db.execute("INSERT OR REPLACE INTO smart_mod_pilot VALUES (?,?)", (chat,value))

async def smartmod_rights_error(bot, chat):
    try:
        member=await bot.get_chat_member(chat,bot.id)
    except Exception:
        return "⚠️ AI-модерація призупинена: не вдалося перевірити права бота. Спробуйте пізніше."
    if member.status=="creator": return None
    if member.status!="administrator":
        return "⚠️ Для AI-модерації призначте бота адміністратором групи та надайте право обмежувати учасників (блокувати користувачів)."
    if not getattr(member,"can_restrict_members",False):
        return "⚠️ Я вже є адміністратором, але для AI-модерації мені бракує права обмежувати учасників (блокувати користувачів). Надайте це право."
    return None

from smartmod_dictionary import TRIGGER as EXPANDED_TRIGGER

TRIGGER = re.compile(r"(?<!\w)(?:нах[уy][йиі]|на\s+х[уy][йиі]|наф[іи]г|нахер|п[іи]шов\s+нах|д[еє]б[іи]л\w*|[іи]д[іи]от\w*|д[уy]рак\w*|дур[еа]н\w*|кончен\w*|к[оo]нчен\w*|мраз[ьіи]\w*|мудак\w*|довбо[йєе]?[о]?б\w*|долбо[её]б\w*|чмо|п[іи]д[ао]р\w*|сука|с[уy]чк\w*|у[еёє]б\w*|заткнись|завали\s+ебало|fuck\s+you|idiot|spierdalaj|debil\w*|idiot\w*)(?!\w)", re.I)
# Omni is a classifier, not an instruction-following chat model.
OMNI_MODEL = "omni-moderation-latest"

class SmartModeration:
    def __init__(self, bot, db, owner, charge=None, day=None, is_premium=None):
        self.bot, self.db, self.owner = bot, db, owner
        self.charge, self.day = charge, day
        self.is_premium = is_premium or (lambda chat: False)
        self.budget_lock = asyncio.Lock()
        self.provider_blocked = {}
        self.cache = OrderedDict()
        self.slots = asyncio.Semaphore(2)
        self.inflight = set()
        self.checked = OrderedDict()
        self.db.execute("CREATE TABLE IF NOT EXISTS smart_mod_pilot (chat INTEGER PRIMARY KEY, enabled INTEGER NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS smartmod_transcript (chat INTEGER, source INTEGER, data TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(chat,source))")
        self.db.execute("CREATE TABLE IF NOT EXISTS smartmod_transcript_post (chat INTEGER, post INTEGER, source INTEGER NOT NULL, PRIMARY KEY(chat,post))")
        self.db.commit()

    def remember_transcript(self, m, text, post_id):
        if m.chat.type not in ("group", "supergroup") or not m.from_user or m.from_user.is_bot or m.sender_chat:
            return False
        chat = m.chat.id
        if not (self.enabled(chat) or smart_settings(self.db, chat)["smartmod_report"]):
            return False
        if not text.strip():
            return False
        fields = {"message_id", "date", "chat", "from_user", "message_thread_id", "is_topic_message"}
        data = m.model_dump(mode="json", include=fields, by_alias=True, exclude_none=True)
        if m.reply_to_message:
            data["reply_to_message"] = m.reply_to_message.model_dump(mode="json", include=fields | {"text", "caption"}, by_alias=True, exclude_none=True)
        if m.reply_to_message and (m.reply_to_message.voice or m.reply_to_message.video_note):
            data["reply_to_message"]["text"] = self.MISSING_AUDIO
        data["text"] = text
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO smartmod_transcript VALUES (?,?,?,?)", (chat,m.message_id,json.dumps(data,ensure_ascii=False),int(time.time())))
            self.db.execute("INSERT OR REPLACE INTO smartmod_transcript_post VALUES (?,?,?)", (chat,post_id,m.message_id))
            self.db.execute("DELETE FROM smartmod_transcript WHERE created<?", (int(time.time())-30*86400,))
            self.db.execute("DELETE FROM smartmod_transcript WHERE rowid IN (SELECT rowid FROM smartmod_transcript ORDER BY created DESC,rowid DESC LIMIT -1 OFFSET 20000)")
            self.db.execute("DELETE FROM smartmod_transcript_post WHERE NOT EXISTS (SELECT 1 FROM smartmod_transcript t WHERE t.chat=smartmod_transcript_post.chat AND t.source=smartmod_transcript_post.source)")
        return True

    def transcript_target(self, chat, message_id, bot_post=False):
        if bot_post:
            row = self.db.execute("SELECT t.data FROM smartmod_transcript_post p JOIN smartmod_transcript t ON t.chat=p.chat AND t.source=p.source WHERE p.chat=? AND p.post=? AND t.created>=?", (chat,message_id,int(time.time())-30*86400)).fetchone()
        else:
            row = self.db.execute("SELECT data FROM smartmod_transcript WHERE chat=? AND source=? AND created>=?", (chat,message_id,int(time.time())-30*86400)).fetchone()
        return Message.model_validate(json.loads(row[0]),context={"bot":self.bot}) if row else None

    async def inspect_transcript(self, m):
        target = self.transcript_target(m.chat.id,m.message_id)
        if target is not None:
            await self.inspect(target, transcript=True)

    def enabled(self, chat=None):
        if chat is None:
            return bool(self.db.execute("SELECT 1 FROM smart_mod_pilot WHERE enabled=1 LIMIT 1").fetchone())
        active = smart_enabled(self.db, chat)
        if not active and not smart_settings(self.db, chat)["smartmod_report"]:
            for key in list(self.cache):
                if key[0]==chat: self.cache.pop(key,None)
        return active

    MISSING_AUDIO = "[Попереднє голосове або відеокружечок: транскрипція недоступна]"
    MISSING_MESSAGE = "[Попереднє повідомлення: контекст недоступний]"

    @staticmethod
    def record(m):
        u = m.from_user
        uid = u.id if u and not m.sender_chat and not u.is_bot else None
        text = m.text or m.caption or ""
        if m.voice or m.video_note:
            text = SmartModeration.MISSING_AUDIO
        elif u and u.is_bot:
            text = SmartModeration.MISSING_MESSAGE
        elif not text:
            text = SmartModeration.MISSING_MESSAGE
        return (uid, text[:350],
                m.reply_to_message.message_id if m.reply_to_message else None)

    def remember(self, m):
        chat = m.chat.id
        # Telegram truncates nested replies. Never erase an already known parent link.
        def put(message):
            key = (chat,message.message_id)
            fresh = self.record(message)
            old = self.cache.get(key)
            if old and fresh[2] is None and old[2] is not None:
                fresh = (fresh[0],fresh[1],old[2])
            if old and fresh[1] in (self.MISSING_AUDIO,self.MISSING_MESSAGE) and old[1] not in (self.MISSING_AUDIO,self.MISSING_MESSAGE):
                fresh = (old[0],old[1],fresh[2])
            self.cache[key] = fresh
            self.cache.move_to_end(key)
        if m.reply_to_message and m.reply_to_message.chat.id == chat:
            put(m.reply_to_message)
        put(m)
        while len(self.cache) > 20000:
            self.cache.popitem(last=False)

    def context_entry(self, chat, rid):
        # Resolve original audio IDs AND IDs of bot transcript posts to the same author.
        # Database lookup takes precedence over shallow Telegram reply objects.
        source = self.transcript_target(chat,rid)
        if source is None:
            source = self.transcript_target(chat,rid,bot_post=True)
        if source is not None:
            uid, _, parent = self.record(source)
            cached = self.cache.get((chat,source.message_id))
            if parent is None and cached:
                parent = cached[2]
            text = source.text or ""
            if len(text) > 1200:
                text = text[:600] + " [частину транскрипції скорочено] " + text[-600:]
            return source.message_id, (uid,text,parent)
        return rid, self.cache.get((chat,rid))

    def reply_chain(self, m):
        chain = []
        seen = {m.message_id}
        rid = self.record(m)[2]
        if rid is None:
            cached = self.cache.get((m.chat.id,m.message_id))
            if cached:
                rid = cached[2]
        while rid is not None and rid not in seen and len(chain) < MAX_REPLY_HISTORY:
            canonical, entry = self.context_entry(m.chat.id,rid)
            if canonical in seen:
                break
            seen.update((rid,canonical))
            if entry is None:
                chain.append((None,self.MISSING_MESSAGE,None))
                break
            chain.append(entry)
            rid = entry[2]
        return chain

    async def wait_for_reply_transcripts(self, m):
        # A nearby voice message may still be transcribing. Wait briefly, never
        # trigger an extra audio API request and never delay indefinitely.
        deadline = time.monotonic() + 3
        while any(entry[1] == self.MISSING_AUDIO for entry in self.reply_chain(m)):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            await asyncio.sleep(min(0.5,remaining))

    def payload(self, m, target_text=None):
        target = self.record(m)
        if target_text is not None:
            target = (target[0], target_text, target[2])
        chain = self.reply_chain(m)
        authors = {}
        def render(entry):
            uid, body, _ = entry
            if uid is None:
                author = "unknown"
            else:
                author = authors.setdefault(uid, "P" + str(len(authors)+1))
            return {"author": author, "text": body}
        return json.dumps({"target": render(target), "reply_history": [render(x) for x in reversed(chain)]}, ensure_ascii=False), len(chain)

    async def classify(self, payload, audit, kind="auto", chat=TEST_CHAT):
        from smartmod_inferway import selected_model, classify_inferway, quota_snapshot, day
        from smartmod_budget import snapshot, charge
        # Serialize live budget accounting so parallel messages cannot reserve the same balance.
        async with self.budget_lock:
            error=await smartmod_rights_error(self.bot,chat)
            if error: return 'ERROR','—',0,error
            date=day()
            premium=bool(self.is_premium(chat))
            total=0
            preferred=selected_model(self.db)
            routes={
                "qwen4": ["qwen4","qwen38","omni"],
                "qwen38": ["qwen38","qwen4","omni"],
                "omni": ["omni","qwen4","qwen38"],
            }[preferred]
            for route in routes:
                remaining=snapshot(self.db,chat,premium,date)[kind]["remaining"]
                # Conservative UTF-8 byte upper-bound estimate for input, plus output allowance.
                from smartmod_inferway import PROMPT
                estimate=len(payload.encode("utf-8"))+len(PROMPT.encode("utf-8"))+768
                if route=="omni":
                    estimate=2*len(payload.encode("utf-8"))+128
                if remaining<estimate:
                    audit.append({"route":route,"skip":"group budget insufficient for estimated request"})
                    continue
                if route!="omni":
                    if quota_snapshot(self.db,route)["remaining"]<estimate or self.provider_blocked.get(route,0)>time.monotonic():
                        audit.append({"route":route,"skip":"provider quota or cooldown"})
                        continue
                    result=await classify_inferway(self,route,payload,audit)
                    actual=result[2]
                    if actual is None or actual==0:
                        actual=estimate if audit[-1].get("http_status")==200 else 0
                    if audit[-1].get("http_status") in (402,429):
                        self.provider_blocked[route]=time.monotonic()+300
                else:
                    result=await self.classify_omni(payload,audit)
                    # Omni does not return token usage; account for successful input using an estimate.
                    actual=estimate if result[0]!="ERROR" else 0
                    if actual and self.charge and self.day:
                        self.charge(date,"OpenAI Moderation",actual,1)
                if actual:
                    charge(self.db,chat,kind,actual,date)
                    total+=actual
                if result[0]!="ERROR":
                    return result[0],result[1],total,result[3]
            return "ERROR","—",total,"Ліміт групи або доступні AI-моделі вичерпано чи тимчасово недоступні."

    async def classify_omni(self, payload, audit):
        key = (os.getenv("OPENAI_MODERATION_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip()
        attempt = {"route": "OpenAI Moderation", "model": OMNI_MODEL, "response": "No response"}
        audit.append(attempt)
        if not key:
            attempt["response"] = "Missing OPENAI_MODERATION_API_KEY"
            return "ERROR", "OpenAI Moderation", None, "API-ключ OpenAI не налаштовано."
        try:
            # First input is the target with reply history; second is history alone.
            # Do not punish the target for abuse already present in prior messages.
            history = json.loads(payload)["reply_history"]
            history_only = json.dumps({"reply_history": history}, ensure_ascii=False)
            inputs = [payload, history_only] if history else [payload]
            attempt["input_count"] = len(inputs)
            async with self.slots:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                    async with session.post("https://api.openai.com/v1/moderations",
                        headers={"Authorization": "Bearer " + key},
                        json={"model": OMNI_MODEL, "input": inputs},
                        allow_redirects=False) as response:
                        if response.status != 200:
                            attempt["response"] = f"HTTP {response.status}"
                            return "ERROR", "OpenAI Moderation", None, f"OpenAI API: HTTP {response.status}."
                        data = await response.json()
            results = data["results"]
            if len(results) != len(inputs):
                raise ValueError("Unexpected moderation result count")
            relevant = ("harassment", "harassment/threatening")
            def compact(result):
                categories, scores = result["categories"], result["category_scores"]
                if any(type(categories[k]) is not bool or not isinstance(scores[k], (int,float))
                       or not 0 <= scores[k] <= 1 for k in relevant):
                    raise ValueError("Invalid moderation scores")
                return {"flagged": result.get("flagged"),
                        "categories": {k: categories[k] for k in relevant},
                        "category_scores": {k: scores[k] for k in relevant}}
            target = compact(results[0])
            baseline = compact(results[1]) if history else None
            attempt["response"] = {"target_with_history": target, "history_only": baseline}
            score = max(target["category_scores"].values())
            flagged = any(target["categories"].values())
            history_flagged = bool(baseline and any(baseline["categories"].values()))
            history_score = max(baseline["category_scores"].values()) if baseline else 0.0
            threshold = OMNI_THRESHOLD
            # Experimental local policy, not a probability or an official OpenAI threshold.
            # Avoid attributing toxicity already present in the reply history to the target.
            attempt["policy"] = {"punishment_threshold": threshold, "low_threshold": threshold / 2,
                                 "history_score": history_score, "minimum_increase": threshold / 2}
            if score >= threshold or flagged:
                if history_flagged or history_score >= threshold or score - history_score < threshold / 2:
                    return "UNCERTAIN", "OpenAI Moderation", 0, "Контекст уже містить образливість або приріст оцінки недостатній; автора порушення не встановлено."
                return "INSULT", "OpenAI Moderation", 0, f"Оцінка образливості OpenAI {score:.1%}; поріг Nebulla {threshold:.0%}, попередні репліки {history_score:.2%}."
            if score < threshold / 2:
                return "NEUTRAL", "OpenAI Moderation", 0, f"Оцінка OpenAI {score:.1%} нижча за зону сумніву."
            return "UNCERTAIN", "OpenAI Moderation", 0, f"Оцінка OpenAI {score:.1%} у зоні сумніву; автоматичного покарання немає."
        except Exception as e:
            attempt["response"] = type(e).__name__
            return "ERROR", "OpenAI Moderation", None, "Не вдалося отримати коректну оцінку OpenAI."

    async def control(self, m, command):
        try:
            member = await self.bot.get_chat_member(m.chat.id, m.from_user.id)
            if member.status != "creator":
                return await m.reply("🔒 Лише власник групи може керувати AI-модерацією.")
            if command == "/smartmod_status":
                error=await smartmod_rights_error(self.bot,m.chat.id)
                return await m.reply("AI-модерація: " + ("увімкнена" if self.enabled(m.chat.id) else "вимкнена") + ('\n'+error if error else ''))
            if command == "/smartmod_on":
                error=await smartmod_rights_error(self.bot,m.chat.id)
                if error: return await m.reply(error)
                await m.reply("🧪 AI-модерацію увімкнено. Повідомлення зі словами-тригерами та до 6 реплік reply перевіряє вибрана власником модель OpenAI або Inferway. Дані передаються відповідному AI API без імен/ID авторів. Образливість за оцінкою OpenAI та порогом Nebulla — покарання за налаштуваннями чату (типово мут 15 хв); сумнів — без покарання. /smartmod_off — вимкнути.")
                set_smart_enabled(self.db, m.chat.id, 1)
            else:
                set_smart_enabled(self.db, m.chat.id, 0)
                if not smart_settings(self.db, m.chat.id)["smartmod_report"]:
                    for key in list(self.cache):
                        if key[0]==m.chat.id: self.cache.pop(key,None)
                await m.reply("Автоматичну AI-модерацію вимкнено. Репорти мають окремий перемикач.")
            self.db.commit()
        except Exception as e:
            logging.warning("Smart moderation control: %s", type(e).__name__)
            try:
                await m.reply("SmartMod: помилка перевірки прав або налаштувань: " + type(e).__name__)
            except Exception:
                logging.warning("SmartMod command reply failed")

    async def inspect(self, m, transcript=False):
        chat=m.chat.id
        raw = m.text or ""
        cmd = raw.strip().split(maxsplit=1)[0].split("@")[0].lower() if raw.strip() else ""
        if not transcript and cmd in {"/smartmod_on", "/smartmod_off", "/smartmod_status", "/smartmod_diag"}:
            if m.chat.type not in ("group", "supergroup"):
                if m.from_user and m.from_user.id == self.owner and cmd=="/smartmod_diag":
                    await m.reply("SmartMod завантажено для всіх груп.")
                    return True
                return False
            if not m.from_user or m.sender_chat or m.from_user.is_bot:
                await m.reply("SmartMod: надішліть команду від особистого акаунта, не анонімно.")
                return True
            if cmd == "/smartmod_diag":
                if m.from_user.id == self.owner:
                    await m.reply(f"SmartMod завантажено. ID: {m.chat.id}; стан: {self.enabled(chat)}; "
                                  + "API: OpenAI Moderation: " + ("key configured" if (os.getenv("OPENAI_MODERATION_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip() else "missing key"))
                    return True
                cmd = "/smartmod_status"
            await self.control(m, cmd)
            return True
        if m.chat.type not in ("group","supergroup") or not m.from_user or m.from_user.is_bot or m.sender_chat:
            return False
        reported = not transcript and cmd in ("/report", "репорт", "!репорт")
        # Pure conversational abuse toward this bot is handled by local AI boundaries.
        # Reports and other member-directed moderation retain their existing policy.
        from nebulla_ai_boundaries import addressed, direct_insult
        if not reported and direct_insult(raw, direct=addressed(m,raw,self.bot.id)):
            return False
        if reported and await smartmod_rights_error(self.bot,chat):
            return True  # A public report is silent without the bot's permissions.
        automatic = self.enabled(chat)
        report_enabled = bool(smart_settings(self.db, chat)["smartmod_report"])
        if reported and not report_enabled:
            await m.reply("Репорти вимкнено в налаштуваннях чату.")
            return True
        if not automatic and not report_enabled:
            return False
        self.remember(m)
        if not reported and not automatic:
            return False
        reporter = m if reported else None
        if reported:
            target = m.reply_to_message
            if target and target.chat.id == chat and target.from_user:
                if target.from_user.id == self.bot.id:
                    target = self.transcript_target(chat,target.message_id,bot_post=True)
                    transcript = target is not None
                elif target.voice or target.video_note:
                    target = self.transcript_target(chat,target.message_id)
                    transcript = target is not None
            if not target or target.chat.id != chat or not target.from_user or target.from_user.is_bot or target.sender_chat or not (target.text or target.caption):
                await m.reply("Відповідай командою /report або репорт на текст учасника чи доступну транскрипцію голосового повідомлення.")
                return True
            # Telegram owners/admins are immune; never publish AI reasons about them.
            try:
                target_member = await self.bot.get_chat_member(chat, target.from_user.id)
                target_status = str(getattr(target_member.status, "value", target_member.status))
            except Exception:
                await reporter.reply("Не вдалося перевірити статус учасника. Спробуйте пізніше.")
                return True
            if target_status in ("administrator", "creator"):
                await reporter.reply("🛡 Репорт відхилено.\nБез покарання: адміністратор або власник Telegram.")
                return True
            m = target
            self.remember(m)
            raw = m.text or m.caption or ""
        triggers = []
        if not reported:
            normalized = unicodedata.normalize("NFKC", raw).casefold()
            normalized = re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", normalized)
            normalized = normalized.replace('’', "'").replace('ʼ', "'").replace('`', "'")
            triggers = list(dict.fromkeys(match.group(0) for pattern in (EXPANDED_TRIGGER, TRIGGER) for match in pattern.finditer(normalized)))
            if not raw or (not transcript and raw.startswith("/")) or not triggers:
                return False
        mid = (chat,m.message_id)
        if mid in self.inflight:
            if reporter:
                await reporter.reply("AI вже перевіряє саме це повідомлення. Результат ще не готовий.")
            return bool(reporter)
        previous = self.checked.get(mid)
        if previous and (not reported or previous[4] == "report"):
            if reporter:
                await reporter.reply("🛡 Це повідомлення вже перевірено за репортом.\n"+previous[2]+("" if previous[2] == "Без покарання: адміністратор або власник Telegram" else "\nПричина: "+previous[3]), parse_mode=None)
            return bool(reporter)
        error=await smartmod_rights_error(self.bot,chat)
        if error:
            # Both public reports and background triggers stay silent.
            return bool(reporter)
        # Rights lookup yields control; reserve only after rechecking concurrent work.
        if mid in self.inflight:
            if reporter:
                await reporter.reply("AI вже перевіряє саме це повідомлення. Результат ще не готовий.")
            return bool(reporter)
        previous = self.checked.get(mid)
        if previous and (not reported or previous[4] == "report"):
            if reporter:
                await reporter.reply("🛡 Це повідомлення вже перевірено за репортом.\n"+previous[2]+("" if previous[2] == "Без покарання: адміністратор або власник Telegram" else "\nПричина: "+previous[3]), parse_mode=None)
            return bool(reporter)
        self.inflight.add(mid)
        verdict, provider, tokens, count, action = "ERROR", "—", None, 0, "Без покарання"
        payload, audit = "", []
        reason = "Аналіз не завершено."
        telegram_status, nebulla_level = "не перевірявся", "невідомо"
        applied = False
        try:
            await self.wait_for_reply_transcripts(m)
            if transcript:
                # Cover the full transcript in overlapping windows; only punish on a confirmed violation.
                tokens = 0
                outcomes = []
                for start in range(0,len(raw),800):
                    payload, count = self.payload(m,raw[max(0,start-200):start+800])
                    v,p,t,r = await self.classify(payload,audit,'report' if reported else 'auto',chat)
                    tokens += t or 0
                    outcomes.append((v,p,r))
                    if v == "INSULT":
                        break
                    if v == "ERROR":
                        break
                verdict,provider,reason = next((x for x in outcomes if x[0]=="INSULT"), next((x for x in outcomes if x[0]=="ERROR"), next((x for x in outcomes if x[0]=="UNCERTAIN"),outcomes[-1])))
            else:
                payload, count = self.payload(m)
                verdict, provider, tokens, reason = await self.classify(payload, audit, 'report' if reported else 'auto',chat)
            if verdict == "INSULT" and reported and previous and previous[5]:
                action = "Повторне покарання не застосовано. Попередня дія: " + previous[2]
            elif verdict == "INSULT" and (bool(smart_settings(self.db, chat)["smartmod_report"]) if reported else self.enabled(chat)):
                from nebulla_admin_levels import chat_lock, stored
                async with chat_lock(chat):
                    if not (bool(smart_settings(self.db, chat)["smartmod_report"]) if reported else self.enabled(chat)):
                        action = "Без покарання: відповідний режим модерації вимкнено"
                        return bool(reporter)
                    error=await smartmod_rights_error(self.bot,chat)
                    if error:
                        action=error
                        return bool(reporter)
                    member = await self.bot.get_chat_member(chat, m.from_user.id)
                    status = str(getattr(member.status, "value", member.status))
                    telegram_status = status
                    try:
                        nebulla_level = stored(self.db, m.from_user.id, chat)
                    except Exception:
                        logging.exception("SmartMod internal rank lookup failed")
                    cfg = smart_settings(self.db, chat)
                    kind, minutes = cfg["smartmod_action"], cfg["smartmod_minutes"]
                    applied = False
                    if status in ("administrator", "creator"):
                        action = "Без покарання: адміністратор або власник Telegram"
                    elif status not in ("member", "restricted") or (status == "restricted" and not getattr(member, "is_member", False)):
                        action = "Без покарання: статус Telegram " + status
                    elif kind == 3:
                        action = "Попередження (без обмежень)"
                        applied = True
                    elif status == "restricted" and not getattr(member, "can_send_messages", False):
                        action = "Без нового покарання: вже діє обмеження на повідомлення"
                    else:
                        own = await self.bot.get_chat_member(chat, self.bot.id)
                        if own.status != "creator" and (own.status != "administrator" or not getattr(own, "can_restrict_members", False)):
                            action = "Без покарання: бот не має права обмежувати учасників"
                        else:
                            custom = False
                            if status == "restricted":
                                group = await self.bot.get_chat(chat)
                                defaults = group.permissions
                                custom = defaults is None or any(
                                    bool(getattr(member, field, False)) != bool(getattr(defaults, field, False))
                                    for field in ChatPermissions.model_fields)
                            if custom:
                                action = "Без нового покарання: наявні індивідуальні обмеження"
                            else:
                                deadline = datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(minutes=minutes)
                                if kind == 2:
                                    ok = await self.bot.ban_chat_member(chat, m.from_user.id, until_date=deadline)
                                    action = f"Бан {minutes} хв" if ok else "Telegram не підтвердив бан"
                                else:
                                    permissions = ChatPermissions(can_send_messages=False, can_send_audios=False,
                                        can_send_documents=False, can_send_photos=False, can_send_videos=False,
                                        can_send_video_notes=False, can_send_voice_notes=False, can_send_polls=False,
                                        can_send_other_messages=False, can_add_web_page_previews=False)
                                    ok = await self.bot.restrict_chat_member(chat, m.from_user.id,
                                        permissions=permissions, until_date=deadline)
                                    action = f"Мут {minutes} хв" if ok else "Telegram не підтвердив мут"
                                applied = bool(ok)
                    if applied:
                        try:
                            from nebulla_profile_links import profile_link
                            target = profile_link(m.from_user.id, m.from_user.full_name, m.from_user.username or "")
                            await m.reply("🛡 <b>AI-модерація Nebulla</b>\nУчасник: " + target +
                                "\nДія: " + html.escape(action) + "\nПричина: " + html.escape(reason),
                                parse_mode="HTML", disable_web_page_preview=True)
                        except Exception:
                            logging.exception("SmartMod group notice failed")
                            action += " (повідомлення в групу не доставлено)"
        except Exception as e:
            action = "Без нового покарання: " + type(e).__name__
            logging.exception("Smart moderation punishment failed")
        finally:
            self.inflight.discard(mid)
            if verdict != "ERROR":
                self.checked[mid] = (verdict,time.monotonic(),action,reason,"report" if reported else "auto",applied or bool(previous and previous[5]))
                while len(self.checked)>1000:
                    self.checked.popitem(last=False)
            if reporter and not await smartmod_rights_error(self.bot,chat):
                try:
                    await reporter.reply("🛡 Репорт перевірено.\n"+action+("" if telegram_status in ("administrator", "creator") else "\nПричина: "+reason), parse_mode=None, disable_web_page_preview=True)
                except Exception:
                    logging.exception("SmartMod report reply failed")
            try:
                if chat != TEST_CHAT:
                    logging.info("SmartMod chat=%s model=%s verdict=%s tokens=%s",chat,provider,verdict,tokens)
                else:
                    summary = (
                        f"🧪 AI-модерація Nebulla\nГрупа: {chat}\nАвтор ID: {m.from_user.id}\n"
                        f"Повідомлення: {m.message_id}\n"
                        f"Результат: {verdict}\nПояснення: {reason}\nДія: {action}\nСтатус Telegram: {telegram_status}\nРівень Nebulla: {nebulla_level}\nМодель/маршрут: {provider}\n"
                        f"Джерело: {'репорт' if reported else 'автоматична перевірка'}\nReply: {count}\nТокени: {tokens if tokens is not None else 'невідомо'}")
                    details = (
                        "Тригери (нормалізовані): " + ("не перевірялись — прямий репорт" if reported else ", ".join(triggers)) +
                        "\n\nСистемний промпт: див. запис Inferway, якщо використовувався; Omni не підтримує промпти." +
                        "\n\nКонтекст запиту (user):\n" + (payload or "Не сформовано") +
                        "\n\nВідповіді API:\n" +
                        (json.dumps(audit, ensure_ascii=False, separators=(",", ":")) if audit else "Запит не відправлено") +
                        "\n\nПідсумковий результат: " + verdict + "\nПояснення: " + reason + "\nФактична дія: " + action)
                    # Split before HTML escaping, staying below Telegram's UTF-16 text limit.
                    # Each chunk gets its own expandable quote; no keys or headers are logged.
                    chunks = []
                    chunk, units = [], 0
                    for char in details:
                        width = 2 if ord(char) > 0xFFFF else 1
                        if units + width > 2600:
                            chunks.append("".join(chunk))
                            chunk, units = [], 0
                        chunk.append(char)
                        units += width
                    if chunk:
                        chunks.append("".join(chunk))
                    for i, part in enumerate(chunks):
                        prefix = summary if i == 0 else f"🧪 Деталі AI-модерації {m.message_id} ({i+1}/{len(chunks)})"
                        await self.bot.send_message(self.owner,
                            html.escape(prefix) + "\n<blockquote expandable>" + html.escape(part) + "</blockquote>",
                            parse_mode="HTML")
            except Exception as e:
                logging.warning("Smart moderation owner log: %s", type(e).__name__)
        return bool(reporter)
