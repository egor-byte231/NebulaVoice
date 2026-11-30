"""Local forensic measurements, not a universal watermark decoder."""
import asyncio
import io
import logging
import json
import hashlib
import sqlite3
import math
import threading
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

_model_lock = threading.Lock()
_model = None

def load_model():
    global _model
    with _model_lock:
        if _model is None:
            import onnxruntime as ort
            from transformers import AutoImageProcessor
            path = Path(__file__).resolve().parent / 'models' / 'haywoodsloan'
            config = json.loads((path / 'config.json').read_text())
            labels = config.get('id2label', {})
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            opts.inter_op_num_threads = 1
            session = ort.InferenceSession(str(path / 'model_int8.onnx'), sess_options=opts, providers=['CPUExecutionProvider'])
            processor = AutoImageProcessor.from_pretrained(str(path), local_files_only=True)
            _model = session, processor, labels
        return _model

def model_score(data):
    import numpy as np
    from PIL import Image
    started = time.perf_counter()
    session, processor, labels = load_model()
    load_ms = (time.perf_counter() - started) * 1000
    ai = [int(k) for k,v in labels.items() if str(v).lower().strip() in {'ai','fake','synthetic','generated','ai-generated','ai_generated','artificial','ai generated','ai generated image','ai-generated image','fake image'}]
    if len(ai) != 1 or ai[0] not in (0,1):
        raise ValueError(f'Unrecognized model labels: {labels}')
    prep_ms = inference_ms = 0.0
    results = []
    with Image.open(io.BytesIO(data)) as im:
        if im.width * im.height > 25_000_000:
            raise ValueError('Image too large')
        rgb = im.convert('RGB')
        w,h = rgb.size
        cw,ch = max(1,w//2),max(1,h//2)
        cx,cy = (w-cw)//2,(h-ch)//2
        regions = [
            ('Ціле фото', (0,0,w,h)),
            ('Центр', (cx,cy,cx+cw,cy+ch)),
            ('Верхній лівий', (0,0,cw,ch)),
            ('Верхній правий', (w-cw,0,w,ch)),
            ('Нижній лівий', (0,h-ch,cw,h)),
            ('Нижній правий', (w-cw,h-ch,w,h)),
        ]
        for name,box in regions:
            started = time.perf_counter()
            x = processor(images=rgb.crop(box), return_tensors='np')['pixel_values'].astype(np.float32)
            prep_ms += (time.perf_counter()-started)*1000
            logging.info('Haywoodsloan inference start region=%s bytes=%d shape=%s', name,len(data),x.shape)
            started = time.perf_counter()
            logits = np.asarray(session.run(None,{session.get_inputs()[0].name:x})[0]).reshape(-1)
            elapsed = (time.perf_counter()-started)*1000
            inference_ms += elapsed
            if len(logits)!=2 or not np.isfinite(logits).all():
                raise ValueError('Unexpected model output')
            p = np.exp(logits.astype(np.float64)-float(logits.max()))
            score = float(p[ai[0]]/p.sum())
            raw = {str(labels.get(str(i),i)):float(v) for i,v in enumerate(logits)}
            results.append((name,score,raw,elapsed))
            logging.info('Haywoodsloan inference finished region=%s %.2f ms logits=%s',name,elapsed,raw)
    return results[0][1], {'load_ms':load_ms,'prep_ms':prep_ms,'inference_ms':inference_ms,'logits':results[0][2],'shape':str(x.shape),'regions':results}

from aiogram import F
from aiogram.filters import Command

MAX_BYTES = 10 * 1024 * 1024

def provenance(data, fmt):
    try:
        import c2pa
        mime = {"JPEG":"image/jpeg","PNG":"image/png","WEBP":"image/webp"}.get(fmt)
        if not mime:
            return {"status":"unsupported format"}
        with c2pa.Reader(mime, io.BytesIO(data)) as reader:
            report = json.loads(reader.json())
        return {"status":"manifest read; trust not inferred", "validation_state":report.get("validation_state"), "validation_status":report.get("validation_status", []), "active_manifest":report.get("active_manifest")}
    except Exception as exc:
        return {"status":"not available or unreadable", "error":type(exc).__name__}

def calibrated_score(db, features, digest):
    import numpy as np
    # Compare against labeled examples; never treat distance as probability.
    def vector(f):
        return np.array([v for c in "RGB" for _,v in sorted(f["channels"][c].items())] + list(f["extra"]), dtype=float)
    groups={"ai":[], "real":[]}
    seen=set()
    for sha,label,raw in db.execute("SELECT sha256,label,features FROM samples WHERE label IN ('ai','real') ORDER BY id DESC LIMIT 2000"):
        if sha==digest or sha in seen:
            continue
        try:
            f=json.loads(raw)
            if f.get("version")!="0.3" or f.get("format")!=features["format"]:
                continue
            v=vector(f)
            if np.isfinite(v).all():
                groups[label].append(v)
                seen.add(sha)
        except (ValueError,KeyError,TypeError):
            continue
    counts=[len(groups[k]) for k in ("ai","real")]
    if min(counts)<30:
        return None,counts
    a,b=map(np.asarray,(groups["ai"],groups["real"]))
    pool=np.vstack((a,b))
    scale=np.maximum(np.std(pool,axis=0),1e-6)
    q=vector(features)
    da=np.sort(np.linalg.norm((a-q)/scale,axis=1))[:5].mean()
    dr=np.sort(np.linalg.norm((b-q)/scale,axis=1))[:5].mean()
    if min(da,dr)>3:
        return None,counts
    return float(dr/max(da+dr,1e-9)),counts

def inspect_image(data, label=None, details=False):
    started = time.perf_counter()
    import numpy as np
    from PIL import Image, ExifTags
    with Image.open(io.BytesIO(data)) as im:
        if im.width * im.height > 25_000_000:
            raise ValueError("Зображення завелике")
        size, fmt = im.size, im.format
        metadata = {str(k):str(v)[:512] for k,v in im.info.items() if isinstance(v,str)}
        exif = {ExifTags.TAGS.get(k,str(k)):str(v)[:512] for k,v in im.getexif().items() if ExifTags.TAGS.get(k) in ("Software","Make","Model","ImageDescription","Artist","Copyright")}
        try:
            xmp = str(im.getxmp())[:4096]
        except Exception:
            xmp = ""
        # Native pixels, no resizing: preserve bit planes and JPEG block alignment.
        rgb = np.asarray(im.convert("RGB").crop((0,0,min(im.width,768),min(im.height,768))))
    if min(rgb.shape[:2]) < 32:
        raise ValueError("Зображення замале")
    n = 8
    k = np.arange(n)[:,None]
    basis = np.cos(np.pi*(np.arange(n)+.5)*k/n)*np.sqrt(2/n)
    basis[0] /= np.sqrt(2)
    channels = {}
    for i,name in enumerate("RGB"):
        raw = rgb[:,:,i]
        a = raw.astype(np.float64)
        residual = a[1:,1:] - a[:-1,1:] - a[1:,:-1] + a[:-1,:-1]
        spec = np.abs(np.fft.fftshift(np.fft.fft2(residual*np.outer(np.hanning(residual.shape[0]),np.hanning(residual.shape[1])))))
        y,x = np.indices(spec.shape)
        radius = np.hypot((y-spec.shape[0]//2)/spec.shape[0],(x-spec.shape[1]//2)/spec.shape[1])
        band = spec[(radius>.08)&(radius<.45)]
        bits = raw & 1
        h,w = (a.shape[0]//8)*8,(a.shape[1]//8)*8
        blocks = a[:h,:w].reshape(h//8,8,w//8,8).transpose(0,2,1,3)
        dct = basis @ (blocks-128) @ basis.T
        energy = np.mean(dct**2,axis=(0,1))
        energy[0,0]=0
        channels[name] = {"fft_peak":float(band.max()/max(float(np.median(band)),1e-9)), "lsb_ones":float(bits.mean()), "lsb_horizontal_changes":float((bits[:,1:]!=bits[:,:-1]).mean()), "dct_high_fraction":float(energy[4:,4:].sum()/max(float(energy.sum()),1e-9))}
    gray=rgb.astype(np.float64).mean(axis=2)
    noise=gray[1:-1,1:-1]-(gray[:-2,1:-1]+gray[2:,1:-1]+gray[1:-1,:-2]+gray[1:-1,2:])/4
    def corr(a,b):
        a,b=a.ravel(),b.ravel()
        a,b=a-a.mean(),b-b.mean()
        return float(np.dot(a,b)/max(float(np.linalg.norm(a)*np.linalg.norm(b)),1e-9))
    extra=[float(noise.std()),float(np.mean(np.abs(noise))),corr(noise[:,1:],noise[:,:-1]),corr(noise[1:,:],noise[:-1,:]),corr(rgb[:,:,0].astype(float)-rgb[:,:,1],rgb[:,:,2].astype(float)-rgb[:,:,1]),corr(noise[:,8:],noise[:,:-8]),corr(noise[8:,:],noise[:-8,:])]
    c2 = provenance(data,fmt)
    features={"version":"0.3","format":fmt,"size":size,"channels":channels,"extra":extra,"c2pa_status":c2["status"]}
    digest=hashlib.sha256(data).hexdigest()
    report = {"version":"0.2","format":fmt,"size":size,"metadata":metadata,"exif":exif,"xmp":xmp,"channels":channels,"c2pa":c2,"synthid":"not tested"}
    # Store only numerical features and provenance status, not photos or personal metadata.
    with sqlite3.connect("watermark_calibration.db",timeout=10) as db:
        db.execute("CREATE TABLE IF NOT EXISTS samples (id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP, sha256 TEXT, label TEXT, features TEXT)")
        score,counts=calibrated_score(db,features,digest)
        cur=db.execute("INSERT INTO samples(sha256,label,features) VALUES(?,?,?)",(digest,label,json.dumps(features)))
        sample=cur.lastrowid
    lines=[f"🔎 Nebulla Watermark Detector • v0.7 • #{sample}",f"Формат: {fmt}, {size[0]} × {size[1]}",f"C2PA: {c2['status']}",f"Стан валідації: {c2.get('validation_state') or 'невідомий'}",f"EXIF: {str(exif)[:350]}",f"XMP: {'є' if xmp else 'немає'}",f"Текстові метадані: {str(metadata)[:350]}"]
    for name,v in channels.items():
        lines.append(f"{name}: FFT {v['fft_peak']:.2f} | LSB {v['lsb_ones']:.3f} | LSB transitions {v['lsb_horizontal_changes']:.3f} | DCT {v['dct_high_fraction']:.4f}")
    lines.extend([f"Мітка тесту: {label or 'невідома'}","SynthID: не перевірено (закритий декодер).","Статистичні ознаки самі по собі не доводять походження."])
    verdict="Не вдалося визначити походження зображення."
    if score is not None:
        if score>=.8:
            verdict="Ймовірно створено ШІ."
        elif score<=.2:
            verdict="Ймовірно не створено ШІ."
    try:
        probability, diagnostics = model_score(data)
        lines.extend([f"Завантаження/доступ до моделі: {diagnostics['load_ms']:.2f} мс", f"Підготовка для ШІ: {diagnostics['prep_ms']:.2f} мс", f"ONNX inference: {diagnostics['inference_ms']:.2f} мс", f"Логіти: {diagnostics['logits']}", f"Вхідний тензор: {diagnostics['shape']}"])
        scores = [v[1] for v in diagnostics['regions']]
        verdict = "Ймовірно створено ШІ." if min(scores)>=.8 else "Ймовірно не створено ШІ." if max(scores)<=.2 else "Походження невизначене."
        model_line = f"Haywoodsloan INT8: ціле фото {probability:.8%}; діапазон 6 оцінок {min(scores):.4%}–{max(scores):.4%} (не калібровані ймовірності)"
        lines.append("Аналіз 6 областей:")
        for name,score,raw,elapsed in diagnostics['regions']:
            lines.append(f"{name}: {score:.8%} | {elapsed:.2f} мс | {raw}")
    except Exception:
        logging.exception("Haywoodsloan inference unavailable")
        model_line = "Haywoodsloan INT8: недоступна; лише статистичний аналіз"
    lines.append(model_line)
    lines.extend([f"SHA-256: {digest}", f"Отримано байтів: {len(data)}", f"Аналіз на VPS: {(time.perf_counter()-started)*1000:.2f} мс"])
    if details:
        lines.extend([f"Додаткові ознаки: {extra}",f"Калібрування AI/real: {counts}",f"Індекс схожості: {score}",verdict])
        return "\n".join(lines)
    return (f"🔎 Nebulla AI Detector • #{sample}\n\n"
            f"Результат: {verdict}\n{model_line}\n\n"
            "Експериментальна перевірка, не доказ походження.")

def register_detector(dp, bot, owner, get_miniapp):
    gate = asyncio.Semaphore(2)
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="image-detector")
    pending = 0
    free_slots = set(range(1,5))

    async def upload(data):
        nonlocal pending
        if pending >= 4:
            raise RuntimeError("busy")
        pending += 1
        slot = min(free_slots)
        free_slots.remove(slot)
        try:
            async with gate:
                return await asyncio.get_running_loop().run_in_executor(pool, inspect_image, data, None, False)
        finally:
            free_slots.add(slot)
            pending -= 1

    @dp.message(Command("detect"))
    async def launch(m):
        from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        app = get_miniapp()
        if not app.username or not m.from_user or m.sender_chat:
            await m.reply("Mini App недоступний.")
            return
        context = f"d{m.chat.id}_m{m.message_id}_u{m.from_user.id}_t{int(time.time())}"
        await m.reply("🔎 Перевірка зображення на ШІ\nЩоб перевірити фото, відкрийте Mini App.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Перевірити зображення",url=app.link(context))]]))

    @dp.message(Command("detect_debug"), F.from_user.id == owner)
    async def detect(m):
        nonlocal pending
        source = m.reply_to_message or m
        media = source.photo[-1] if source.photo else source.document
        if not media:
            await m.reply("Надішли /detect у відповідь на фото або файл зображення.")
            return
        if not media.file_size or media.file_size > MAX_BYTES:
            await m.reply("Допустимий розмір файлу: до 10 МБ.")
            return
        if pending >= 4:
            await m.reply("Усі 4 слоти зайняті. Спробуй пізніше.")
            return
        pending += 1
        slot = min(free_slots)
        free_slots.remove(slot)
        received = time.perf_counter()
        try:
            async with gate:
                try:
                    download_started = time.perf_counter()
                    queue_ms = (download_started - received)*1000
                    buf = io.BytesIO()
                    await bot.download(media, destination=buf, timeout=30)
                    download_ms = (time.perf_counter()-download_started)*1000
                    if buf.tell() > MAX_BYTES:
                        raise ValueError("Файл завеликий")
                    args = (m.text or "").split(maxsplit=1)
                    label = args[1].strip().lower() if len(args)>1 else None
                    if label not in (None,"ai","real"):
                        await m.reply("Мітки: /detect ai або /detect real")
                        return
                    details = args[0].split("@")[0].lower() == "/detect_debug"
                    result = await asyncio.get_running_loop().run_in_executor(pool, inspect_image, buf.getvalue(), label, details)
                    total_ms = (time.perf_counter()-received)*1000
                    logging.info('Detector slot=%d bytes=%d download_ms=%.2f total_ms=%.2f', slot, buf.tell(), download_ms, total_ms)
                    if details:
                        result += f'\nСлот: {slot}/4\nОчікування: {queue_ms:.2f} мс\nЗавантаження фото: {download_ms:.2f} мс\nЗагальний час до відповіді: {total_ms:.2f} мс'
                    await m.reply(result, parse_mode=None)
                except Exception:
                    logging.exception("Nebulla detector failed")
                    await m.reply("Не вдалося перевірити зображення.")
        finally:
            free_slots.add(slot)
            pending -= 1

    @dp.message(Command("detect_debug"))
    async def deny(m):
        return

    return upload
