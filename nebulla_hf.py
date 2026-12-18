"""Private, one-shot RP previews. Only the public community Space is used."""
import asyncio
import base64
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiogram import F
from aiogram.filters import Command
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup

SPACE = "ShaundeOoO/ltx-2.3-fast"
ROOT = Path.home() / "nebulla_assets" / "events" / "seven_sins"
BUSY = asyncio.Lock()
SCENES = {
    "hit": ("wrath", "A horned knight strikes a shield once. Sparks scatter and fade."),
    "punish": ("wrath", "A demon queen lowers her scepter and a circle of light surrounds the kneeling knight."),
    "burn": ("wrath", "A sorceress raises her hands. A spectral figure dissolves into fiery embers."),
    "slap": ("wrath", "A demon noblewoman slaps an adult aristocrat once. His head turns, his hair follows."),
    "kill": ("wrath", "A victorious knight lowers his blade while a silver spirit rises from fallen armor."),
    "kiss": ("lust", "Two adult lovers lean in, share a gentle kiss, and slowly pull apart."),
}


class Problem(Exception):
    pass


def check(status):
    if status in (401,403):
        raise Problem("Hugging Face відхилив доступ. Перевір HF_TOKEN та права.")
    if status in (402,429):
        raise Problem("Ліміт або квота HF. Зупинено без платного повтору.")
    if status != 200:
        raise Problem(f"HF повернув HTTP {status}. Перевір /hfcheck пізніше.")


async def endpoint(session):
    token = os.environ.get("HF_TOKEN","").strip()
    if not re.fullmatch(r"hf_[a-zA-Z0-9]+",token):
        raise Problem("Перевір HF_TOKEN у .env і перезапусти сервіс.")
    headers = {"Authorization":"Bearer "+token}
    async with session.get("https://huggingface.co/api/whoami-v2",headers=headers,allow_redirects=False) as r:
        check(r.status)
    async with session.get("https://huggingface.co/api/spaces/"+SPACE,allow_redirects=False) as r:
        check(r.status)
        meta = await r.json()
    host = meta.get("host") or meta.get("subdomain") or ""
    host = urlsplit(host).hostname if host.startswith("https://") else host
    host = (host or "").removesuffix(".hf.space")
    if not re.fullmatch(r"shaundeooo-ltx-2-*3-fast",host):
        raise Problem("Не вдалося підтвердити адресу Space. Генерацію зупинено.")
    api = f"https://{host}.hf.space/gradio_api"
    async with session.get(api+"/info",headers=headers,allow_redirects=False) as r:
        check(r.status)
        if "/generate" not in (await r.json()).get("named_endpoints",{}):
            raise Problem("Space не оголошує /generate. Запит не надіслано.")
    return api+"/call/generate",headers


def decode_sse(raw):
    for block in raw.replace(b"\r\n",b"\n").split(b"\n\n"):
        if b"event: error" in block:
            if b"quota" in block.lower():
                raise Problem("Квота ZeroGPU вичерпана. Спробуй після її відновлення.")
            raise Problem("Space не завершив генерацію. Перевір квоту та стан сервісу.")
        if b"event: complete" in block:
            data = next((x[5:] for x in block.splitlines() if x.startswith(b"data:")),b"")
            uri = json.loads(data)[0]["video"]["url"]
            prefix,_,payload=uri.partition(",")
            if prefix not in ("data:video/mp4;base64","data:video/h264;base64"):
                raise Problem("Невідомий формат відповіді HF.")
            video=base64.b64decode(payload,validate=True)
            if video[4:8]!=b"ftyp":
                raise Problem("HF не повернув MP4.")
            return video
    raise Problem("Потік HF перервався. Автоматичного повтору немає.")


async def generate(session,url,headers,photo,prompt):
    uri="data:image/jpeg;base64,"+base64.b64encode(photo).decode()
    inputs=[uri,prompt,"flicker, text, distorted faces, extra fingers","1080p",6,-1,"video/h264-mp4",False,True]
    async with session.post(url,json={"data":inputs},headers=headers,allow_redirects=False) as r:
        check(r.status)
        job=(await r.json()).get("event_id","")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",job):
            raise Problem("HF не підтвердив запуск.")
    async with session.get(url+"/"+job,headers=headers,allow_redirects=False) as r:
        check(r.status)
        raw=bytearray()
        async for part in r.content.iter_chunked(65536):
            raw.extend(part)
            if len(raw)>48*1024*1024:
                raise Problem("Відповідь HF завелика.")
    return await asyncio.to_thread(decode_sse,bytes(raw))


async def convert(src,dst):
    filters=("scale=1080:1080:force_original_aspect_ratio=decrease:force_divisible_by=2,"
             "pad=1080:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,tpad=stop_mode=clone:stop_duration=0.15,"
             "minterpolate=fps=30:mi_mode=mci:me_mode=bidir:search_param=8")
    proc=await asyncio.create_subprocess_exec("nice","-n","15","ffmpeg","-nostdin","-v","error",
        "-protocol_whitelist","file","-f","mov","-threads","1","-i",str(src),"-an","-sn","-dn",
        "-filter_threads","1","-vf",filters,"-frames:v","180","-c:v","libx264","-threads","1",
        "-preset","veryfast","-crf","19","-pix_fmt","yuv420p","-movflags","+faststart",str(dst),
        env={"PATH":os.environ["PATH"]},stderr=asyncio.subprocess.DEVNULL)
    try:
        code=await asyncio.wait_for(proc.wait(),600)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if code or not dst.is_file() or not 0<dst.stat().st_size<49_000_000:
        raise Problem("Не вдалося обробити MP4. Перевір FFmpeg на VPS.")


def register(dp,owner):
    async def command_handler(message,command):
        if message.chat.id!=owner or message.from_user.id!=owner:
            return
        preview=command.command.lower()=="animate"
        key=(command.args or "").strip().lower()
        original=message.reply_to_message
        if preview and (key not in SCENES or not original or not original.photo):
            return await message.answer("Відповідай на фото командою /animate hit. Фото буде передано до публічного Space на Hugging Face. Варіанти: "+", ".join(SCENES))
        if BUSY.locked():
            return await message.answer("Вже виконується запит HF. Дочекайся завершення.")
        async with BUSY:
            status=await message.answer("Перевіряю HF…")
            try:
                if not shutil.which("ffmpeg"):
                    raise Problem("На VPS немає FFmpeg.")
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600,connect=20)) as session:
                    url,headers=await asyncio.wait_for(endpoint(session),60)
                    if not preview:
                        return await status.edit_text("✅ Токен прийнято, /generate доступний. Квоту й генерацію не перевірено. Відповідай на власне фото командою /animate hit. Фото отримає сторонній Space HF.")
                    photo=original.photo[-1]
                    if (photo.file_size or 0)>6_000_000:
                        raise Problem("Фото завелике. Надішли JPEG до 6 МБ.")
                    buf=await message.bot.download(photo)
                    await status.edit_text("Генерую один тест у HF. Запит використовує квоту ZeroGPU.")
                    prompt=SCENES[key][1]+" Dark gothic fantasy, natural human motion, locked camera, keep faces and clothing consistent, one continuous shot."
                    video=await generate(session,url,headers,buf.getvalue(),prompt)
                await status.edit_text("Обробляю відео до 1080 × 1080, 30 FPS…")
                drafts=ROOT/"drafts"
                drafts.mkdir(parents=True,exist_ok=True,mode=0o700)
                ref=key+"-"+secrets.token_hex(8)
                draft=drafts/(ref+".mp4")
                with tempfile.TemporaryDirectory(dir=drafts) as tmp:
                    src=Path(tmp)/"source.mp4"
                    src.write_bytes(video)
                    out=Path(tmp)/"out.mp4"
                    await convert(src,out)
                    out.replace(draft)
                buttons=[InlineKeyboardButton(text=t,callback_data=f"hfskin:{op}:{ref}") for op,t in (("yes","✅ Затвердити"),("no","🗑 Відхилити"))]
                await message.bot.send_animation(owner,FSInputFile(draft),caption=key,reply_markup=InlineKeyboardMarkup(inline_keyboard=[buttons]))
                await status.edit_text("Готово. Для нової версії повтори команду у відповідь на фото.")
            except Problem as exc:
                await status.edit_text(str(exc))
            except TimeoutError:
                await status.edit_text("Час очікування минув. Перевір /hfcheck. Повторний запит не надсилався.")
            except Exception as exc:
                logging.warning("HF preview failed: %s",type(exc).__name__)
                await status.edit_text("Помилка HF або доставки: "+type(exc).__name__)

    async def decide(q):
        if q.from_user.id!=owner or not q.message or q.message.chat.id!=owner:
            return await q.answer("Недоступно.")
        match=re.fullmatch(r"hfskin:(yes|no):(([a-z]+)-[0-9a-f]{16})",q.data)
        if not match or match[3] not in SCENES:
            return await q.answer("Некоректна дія.")
        path=ROOT/"drafts"/(match[2]+".mp4")
        if not path.is_file():
            return await q.answer("Уже оброблено.")
        if match[1]=="yes":
            folder=ROOT/SCENES[match[3]][0]
            folder.mkdir(exist_ok=True)
            path.replace(folder/(match[3]+".mp4"))
            note="✅ Збережено: "+match[3]+".mp4"
        else:
            path.unlink()
            note="Чернетку видалено."
        await q.answer(note)
        await q.message.edit_caption(caption=note,reply_markup=None)

    dp.message.register(command_handler,F.chat.type=="private",F.from_user.id==owner,Command("hfcheck","animate"))
    dp.callback_query.register(decide,F.data.startswith("hfskin:"))
