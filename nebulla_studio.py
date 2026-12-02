"""Owner-only experimental montage renderer."""
import asyncio
import array
import math
import tempfile
from pathlib import Path
from aiohttp import web

def install_studio(app, authorize, mini):
    lock = asyncio.Lock()

    async def owner(request):
        uid = await authorize(request)
        if not mini.owner_id or uid != mini.owner_id:
            raise web.HTTPForbidden()

    async def access(request):
        await owner(request)
        return web.json_response({'ok': True}, headers={'Cache-Control':'no-store'})

    async def ff(*args, capture=False):
        proc = await asyncio.create_subprocess_exec(
            'ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error',
            '-threads', '1', '-filter_threads', '1', '-y', *args,
            stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 90)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if proc.returncode:
            raise ValueError('Не вдалося обробити медіа')
        return out

    async def render(request):
        await owner(request)
        if lock.locked():
            raise web.HTTPTooManyRequests(text='Рендеринг уже триває')
        async with lock:
            try:
                with tempfile.TemporaryDirectory(prefix='nebulla-studio-') as tmp:
                    root = Path(tmp)
                    reader = await request.multipart()
                    clips = []
                    music = None
                    total = 0
                    while True:
                        part = await asyncio.wait_for(reader.next(), 30)
                        if part is None:
                            break
                        if part.name not in ('media', 'music') or not part.filename:
                            raise ValueError('Некоректний файл')
                        if part.name == 'music' and music is not None:
                            raise ValueError('Один аудіофайл')
                        if part.name == 'media' and len(clips) >= 8:
                            raise ValueError('Максимум 8 кадрів')
                        path = root / ('audio' if part.name == 'music' else 'input'+str(len(clips)))
                        with path.open('wb') as f:
                            while True:
                                chunk = await asyncio.wait_for(part.read_chunk(), 30)
                                if not chunk:
                                    break
                                total += len(chunk)
                                if total > 60*1024*1024:
                                    raise ValueError('Ліміт 60 МБ')
                                f.write(chunk)
                        if part.name == 'music':
                            music = path
                        else:
                            clips.append(path)
                    if not clips or music is None:
                        raise ValueError('Додай фото/відео та музику')
                    # Detect strong energy onsets in 50ms windows.
                    pcm = await ff('-i',str(music),'-t','20','-vn','-ac','1','-ar','8000','-f','s16le','pipe:1',capture=True)
                    samples = array.array('h',pcm)
                    energy = [math.sqrt(sum(v*v for v in samples[i:i+400])/400) for i in range(0,len(samples)-399,400)]
                    duration = len(energy)*.05
                    if duration < 2:
                        raise ValueError('Музика має тривати від 2 секунд')
                    peaks = [i*.05 for i in range(4,len(energy)-1) if energy[i]>energy[i-1]*1.3 and energy[i]>energy[i+1] and energy[i]>100]
                    n = min(len(clips), max(1,int(duration)))
                    cuts = [0.]
                    for i in range(1,n):
                        target = duration*i/n
                        choices = [x for x in peaks if abs(x-target)<.45 and x-cuts[-1]>.6 and duration-x>(n-i)*.6]
                        cuts.append(min(choices,key=lambda x:abs(x-target)) if choices else target)
                    cuts.append(duration)
                    segments = []
                    for i, source in enumerate(clips[:n]):
                        dest = root / ('segment%d.mp4'%i)
                        length = cuts[i+1]-cuts[i]
                        vf = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,setsar=1,fps=24,eq=contrast=1.12:saturation=0.85,fade=t=in:st=0:d=0.08"
                        await ff('-stream_loop','-1','-i',str(source),'-t',str(length),'-an','-vf',vf,'-c:v','libx264','-threads','1','-preset','ultrafast','-pix_fmt','yuv420p',str(dest))
                        segments.append(dest)
                    listing = root/'concat.txt'
                    listing.write_text(''.join("file '"+p.name+"'\n" for p in segments))
                    output = root/'edit.mp4'
                    await ff('-f','concat','-safe','1','-i',str(listing),'-i',str(music),'-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-shortest','-movflags','+faststart',str(output))
                    return web.Response(body=output.read_bytes(),content_type='video/mp4',headers={'Cache-Control':'no-store','Content-Disposition':'attachment; filename="nebulla-edit.mp4"'})
            except (ValueError, asyncio.TimeoutError, OSError):
                raise web.HTTPBadRequest(text='Не вдалося створити едіт. Перевір файли та їх розмір.')

    app.router.add_get('/music/studio/access',access)
    app.router.add_post('/music/studio/render',render)
