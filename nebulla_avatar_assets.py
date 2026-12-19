"""Pinned Rocketbox / Avatar Studio models for the Nebulla board game."""
from __future__ import annotations

import hashlib
from io import BytesIO
import json
import struct
from pathlib import Path

AVATAR_SOURCE = 'https://raw.githubusercontent.com/memoriesrohit/avatar-studio/2fd9ec82fbe1613d40ae38aadcca3f410725f740/'
# Original assets are validated before packing. No face or clothing texture is
# altered. Only unused animation data and unreferenced buffers are removed.
AVATARS = {
    'daniel': ('daniel_formal.glb', '11cd9aba59f694ddd09e32e838b61df70c408c5a8ddf69faa038efeeeebee869'),
    'aisha': ('aisha_formal.glb', '523b302d8278f41eec63931763cd7fee98ad566bce498761d4f2cdae041897a6'),
    'andre': ('andre_casual.glb', '65c2dd49191505efe01546ff73dd98a0eada760059628612f1aa5e07785b2953'),
    'arjun': ('arjun_smart.glb', '1112221255e1da4da05b5200f314694c98e37988f00937048a5cea1327debd32'),
    'emma': ('emma_casual.glb', 'dc825893bdb47fa25fe3017ab0c923018b57003a7d734a5206366fb95036769a'),
    'kenji': ('kenji_formal.glb', '7246b4e2c7d1579fce6b53f223d133109a98c0243fda619a983f069460ecfe53'),
    'marcus': ('marcus_formal.glb', '0c8f874406273ca34df4c246ffc609ebf35b4d424911316ecf0154f7f07135d5'),
    'mia': ('mia_smart.glb', '3abfa3aa9916171b711fcef9012ecf849e9ee93e7cfa030eb669492f8a5cf674'),
    'priya': ('priya_casual.glb', 'c56dc61a98d803e9cd30885f77fc05a2285494c0634642084d00b232e99fdb51'),
}
AVATAR_FILES = frozenset('avatar-' + name + '.glb' for name in AVATARS)
VISITOR_FILES = frozenset('visitor-' + name + '.glb' for name in AVATARS)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_glb(data: bytes):
    if len(data) < 20:
        raise ValueError('Truncated GLB')
    magic, version, length = struct.unpack_from('<4sII', data)
    if magic != b'glTF' or version != 2 or length != len(data):
        raise ValueError('Invalid GLB header')
    chunks = {}
    offset = 12
    while offset < length:
        size, kind = struct.unpack_from('<II', data, offset)
        offset += 8
        if offset + size > length:
            raise ValueError('Invalid GLB chunk')
        chunks[kind] = data[offset:offset + size]
        offset += size
    return json.loads(chunks[0x4E4F534A]), chunks[0x004E4942]


CLUB_CLIPS = frozenset({'Idle', 'Walk', 'Talk', 'Laugh', 'Cheer', 'Clap', 'Wave', 'Think', 'Shrug'})
CLUB_ANIMATIONS_FILE = 'club-motion-v1.glb'


ASSET_PACK_VERSION = 'v2'
# Keep the closest face crisp. Body and clothing diffuse maps use 1K, normal
# maps use 1K for the face / 512 for clothing, packed roughness at 512.
# This replaces dozens of decoded 2048x2048 textures without changing meshes.
def _optimized_image_views(doc: dict, binary: bytes, *, visitor: bool = False) -> dict[int, bytes]:
    from PIL import Image
    textures = doc.get('textures', [])
    images = doc.get('images', [])
    if not textures or not images:
        return {}
    limits = {}
    lossless = set()

    def mark(info, limit, data_map=False):
        if not info or 'index' not in info:
            return
        texture = textures[info['index']]
        index = texture.get('extensions', {}).get('EXT_texture_webp', {}).get('source', texture.get('source'))
        if index is None:
            return
        limits[index] = max(min(limit, 512 if not data_map else 256) if visitor else limit, limits.get(index, 0))
        if data_map:
            lossless.add(index)

    for material in doc.get('materials', []):
        face = material.get('name', '').lower().endswith('_head')
        pbr = material.get('pbrMetallicRoughness', {})
        mark(pbr.get('baseColorTexture'), 2048 if face else 1024)
        mark(pbr.get('metallicRoughnessTexture'), 512, True)
        mark(material.get('normalTexture'), 1024 if face else 512, True)
        mark(material.get('occlusionTexture'), 512, True)
        mark(material.get('emissiveTexture'), 1024)
    changed = {}
    for i, limit in limits.items():
        image = images[i]
        # WebP source is pinned and verified; never silently change MIME type.
        if image.get('mimeType') != 'image/webp' or 'bufferView' not in image:
            continue
        view_id = image['bufferView']
        view = doc['bufferViews'][view_id]
        offset = view.get('byteOffset', 0)
        data = binary[offset:offset+view['byteLength']]
        with Image.open(BytesIO(data)) as original:
            if max(original.size) <= limit:
                continue
            original.load()
            resized = original.copy()
            resized.thumbnail((limit, limit), Image.Resampling.LANCZOS)
            out = BytesIO()
            resized.save(out, format='WEBP', lossless=i in lossless, quality=86, method=4)
            changed[view_id] = out.getvalue()
    return changed


def pack_glb(data: bytes, *, animations_only: bool = False, optimize_images: bool = False, visitor: bool = False) -> bytes:
    doc, binary = read_glb(data)
    if len(doc['buffers']) != 1 or doc['buffers'][0].get('uri'):
        raise ValueError('Expected one embedded buffer')
    # The pinned source models use only the WebP texture extension. Refuse
    # unknown extensions so no hidden buffer/accessor references are lost.
    if set(doc.get('extensionsUsed', ())) - {'EXT_texture_webp'}:
        raise ValueError('Unexpected GLB extensions')
    doc['animations'] = [a for a in doc.get('animations', []) if a.get('name') in (CLUB_CLIPS if animations_only else {'Idle'})]
    if not doc['animations']:
        raise ValueError('Idle animation missing')

    if animations_only:
        # Reuse the same named rig across the roster. A stand-alone motion
        # library carries no textures, meshes, skin matrices or face morphs.
        for node in doc['nodes']:
            node.pop('mesh', None)
            node.pop('skin', None)
            node.pop('weights', None)
        for animation in doc['animations']:
            channels = [ch for ch in animation['channels']
                        if ch['target']['path'] == 'rotation']
            used = sorted({ch['sampler'] for ch in channels})
            remap = {old: new for new, old in enumerate(used)}
            animation['samplers'] = [animation['samplers'][i] for i in used]
            for ch in channels:
                ch['sampler'] = remap[ch['sampler']]
            animation['channels'] = channels
        for key in ('meshes', 'skins', 'materials', 'textures', 'images', 'samplers',
                    'extensionsUsed', 'extensionsRequired'):
            doc.pop(key, None)

    if visitor:
        # Walking visitors use the named skeleton, not facial morphs or
        # embedded animation clips. Keep the complete mesh topology/skin.
        doc['animations'] = []
        for node in doc.get('nodes', []):
            node.pop('weights', None)
        for mesh in doc.get('meshes', []):
            mesh.pop('weights', None)
            mesh.get('extras', {}).pop('targetNames', None)
            for primitive in mesh['primitives']:
                primitive.pop('targets', None)

    refs = []
    for mesh in doc.get('meshes', []):
        for primitive in mesh['primitives']:
            refs.extend((primitive['attributes'], key) for key in primitive['attributes'])
            if 'indices' in primitive:
                refs.append((primitive, 'indices'))
            for target in primitive.get('targets', []):
                refs.extend((target, key) for key in target)
    for skin in doc.get('skins', []):
        if 'inverseBindMatrices' in skin:
            refs.append((skin, 'inverseBindMatrices'))
    for animation in doc['animations']:
        for sampler in animation['samplers']:
            refs.extend((sampler, key) for key in ('input', 'output'))

    old_accessors = doc['accessors']
    used_accessors = sorted({parent[key] for parent, key in refs})
    remap = {old: new for new, old in enumerate(used_accessors)}
    doc['accessors'] = [old_accessors[i] for i in used_accessors]
    for parent, key in refs:
        parent[key] = remap[parent[key]]

    view_refs = []
    for accessor in doc['accessors']:
        if 'bufferView' in accessor:
            view_refs.append((accessor, 'bufferView'))
        if 'sparse' in accessor:
            for key in ('indices', 'values'):
                view_refs.append((accessor['sparse'][key], 'bufferView'))
    for image in doc.get('images', []):
        if 'bufferView' in image:
            view_refs.append((image, 'bufferView'))

    optimized = _optimized_image_views(doc, binary, visitor=visitor) if optimize_images and not animations_only else {}
    old_views = doc['bufferViews']
    used_views = sorted({parent[key] for parent, key in view_refs})
    view_map = {old: new for new, old in enumerate(used_views)}
    new_binary = bytearray()
    doc['bufferViews'] = []
    for index in used_views:
        view = dict(old_views[index])
        if view.get('buffer', 0) != 0:
            raise ValueError('Unexpected external buffer')
        start = view.get('byteOffset', 0)
        end = start + view['byteLength']
        if end > len(binary):
            raise ValueError('Invalid buffer view')
        new_binary.extend(b'\0' * (-len(new_binary) % 4))
        view['byteOffset'] = len(new_binary)
        payload = optimized.get(index, binary[start:end])
        view['byteLength'] = len(payload)
        new_binary.extend(payload)
        doc['bufferViews'].append(view)
    for parent, key in view_refs:
        parent[key] = view_map[parent[key]]
    doc['buffers'][0]['byteLength'] = len(new_binary)

    encoded = json.dumps(doc, ensure_ascii=False, separators=(',', ':')).encode()
    encoded += b' ' * (-len(encoded) % 4)
    new_binary.extend(b'\0' * (-len(new_binary) % 4))
    return (struct.pack('<4sII', b'glTF', 2, 12 + 8 + len(encoded) + 8 + len(new_binary))
            + struct.pack('<II', len(encoded), 0x4E4F534A) + encoded
            + struct.pack('<II', len(new_binary), 0x004E4942) + new_binary)


def install_one(name: str, dest: Path, fetch) -> str:
    source, expected = AVATARS[name]
    out = dest / ('avatar-' + name + '.glb')
    stamp = out.with_suffix('.sha256')
    # Source hash + packed hash identify the exact local, versioned asset.
    cached = None
    if stamp.is_file() and out.is_file():
        fields = stamp.read_text().split()
        installed = out.read_bytes()
        if len(fields) == 3 and fields[1] == expected and fields[2] == sha256(installed):
            if fields[0] == ASSET_PACK_VERSION:
                return name + ' already installed'
            if fields[0] == 'v1':
                # The verified previous packed GLB contains the source textures.
                # Upgrade offline without re-downloading all nine characters.
                cached = installed
    data = cached if cached is not None else (dest / 'daniel.glb').read_bytes() if name == 'daniel' and (dest / 'daniel.glb').is_file() else fetch(AVATAR_SOURCE + 'models/' + source)
    if cached is None and sha256(data) != expected:
        raise ValueError('Avatar checksum mismatch: ' + name)
    packed = pack_glb(data, optimize_images=True)
    tmp = out.with_suffix('.tmp')
    tmp.write_bytes(packed)
    tmp.replace(out)
    stamp_tmp = stamp.with_suffix('.tmp')
    stamp_tmp.write_text(ASSET_PACK_VERSION + ' ' + expected + ' ' + sha256(packed) + '\n')
    stamp_tmp.replace(stamp)
    return name + f' installed ({len(packed) / 1024**2:.1f} MB)'


def install_visitor(name: str, dest: Path) -> str:
    source = dest / ('avatar-' + name + '.glb')
    data = source.read_bytes()
    source_hash = sha256(data)
    stamp = source.with_suffix('.sha256')
    fields = stamp.read_text().split()
    if len(fields) != 3 or fields[0] != ASSET_PACK_VERSION or fields[1] != AVATARS[name][1] or fields[2] != source_hash:
        raise ValueError('Visitor source checksum mismatch: ' + name)
    out = dest / ('visitor-' + name + '.glb')
    mark = out.with_suffix('.sha256')
    if out.is_file() and mark.is_file() and mark.read_text().split() == ['v1', source_hash, sha256(out.read_bytes())]:
        return name + ' visitor already installed'
    packed = pack_glb(data, optimize_images=True, visitor=True)
    tmp = out.with_suffix('.tmp')
    tmp.write_bytes(packed)
    tmp.replace(out)
    mark_tmp = mark.with_suffix('.tmp')
    mark_tmp.write_text('v1 '+source_hash+' '+sha256(packed)+'\n')
    mark_tmp.replace(mark)
    return name + f' visitor installed ({len(packed) / 1024**2:.1f} MB)'

def install_club_motion(dest: Path) -> str:
    source = (dest / 'daniel.glb').read_bytes()
    if sha256(source) != AVATARS['daniel'][1]:
        raise ValueError('Club motion source checksum mismatch')
    out = dest / CLUB_ANIMATIONS_FILE
    packed = pack_glb(source, animations_only=True)
    if out.is_file() and sha256(out.read_bytes()) == sha256(packed):
        return 'Club motion library already installed'
    tmp = out.with_suffix('.tmp')
    tmp.write_bytes(packed)
    tmp.replace(out)
    return f'Club motion library installed ({len(packed) / 1024**2:.1f} MB)'
