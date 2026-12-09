import asyncio
import html
import re
import unicodedata
from aiogram import F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from nebulla_game_format import player_link, player_quote
from whoami_categories import CATEGORIES, enabled_categories, set_category, choose_characters

games = {}
def kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t,d in row] for row in rows])
def norm(s):
    return re.sub(r"[^\w]", "", unicodedata.normalize("NFKC", s).casefold())
def name(u):
    return html.escape(u.full_name)
def lobby_text(users):
    names = player_quote([player_link(user.full_name, uid) for uid, user in users.items()], html=True)
    return (f"🎭 Хто я?\nРеєстрація: 2–20 гравців.\nВідкрийте бота в ЛС перед вступом.\n"
            f"Учасники: {len(users)}\n{names}")

def install(dp, owner):
    async def admin(bot, chat, uid):
        if uid == owner: return True
        try: return (await bot.get_chat_member(chat, uid)).status in ("administrator","creator")
        except Exception: return False
    def settings(chat):
        enabled = enabled_categories(chat)
        return kb(*[[(("✅ " if c in enabled else "❌ ")+c, f"wa:cat:{i}")] for i,c in enumerate(CATEGORIES)])
    async def turn(bot, chat, g):
        if games.get(chat) is not g: return
        uid = g["order"][g["index"]]
        g["serial"] += 1
        serial = g["serial"]
        await bot.send_message(chat, f"🎭 Хто я?\nХід: {name(g['users'][uid])}\nПостав запитання в чаті. Інші відповідають так або ні.\n/guess відповідь — відгадати себе.\n60 секунд.", parse_mode="HTML", reply_markup=kb([("⏭ Пропустити хід","wa:skip")]))
        async def timeout():
            await asyncio.sleep(60)
            if games.get(chat) is g and g["serial"] == serial:
                g["index"] = (g["index"]+1)%len(g["order"])
                await turn(bot,chat,g)
        asyncio.create_task(timeout())
    @dp.message(Command("whoamisettings"), F.chat.type.in_({"group","supergroup"}))
    async def config(m):
        if not await admin(m.bot,m.chat.id,m.from_user.id): return await m.answer("Лише адміністратори.")
        await m.answer("⚙️ Категорії гри Хто я?",reply_markup=settings(m.chat.id))
    @dp.message(Command("whoami"), F.chat.type.in_({"group","supergroup"}))
    async def start(m, actor=None):
        actor=actor or m.from_user
        chat=m.chat.id
        if chat in games: return await m.answer("Гра вже відкрита.")
        g={"host":actor.id,"users":{},"phase":"lobby","serial":0}
        games[chat]=g
        msg=await m.answer(lobby_text(g["users"]),parse_mode="HTML",reply_markup=kb([("➕ Вступити","wa:join"),("➖ Вийти","wa:leave")],[("▶️ Почати","wa:start"),("❌ Скасувати","wa:stop")],[("⚙️ Категорії","wa:settings")]))
        g["message"]=msg.message_id
        async def expire():
            await asyncio.sleep(120)
            if games.get(chat) is g and g["phase"]=="lobby":
                games.pop(chat,None)
                await m.bot.edit_message_text("Реєстрацію завершено. Запустіть /whoami знову.",chat_id=chat,message_id=msg.message_id)
        asyncio.create_task(expire())
    @dp.callback_query(F.data.startswith("wa:"))
    async def callback(q):
        if not q.message: return await q.answer()
        chat=q.message.chat.id; uid=q.from_user.id; action=q.data[3:]
        if action=="settings":
            g=games.get(chat)
            if not g or g["phase"]!="lobby" or q.message.message_id!=g.get("message"):
                return await q.answer("Реєстрацію закрито")
            if not await admin(q.bot,chat,uid):
                return await q.answer("Лише адміністратори",show_alert=True)
            await q.answer()
            return await q.message.answer("⚙️ Категорії гри Хто я?",reply_markup=settings(chat))
        if action.startswith("cat:"):
            if not await admin(q.bot,chat,uid): return await q.answer("Лише адміністратори",show_alert=True)
            try:
                c=CATEGORIES[int(action.split(":")[1])]
                set_category(chat,c,c not in enabled_categories(chat))
            except (ValueError,IndexError): return await q.answer("Залиште хоча б одну категорію",show_alert=True)
            await q.message.edit_reply_markup(reply_markup=settings(chat))
            return await q.answer()
        g=games.get(chat)
        if not g: return await q.answer("Гра завершена")
        if action in ("join","leave","start","stop") and (g["phase"]!="lobby" or q.message.message_id!=g.get("message")): return await q.answer("Реєстрацію закрито")
        if action=="join":
            if uid in g["users"]: return await q.answer("Ви вже в грі")
            if len(g["users"])>=20: return await q.answer("Місць немає")
            try: await q.bot.send_message(uid,"🎭 Ви приєднуєтесь до гри Хто я?")
            except Exception: return await q.answer("Спочатку відкрийте бота в ЛС та натисніть Start",show_alert=True)
            if games.get(chat) is not g or g["phase"]!="lobby" or len(g["users"])>=20: return await q.answer("Вступ недоступний")
            g["users"][uid]=q.from_user
        elif action=="leave":
            if uid not in g["users"]: return await q.answer("Ви не в грі")
            g["users"].pop(uid)
        elif action in ("start","stop"):
            if uid!=g["host"] and not await admin(q.bot,chat,uid): return await q.answer("Лише організатор або адміністратор")
            if action=="stop":
                games.pop(chat,None); await q.message.edit_text("Гру скасовано."); return await q.answer()
            if len(g["users"])<2: return await q.answer("Потрібно мінімум 2 гравці")
            g["phase"]="starting"
            g["order"]=list(g["users"]); g["index"]=0
            g["roles"]=dict(zip(g["order"],choose_characters(chat,len(g["order"]))))
            try:
                for player in g["order"]:
                    lines=[f"{name(g['users'][other])}: {html.escape(role['name'])}" for other,role in g["roles"].items() if other!=player]
                    await q.bot.send_message(player,"🎭 Персонажі інших гравців:\n"+"\n".join(lines),parse_mode="HTML")
            except Exception:
                games.pop(chat,None); await q.message.edit_text("Не вдалося надіслати ролі. Почніть гру знову."); return await q.answer()
            if games.get(chat) is not g: return await q.answer()
            g["phase"]="playing"; await q.message.edit_text("🎭 Гра почалася! Персонажі в ЛС.")
            await q.answer(); return await turn(q.bot,chat,g)
        elif action=="skip":
            if g["phase"]!="playing" or uid!=g["order"][g["index"]]: return await q.answer("Не ваш хід")
            g["index"]=(g["index"]+1)%len(g["order"]); await q.answer(); return await turn(q.bot,chat,g)
        else: return await q.answer()
        await q.answer()
        await q.message.edit_text(lobby_text(g["users"]),parse_mode="HTML",reply_markup=q.message.reply_markup)
    @dp.message(Command("guess"), F.chat.type.in_({"group","supergroup"}))
    async def guess(m):
        g=games.get(m.chat.id)
        if not g or g["phase"]!="playing": return
        uid=m.from_user.id
        if uid!=g["order"][g["index"]]: return await m.answer("Зараз не ваш хід.")
        parts=m.text.split(maxsplit=1)
        if len(parts)<2: return await m.answer("/guess персонаж")
        if norm(parts[1])==norm(g["roles"][uid]["name"]):
            games.pop(m.chat.id,None)
            await m.answer(f"🏆 {name(m.from_user)} переміг! Персонаж: {html.escape(g['roles'][uid]['name'])}",parse_mode="HTML")
        else:
            await m.answer("❌ Не вгадано.")
            g["index"]=(g["index"]+1)%len(g["order"]); await turn(m.bot,m.chat.id,g)
    @dp.message(Command("whoamistop"), F.chat.type.in_({"group","supergroup"}))
    async def stop(m):
        g=games.get(m.chat.id)
        if g and (m.from_user.id==g["host"] or await admin(m.bot,m.chat.id,m.from_user.id)):
            games.pop(m.chat.id,None); await m.answer("Гру завершено.")
    return start
