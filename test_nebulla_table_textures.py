"""Regression checks for the self-hosted high-resolution surface pack."""
import unittest
from pathlib import Path
from PIL import Image, ImageStat

ROOT = Path(__file__).with_name('nebulla_table_textures')

class TableTextureTests(unittest.TestCase):
    def test_quality_maps_are_complete_and_sized_for_mobile(self):
        for surface in ('floor', 'wood'):
            for suffix, size in (('', 1536), ('-normal', 1024), ('-rough', 1024)):
                with self.subTest(surface=surface, suffix=suffix):
                    path = ROOT / (surface + suffix + '.jpg')
                    with Image.open(path) as image:
                        image.load()
                        self.assertEqual(image.size, (size, size))
                        self.assertEqual(image.mode, 'RGB')
                        self.assertLess(path.stat().st_size, 600_000)
                        self.assertGreater(max(ImageStat.Stat(image).stddev), 1)
    def test_map_names_are_served(self):
        source = Path(__file__).with_name('nebulla_board.py').read_text()
        for surface in ('wood', 'floor'):
            for suffix in ('', '-normal', '-rough'):
                self.assertIn(f"'table-{surface}{suffix}.jpg'", source)

if __name__ == '__main__':
    unittest.main()
