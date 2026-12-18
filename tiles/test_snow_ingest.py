"""Sparse raster storage checks for the AROME snowfall collector."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import rasterio
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).parent))
from snow_ingest import write_sparse_event


class SparseSnowIngestChecks(unittest.TestCase):
    def test_dry_field_creates_no_raster_and_wet_field_is_compressed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'event.tif'
            values = np.zeros((101, 2801), dtype=np.uint32)
            profile = {'driver': 'GTiff', 'width': 2801, 'height': 101, 'count': 1,
                       'dtype': 'uint32', 'crs': 'EPSG:4326',
                       'transform': from_origin(-12, 55, .01, .01)}
            start = datetime(2026, 11, 5, tzinfo=timezone.utc)
            end = start + timedelta(hours=1)

            self.assertFalse(write_sparse_event(path, values, profile, start, end))
            self.assertFalse(path.exists())

            values[40:50, 1200:1300] = 20
            self.assertTrue(write_sparse_event(path, values, profile, start, end))
            self.assertLess(path.stat().st_size, values.nbytes // 10)
            with rasterio.open(path) as dataset:
                self.assertEqual(dataset.nodata, 0)
                self.assertEqual(dataset.tags()['interval_start'], '2026-11-05T00:00:00Z')


if __name__ == '__main__':
    unittest.main()
