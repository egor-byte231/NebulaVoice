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

SPACE = "Lightricks/LTX-2-3"
WAN = "zerogpu-aoti/wan2-2-fp8da-aoti-faster"
ROOT = Path.home() / "nebulla_assets" / "events" / "seven_sins"
MAX_GENERATIONS = 3
SCENES = {'hit': 'wrath', 'punish': 'wrath', 'burn': 'wrath', 'slap': 'wrath', 'kill': 'wrath', 'kiss': 'lust'}


class Problem(Exception):
    pass


def check(status):
    if status in (401,403):
        raise Problem("Hugging Face відхилив доступ. Перевір HF_TOKEN та права.")
    if status in (402,429):
        raise Problem("Ліміт або квота HF. Зупинено без платного повтору.")
    if status != 200:
        raise Problem("Запит HF завершився помилкою.")


def error_detail(raw):
    """Extract only the public message, never dump response objects or HTML."""
    def message(value, depth=0):
        if depth>5:
            return ""
        if isinstance(value,str):
            return value.strip()
        if isinstance(value,dict):
            for field in ("message","error","detail","msg","description","reason","errors"):
                item=message(value.get(field),depth+1)
                if item:
                    return item
        if isinstance(value,list):
            return " ".join(message(v,depth+1) for v in value[:3]).strip()
        return ""

    text=raw[:8192].decode("utf-8","replace").strip()
    try:
        text=message(json.loads(text))
    except (ValueError,RecursionError):
        if text.startswith(("{","[",'"')):
            return ""
    if not text or text.startswith("<"):
        return ""
    for name in ("HF_TOKEN","BOT_TOKEN"):
        secret=os.getenv(name,"").strip()
        if secret:
            text=text.replace(secret,"[приховано]")
    text=re.sub(r"(?i)(?:https?://|www\.|data:)[^\s]+","[посилання]",text)
    text=re.sub(r"(?i)\b(?:bearer\s+|hf_|\d{6,}:)[\w.~-]+","[приховано]",text)
    text=re.sub(r"(?i)\b(?:authorization|token|api[_-]?key|cookie|password)\s*[:=].*","[приховано]",text)
    return " ".join(text.split())[:600]


def service_error(stage,raw):
    detail=error_detail(raw)
    return Problem(stage+("\nHF: "+detail if detail else "\nHF не надав опису помилки."))


async def check_response(r,stage):
    if r.status==200:
        return
    try:
        async with asyncio.timeout(4):
            body=await r.content.readexactly(8192)
    except asyncio.IncompleteReadError as exc:
        body=exc.partial
    except (aiohttp.ClientError,TimeoutError):
        body=b""
    try:
        check(r.status)
    except Problem as exc:
        raise service_error(f"{stage} · HTTP {r.status} · {exc}",body) from None


async def get_info(session,url,label,headers=None):
    try:
        kwargs={"headers":headers} if headers else {}
        async with session.get(url,allow_redirects=False,**kwargs) as r:
            await check_response(r,label)
            return await r.json()
    except (aiohttp.ClientError,TimeoutError,ValueError) as exc:
        raise Problem(f"{label} — {type(exc).__name__}.") from None


async def auth(session):
    token = os.environ.get("HF_TOKEN","").strip()
    if not re.fullmatch(r"hf_[a-zA-Z0-9]+",token):
        raise Problem("Перевір HF_TOKEN у .env і перезапусти сервіс.")
    headers = {"Authorization":"Bearer "+token}
    await get_info(session,"https://huggingface.co/api/whoami-v2","Перевірка токена",headers)
    return headers


async def endpoint(session,wan=False,headers=None):
    headers=headers or await auth(session)
    name=WAN if wan else SPACE
    meta=await get_info(session,"https://huggingface.co/api/spaces/"+name,"Метадані Space")
    stage=(meta.get("runtime") or {}).get("stage")
    if stage in ("RUNTIME_ERROR","BUILD_ERROR","PAUSED","CONFIG_ERROR","NO_APP_FILE"):
        raise Problem(f"Space недоступний ({stage}).")
    host = meta.get("host") or meta.get("subdomain") or ""
    host = urlsplit(host).hostname if host.startswith("https://") else host
    host = (host or "").removesuffix(".hf.space")
    expected = WAN.replace("/","-") if wan else "lightricks-ltx-2-3"
    if not re.fullmatch(expected,host):
        raise Problem("Не вдалося підтвердити адресу Space.")
    api = f"https://{host}.hf.space/gradio_api"
    if not wan:
        headers={"X-HF-Authorization":headers["Authorization"]}
    info=await get_info(session,api+"/info","Gradio API",headers)
    route="/generate_video"
    if route not in info.get("named_endpoints",{}):
        raise Problem("Space не оголошує "+route+".")
    if not wan:
        params=info["named_endpoints"][route].get("parameters",[])
        if len(params)!=8:
            raise Problem("Змінився API LTX-2.3. Фото не передано.")
    return api+"/call"+route,headers


async def report(session):
    headers=await asyncio.wait_for(auth(session),15)
    async def probe(wan):
        try:
            await asyncio.wait_for(endpoint(session,wan,headers),30)
            return "✅ API доступний"
        except Problem as exc:
            return str(exc)
        except TimeoutError:
            return "Час перевірки вичерпано."
    ltx,wan=await asyncio.gather(probe(False),probe(True))
    return (f"✅ Токен прийнято.\nLTX-2.3 Lightricks — {ltx}\nWan — {wan}\n"
            "Квоту не перевірено. Команди у відповідь на фото передадуть його обраному Space.\n"
            "LTX-2.3 /animate hit <промпт> · Wan /animatewan hit <промпт>")


def decode_sse(raw,file_output=False):
    for block in raw.replace(b"\r\n",b"\n").split(b"\n\n"):
        lines=block.splitlines()
        event=next((x[6:].strip() for x in lines if x.startswith(b"event:")),b"")
        if event not in (b"error",b"complete"):
            continue
        data=b"\n".join(x[5:].lstrip() for x in lines if x.startswith(b"data:"))
        if event==b"error":
            raise service_error("Генерація · Gradio event: error",data)
        if event==b"complete":
            if data.lstrip().startswith(b"{"):
                raise service_error("Генерація · неочікувана відповідь HF",data)
            outputs=json.loads(data)
            if not isinstance(outputs,list) or not outputs or not isinstance(outputs[0],dict):
                raise Problem("Space не повернув відео або опису помилки.")
            result=outputs[0]
            if file_output:
                file=result.get("video",result)
                path=file.get("path","") if isinstance(file,dict) else ""
                if not isinstance(path,str) or not re.fullmatch(r"/tmp/[a-zA-Z0-9_./-]+[.]mp4",path) or ".." in path:
                    raise Problem("Некоректний шлях відео HF.")
                return path
            uri=result["video"]["url"]
            prefix,_,payload=uri.partition(",")
            if prefix not in ("data:video/mp4;base64","data:video/h264;base64"):
                raise Problem("Невідомий формат відповіді HF.")
            video=base64.b64decode(payload,validate=True)
            if video[4:8]!=b"ftyp":
                raise Problem("HF не повернув MP4.")
            return video
    raise Problem("Потік HF перервався. Автоматичного повтору немає.")


async def generate(session,url,headers,photo,prompt):
    ext="png" if photo.startswith(b"\x89PNG") else "jpg"
    mime="image/png" if ext=="png" else "image/jpeg"
    ltx=url.startswith("https://lightricks-ltx-2-3.hf.space/")
    api=url.split("/call/")[0]
    form=aiohttp.FormData()
    form.add_field("files",photo,filename="image."+ext,content_type=mime)
    async with session.post(api+"/upload",data=form,headers=headers,allow_redirects=False) as r:
        await check_response(r,"Завантаження фото")
        path=(await r.json())[0]
    if not isinstance(path,str) or not path.startswith("/tmp/") or ".." in path:
        raise Problem("Некоректна відповідь завантаження HF.")
    image={"path":path,"orig_name":"image."+ext,"meta":{"_type":"gradio.FileData"}}
    inputs=([image,prompt,5,False,42,True,1024,1024] if ltx
            else [image,prompt,4,"",5,1,1,42,True])
    async with session.post(url,json={"data":inputs},headers=headers,allow_redirects=False) as r:
        await check_response(r,"Запуск генерації")
        response=await r.json()
        job=response.get("event_id","") if isinstance(response,dict) else ""
        if not isinstance(job,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",job):
            raise service_error("HF не підтвердив запуск.",json.dumps(response,ensure_ascii=False).encode())
    async with session.get(url+"/"+job,headers=headers,allow_redirects=False) as r:
        await check_response(r,"Очікування відео")
        raw=bytearray()
        async for part in r.content.iter_chunked(65536):
            raw.extend(part)
            if len(raw)>48*1024*1024:
                raise Problem("Відповідь HF завелика.")
    result=await asyncio.to_thread(decode_sse,bytes(raw),True)
    async with session.get(api+"/file="+result,headers=headers,allow_redirects=False) as r:
        await check_response(r,"Завантаження MP4")
        video=bytearray()
        async for part in r.content.iter_chunked(65536):
            video.extend(part)
            if len(video)>40*1024*1024:
                raise Problem("MP4 Wan завеликий.")
        if video[4:8]!=b"ftyp":
            raise Problem("HF не повернув MP4.")
        return bytes(video)


async def track(status,work,label,progress=None):
    task=asyncio.ensure_future(work)
    start=asyncio.get_running_loop().time()
    try:
        while not task.done():
            seconds=int(asyncio.get_running_loop().time()-start)
            pct="" if progress is None else f" · {progress[0]}%"
            try:
                await asyncio.wait_for(status.edit_text(f"{label}{pct} · {seconds//60}:{seconds%60:02d}"),4)
            except Exception:
                logging.info("Skipped HF progress edit")
            await asyncio.wait({task},timeout=5)
        return await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)


async def convert(src,dst,progress=None,duration=6):
    probe=await asyncio.create_subprocess_exec("ffprobe","-v","error","-protocol_whitelist","file",
        "-f","mov","-select_streams","v:0","-show_entries","stream=duration","-of","csv=p=0",str(src),
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,env={"PATH":os.environ["PATH"]})
    try:
        output,_=await asyncio.wait_for(probe.communicate(),15)
        duration=min(6,float(output.strip()))
    except ValueError:
        pass
    finally:
        if probe.returncode is None:
            probe.kill()
            await probe.wait()
    target=max(1,round(duration*30))
    filters=("scale=1080:1080:force_original_aspect_ratio=decrease:force_divisible_by=2,"
             "pad=1080:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,tpad=stop_mode=clone:stop_duration=0.15,"
             "minterpolate=fps=30:mi_mode=mci:me_mode=bidir:search_param=8")
    proc=await asyncio.create_subprocess_exec("nice","-n","15","ffmpeg","-nostdin","-v","error",
        "-protocol_whitelist","file","-f","mov","-threads","1","-i",str(src),"-an","-sn","-dn",
        "-progress","pipe:1","-nostats","-filter_threads","1","-vf",filters,"-frames:v",str(target),"-c:v","libx264","-threads","1",
        "-preset","veryfast","-crf","19","-pix_fmt","yuv420p","-movflags","+faststart",str(dst),
        stdout=asyncio.subprocess.PIPE,env={"PATH":os.environ["PATH"]},stderr=asyncio.subprocess.DEVNULL)
    try:
        async with asyncio.timeout(600):
            async for line in proc.stdout:
                if progress is not None and line.startswith(b"frame="):
                    progress[0]=min(99,100*int(line.split(b"=")[1])//target)
            code=await proc.wait()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if code or not dst.is_file() or not 0<dst.stat().st_size<49_000_000:
        raise Problem("Не вдалося обробити MP4. Перевір FFmpeg на VPS.")


def backup(key, data):
    if not data or len(data)>6_000_000:
        raise Problem("Надішли PNG або JPEG до 6 МБ.")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        ext="png"
    elif data.startswith(b"\xff\xd8\xff"):
        ext="jpg"
    else:
        raise Problem("Потрібне фото PNG або JPEG.")
    import hashlib
    folder=ROOT/SCENES[key]/"sources"
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    file=folder/(key+"-"+hashlib.sha256(data).hexdigest()+"."+ext)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        tmp=Path(temp)/"photo"
        tmp.write_bytes(data)
        tmp.replace(file)
    if file.read_bytes()!=data:
        raise Problem("Не вдалося перевірити копію на VPS.")
    return file


def activate_photo(key,source):
    folder=ROOT/SCENES[key]
    target=folder/(key+source.suffix)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        tmp=Path(temp)/"copy"
        os.link(source,tmp)
        tmp.replace(target)
    other=".jpg" if source.suffix==".png" else ".png"
    (folder/(key+other)).unlink(missing_ok=True)
    return target


def fallback(key):
    folder=ROOT/SCENES[key]
    for ext in ("png","jpg"):
        photo=folder/(key+"."+ext)
        if photo.is_file() and photo.stat().st_size:
            return photo


async def send_event(bot,chat_id,uid,key,**kwargs):
    # Until the event inventory launches only the owner can equip these skins.
    if key not in SCENES or str(uid)!=os.getenv("OWNER_ID"):
        return None
    from aiogram.exceptions import TelegramBadRequest
    video=ROOT/SCENES[key]/(key+".mp4")
    try:
        if video.is_file() and video.stat().st_size:
            return await bot.send_animation(chat_id,FSInputFile(video),**kwargs)
    except (OSError,TelegramBadRequest):
        logging.warning("RP animation unavailable: %s",key)
    photo=fallback(key)
    if photo:
        try:
            return await bot.send_photo(chat_id,FSInputFile(photo),**kwargs)
        except (OSError,TelegramBadRequest):
            logging.warning("RP backup unavailable: %s",key)
    return None


def register(dp,owner):
    slots=asyncio.BoundedSemaphore(MAX_GENERATIONS)
    maintenance=asyncio.Lock()
    encoder=asyncio.Lock()


    async def command_handler(message,command):
        if message.chat.id!=owner or message.from_user.id!=owner:
            return
        wan=command.command.lower()=="animatewan"
        save_only=command.command.lower()=="skinphoto"
        preview=save_only or wan or command.command.lower()=="animate"
        args=(command.args or "").strip()
        key=args.lower()
        if preview and not save_only:
            parts=args.split(maxsplit=1)
            key=parts[0].lower() if parts else ""
            prompt=parts[1] if len(parts)==2 else ""
            if key not in SCENES or not prompt:
                return await message.answer(
                    "Відповідай на фото командою з власним описом руху.\n"
                    f"/{command.command} hit Демон б’є кулаком по центру щита, щит відхиляється назад.\n"
                    "Скіни: "+", ".join(SCENES)+"\nФото й опис отримає сторонній Space HF. Запит ще не відправлено.",
                    parse_mode=None)
        original=message.reply_to_message
        if command.command.lower()=="skinstatus":
            if key not in SCENES:
                return await message.answer("Приклад: /skinstatus hit")
            folder=ROOT/SCENES[key]
            count=sum(1 for path in (folder/"sources").glob(key+"-*") if path.is_file())
            video=folder/(key+".mp4")
            drafts=list((ROOT/"drafts").glob(key+"-*.mp4"))
            active=video.is_file() and video.stat().st_size>0
            reserve=fallback(key)
            detail=f"{video.name} · {video.stat().st_size} байт" if active else "немає"
            return await message.answer(f"{folder}\nВідео: {detail}\nРезерв: {reserve.name if reserve else 'немає'}\nЧернеток MP4: {len(drafts)} · копій фото: {count}",parse_mode=None)
        photo=(original.photo[-1] if original.photo else original.document) if original else None
        if preview and (key not in SCENES or not photo):
            if save_only:
                return await message.answer("Відповідай на фото командою /skinphoto hit")
            return await message.answer(f"Відповідай на фото: /{command.command} {key} <власний промпт>",parse_mode=None)
        generating=preview and not save_only
        gate=slots if generating else maintenance
        if gate.locked():
            if generating:
                return await message.answer(f"Усі {MAX_GENERATIONS} слоти зайняті. Запит не надіслано. Повтори після завершення одного відео.")
            return await message.answer("Попередня перевірка або запис фото ще триває.")
        async with gate:
            label=(key+(" · Wan · " if wan else " · LTX-2.3 · ")) if generating else ""
            status=await message.answer(label+"Зберігаю фото…" if preview else "Перевіряю HF…")
            try:
                if preview:
                    if (photo.file_size or 0)>6_000_000:
                        raise Problem("Надішли PNG або JPEG до 6 МБ.")
                    data=(await message.bot.download(photo)).getvalue()
                    source=await asyncio.to_thread(backup,key,data)
                    if save_only:
                        saved=activate_photo(key,source)
                        return await status.edit_text(f"✅ Резерв збережено: {saved}. Відео не змінено.",parse_mode=None)
                    await message.answer(f"✅ Фото записано й перевірено на VPS: {source}",parse_mode=None)
                if not shutil.which("ffmpeg"):
                    raise Problem("На VPS немає FFmpeg.")
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600,connect=20)) as session:
                    if not preview:
                        return await status.edit_text(await report(session),parse_mode=None)
                    url,headers=await asyncio.wait_for(endpoint(session,wan),60)

                    video=await track(status,generate(session,url,headers,data,prompt),label+"1/3 · Очікування відео HF")

                drafts=ROOT/"drafts"
                drafts.mkdir(parents=True,exist_ok=True,mode=0o700)
                ref=key+"-"+secrets.token_hex(8)
                draft=drafts/(ref+".mp4")
                with tempfile.TemporaryDirectory(dir=drafts) as tmp:
                    src=Path(tmp)/"source.mp4"
                    src.write_bytes(video)
                    out=Path(tmp)/"out.mp4"
                    progress=[0]
                    # The VPS has two vCPUs. Serialize only local interpolation/encoding.
                    if encoder.locked():
                        try:
                            await status.edit_text(label+"2/3 · Очікую на вільний FFmpeg")
                        except Exception:
                            logging.info("Skipped HF encoder wait edit")
                    async with encoder:
                        await track(status,convert(src,out,progress,5),label+"2/3 · Обробка на VPS",progress)
                    size=out.stat().st_size
                    os.link(source,draft.with_suffix(source.suffix))
                    out.replace(draft)
                if not draft.is_file() or draft.stat().st_size!=size:
                    raise Problem("Запис MP4 не підтверджено.")
                buttons=[InlineKeyboardButton(text=t,callback_data=f"hfskin:{op}:{ref}") for op,t in (("yes","✅ Затвердити"),("no","🗑 Відхилити"))]
                await track(status,message.bot.send_animation(owner,FSInputFile(draft),caption=key,reply_markup=InlineKeyboardMarkup(inline_keyboard=[buttons])),label+"3/3 · MP4 на VPS · Надсилання")
                await status.edit_text(label+"100% · Чернетку збережено на VPS. Натисни «Затвердити», щоб активувати відео.")
            except Problem as exc:
                await status.edit_text(label+str(exc),parse_mode=None,disable_web_page_preview=True)
            except TimeoutError:
                await status.edit_text(label+"Час очікування минув. Перевір /hfcheck. Повторний запит не надсилався.")
            except Exception as exc:
                logging.warning("HF preview failed: %s",type(exc).__name__)
                await status.edit_text(label+"Помилка HF або доставки: "+type(exc).__name__)

    async def decide(q):
        if q.from_user.id!=owner or not q.message or q.message.chat.id!=owner:
            return await q.answer("Недоступно.")
        match=re.fullmatch(r"hfskin:(yes|no):(([a-z]+)-[0-9a-f]{16})",q.data)
        if not match or match[3] not in SCENES:
            return await q.answer("Некоректна дія.")
        path=ROOT/"drafts"/(match[2]+".mp4")
        if not path.is_file():
            return await q.answer("Уже оброблено.")
        photos=[path.with_suffix(ext) for ext in (".png",".jpg") if path.with_suffix(ext).is_file()]
        if match[1]=="yes":
            folder=ROOT/SCENES[match[3]]
            folder.mkdir(exist_ok=True)
            size=path.stat().st_size
            if not size:
                return await q.answer("Порожнє відео. Не активовано.")
            dest=folder/(match[3]+".mp4")
            for photo in photos:
                activate_photo(match[3],photo)
                photo.unlink()
            path.replace(dest)
            if not dest.is_file() or dest.stat().st_size!=size:
                return await q.answer("Не вдалося підтвердити запис на VPS.")
            note=f"✅ Активовано {dest.name} · {size} байт"
            if not fallback(match[3]):
                note+=" · Резерв додай через /skinphoto "+match[3]
        else:
            path.unlink()
            for photo in photos: photo.unlink()
            note="Чернетку видалено."
        await q.answer(note)
        await q.message.edit_caption(caption=note,reply_markup=None)

    dp.message.register(command_handler,F.chat.type=="private",F.from_user.id==owner,Command("hfcheck","animate","animatewan","skinstatus","skinphoto"))
    dp.callback_query.register(decide,F.data.startswith("hfskin:"))
