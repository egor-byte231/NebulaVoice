"""Prepare Telegram-compatible videos without unnecessarily re-encoding."""
import asyncio
import json
import math
from fractions import Fraction
from pathlib import Path

VIDEO_LOCK = asyncio.Semaphore(1)


async def command(*args, timeout=60):
    proc = await asyncio.create_subprocess_exec(*map(str, args),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except BaseException:
        if proc.returncode is None:
            proc.kill()
            await proc.communicate()
        raise
    if proc.returncode:
        raise RuntimeError(f'{args[0]} failed: {err[-600:].decode(errors="replace")}')
    return out


def number(value, default=0):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (ValueError, TypeError):
        return default


def frame_rate(value):
    try:
        return float(Fraction(value))
    except (ValueError, ZeroDivisionError, TypeError):
        return 0


async def probe(path):
    data = json.loads(await command('ffprobe', '-v', 'error', '-show_streams',
                                    '-show_format', '-of', 'json', path))
    video = next((s for s in data['streams'] if s['codec_type'] == 'video'
                  and not s.get('disposition', {}).get('attached_pic')), None)
    if not video:
        raise ValueError('У файлі немає відеодоріжки.')
    audio = next((s for s in data['streams'] if s['codec_type'] == 'audio'), None)
    duration = number(video.get('duration')) or number(data['format'].get('duration'))
    width, height = int(video['width']), int(video['height'])
    rotation = next((number(s.get('rotation')) for s in video.get('side_data_list', [])
                     if 'rotation' in s), number(video.get('tags', {}).get('rotate')))
    if abs(rotation) % 180 == 90:
        width, height = height, width
    fps = frame_rate(video.get('avg_frame_rate')) or frame_rate(video.get('r_frame_rate')) or 30
    nominal = frame_rate(video.get('r_frame_rate')) or fps
    bitrate = number(video.get('bit_rate')) or number(data['format'].get('bit_rate'))
    return dict(video=video, audio=audio, width=width, height=height,
                duration=duration, fps=fps, nominal=nominal, bitrate=bitrate,
                rotation=rotation)


def faststart(path):
    """Check top-level MP4 boxes without reading the whole video into RAM."""
    if Path(path).suffix.lower() != '.mp4':
        return False
    try:
        size = Path(path).stat().st_size
        with Path(path).open('rb') as src:
            pos = 0
            for _ in range(1000):
                if pos+8 > size:
                    return False
                src.seek(pos)
                head = src.read(8)
                length = int.from_bytes(head[:4], 'big')
                kind = head[4:]
                header_size = 8
                if length == 1:
                    length = int.from_bytes(src.read(8), 'big')
                    header_size = 16
                if kind == b'moov':
                    return True
                if kind == b'mdat' or length < header_size or pos+length > size:
                    return False
                pos += length
    except OSError:
        pass
    return False


async def convert(args, duration, progress=None, phase='encoding'):
    if not progress:
        await command(*args,timeout=2700)
        return
    args = [*args[:1],'-progress','pipe:1','-nostats',*args[1:]]
    proc = await asyncio.create_subprocess_exec(*map(str,args),
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    errors = asyncio.create_task(proc.stderr.read())
    async def consume():
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            key, _, value = line.decode(errors='replace').strip().partition('=')
            if key == 'out_time_us' and duration > 0:
                pct = min(99,max(0,int(number(value)/1000000/duration*100)))
                await progress(phase,pct)
        await proc.wait()
        err = await errors
        if proc.returncode:
            raise RuntimeError('ffmpeg failed: '+err[-600:].decode(errors='replace'))
    try:
        await asyncio.wait_for(consume(),timeout=2700)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.stdout.read()
            await proc.wait()
        await errors


async def prepare_video(path, optimize=True, *, quick=False, progress=None):
    """Avoid full video encoding when streams already meet Telegram requirements."""
    path = Path(path)
    if progress:
        await progress('inspect')
    meta = await probe(path)
    if not optimize:
        return path, meta
    v, a = meta['video'], meta['audio']
    fps = meta['fps']
    rate = min(60, fps)
    maxrate = 12000000 if rate > 40 else 8000000
    # Link videos usually arrive as already encoded AVC/AAC. VFR is valid MP4;
    # normalizing it or re-encoding a compatible audio track adds needless delay.
    copy_limit = maxrate*2 if quick else maxrate
    video_ok = (v.get('codec_name') == 'h264' and v.get('pix_fmt') == 'yuv420p'
        and max(meta['width'],meta['height']) <= 2560 and min(meta['width'],meta['height']) <= 1080
        and fps <= 60.1 and (quick or abs(meta['nominal']-fps)<.1)
        and 0 < meta['bitrate'] <= copy_limit and not meta['rotation'])
    audio_ok = not a or a.get('codec_name') == 'aac'
    if quick and video_ok and audio_ok and faststart(path):
        return path,meta
    target_dir = path.parent/'streamable'
    target_dir.mkdir(exist_ok=True)
    target=target_dir/(path.stem+'.mp4')
    args=['ffmpeg','-hide_banner','-loglevel','error','-nostdin','-y',
          '-threads','2','-i',path,'-map',f"0:{v['index']}"]
    if a:
        args += ['-map',f"0:{a['index']}"]
    if video_ok:
        args += ['-c:v','copy']
    else:
        width,height=meta['width'],meta['height']
        scale=min(1,2560/max(width,height),1080/min(width,height))
        out_w=max(2,int(width*scale)//2*2)
        out_h=max(2,int(height*scale)//2*2)
        rate_text=str(Fraction(rate).limit_denominator(1001))
        args += ['-vf',f'scale={out_w}:{out_h}:flags=lanczos,setsar=1,fps={rate_text}',
                 '-filter_threads','2','-c:v','libx264','-threads','2',
                 '-preset','veryfast','-crf','19','-pix_fmt','yuv420p',
                 '-maxrate',str(maxrate),'-bufsize',str(2*maxrate),
                 '-g',str(max(1,round(2*rate)))]
    args += ['-c:a','copy'] if audio_ok else ['-c:a','aac','-b:a','160k']
    args += ['-movflags','+faststart',target]
    if video_ok:
        if progress: await progress('remux')
        await convert(args,meta['duration'],progress,'remux')
    else:
        if progress and VIDEO_LOCK.locked():
            await progress('encode_queue')
        async with VIDEO_LOCK:
            if progress: await progress('encoding')
            await convert(args,meta['duration'],progress,'encoding')
    final=await probe(target)
    if final['duration']<=0 or not target.stat().st_size:
        raise RuntimeError('Invalid prepared video')
    return target,final
