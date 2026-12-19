import json
from io import BytesIO
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from nebulla_avatar_assets import AVATARS, AVATAR_FILES, VISITOR_FILES, install_one, install_visitor, pack_glb, read_glb, sha256


def fixture(extensions=()):
    # Distinct recognizable bytes for each view: sparse morph, texture, skin,
    # and Idle all survive, while unused Walk channels disappear.
    binary = b''.join(bytes([n]) * 4 for n in range(10))
    doc = {
        'asset': {'version': '2.0'}, 'extensionsUsed': list(extensions),
        'buffers': [{'byteLength': len(binary)}],
        'bufferViews': [{'buffer': 0, 'byteOffset': n * 4, 'byteLength': 4} for n in range(10)],
        'accessors': [{'bufferView': n} for n in range(6)] + [
            {'sparse': {'count': 1, 'indices': {'bufferView': 6}, 'values': {'bufferView': 7}}},
            {'bufferView': 8}],
        'meshes': [{'primitives': [{'attributes': {'POSITION': 0}, 'indices': 1,
                                    'targets': [{'POSITION': 6}]}]}],
        'skins': [{'inverseBindMatrices': 7}], 'images': [{'bufferView': 9}],
        'animations': [{'name': 'Walk', 'samplers': [{'input': 2, 'output': 3}]},
                       {'name': 'Idle', 'samplers': [{'input': 4, 'output': 5}]}],
    }
    encoded = json.dumps(doc).encode()
    encoded += b' ' * (-len(encoded) % 4)
    return (struct.pack('<4sII', b'glTF', 2, 28 + len(encoded) + len(binary))
            + struct.pack('<II', len(encoded), 0x4E4F534A) + encoded
            + struct.pack('<II', len(binary), 0x004E4942) + binary)


class AvatarAssetTests(unittest.TestCase):
    def test_pack_preserves_required_geometry_and_texture_data(self):
        doc, binary = read_glb(pack_glb(fixture(['EXT_texture_webp'])))
        self.assertEqual(len(doc['accessors']), 6)
        self.assertEqual([a['name'] for a in doc['animations']], ['Idle'])
        self.assertEqual(doc['animations'][0]['samplers'][0], {'input': 2, 'output': 3})
        primitive = doc['meshes'][0]['primitives'][0]
        sparse = doc['accessors'][primitive['targets'][0]['POSITION']]['sparse']
        def view_bytes(view_id):
            view = doc['bufferViews'][view_id]
            return binary[view['byteOffset']:view['byteOffset']+view['byteLength']]
        self.assertEqual(view_bytes(sparse['indices']['bufferView']), b'\x06'*4)
        self.assertEqual(view_bytes(sparse['values']['bufferView']), b'\x07'*4)
        self.assertEqual(view_bytes(doc['images'][0]['bufferView']), b'\x09'*4)
        self.assertEqual(view_bytes(doc['accessors'][doc['skins'][0]['inverseBindMatrices']]['bufferView']), b'\x08'*4)
        self.assertEqual(len(binary), 32)

    def test_cached_install_and_hash_validation(self):
        data = fixture()
        with tempfile.TemporaryDirectory() as td, patch.dict(AVATARS, {'test': ('test.glb', sha256(data))}):
            dest = Path(td)
            fetch = Mock(return_value=b'wrong')
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                install_one('test', dest, fetch)
            self.assertFalse((dest/'avatar-test.glb').exists())
            fetch.return_value = data
            self.assertIn('installed', install_one('test', dest, fetch))
            fetch.reset_mock()
            self.assertIn('already installed', install_one('test', dest, fetch))
            fetch.assert_not_called()
            (dest/'avatar-test.glb').write_bytes(b'tampered')
            self.assertIn('installed', install_one('test', dest, fetch))
            fetch.assert_called_once()

    def test_optimized_textures_keep_face_and_reduce_other_maps(self):
        from PIL import Image
        from nebulla_avatar_assets import _optimized_image_views
        original = BytesIO()
        Image.new('RGB', (2048, 2048), (92, 130, 170)).save(original, 'WEBP')
        data = original.getvalue()
        doc = {'bufferViews': [{'buffer': 0, 'byteOffset': i*len(data), 'byteLength': len(data)} for i in range(3)],
               'images': [{'bufferView': i, 'mimeType': 'image/webp'} for i in range(3)],
               'textures': [{'extensions': {'EXT_texture_webp': {'source': i}}} for i in range(3)],
               'materials': [{'name': 'm008_head', 'pbrMetallicRoughness': {'baseColorTexture': {'index': 0}}},
                             {'name': 'jacket', 'pbrMetallicRoughness': {'baseColorTexture': {'index': 1}}, 'normalTexture': {'index': 2}}]}
        changed = _optimized_image_views(doc, data*3)
        self.assertNotIn(0, changed)
        self.assertEqual(Image.open(BytesIO(changed[1])).size, (1024, 1024))
        self.assertEqual(Image.open(BytesIO(changed[2])).size, (512, 512))

    def test_v1_packed_avatar_migrates_without_network(self):
        from nebulla_avatar_assets import ASSET_PACK_VERSION
        source = fixture()
        with tempfile.TemporaryDirectory() as td, patch.dict(AVATARS, {'test': ('test.glb', sha256(source))}):
            dest = Path(td)
            old = pack_glb(source)
            (dest/'avatar-test.glb').write_bytes(old)
            (dest/'avatar-test.sha256').write_text('v1 '+sha256(source)+' '+sha256(old)+'\n')
            fetch = Mock(side_effect=AssertionError('unexpected network'))
            self.assertIn('installed', install_one('test', dest, fetch))
            fetch.assert_not_called()
            self.assertTrue((dest/'avatar-test.sha256').read_text().startswith(ASSET_PACK_VERSION+' '))

    def test_visitor_keeps_skin_and_mesh_but_drops_morphs_and_clips(self):
        doc, binary = read_glb(pack_glb(fixture(), visitor=True))
        primitive = doc['meshes'][0]['primitives'][0]
        self.assertNotIn('targets', primitive)
        self.assertFalse(doc.get('animations'))
        self.assertEqual(len(doc['accessors']), 3)
        skin_accessor = doc['accessors'][doc['skins'][0]['inverseBindMatrices']]
        view = doc['bufferViews'][skin_accessor['bufferView']]
        self.assertEqual(binary[view['byteOffset']:view['byteOffset']+4], b'\x08'*4)

    def test_visitor_cached_local_install(self):
        data = fixture()
        with tempfile.TemporaryDirectory() as td, patch.dict(AVATARS, {'test': ('test.glb', sha256(data))}):
            dest = Path(td)
            install_one('test', dest, Mock(return_value=data))
            self.assertIn('visitor installed', install_visitor('test', dest))
            self.assertIn('visitor already installed', install_visitor('test', dest))
            (dest/'visitor-test.glb').write_bytes(b'tampered')
            self.assertIn('visitor installed', install_visitor('test', dest))
            self.assertEqual(VISITOR_FILES, {'visitor-'+name+'.glb' for name in AVATARS if name != 'test'})

    def test_reject_unsupported_data(self):
        with self.assertRaises(ValueError):
            read_glb(fixture()[:-1])
        with self.assertRaisesRegex(ValueError, 'Unexpected GLB extensions'):
            pack_glb(fixture(['KHR_draco_mesh_compression']))

    def test_asset_allowlist(self):
        self.assertEqual(len(AVATAR_FILES), 9)
        self.assertEqual(AVATAR_FILES, {'avatar-'+name+'.glb' for name in AVATARS})


if __name__ == '__main__':
    unittest.main()
