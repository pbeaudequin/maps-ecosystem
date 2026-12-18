"""Daily S2M snow depth projected onto Alpine terrain."""
import gzip
import io
import json
import logging
import math
import time
from datetime import date
from functools import lru_cache
from pathlib import Path
from threading import Lock
from urllib.request import urlopen

import numpy as np
from PIL import Image
from rasterio.features import rasterize
from rasterio.transform import from_bounds
from shapely.geometry import box, shape

SOURCE = 'https://meteofrance.s3.sbg.io.cloud.ovh.net/data/REF_CC/NIVO/donnees_nivologiques_{}.csv.gz'
TERRAIN = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{}/{}/{}.png'
THRESHOLDS = (1, 5, 10, 20, 30, 50, 80, 120, 180)
WORLD = 20037508.342789244


def read_depths(stream):
    days = {}
    for line in stream:
        fields = line.split(b';', 6)
        if len(fields) != 7 or not fields[0].isdigit() or not fields[5].isdigit():
            continue
        code = int(fields[0])
        if 1 <= code <= 27:
            day = fields[1]
            if day not in days and len(days) == 2:
                oldest = min(days)
                if day < oldest:
                    continue
                del days[oldest]
            days.setdefault(day, {})[(code, *(int(value) for value in fields[2:5]))] = int(fields[5])
    latest = max(days, default=b'')
    if not latest:
        raise ValueError('No Alpine snow depth data')
    day = latest.decode()
    return date(int(day[:4]), int(day[4:6]), int(day[6:])).isoformat(), days[latest]


class SnowDepth:
    def __init__(self, colors):
        self.colors = np.array([(0, 0, 0, 0), *(tuple(rgb) + (190,) for rgb in colors)], dtype=np.uint8)
        features = json.loads((Path(__file__).parent / 'boundaries/s2m-alps.geojson').read_text())['features']
        self.massifs = [(shape(feature['geometry']), feature['properties']['code']) for feature in features]
        self.lock = Lock()
        self.checked_until = 0.0
        self.snapshot = ('', {})

    def latest(self):
        if time.monotonic() < self.checked_until:
            return self.snapshot
        with self.lock:
            if time.monotonic() < self.checked_until:
                return self.snapshot
            today = date.today()
            years = [today.year, today.year - 1] if today.month == 1 else [today.year]
            updated = False
            for year in years:
                try:
                    with urlopen(SOURCE.format(year), timeout=10) as response, gzip.GzipFile(fileobj=response) as stream:
                        candidate = read_depths(stream)
                    if candidate[0] >= self.snapshot[0]:
                        self.snapshot = candidate
                    updated = True
                    break
                except (OSError, ValueError, EOFError):
                    logging.warning('Cannot read Météo-France snow depths for %s', year)
            self.checked_until = time.monotonic() + (3 * 3600 if updated else 60)
            return self.snapshot

    @lru_cache(maxsize=256)
    def terrain(self, z, x, y):
        with urlopen(TERRAIN.format(z, x, y), timeout=8) as response:
            with Image.open(io.BytesIO(response.read(512_000))) as image:
                if image.size != (256, 256):
                    raise ValueError('Unexpected elevation tile dimensions')
                rgb = np.asarray(image.convert('RGB'), dtype=np.float32)
        return 256 * rgb[:, :, 0] + rgb[:, :, 1] + rgb[:, :, 2] / 256 - 32768

    def tile(self, z, x, y):
        day, depths = self.latest()
        if not day:
            raise OSError('Snow depth unavailable')
        return day, self.render(day, z, x, y)

    @lru_cache(maxsize=512)
    def render(self, day, z, x, y):
        current_day, depths = self.snapshot
        if current_day != day:
            raise OSError('Snow depth snapshot changed')
        span = 2 * WORLD / 2**z
        west, north = -WORLD + x * span, WORLD - y * span
        bounds = west, north - span, west + span, north
        footprint = box(*bounds)
        shapes = [(geometry, code) for geometry, code in self.massifs if geometry.intersects(footprint)]
        bands = np.zeros((256, 256), dtype=np.uint8)
        if shapes:
            massifs = rasterize(shapes, out_shape=bands.shape, transform=from_bounds(*bounds, 256, 256),
                                dtype='uint8')
            height = self.terrain(z, x, y)
            mercator_y = north - (np.arange(256) + 0.5) * span / 256
            spacing = (span / 256 / np.cosh(mercator_y * math.pi / WORLD))[:, None]
            south, east = np.gradient(height)
            slope = np.degrees(np.arctan(np.hypot(south, east) / spacing))
            aspect = (np.floor((np.degrees(np.arctan2(-east, south)) + 22.5) / 45).astype(int) % 8) * 45
            slope_class = np.where(slope < 10, 0, np.where(slope < 30, 20, 40))
            aspect[slope_class == 0] = -1
            altitude = np.floor((height + 150) / 300).astype(int) * 300
            indices = np.flatnonzero(massifs)
            classes, inverse = np.unique(
                np.column_stack([layer.flat[indices] for layer in (massifs, altitude, aspect, slope_class)]),
                axis=0, return_inverse=True,
            )
            values = [depths.get(tuple(row), 0) for row in classes]
            bands.flat[indices] = np.searchsorted(THRESHOLDS, values, side='right')[inverse]
        buffer = io.BytesIO()
        Image.fromarray(self.colors[bands]).save(buffer, format='PNG')
        return buffer.getvalue()
