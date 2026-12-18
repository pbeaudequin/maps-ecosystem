"""On-demand, clear-sky terrain-shadow tiles based on Mapzen Terrarium."""
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from urllib.error import URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image, UnidentifiedImageError

DEM_ZOOM = 12
DEM_TILE_SIZE = 256
DEM_PIXEL_M = 40075016.686 / (2**DEM_ZOOM * DEM_TILE_SIZE)
MAX_SHADOW_DISTANCE_M = 8200
MAX_LATITUDE = 70
OUTPUT_ROOT = 'solar-shadow-v1'
DEM_ROOT = 'solar-dem-v1'
MAX_INFLIGHT = 24
SOLAR_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='solar-shadow')
SOLAR_LOCK = Lock()
SOLAR_INFLIGHT = {}


class SolarBusy(Exception):
    pass


def sun_position(day, minute, latitude, longitude):
    local = datetime.combine(day, datetime.min.time(), ZoneInfo('Europe/Paris')).replace(
        hour=minute // 60, minute=minute % 60)
    instant = local.astimezone(timezone.utc)
    days = instant.timestamp() / 86400 - 10957.5
    anomaly = math.radians((357.528 + 0.9856003 * days) % 360)
    longitude_sun = math.radians((280.460 + 0.9856474 * days
                                  + 1.915 * math.sin(anomaly)
                                  + 0.020 * math.sin(2 * anomaly)) % 360)
    tilt = math.radians(23.439 - 0.0000004 * days)
    right_ascension = math.atan2(math.cos(tilt) * math.sin(longitude_sun),
                                 math.cos(longitude_sun))
    declination = math.asin(math.sin(tilt) * math.sin(longitude_sun))
    hour_angle = math.radians((280.46061837 + 360.98564736629 * days
                               + longitude) % 360) - right_ascension
    lat = math.radians(latitude)
    east = -math.cos(declination) * math.sin(hour_angle)
    north = (math.sin(declination) * math.cos(lat)
             - math.cos(declination) * math.cos(hour_angle) * math.sin(lat))
    up = (math.sin(declination) * math.sin(lat)
          + math.cos(declination) * math.cos(hour_angle) * math.cos(lat))
    return math.atan2(east, north), math.degrees(math.asin(up))


# The encoded DEM is also cached on disk; keep decoded arrays small on the 1.5 GiB service.
@lru_cache(maxsize=24)
def _dem_tile(path_text, tile_x, tile_y, cache_writer):
    path = Path(path_text)
    if path.is_file():
        raw = path.read_bytes()
    else:
        url = (f'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/'
               f'{DEM_ZOOM}/{tile_x}/{tile_y}.png')
        req = Request(url, headers={'User-Agent': 'maps.example.invalid terrain-shadow'})
        with urlopen(req, timeout=20) as response:
            raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError('Terrain tile is too large')
        try:
            with Image.open(BytesIO(raw)) as image:
                image.load()
                if image.format != 'PNG' or image.size != (DEM_TILE_SIZE, DEM_TILE_SIZE):
                    raise ValueError('Unexpected terrain tile')
        except (UnidentifiedImageError, OSError) as error:
            raise ValueError('Invalid terrain tile') from error
        cache_writer(path, raw)
    try:
        with Image.open(BytesIO(raw)) as image:
            image.load()
            if image.format != 'PNG' or image.size != (DEM_TILE_SIZE, DEM_TILE_SIZE):
                raise ValueError('Unexpected terrain tile')
            rgb = np.asarray(image.convert('RGB'), dtype=np.float32)
    except (UnidentifiedImageError, OSError) as error:
        raise ValueError('Invalid terrain tile') from error
    elevation = rgb[:, :, 0] * 256 + rgb[:, :, 1] + rgb[:, :, 2] / 256 - 32768
    elevation.setflags(write=False)
    return elevation


def _terrain_window(tile_x, tile_y, zoom, padding, root, cache_writer):
    factor = 1 << (zoom - DEM_ZOOM)
    core_size = DEM_TILE_SIZE // factor
    left = tile_x * core_size - padding
    top = tile_y * core_size - padding
    width = core_size + 2 * padding
    height = core_size + 2 * padding
    terrain = np.empty((height, width), dtype=np.float32)
    tile_count = 1 << DEM_ZOOM
    first_x, last_x = left // DEM_TILE_SIZE, (left + width - 1) // DEM_TILE_SIZE
    first_y, last_y = top // DEM_TILE_SIZE, (top + height - 1) // DEM_TILE_SIZE
    for source_y in range(first_y, last_y + 1):
        if not 0 <= source_y < tile_count:
            raise ValueError('Solar tile is outside terrain coverage')
        dest_y = source_y * DEM_TILE_SIZE - top
        y0, y1 = max(dest_y, 0), min(dest_y + DEM_TILE_SIZE, height)
        for source_x in range(first_x, last_x + 1):
            wrapped_x = source_x % tile_count
            path = root / DEM_ROOT / str(DEM_ZOOM) / str(wrapped_x) / f'{source_y}.png'
            dem = _dem_tile(str(path), wrapped_x, source_y, cache_writer)
            dest_x = source_x * DEM_TILE_SIZE - left
            x0, x1 = max(dest_x, 0), min(dest_x + DEM_TILE_SIZE, width)
            terrain[y0:y1, x0:x1] = dem[y0-dest_y:y1-dest_y, x0-dest_x:x1-dest_x]
    return terrain


def _make_png(shadow):
    rgba = np.zeros((DEM_TILE_SIZE, DEM_TILE_SIZE, 4), dtype=np.uint8)
    rgba[shadow] = (37, 46, 75, 147)
    output = BytesIO()
    Image.fromarray(rgba).save(output, format='PNG', optimize=True)
    return output.getvalue()


def _render(tile_x, tile_y, zoom, day, minute, root, cache_writer):
    factor = 1 << (zoom - DEM_ZOOM)
    latitude = math.degrees(math.atan(math.sinh(math.pi *
        (1 - 2 * (tile_y + 0.5) / (1 << zoom)))))
    longitude = (tile_x + 0.5) / (1 << zoom) * 360 - 180
    if abs(latitude) > MAX_LATITUDE:
        raise ValueError('Solar calculation is limited to 70 degrees latitude')
    padding = math.ceil(MAX_SHADOW_DISTANCE_M /
                        (DEM_PIXEL_M * math.cos(math.radians(latitude)))) + 1
    terrain = _terrain_window(tile_x, tile_y, zoom, padding, root, cache_writer)
    base_rows = np.arange(DEM_TILE_SIZE, dtype=np.int32) // factor
    base_cols = np.arange(DEM_TILE_SIZE, dtype=np.int32) // factor
    base = terrain[np.ix_(padding + base_rows, padding + base_cols)]
    azimuth, altitude = sun_position(day, minute, latitude, longitude)
    shadow = np.zeros((DEM_TILE_SIZE, DEM_TILE_SIZE), dtype=bool)
    if altitude <= 0:
        shadow.fill(True)
    else:
        tangent = math.tan(math.radians(altitude))
        cos_lat = math.cos(math.radians(latitude))
        sin_az, minus_cos_az = math.sin(azimuth), -math.cos(azimuth)
        previous = None
        for step in range(1, padding + 1):
            dx, dy = round(step * sin_az), round(step * minus_cos_az)
            if (dx, dy) == previous or (dx == 0 and dy == 0):
                continue
            previous = (dx, dy)
            distance = math.hypot(dx, dy) * DEM_PIXEL_M * cos_lat
            if distance > MAX_SHADOW_DISTANCE_M:
                break
            remote = terrain[np.ix_(padding + base_rows + dy,
                                    padding + base_cols + dx)]
            shadow |= remote - base > distance * tangent
            if shadow.all():
                break
    data = _make_png(shadow)
    output_path = root / OUTPUT_ROOT / str(zoom) / str(tile_x) / str(tile_y) / day.isoformat() / f'{minute}.png'
    cache_writer(output_path, data)
    return data


def shadow_tile(tile_x, tile_y, zoom, day, minute, root, cache_writer):
    output_path = root / OUTPUT_ROOT / str(zoom) / str(tile_x) / str(tile_y) / day.isoformat() / f'{minute}.png'
    try:
        return output_path.read_bytes(), 'HIT'
    except FileNotFoundError:
        pass
    key = (tile_x, tile_y, zoom, day, minute)
    with SOLAR_LOCK:
        future = SOLAR_INFLIGHT.get(key)
        if future is None:
            if len(SOLAR_INFLIGHT) >= MAX_INFLIGHT:
                raise SolarBusy
            future = SOLAR_POOL.submit(_render, tile_x, tile_y, zoom, day, minute, root, cache_writer)
            SOLAR_INFLIGHT[key] = future
    try:
        return future.result(timeout=100), 'MISS'
    finally:
        if future.done():
            with SOLAR_LOCK:
                if SOLAR_INFLIGHT.get(key) is future:
                    SOLAR_INFLIGHT.pop(key, None)
