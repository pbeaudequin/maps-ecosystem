"""Sparse AROME snowfall archive point-query checks."""
from datetime import datetime, timezone, timedelta
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import rasterio
from rasterio.transform import from_origin

spec = importlib.util.spec_from_file_location('snow_archive', Path(__file__).with_name('snow_archive.py'))
assert spec is not None
snow = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(snow)


class SparseSnowArchiveChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.france = self.root / 'france'
        self.stripe = self.france / 'stripe-06'
        self.paca = self.root / 'paca'
        self.stripe.mkdir(parents=True)
        self.paca.mkdir()
        self.france_coverage = {'start': '2026-11-01T00:00:00Z', 'end': '2026-11-03T00:00:00Z'}
        (self.france / 'coverage.json').write_text(json.dumps(self.france_coverage))
        self.paca_coverage = {'start': '2025-11-01T00:00:00Z', 'end': '2026-11-01T00:00:00Z'}
        (self.paca / 'coverage.json').write_text(json.dumps(self.paca_coverage))

    def tearDown(self):
        self.temporary.cleanup()

    def write_event(self, root, stamp, amount, origin=(4.0, 44.0)):
        path = root / f'event_{stamp.strftime("%Y%m%dT%H%M%SZ")}.tif'
        with rasterio.open(path, 'w', driver='GTiff', width=3, height=3, count=1,
                           dtype='uint32', crs='EPSG:4326',
                           transform=from_origin(origin[0], origin[1], .01, .01), nodata=0,
                           compress='DEFLATE') as dataset:
            dataset.write(np.full((3, 3), amount * 100, dtype=np.uint32), 1)
        return path

    def test_dry_coverage_returns_zero_without_zero_rasters(self):
        start = datetime(2026, 11, 2, tzinfo=timezone.utc)
        end = start + timedelta(hours=1)
        with patch.object(snow, 'FRANCE_ROOT', self.france):
            values = snow.sample_buckets(43.62, 4, [start], [end], 'france', 86400)
        self.assertEqual(values, [{'snow_mm': 0.0, 'snow_available': True,
                                   'snow_period_minutes': 60}])
        self.assertEqual(list(self.stripe.glob('event_*.tif')), [])

    def test_hourly_snow_event_is_sampled_and_summed(self):
        end = datetime(2026, 11, 2, 2, tzinfo=timezone.utc)
        start = end - timedelta(hours=2)
        self.write_event(self.stripe, end - timedelta(hours=1), 2)
        self.write_event(self.stripe, end, 3)
        with patch.object(snow, 'FRANCE_ROOT', self.france):
            values = snow.sample_buckets(43.98, 4.02, [start], [end], 'france', 86400)
        self.assertEqual(values[0]['snow_mm'], 5.0)
        self.assertTrue(values[0]['snow_available'])

    def test_daily_paca_snow_event_covers_long_period(self):
        end = datetime(2026, 10, 30, tzinfo=timezone.utc)
        start = end - timedelta(days=2)
        self.write_event(self.paca, end - timedelta(days=1), 7, origin=(6.0, 44.01))
        with patch.object(snow, 'PACA_ROOT', self.paca):
            values = snow.sample_buckets(44.0, 6.0, [start], [end], 'paca', 31536000)
        self.assertEqual(values[0]['snow_mm'], 7.0)
        self.assertTrue(values[0]['snow_available'])
        self.assertEqual(values[0]['snow_period_minutes'], 1440)

    def test_missing_day_after_midnight_does_not_hide_previous_complete_day(self):
        start = datetime(2026, 10, 31, tzinfo=timezone.utc)
        end = datetime(2026, 11, 1, tzinfo=timezone.utc)
        self.paca_coverage['missing_days'] = ['2026-11-01']
        (self.paca / 'coverage.json').write_text(json.dumps(self.paca_coverage))
        with patch.object(snow, 'PACA_ROOT', self.paca):
            values = snow.sample_buckets(44, 6, [start], [end], 'paca', 31536000)
        self.assertTrue(values[0]['snow_available'])


if __name__ == '__main__':
    unittest.main()
