import json
import struct
import unittest
from nebulla_avatar_assets import CLUB_ANIMATIONS_FILE, pack_glb, read_glb
from test_nebulla_avatar_assets import fixture


class ClubMotionTests(unittest.TestCase):
    def test_motion_library_removes_meshes_textures_and_translation(self):
        doc, binary = read_glb(fixture())
        doc['nodes'] = [{'name': 'mixamorigHips', 'mesh': 0, 'skin': 0}]
        for animation in doc['animations']:
            animation['samplers'].append({'input': 0, 'output': 1})
            animation['channels'] = [
                {'sampler': 0, 'target': {'node': 0, 'path': 'rotation'}},
                {'sampler': 1, 'target': {'node': 0, 'path': 'translation'}},
            ]
        encoded = json.dumps(doc).encode()
        encoded += b' ' * (-len(encoded) % 4)
        data = (struct.pack('<4sII', b'glTF', 2, 28 + len(encoded) + len(binary))
                + struct.pack('<II', len(encoded), 0x4E4F534A) + encoded
                + struct.pack('<II', len(binary), 0x004E4942) + binary)
        packed, buffers = read_glb(pack_glb(data, animations_only=True))
        self.assertEqual(packed['nodes'], [{'name': 'mixamorigHips'}])
        self.assertEqual({a['name'] for a in packed['animations']}, {'Idle', 'Walk'})
        for a in packed['animations']:
            self.assertEqual(len(a['channels']), 1)
            self.assertEqual(a['channels'][0]['target']['path'], 'rotation')
            self.assertEqual(len(a['samplers']), 1)
        self.assertNotIn('meshes', packed)
        self.assertNotIn('images', packed)
        self.assertNotIn('skins', packed)
        self.assertEqual(len(buffers), 16)
        self.assertTrue(CLUB_ANIMATIONS_FILE.endswith('.glb'))


if __name__ == '__main__':
    unittest.main()
