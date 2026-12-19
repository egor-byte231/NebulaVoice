"""Install pinned, verified 3D assets locally; no runtime third-party requests."""
import base64, hashlib, io, os, tarfile, tempfile, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from nebulla_avatar_assets import AVATARS, AVATAR_SOURCE, install_one, install_club_motion, install_visitor
from pathlib import Path
ROOT=Path(__file__).resolve().parent
DEST=ROOT/'nebulla_3d_assets'
THREE='https://registry.npmjs.org/three/-/three-0.171.0.tgz'
THREE_SHA='Y/lAXPaKZPcEdkKjh0JOAHVv8OOnv/NDJqm0wjfCzyQmfKxV7zvkwsnBgPBKTzJHToSOhRGQAGbPJObT59B/PQ=='
AVATAR=AVATAR_SOURCE
MODEL_SHA='11cd9aba59f694ddd09e32e838b61df70c408c5a8ddf69faa038efeeeebee869'
FILES={'three.module.min.js':'build/three.module.min.js','three.core.min.js':'build/three.core.min.js','GLTFLoader.js':'examples/jsm/loaders/GLTFLoader.js','BufferGeometryUtils.js':'examples/jsm/utils/BufferGeometryUtils.js','SkeletonUtils.js':'examples/jsm/utils/SkeletonUtils.js'}

def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Nebulla3D/1.0'}),timeout=120) as r:
        return r.read(40*1024*1024+1)

def sha(b):return hashlib.sha256(b).hexdigest()

def install_base():
    DEST.mkdir(exist_ok=True)
    ready=DEST/'ready-v1'
    if ready.is_file() and all((DEST/x).is_file() for x in [*FILES,'daniel.glb','NOTICE.txt']) and sha((DEST/'daniel.glb').read_bytes())==MODEL_SHA:
        print('Base 3D assets already installed');return
    archive=fetch(THREE)
    if base64.b64encode(hashlib.sha512(archive).digest()).decode()!=THREE_SHA:raise SystemExit('Three.js checksum mismatch')
    model=fetch(AVATAR+'models/daniel_formal.glb')
    if sha(model)!=MODEL_SHA:raise SystemExit('Avatar checksum mismatch')
    notice=fetch(AVATAR+'THIRD_PARTY_NOTICES.md')
    with tempfile.TemporaryDirectory(dir=ROOT) as td, tarfile.open(fileobj=io.BytesIO(archive),mode='r:gz') as tar:
        staging=Path(td)
        for out,src in FILES.items():
            b=tar.extractfile('package/'+src).read()
            if out in ('GLTFLoader.js','BufferGeometryUtils.js','SkeletonUtils.js'):
                b=b.replace(b"from 'three'",b"from './three.module.min.js'").replace(b"../utils/BufferGeometryUtils.js",b"./BufferGeometryUtils.js")
            (staging/out).write_bytes(b)
        (staging/'daniel.glb').write_bytes(model)
        (staging/'NOTICE.txt').write_bytes(b'Microsoft Rocketbox / Avatar Studio: '+AVATAR.encode()+b'\n'+notice+b'\nThree.js:\n'+tar.extractfile('package/LICENSE').read())
        for f in staging.iterdir():os.replace(f,DEST/f.name)
        ready.write_text('v1\n')
    print('3D assets installed (Three.js + rigged Rocketbox avatar)')
def main():
    install_base()
    # Install each verified model locally; future runs reuse the packed files.
    failures=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs={pool.submit(install_one,name,DEST,fetch):name for name in AVATARS}
        for job in as_completed(jobs):
            try:print(job.result(),flush=True)
            except Exception as exc:failures.append((jobs[job],str(exc)))
    if failures:
        for name,err in failures:print(f'Avatar {name}: {err}',flush=True)
        raise SystemExit('Some avatars could not be installed; rerun setup to retry.')
    with ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(lambda name: install_visitor(name, DEST), AVATARS):
            print(result, flush=True)
    print(install_club_motion(DEST))
    print(f'All {len(AVATARS)} character models are ready.')

if __name__=='__main__':main()
