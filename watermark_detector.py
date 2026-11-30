"""External SynthID detector link; local inference disabled."""
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

def register_detector(dp, bot, owner, get_miniapp):
    @dp.message(Command("detect"))
    async def launch(m):
        await m.reply(
            "🔎 Перевірка контенту на ШІ\n\nДля перевірки відкрийте офіційний детектор SynthID.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Відкрити SynthID ↗", url="https://synthid.com")]])
        )

    @dp.message(Command("detect_debug"))
    async def deny(m):
        return

    return None
