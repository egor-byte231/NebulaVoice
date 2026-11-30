"""Experimental local image signal inspection; not a SynthID decoder."""
import asyncio
import io
import logging
from aiogram import F
from aiogram.filters import Command

MAX_BYTES = 10 * 1024 * 1024

def inspect_image(data):
    import numpy as np
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        if im.width * im.height > 25_000_000:
            raise ValueError("Зображення завелике")
        size = im.size
        fmt = im.format
        metadata = list(im.info.keys())
        im.thumbnail((768, 768))
        a = np.asarray(im.convert("L"), dtype=np.float64)
    if min(a.shape) < 32:
        raise ValueError("Зображення замале")
    # Windowed high-pass residual; periodic peaks can also arise naturally.
    residual = a[1:, 1:] - a[:-1, 1:] - a[1:, :-1] + a[:-1, :-1]
    window = np.outer(np.hanning(residual.shape[0]), np.hanning(residual.shape[1]))
    spectrum = np.abs(np.fft.fftshift(np.fft.fft2(residual * window)))
    y, x = np.indices(spectrum.shape)
    radius = np.hypot((y-spectrum.shape[0]//2)/spectrum.shape[0], (x-spectrum.shape[1]//2)/spectrum.shape[1])
    band = spectrum[(radius > .08) & (radius < .45)]
    ratio = float(np.max(band) / max(float(np.median(band)), 1e-9))
    return (f"🔎 Nebulla Watermark Detector • v0.1\n\n"
            f"Формат: {fmt}\nРозмір: {size[0]} × {size[1]}\n"
            f"Поля метаданих: {', '.join(metadata[:12]) or 'немає'}\n"
            f"Спектральний пік / медіана: {ratio:.2f}\n\n"
            "Висновок: наявність водяного знака не встановлено. "
            "Показник експериментальний; природні текстури та JPEG також створюють піки. "
            "SynthID та криптографічні підписи не перевіряються.")

def register_detector(dp, bot, owner):
    gate = asyncio.Lock()

    @dp.message(Command("detect"), F.from_user.id == owner)
    async def detect(m):
        source = m.reply_to_message or m
        media = source.photo[-1] if source.photo else source.document
        if not media:
            await m.reply("Надішли /detect у відповідь на фото або файл зображення.")
            return
        if not media.file_size or media.file_size > MAX_BYTES:
            await m.reply("Допустимий розмір файлу: до 10 МБ.")
            return
        if gate.locked():
            await m.reply("Перевірка вже виконується.")
            return
        async with gate:
            try:
                buf = io.BytesIO()
                await bot.download(media, destination=buf, timeout=30)
                if buf.tell() > MAX_BYTES:
                    raise ValueError("Файл завеликий")
                result = await asyncio.to_thread(inspect_image, buf.getvalue())
                await m.reply(result, parse_mode=None)
            except Exception:
                logging.exception("Nebulla detector failed")
                await m.reply("Не вдалося перевірити зображення.")

    @dp.message(Command("detect"))
    async def deny(m):
        return
