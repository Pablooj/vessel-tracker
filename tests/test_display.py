import tempfile
import unittest
from pathlib import Path

from PIL import Image

from vessel_tracker.config import load_settings
from vessel_tracker.display import run_display
from vessel_tracker.vessels import Vessel, VesselStore


class PillowDisplayTests(unittest.TestCase):
    def test_saves_800_by_480_eight_bit_grayscale_png_without_palette_quantization(self):
        settings = load_settings()
        bbox = settings.bbox
        west = bbox.min_lon + (bbox.max_lon - bbox.min_lon) * 0.2
        east = bbox.min_lon + (bbox.max_lon - bbox.min_lon) * 0.8
        south = bbox.min_lat + (bbox.max_lat - bbox.min_lat) * 0.2
        north = bbox.min_lat + (bbox.max_lat - bbox.min_lat) * 0.8
        coastline = [[
            (west, south),
            (east, south),
            (east, north),
            (west, north),
            (west, south),
        ]]
        store = VesselStore()
        store.upsert(
            Vessel(
                mmsi=123456789,
                lat=(bbox.min_lat + bbox.max_lat) / 2,
                lon=(bbox.min_lon + bbox.max_lon) / 2,
                heading=90,
                sog=8.5,
                name="Test vessel",
                ship_type="70",
                destination="ESVGO",
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "map.png"
            run_display(settings, store, coastline, save_path=str(path))

            contents = path.read_bytes()
            with Image.open(path) as image:
                self.assertEqual(image.mode, "L")
                self.assertEqual(image.size, (800, 480))
                tones = {tone for _, tone in image.getcolors(256)}

        self.assertEqual(contents[24], 8)
        self.assertEqual(contents[25], 0)
        self.assertLess(len(contents), 2 * 1024 * 1024)
        self.assertIn(230, tones)
        self.assertIn(255, tones)
        self.assertGreater(len(tones - {0, 230, 255}), 0)


if __name__ == "__main__":
    unittest.main()
