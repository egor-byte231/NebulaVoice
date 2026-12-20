"""Shared link-video download and one-message Telegram delivery."""
import asyncio
import logging
import math
import os
import shutil
import signal
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile
from nebulla_post_upload import MAX_SIZE
from nebulla_post_video import command, prepare_video

log = logging.getLogger(__name__)
# Large concurrent downloads and FFmpeg merges must not exhaust the VPS.
DOWNLOAD_SLOTS = asyncio.Semaphore(2)
BOT_API_LIMIT = 50 * 1024 * 1024
RESTRICTED = ('drm protected', 'sign in to confirm', 'login_required',
              'login required', 'private video', 'members-only',
              'not available in your country', 'copyright', 'age-restricted')


class VideoProgress:
    def __init__(self,status,kind='відео'):
        self.status=status
        self.kind=kind
        self.phase=None
        self.last=0
        self.text=None

    async def __call__(self,phase,percent=None,detail=None):
        now=time.monotonic()
        if phase==self.phase and now-self.last<5:
            return
        labels={'download_queue':'Очікую вільне завантаження',
                'download':'Завантажую '+self.kind,
                'inspect':'Перевіряю формат '+self.kind,
                'remux':'Готую MP4 без перекодування',
                'encode_queue':'Очікую вільний FFmpeg',
                'encoding':'Перекодовую несумісне '+self.kind,
                'sending':'Надсилаю '+self.kind+' у Telegram'}
        text='⏳ '+labels.get(phase,phase)
        if percent is not None:
            text+=' — '+str(max(0,min(100,int(percent))))+'%'
        if detail:
            text+=' · '+detail
        self.phase,self.last=phase,now
        if text==self.text:
            return
        self.text=text
        try:
            await asyncio.wait_for(self.status.edit_text(text+'…'),timeout=4)
        except Exception:
            pass


class ProgressFile(FSInputFile):
    def __init__(self,path,progress):
        super().__init__(path)
        self.progress=progress
        self.size=Path(path).stat().st_size

    async def read(self,bot):
        sent=0
        async for chunk in super().read(bot):
            yield chunk
            sent+=len(chunk)
            if self.progress:
                await self.progress('sending',sent*100/self.size)


def download_args(url, folder, max_duration=None):
    local = Path(__file__).resolve().parent / '.venv/bin/yt-dlp'
    argv = [str(local) if local.is_file() else 'yt-dlp', '--ignore-config',
            '--no-playlist', '--max-filesize', '2000M', '--socket-timeout', '15',
            '--no-progress', '--no-warnings', '--concurrent-fragments', '4', '--retries', '2', '--fragment-retries', '2', '--extractor-retries', '1']
    if max_duration is not None:
        argv += ['--match-filter', f'duration <= {int(max_duration)}']
    host = (urlsplit(url).hostname or '').lower()
    if host in ('youtube.com','www.youtube.com','m.youtube.com','music.youtube.com','youtu.be'):
        profile = os.getenv('YOUTUBE_FIREFOX_PROFILE', '').strip()
        if profile:
            path = Path(profile).expanduser().resolve()
            if not (path/'cookies.sqlite').is_file():
                raise RuntimeError('YouTube Firefox profile unavailable')
            argv += ['--cookies-from-browser', f'firefox:{path}']
    # Preserve the source's frame rate and choose mobile-compatible video where available.
    argv += ['-f', 'bestvideo[ext=mp4][vcodec^=avc1][height>=720][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4][vcodec^=avc1][height>=720][height<=1080]/bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4][height<=1080]/bestvideo[height<=1080]+bestaudio/best',
             '--merge-output-format', 'mp4', '--remux-video', 'mp4',
             '-o', str(folder/'media.%(ext)s'), '--', url]
    return argv


async def run_downloader(args, folder, progress=None):
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.DEVNULL,
                                               stderr=asyncio.subprocess.PIPE, start_new_session=True)
    job = asyncio.create_task(proc.communicate())
    async def monitor():
        last_growth=time.monotonic()
        previous=-1
        while not job.done():
            # Intermediate audio/video and merged output can coexist.
            used = 0
            for p in folder.iterdir():
                try:
                    if p.is_file(): used += p.stat().st_size
                except FileNotFoundError:
                    pass
            if used > 3*MAX_SIZE or shutil.disk_usage(folder).free < 256*1024*1024:
                raise ValueError('Media size or disk limit')
            if used != previous:
                previous=used
                last_growth=time.monotonic()
            if progress: await progress('download',detail=f'{used/1048576:.1f} МБ на диску')
            if time.monotonic()-last_growth>90:
                raise TimeoutError('No video download progress for 90 seconds')
            await asyncio.wait({job}, timeout=1)
        _, err = await job
        if proc.returncode:
            lines = err.decode(errors='replace').splitlines()
            detail = next((line for line in reversed(lines) if line.lstrip().startswith('ERROR:')), '\n'.join(lines[-3:]))
            raise RuntimeError(detail or f'yt-dlp exit code {proc.returncode}')
    try:
        await asyncio.wait_for(monitor(), timeout=1200)
    finally:
        if not job.done():
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await job


async def download_link_video(url, folder, max_duration=None, progress=None):
    folder = Path(folder)
    args = download_args(url, folder, max_duration)
    if progress and DOWNLOAD_SLOTS.locked(): await progress('download_queue')
    async with DOWNLOAD_SLOTS:
        if progress: await progress('download')
        if shutil.disk_usage(folder).free < 256*1024*1024:
            raise ValueError('Media size or disk limit')
        for attempt in range(2):
            try:
                await run_downloader(args, folder, progress)
                break
            except (RuntimeError, asyncio.TimeoutError) as exc:
                if attempt or isinstance(exc, asyncio.TimeoutError) or any(marker in str(exc).lower() for marker in RESTRICTED):
                    raise
                for partial in folder.glob('media.*'):
                    if partial.is_file():
                        partial.unlink()
                await asyncio.sleep(1)
        path = folder/'media.mp4'
        if not path.is_file() or not 0 < path.stat().st_size <= MAX_SIZE:
            raise ValueError('Media size or format')
        return path


async def video_thumbnail(path):
    dest = path.parent/'preview.jpg'
    try:
        await command('ffmpeg','-hide_banner','-loglevel','error','-nostdin','-y',
                      '-i',path,'-map','0:v:0','-an','-frames:v','1',
                      '-vf','scale=320:320:force_original_aspect_ratio=decrease,setsar=1',
                      '-c:v','mjpeg','-q:v','5','-threads','1',dest,timeout=15)
        if dest.is_file() and 0 < dest.stat().st_size < 200000:
            return dest
    except Exception:
        log.warning('Video thumbnail unavailable')
    return None


async def send_link_video(bot, path, chat_id, *, reply_parameters=None, message_thread_id=None, caption=None, progress=None):
    path = Path(path)
    if shutil.disk_usage(path.parent).free < path.stat().st_size + 256*1024*1024:
        raise ValueError('Media size or disk limit')
    path, meta = await prepare_video(path, True, quick=True, progress=progress)
    size = path.stat().st_size
    if not 0 < size <= MAX_SIZE:
        raise ValueError('Media size or format')
    thumb = await video_thumbnail(path)
    if progress: await progress('sending',0)
    if size <= BOT_API_LIMIT:
        kwargs = dict(chat_id=chat_id,video=ProgressFile(path,progress) if progress else FSInputFile(path), supports_streaming=True,
                      width=meta['width'], height=meta['height'], duration=max(1,math.ceil(meta['duration'])),
                      caption=caption,parse_mode=None,reply_parameters=reply_parameters,
                      message_thread_id=message_thread_id,request_timeout=300)
        if thumb:
            kwargs['thumbnail'] = FSInputFile(thumb)
        try:
            return await bot.send_video(**kwargs)
        except TelegramBadRequest as exc:
            if thumb is None or not any(word in str(exc).lower() for word in ('thumbnail','thumb','image_process_failed')):
                raise
            kwargs.pop('thumbnail',None)
            return await bot.send_video(**kwargs)
    # Large files must use MTProto rather than the cloud Bot API. Send directly
    # to the requested chat, never to the owner's DM as a staging area.
    from telethon import TelegramClient
    from telethon.sessions import MemorySession
    from telethon.tl.types import DocumentAttributeVideo
    api_id = os.getenv('TELEGRAM_API_ID') or os.getenv('NEBULA_ADMIN_API_ID')
    api_hash = os.getenv('TELEGRAM_API_HASH') or os.getenv('NEBULA_ADMIN_API_HASH')
    if not api_id or not api_hash:
        raise RuntimeError('MTProto API credentials unavailable')
    client = TelegramClient(MemorySession(),int(api_id),api_hash,receive_updates=False,flood_sleep_threshold=0)
    try:
        await client.start(bot_token=bot.token)
        peer = await client.get_input_entity(chat_id)
        reply_to = getattr(reply_parameters,'message_id',None) or message_thread_id
        options = dict(caption=caption or '',parse_mode=None,
                       supports_streaming=True,force_document=False,reply_to=reply_to,
                       attributes=[DocumentAttributeVideo(duration=meta['duration'],w=meta['width'],
                                    h=meta['height'],supports_streaming=True)])
        if thumb:
            options['thumb'] = str(thumb)
        if progress:
            async def report(sent,total):
                if total: await progress('sending',sent*100/total)
            options['progress_callback']=report
        return await client.send_file(peer,str(path),**options)
    finally:
        await client.disconnect()
