"""Local, persistent conversational boundaries; never restrict Telegram permissions."""
import math
import re
import time
import unicodedata

NAME = r"(?:@nebulavcbot|небулл[ао]|небул[ао]|nebulla|nebula)"
MENTION = re.compile(r"(?<!\w)" + NAME + r"(?!\w)", re.I)
PREFIX = re.compile(r"^\s*" + NAME + r"(?!\w)[\s,:!—-]*", re.I)
SUFFIX = re.compile(r"(?<!\w)" + NAME + r"[\s.,!:;…—-]*$", re.I)
INSULT = r"(?:дурак|дурень|дурепа|дурко|деб[іи]л|[іи]д[іи]от|лох|г[ао]ндон|тупиц[яа]|тупий|тупой|тупа|тупая|у[еє]б[оа]к|довбойоб|долбо[её]б|муд[аи]к|мудило|сука|п[іи]д[ао]р(?:ас)?|нікчема|мразь|сволоч[ь]?|чмо|помийка|ублюдок|кретин|кретін|засранець|засранец|клоун|душнила|тварь|тварина|падл[ао]|виродок|урод|ущербок|блядь|шлюха|підор|дибіл)"
TARGETED = re.compile(r"(?:(?:ну|та|бля|блять)\s+)?(?:(?:ти|ты)\s+)?(?:(?:реально|просто|такий|така|такой|такая|повний|полный|сраний|сраный)\s+)*" + INSULT + r"(?:\s+(?:бот|ботяра))?", re.I)
# Direct imperatives and bare dismissals need not contain the verb:
# "Небулла нахуй", or a reply "пішов ти нахуй", are both directed abuse.
PROFANE_DEST = r"(?:[нn][аa]\s*[хx][уy](?:[йиіiяю]|\*)?|[нn][аa]\s*[хx]\*[йиіi]|нах|на\s*хер|на\s*хр[еє]н|в\s+п[іи]зду)"
DISMISS = re.compile(
    r"(?:(?:та|ну|да|бля|блять|ти|ты)\s+)*"
    r"(?:(?:[іи]ди|йди|[іи]діть|идите|йдіть|п[іи]ш[оа]в|п[іи]шла|пош[её]л|пошла|пішли|пошли|вали|провалюй|проваливай|відвали|отвали|відчепись|отстань)\s+(?:(?:ти|ты)\s+)?"+PROFANE_DEST
    +r"|"+PROFANE_DEST+r"(?:\s+(?:теб[еяі]|тобі|ти|ты))?"
    +r"|(?:завали|закрий|закрой)\s+(?:св[іо]й\s+|свой\s+)?(?:рот|[еє]бало)"
    +r"|заткни(?:сь|ся)|отъебись|від[’'ʼ]?їбись|від[’'ʼ]?єбись|fuck\s+you|spierdalaj)"
    +r"(?:\s+(?:ти|ты|бот|ботяра|будь ласка|пожалуйста|"+INSULT+r"))*", re.I)
JOKE = re.compile(r"😂|🤣|😅|😉|\b(?:ахах[а-х]*|хах[а-х]*|пхпх|рофл|жарт(?:ую)?|шучу|lol|lmao)\b", re.I)
EXPLICIT_JOKE = re.compile(r"\b(?:жартую|шучу|це жарт|это шутка|це рофл|это рофл|рофлю)\b", re.I)
TRAILING_REACTION = re.compile(r"(?:[\s.,!…—()😂🤣😅😉💀🤡]|\b(?:ахах[а-х]*|хах[а-х]*|пхпх|lol|lmao)\b)+$", re.I)
FRIENDLY = re.compile(r"(?:дякую|спасибо|дякс|вибач(?:те)?|вибачай|пробач(?:те)?|извини(?:те)?|сорі|сорри|ти молодець|ты молодец|ти красава|ты красава)[\s.!💜❤️]*", re.I)
DECAY = 24 * 3600
DURATIONS = (900, 3600, 6 * 3600, 24 * 3600)
REASON = "повторні образи, адресовані Nebulla AI"


def _normal(raw):
    s = unicodedata.normalize("NFKC", raw or "").casefold()
    return "".join(c for c in s if unicodedata.category(c) != "Cf")


def addressed(message, raw, bot_id):
    reply = getattr(message, "reply_to_message", None)
    sender = getattr(reply, "from_user", None)
    via = getattr(reply, "via_bot", None)
    text = _normal(raw)
    return bool(PREFIX.match(text) or SUFFIX.search(TRAILING_REACTION.sub("", text))
                or re.search(r"(?<!\w)@nebulavcbot(?!\w)", text, re.I)
                or re.search(r"[,!:]\s*" + NAME + r"\s*[,!:]", text, re.I)
                or (sender and sender.id == bot_id)
                or (getattr(reply, "audio", None) and via and via.id == bot_id))


def direct_insult(raw, *, direct):
    """High precision only: don't sanction quotations, questions, or unclear targets."""
    if not direct or not raw or len(raw) > 180:
        return False
    s = _normal(raw)
    if EXPLICIT_JOKE.search(s) or any(c in s for c in '?«»"“”'):
        return False
    joke = bool(JOKE.search(s))
    s = PREFIX.sub("", s)
    s = MENTION.sub(" ", s)
    s = re.sub(r"[,!:;—]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" .…-")
    # Laughter/emoji alone is not a free pass for an explicit hostile imperative.
    s = TRAILING_REACTION.sub("", s).strip(" .…-")
    if DISMISS.fullmatch(s):
        return True
    return not joke and bool(TARGETED.fullmatch(s))


async def intercept_direct_abuse(db, message, raw, bot_id):
    """Early path for targeted messages, before games/chorus/LLM handlers."""
    if not raw or raw.lstrip().startswith(("/", "!")):
        return False
    private = getattr(getattr(message, "chat", None), "type", None) == "private"
    if not direct_insult(raw, direct=private or addressed(message, raw, bot_id)):
        return False
    return await gate(db, message, raw)


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ai_boundaries (
        user_id INTEGER PRIMARY KEY, strikes INTEGER NOT NULL,
        updated REAL NOT NULL, until_at REAL NOT NULL)""")


def remaining(db, user_id, now=None):
    now = time.time() if now is None else now
    _schema(db)
    row = db.execute("SELECT until_at FROM ai_boundaries WHERE user_id=?", (user_id,)).fetchone()
    return max(0, math.ceil(row[0] - now)) if row else 0


def duration_text(seconds):
    h, rest = divmod(max(0, int(seconds)), 3600)
    m, s = divmod(rest, 60)
    return " ".join(x for x in (f"{h} год" if h else "", f"{m} хв" if m else "", f"{s} с" if s else "") if x) or "0 с"


def notice(seconds):
    return f"🤖 ШІ ігнорує вас.\n⏳ Залишилося: {duration_text(seconds)}.\nПричина: {REASON}."


def decide(db, user_id, raw, *, direct=True, now=None):
    """Returns a local response or None. Active blocks do not extend on retries."""
    now = time.time() if now is None else now
    left = remaining(db, user_id, now)
    if left:
        return notice(left)
    _schema(db)
    row = db.execute("SELECT strikes,updated FROM ai_boundaries WHERE user_id=?", (user_id,)).fetchone()
    strikes = max(0, row[0] - int(max(0, now - row[1]) // DECAY)) if row else 0
    if not direct_insult(raw, direct=direct):
        clean = PREFIX.sub("", raw).strip()
        if row and FRIENDLY.fullmatch(clean) and strikes:
            with db:
                db.execute("UPDATE ai_boundaries SET strikes=?,updated=? WHERE user_id=?", (strikes-1, now, user_id))
        return None
    strikes = min(strikes + 1, 2 + len(DURATIONS))
    seconds = DURATIONS[strikes-3] if strikes >= 3 else 0
    with db:
        db.execute("INSERT INTO ai_boundaries VALUES (?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET strikes=excluded.strikes,updated=excluded.updated,until_at=excluded.until_at", (user_id, strikes, now, now+seconds))
    if seconds:
        return notice(seconds)
    if strikes == 1:
        return "Давай нормально спілкуватися, без образ 🙂"
    return "Будь ласка, припини образи. Якщо це повториться, я тимчасово не відповідатиму на твої запити до ШІ."


async def gate(db, message, raw, *, direct=True):
    user = getattr(message, "from_user", None)
    if not user or getattr(user, "is_bot", False) or getattr(message, "sender_chat", None):
        return False
    response = decide(db, user.id, raw, direct=direct)
    if response is None:
        return False
    await message.reply(response, parse_mode=None)
    return True
