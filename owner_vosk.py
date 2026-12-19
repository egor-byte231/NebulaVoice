"""Private, opt-in speech recognition. Only the installer uses the network."""
import asyncio
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent / '.vosk-models'
PACKS = {
    'uk': ('Українська', 'uk-v3-nano', 'd6b50be0a2d20f891720f3a83c98290bb2d396fd666142dbf716e8ad302f8233'),
    'ru': ('Російська', 'ru-0.22', '961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4'),
    'pl': ('Польська', 'pl-0.22', 'c4cd16498ea544f446f9e9a55cbd602b71cfe5a2b6f2b0834d81e1b6fce15f0d'),
}
_lock = asyncio.Lock()


def folder(lang):
    return ROOT / ('vosk-model-small-' + PACKS[lang][1])


def install(lang, archive=None):
    import urllib.request
    import vosk
    target = folder(lang)
    if target.is_dir():
        vosk.Model(str(target))
        return
    ROOT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        if archive is None:
            archive = Path(temp) / 'model.zip'
            url = 'https://alphacephei.com/vosk/models/' + target.name + '.zip'
            with urllib.request.urlopen(url, timeout=120) as src, archive.open('wb') as dst:
                shutil.copyfileobj(src, dst)
        with open(archive, 'rb') as src:
            if hashlib.file_digest(src, 'sha256').hexdigest() != PACKS[lang][2]:
                raise ValueError(f'Invalid checksum for {lang}')
        with zipfile.ZipFile(archive) as z:
            z.extractall(temp)
        candidate = Path(temp) / target.name
        vosk.Model(str(candidate))
        candidate.rename(target)


def ready(lang):
    return (lang in PACKS and (folder(lang) / 'am/final.mdl').is_file()
            and importlib.util.find_spec('vosk') is not None and bool(shutil.which('ffmpeg')))


def preference(db, owner, value=None):
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS owner_vosk (uid INTEGER PRIMARY KEY, lang TEXT NOT NULL)')
        if value is not None:
            if value != 'off' and not ready(value):
                raise ValueError('Модель недоступна на VPS. Вибір не змінено.')
            db.execute('INSERT OR REPLACE INTO owner_vosk VALUES (?,?)', (owner, value))
        row = db.execute('SELECT lang FROM owner_vosk WHERE uid=?', (owner,)).fetchone()
    return row[0] if row else 'off'


def route(db, owner, message):
    user = message.from_user
    if (not user or user.id != owner or user.is_bot or message.sender_chat
            or message.chat.type != 'private' or message.chat.id != owner):
        return None
    lang = preference(db, owner)
    return None if lang == 'off' else lang


def recognize(lang, source):
    import vosk
    vosk.SetLogLevel(-1)
    model = vosk.Model(str(folder(lang)))
    recognizer = vosk.KaldiRecognizer(model, 16000)
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-i', str(source), '-vn',
               '-ac', '1', '-ar', '16000', '-f', 's16le', 'pipe:1']
    texts = []
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
        while chunk := proc.stdout.read(8000):
            if recognizer.AcceptWaveform(chunk):
                texts.append(json.loads(recognizer.Result())['text'])
        if proc.wait():
            raise ValueError('FFmpeg')
    texts.append(json.loads(recognizer.FinalResult())['text'])
    return ' '.join(filter(None, texts)).strip()


async def transcribe(lang, source):
    if not ready(lang):
        raise RuntimeError('Model unavailable')
    # One short-lived worker bounds RAM usage and isolates native library failures.
    async with _lock:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(Path(__file__).resolve()), 'run', lang, str(source),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            output, _ = await asyncio.wait_for(proc.communicate(), 540)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if proc.returncode:
            raise RuntimeError('Vosk worker failed')
        return output.decode('utf-8').strip()


if __name__ == '__main__':
    if sys.argv[1:2] == ['install']:
        for code in sys.argv[2:] or PACKS:
            install(code)
            print('Ready:', code)
    elif sys.argv[1:2] == ['run']:
        sys.stdout.buffer.write(recognize(sys.argv[2], sys.argv[3]).encode())
