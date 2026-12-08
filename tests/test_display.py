import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from vessel_tracker.display import _save_eink_png


class SaveEinkPngTests(unittest.TestCase):
    def test_saves_four_shades_as_two_bit_png_without_dithering(self):
        source = Image.fromarray(
            np.array([[0, 42, 43, 127, 128, 212, 213, 255]], dtype=np.uint8),
            mode="L",
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "map.png"
            _save_eink_png(source, str(path))

            contents = path.read_bytes()
            with Image.open(path) as result:
                pixels = list(result.convert("RGB").getdata())

        self.assertEqual(contents[24], 2)
        self.assertEqual(contents[25], 3)
        self.assertEqual(
            pixels,
            [
                (0, 0, 0),
                (0, 0, 0),
                (85, 85, 85),
                (85, 85, 85),
                (170, 170, 170),
                (170, 170, 170),
                (255, 255, 255),
                (255, 255, 255),
            ],
        )


if __name__ == "__main__":
    unittest.main()
