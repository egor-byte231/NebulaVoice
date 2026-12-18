"""One-off cleanup for the 18 December 2026 Nebulla HF session. Dry run by default."""
import argparse
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ=ZoneInfo("Europe/Warsaw")
START=datetime(2026,12,18,22,58,tzinfo=TZ).timestamp()
END=datetime(2026,12,18,23,42,tzinfo=TZ).timestamp()
SCENES=dict.fromkeys(('hit','punish','burn','kill','slap'),'wrath')
SCENES['kiss']='lust'


def candidates(root):
    if not root.is_dir() or root.resolve()!=root.absolute():
        raise ValueError(f"Перевір шлях до папки івенту: {root}")
    for key,group in SCENES.items():
        folder=root/group
        sources=folder/'sources'
        if sources.resolve()!=sources or not sources.is_dir():
            continue
        originals={os.stat(f).st_ino for f in sources.glob(key+'-*')
                   if not f.is_symlink() and f.is_file()
                   and re.fullmatch(key+r'-[a-f0-9]{64}\.(jpg|png)',f.name)}
        for path in [folder/(key+'.mp4'),*(root/'drafts').glob(key+'-*.mp4')]:
            if path.resolve()!=path or not path.is_file():
                continue
            if path.parent!=folder and not re.fullmatch(key+r'-[a-f0-9]{16}\.mp4',path.name):
                continue
            stat=path.stat()
            if not START<=stat.st_mtime<END:
                continue
            for ext in ('.jpg','.png'):
                photo=path.with_suffix(ext)
                if photo.is_file() and not photo.is_symlink() and photo.stat().st_ino in originals and photo.stat().st_dev==sources.stat().st_dev:
                    yield path,stat
                    break


def cleanup(root,apply=False):
    items=list(candidates(root))
    for path,stat in items:
        print(datetime.fromtimestamp(stat.st_mtime,TZ).strftime('%H:%M:%S'),path.relative_to(root))
        if apply:
            current=path.lstat()
            if (stat.st_dev,stat.st_ino,stat.st_mtime_ns)!=(current.st_dev,current.st_ino,current.st_mtime_ns):
                raise RuntimeError(f"Файл змінився: {path}")
            path.unlink()
    print("Видалено MP4:" if apply else "Знайдено MP4:",len(items))
    if apply and list(candidates(root)):
        raise RuntimeError("Залишились відео сесії.")


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    cleanup(Path.home()/'nebulla_assets/events/seven_sins',parser.parse_args().apply)
