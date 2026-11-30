"""Local forensic measurements, not a universal watermark decoder."""
import asyncio
import io
import logging
import json
import hashlib
import sqlite3
import math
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
    lines=[f"🔎 Nebulla Watermark Detector • v0.3 • #{sample}",f"Формат: {fmt}, {size[0]} × {size[1]}",f"C2PA: {c2['status']}",f"Стан валідації: {c2.get('validation_state') or 'невідомий'}",f"EXIF: {str(exif)[:350]}",f"XMP: {'є' if xmp else 'немає'}",f"Текстові метадані: {str(metadata)[:350]}"]
    for name,v in channels.items():
        lines.append(f"{name}: FFT {v['fft_peak']:.2f} | LSB {v['lsb_ones']:.3f} | LSB transitions {v['lsb_horizontal_changes']:.3f} | DCT {v['dct_high_fraction']:.4f}")
    lines.extend([f"Мітка тесту: {label or 'невідома'}","SynthID: не перевірено (закритий декодер).","Висновок: статистичні ознаки не підтверджують водяний знак або генерацію ШІ."])
    verdict="Не вдалося визначити походження зображення."
    if score is not None:
        if score>=.8:
            verdict="Ймовірно створено ШІ."
        elif score<=.2:
            verdict="Ймовірно не створено ШІ."
    if details:
        lines.extend([f"Додаткові ознаки: {extra}",f"Калібрування AI/real: {counts}",f"Індекс схожості: {score}",verdict])
        return "\n".join(lines)
    return (f"🔎 Nebulla AI Detector • #{sample}\n\n"
            f"Результат: {verdict}\n\n"
            "Експериментальна перевірка, не доказ походження.")

def register_detector(dp, bot, owner):
    gate = asyncio.Lock()

    @dp.message(Command("detect", "detect_debug"), F.from_user.id == owner)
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
                args = (m.text or "").split(maxsplit=1)
                label = args[1].strip().lower() if len(args)>1 else None
                if label not in (None,"ai","real"):
                    await m.reply("Мітки: /detect ai або /detect real")
                    return
                details = args[0].split("@")[0].lower() == "/detect_debug"
                result = await asyncio.to_thread(inspect_image, buf.getvalue(), label, details)
                await m.reply(result, parse_mode=None)
            except Exception:
                logging.exception("Nebulla detector failed")
                await m.reply("Не вдалося перевірити зображення.")

    @dp.message(Command("detect", "detect_debug"))
    async def deny(m):
        return
