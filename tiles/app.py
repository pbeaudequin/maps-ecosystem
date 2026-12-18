"""Private XYZ compositor: IGN, Sorbetto, swisstopo, basemap.at, IGN Spain and IGM Italy."""
from contextlib import closing, contextmanager
import ctypes
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict, deque
from bisect import bisect_right
from functools import lru_cache
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import math
import os
import aqx_access
import aqx_metrics

from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import time
import re
import urllib.error
import urllib.parse
import urllib.request
from weakref import WeakValueDictionary

from flask import Flask, Response, abort, g, jsonify, request, send_file, has_request_context
from arome_pi import AromeError, point_precipitation
from radar_ranges import build_cumulative_window, histogram_bounds, resolve_point_source
from snow_archive import sample_buckets as sample_snow_buckets
from snow_tiles import snow_coverage, snow_png, regional_mask
from snow_depth import SnowDepth
from ski_run_tiles import render_ski_runs
import numpy as np
import rasterio
from rasterio.warp import transform as transform_coordinates
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT
from PIL import Image, UnidentifiedImageError
from shapely import contains_xy as shapely_contains_xy, prepare
from shapely.geometry import GeometryCollection, shape, box
from shapely.ops import unary_union

# GEOS prepared geometries retain lazy internal indexes. Sharing them between
# request/render threads can corrupt those indexes even after prepare(). Keep
# native predicate calls serialized; fetching and image rendering stay parallel.
geometry_lock = threading.Lock()


def contains_xy(geometry, x, y):
    with geometry_lock:
        return shapely_contains_xy(geometry, x, y)


def intersects(geometry, other):
    with geometry_lock:
        return geometry.intersects(other)


def covers(geometry, other):
    with geometry_lock:
        return geometry.covers(other)


DATA = Path(os.getenv('TILES_DATA', '/data'))
SECRET_DIR = Path(os.getenv('TILES_SECRETS', '/run/secrets'))
if not (DATA / '.tiles-volume').is_file():
    raise RuntimeError('Tile data volume is not mounted')
TOKEN = (SECRET_DIR / 'access-token').read_text().strip()
if len(TOKEN) < 32:
    raise RuntimeError('Missing access token')
IGN_TEMPLATE = (SECRET_DIR / 'ign-url').read_text().strip()
if not IGN_TEMPLATE.startswith('https://data.geopf.fr/'):
    raise RuntimeError('IGN endpoint must use the configured provider')
SLOPES_TEMPLATE = 'https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=GEOGRAPHICALGRIDSYSTEMS.SLOPES.MOUNTAIN&STYLE=normal&FORMAT=image/png&TILEMATRIXSET=PM_0_16&TILEMATRIX={$z}&TILECOL={$x}&TILEROW={$y}'
SLOPE_OVERLAY_OPACITY = .34
SWISSTOPO_TEMPLATE = 'https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-farbe/default/current/3857/{$z}/{$x}/{$y}.jpeg'
SWISS_SLOPES_TEMPLATE = 'https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.hangneigung-ueber_30/default/current/3857/{$z}/{$x}/{$y}.png'
AUSTRIA_TEMPLATE = 'https://mapsneu.wien.gv.at/basemap/geolandbasemap/normal/google3857/{$z}/{$y}/{$x}.png'
SPAIN_TEMPLATE = 'https://www.ign.es/wmts/mapa-raster?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=MTN&STYLE=default&FORMAT=image/jpeg&TILEMATRIXSET=GoogleMapsCompatible&TILEMATRIX={$z}&TILECOL={$x}&TILEROW={$y}'
IGM_TEMPLATE = os.getenv('IGM_TILE_TEMPLATE', 'https://igmi.esercito.difesa.it/porta-magna/wmts/xyz/?iz={$z}&ix={$x}&iy={$y}')
ITALY_BOUNDARY = Path(__file__).parent / 'boundaries/italy-national-boundary.geojson'
ITALY_BYTES = ITALY_BOUNDARY.read_bytes()
ITALY = unary_union([shape(feature['geometry']) for feature in json.loads(ITALY_BYTES)['features']])
SPAIN_BOUNDARY = Path(__file__).parent / 'boundaries/spain-national-boundary.geojson'
SPAIN_BYTES = SPAIN_BOUNDARY.read_bytes()
SPAIN = unary_union([shape(feature['geometry']) for feature in json.loads(SPAIN_BYTES)['features']])
METROPOLITAN_BOUNDARY = Path(__file__).parent / 'boundaries/france-metropolitan-regions.geojson'
BOUNDARY_BYTES = METROPOLITAN_BOUNDARY.read_bytes()
BOUNDARY_DATA = json.loads(BOUNDARY_BYTES)
FRANCE_ALPINE_BOUNDARY = Path(__file__).parent / 'boundaries/france-alpine-regions-ign-latest.geojson'
ALPINE_BOUNDARY_BYTES = FRANCE_ALPINE_BOUNDARY.read_bytes()
ALPINE_BOUNDARY_DATA = json.loads(ALPINE_BOUNDARY_BYTES)
legacy_alpine_names = {'Auvergne-Rhône-Alpes', 'Provence-Alpes-Côte d’Azur', "Provence-Alpes-Côte d'Azur"}
FRANCE = unary_union(
    [shape(feature['geometry']) for feature in BOUNDARY_DATA['features']
     if feature.get('properties', {}).get('name') not in legacy_alpine_names]
    + [shape(feature['geometry']) for feature in ALPINE_BOUNDARY_DATA['features']]
)
PACA = unary_union([shape(feature['geometry']) for feature in BOUNDARY_DATA['features']
                    if feature.get('properties', {}).get('name') in
                    {'Provence-Alpes-Côte d’Azur', "Provence-Alpes-Côte d'Azur"}])
PACA_GEOMETRY_JSON = json.dumps(PACA.__geo_interface__)
SWITZERLAND_BOUNDARY = Path(__file__).parent / 'boundaries/switzerland-national-boundary.geojson'
SWITZERLAND_BYTES = SWITZERLAND_BOUNDARY.read_bytes()
SWITZERLAND_DATA = json.loads(SWITZERLAND_BYTES)
SWITZERLAND = unary_union([shape(feature['geometry']) for feature in SWITZERLAND_DATA['features']])
prepare(SWITZERLAND)
AUSTRIA_BOUNDARY = Path(__file__).parent / 'boundaries/austria-national-boundary.geojson'
AUSTRIA_BYTES = AUSTRIA_BOUNDARY.read_bytes()
AUSTRIA_DATA = json.loads(AUSTRIA_BYTES)
AUSTRIA = unary_union([shape(feature['geometry']) for feature in AUSTRIA_DATA['features']])
prepare(AUSTRIA)
MARITIME_BOUNDARY = Path(__file__).parent / 'boundaries/france-maritime-3km.geojson'
MARITIME_BYTES = MARITIME_BOUNDARY.read_bytes()
MARITIME_DATA = json.loads(MARITIME_BYTES)
FRANCE_MARITIME = unary_union([shape(feature['geometry']) for feature in MARITIME_DATA['features']])
FRONTIER_GAPS = Path(__file__).parent / 'boundaries/france-neighbor-border-gaps.geojson'
FRONTIER_GAP_BYTES = FRONTIER_GAPS.read_bytes()
FRONTIER_GAP_DATA = json.loads(FRONTIER_GAP_BYTES)
ITALY_BORDER_GAP = shape(next(feature['geometry'] for feature in FRONTIER_GAP_DATA['features']
                              if feature['properties']['country'] == 'italy'))
SWITZERLAND_BORDER_GAP = shape(next(feature['geometry'] for feature in FRONTIER_GAP_DATA['features']
                                    if feature['properties']['country'] == 'switzerland'))
SWISS_ITALIAN_GAPS = Path(__file__).parent / 'boundaries/switzerland-italy-border-gaps.geojson'
SWISS_ITALIAN_GAP_BYTES = SWISS_ITALIAN_GAPS.read_bytes()
SWISS_ITALIAN_GAP = shape(json.loads(SWISS_ITALIAN_GAP_BYTES)['features'][0]['geometry'])
SORBETTO_DIR = DATA / 'sources/sorbetto'
ATHM_ARCHIVES = sorted((DATA / 'sources/athm').glob('*.mbtiles'))
SORBETTO_ARCHIVES = []
for path in sorted(SORBETTO_DIR.glob('*.mbtiles')):
    with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True)) as db:
        metadata = dict(db.execute('SELECT name,value FROM metadata'))
    bounds = tuple(float(v) for v in metadata['bounds'].split(','))
    SORBETTO_ARCHIVES.append((path, bounds))
if not SORBETTO_ARCHIVES:
    raise RuntimeError('No Sorbetto MBTiles archives are installed')
# The official 2512 set covers the Western Alps. Use all archive bounds and
# Keep detailed French commune boundaries as the country/source mask. The
# southward French band can extend beyond Sorbetto archive bounds.
BBOX = (
    min(bounds[0] for _, bounds in SORBETTO_ARCHIVES),
    min(bounds[1] for _, bounds in SORBETTO_ARCHIVES),
    max(bounds[2] for _, bounds in SORBETTO_ARCHIVES),
    max(bounds[3] for _, bounds in SORBETTO_ARCHIVES),
)
# Coverage only needs intersection checks, not an expensive cross-border union.
AREA = GeometryCollection([box(*BBOX), FRANCE, FRANCE_MARITIME, SWITZERLAND,
                           SWITZERLAND_BORDER_GAP, AUSTRIA, SPAIN, ITALY,
                           ITALY_BORDER_GAP, SWISS_ITALIAN_GAP])
# contains_xy in Shapely 2.1 prepares scalar geometries in place. Do that before
# any request threads can race with each other (or the elevation endpoints).
for geometry in (FRANCE, SWITZERLAND, SWITZERLAND_BORDER_GAP, AUSTRIA, SPAIN,
                 ITALY, ITALY_BORDER_GAP, SWISS_ITALIAN_GAP, FRANCE_MARITIME, AREA):
    prepare(geometry)
    point = geometry.representative_point()
    contains_xy(geometry, point.x, point.y)
    intersects(geometry, box(*geometry.bounds))
SORBETTO_BOUNDS = BBOX
archive_identity = '|'.join(f'{path.name}:{bounds}' for path, bounds in SORBETTO_ARCHIVES).encode()
CACHE_VERSION = hashlib.sha256(b'render-v20-swiss-italy-border-gap' + archive_identity + BOUNDARY_BYTES + SWITZERLAND_BYTES + AUSTRIA_BYTES + MARITIME_BYTES + ALPINE_BOUNDARY_BYTES + FRONTIER_GAP_BYTES + SWISS_ITALIAN_GAP_BYTES + SPAIN_BYTES + ITALY_BYTES).hexdigest()[:16]
CACHE_ROOT = Path(os.getenv('TILES_CACHE_ROOT', str(DATA / 'cache')))
CACHE = CACHE_ROOT / CACHE_VERSION
CACHE.mkdir(parents=True, exist_ok=True)
RADAR_ROOT = Path(os.getenv('RADAR_DATA_DIR', str(DATA / 'radar')))
RADAR_PREFIX_ROOT = RADAR_ROOT / 'prefix-paca'
RADAR_FRANCE_PREFIX_ROOT = RADAR_ROOT / 'prefix-france'
RADAR_RANGE_PRESETS_SECONDS = (3600, 10800, 21600, 43200, 86400, 259200,
                              604800, 1209600, 2592000, 7776000, 15552000,
                              23328000, 31536000)
radar_point_lock = threading.Lock()
radar_point_datasets = OrderedDict()
RADAR_POINT_DATASET_LIMIT = 256
radar_point_ready = False
radar_locks = WeakValueDictionary()
radar_locks_guard = threading.Lock()
RADAR_RENDER_WORKERS = 2
radar_render_slots = threading.BoundedSemaphore(RADAR_RENDER_WORKERS)
radar_range_pool = ThreadPoolExecutor(max_workers=RADAR_RENDER_WORKERS, thread_name_prefix='radar-range')
CACHE_LIMIT = int(os.getenv('TILES_CACHE_BYTES', str(1024**3)))
MIN_FREE = int(os.getenv('TILES_MIN_FREE_BYTES', str(5 * 1024**3)))
FETCH_ENABLED = os.getenv('TILES_FETCH_ENABLED', '1') == '1'
FETCH_INTERVAL = float(os.getenv('TILES_FETCH_INTERVAL', '0.25'))
FETCH_CONCURRENCY = int(os.getenv('TILES_FETCH_CONCURRENCY', '3'))
ELEVATION_DB = DATA / 'elevation/elevations.sqlite'
TINITALY_DIR = DATA / 'sources/tinitaly-1.1'
TINITALY_RASTERS = []
for path in sorted(TINITALY_DIR.glob('*.tif')):
    with rasterio.open(path) as dem:
        if dem.count != 1 or dem.crs is None:
            raise RuntimeError(f'Invalid TINITALY raster: {path.name}')
        TINITALY_RASTERS.append((path, dem.bounds, str(dem.crs)))
ELEVATION_EDITION = hashlib.sha256(('ign-rge-alti+geoadmin-comb+tinitaly-1.1+ign-es-mdt05-v1+italy-mask-v1|' + hashlib.sha256(SPAIN_BYTES + ITALY_BYTES).hexdigest() + '|' + '|'.join(
    f'{path.name}:{path.stat().st_size}:{path.stat().st_mtime_ns}'
    for path, _, _ in TINITALY_RASTERS)).encode()).hexdigest()[:16]
ELEVATION_URL = 'https://data.geopf.fr/altimetrie/1.0/calcul/alti/rest/elevation.json'
PROFILE_URL = 'https://data.geopf.fr/altimetrie/1.0/calcul/alti/rest/elevationLine.json'
SPAIN_ELEVATION_URL = 'https://api-processes.idee.es/processes/getElevation/execution'
SPAIN_ELEVATION_SOURCE = 'IGN España MDT05'
GEOADMIN_HEIGHT_URL = 'https://api3.geo.admin.ch/rest/services/height'
GEOADMIN_PROFILE_URL = 'https://api3.geo.admin.ch/rest/services/profile.json'
ELEVATION_INTERVAL = 0.25
source_locks = WeakValueDictionary()
source_locks_guard = threading.Lock()
elevation_locks = [threading.Lock() for _ in range(128)]
fetch_slots = threading.BoundedSemaphore(FETCH_CONCURRENCY)
fetch_rate_lock = threading.Lock()
elevation_rate_lock = threading.Lock()
cache_lock = threading.Lock()
fetch_after = 0.0
fetch_started = 0.0
elevation_started = 0.0
archive_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix='archive')
# Match the three allocated CPUs; network waits never enter this bounded FIFO.
render_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='render')
render_locks = WeakValueDictionary()
render_locks_guard = threading.Lock()
cache_size = sum(p.stat().st_size for p in CACHE_ROOT.rglob('*.png'))
prefetch_condition = threading.Condition()
prefetch_pending = deque()
prefetch_inflight = set()
prefetch_threads = []
prefetch_active_tiles = 0
prefetch_completed = 0
prefetch_failed = 0
prefetch_stopping = False
app = Flask(__name__)
aqx_metrics.start_metadata_writer()
app.config['MAX_CONTENT_LENGTH'] = 16384
ELEVATION_DB.parent.mkdir(parents=True, exist_ok=True)
with closing(sqlite3.connect(ELEVATION_DB)) as db:
    db.execute('CREATE TABLE IF NOT EXISTS elevations (lat_e5 INTEGER NOT NULL, lon_e5 INTEGER NOT NULL, elevation_m REAL, source TEXT, PRIMARY KEY (lat_e5, lon_e5))')
    if 'source' not in {row[1] for row in db.execute('PRAGMA table_info(elevations)')}:
        db.execute('ALTER TABLE elevations ADD COLUMN source TEXT')
    db.execute('CREATE TABLE IF NOT EXISTS elevation_profiles (a_lat_e5 INTEGER NOT NULL, a_lon_e5 INTEGER NOT NULL, b_lat_e5 INTEGER NOT NULL, b_lon_e5 INTEGER NOT NULL, samples INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (a_lat_e5, a_lon_e5, b_lat_e5, b_lon_e5, samples))')
    db.execute('CREATE TABLE IF NOT EXISTS elevation_path_profiles (path_key TEXT PRIMARY KEY, payload TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS elevation_profiles_v2 (a_lat_e5 INTEGER NOT NULL, a_lon_e5 INTEGER NOT NULL, b_lat_e5 INTEGER NOT NULL, b_lon_e5 INTEGER NOT NULL, samples INTEGER NOT NULL, edition TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (a_lat_e5, a_lon_e5, b_lat_e5, b_lon_e5, samples, edition))')
    db.execute('CREATE TABLE IF NOT EXISTS elevation_path_profiles_v2 (path_key TEXT NOT NULL, edition TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (path_key, edition))')
    db.commit()

class TileError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


class SourceMissing(Exception):
    def __init__(self, source, z, x, y):
        self.coordinates = (source, z, x, y)


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.tile-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def decode(data, source):
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            if image.size != (256, 256) or image.format != ('PNG' if source in ('slopes', 'swiss-slopes', 'basemap-at', 'igm-it') else 'JPEG'):
                raise ValueError('Unexpected tile type')
            return image.convert('RGBA')
    except (UnidentifiedImageError, OSError, ValueError):
        raise TileError(502, 'Source returned an invalid tile') from None


def archive_tile(source, z, x, y, *, local_only=False):
    global fetch_after, fetch_started
    if source == 'sorbetto':
        tile_area = box(*tile_bounds(z,x,y))
        candidates = [(path, bounds) for path, bounds in SORBETTO_ARCHIVES
                      if bounds[0] <= tile_area.bounds[2] and bounds[2] >= tile_area.bounds[0]
                      and bounds[1] <= tile_area.bounds[3] and bounds[3] >= tile_area.bounds[1]]
        for path, _ in candidates:
            with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True)) as db:
                row = db.execute('SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?', (z,x,2**z-1-y)).fetchone()
            if row:
                return decode(row[0], source)
        return None
    suffix = 'png' if source in ('slopes', 'swiss-slopes', 'basemap-at', 'igm-it') else 'jpg'
    target = DATA / 'sources' / source / str(z) / str(x) / f'{y}.{suffix}'
    with source_locks_guard:
        source_lock = source_locks.setdefault(str(target), threading.Lock())
    # Coalesce requests for the same original while allowing distinct tiles to
    # fetch concurrently. Samples are immutable, so checking them can happen first.
    if target.is_file():
        return decode(target.read_bytes(), source)
    samples = DATA / 'sources' / source / 'samples.mbtiles'
    if samples.is_file():
        with closing(sqlite3.connect(f'file:{samples}?mode=ro', uri=True)) as db:
            row = db.execute('SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?', (z,x,2**z-1-y)).fetchone()
        if row:
            return decode(row[0], source)
    if local_only:
        raise SourceMissing(source, z, x, y)
    if not FETCH_ENABLED:
        raise TileError(503, 'Tile is not archived and upstream access is disabled')
    with measured_slot(source_lock, 'source_lock', source=source, z=z, x=x, y=y):
        if target.is_file():
            return decode(target.read_bytes(), source)
        if shutil.disk_usage(DATA).free < MIN_FREE:
            raise TileError(507, 'Archive storage reserve reached')
        fetch_wait_started = time.monotonic()
        fetch_slots.acquire()
        observe_tile_stage('fetch_slot_wait', fetch_wait_started, source=source, z=z, x=x, y=y)
        slot_owned = True
        pacing_started = time.monotonic()
        try:
            # Pace request starts without serializing the network calls. A small
            # semaphore bounds in-flight work; a 429 pauses new starts globally.
            while True:
                with fetch_rate_lock:
                    wait = max(fetch_after, fetch_started + FETCH_INTERVAL) - time.monotonic()
                    if wait <= 0:
                        fetch_started = time.monotonic()
                        break
                time.sleep(wait)
        except BaseException:
            if slot_owned:
                fetch_slots.release()
            raise
        observe_tile_stage('fetch_rate_wait', pacing_started, source=source, z=z, x=x, y=y)
        upstream_started = time.monotonic()
        template = (SLOPES_TEMPLATE if source == 'slopes' else
                    SWISS_SLOPES_TEMPLATE if source == 'swiss-slopes' else
                    SWISSTOPO_TEMPLATE if source == 'swisstopo' else
                    AUSTRIA_TEMPLATE if source == 'basemap-at' else
                    SPAIN_TEMPLATE if source == 'ign-es' else
                    IGM_TEMPLATE if source == 'igm-it' else IGN_TEMPLATE)
        url = template.replace('{$z}', str(z)).replace('{$x}', str(x)).replace('{$y}', str(y))
        try:
            referer = ('https://map.geo.admin.ch/' if source in ('swisstopo', 'swiss-slopes') else
                       'https://basemap.at/' if source == 'basemap-at' else
                       'https://www.ign.es/' if source == 'ign-es' else
                       'https://igmi.esercito.difesa.it/' if source == 'igm-it' else 'https://data.geopf.fr/')
            req = urllib.request.Request(url, headers={'Referer': referer})
            application = getattr(g, 'aqx_application', 'internal') if has_request_context() else 'background'
            if has_request_context():
                g.tile_remote_fetches = getattr(g, 'tile_remote_fetches', 0) + 1
            outcome = 'error'
            try:
                with urllib.request.urlopen(req, timeout=15) as response:
                    data = response.read(2*1024*1024 + 1)
                    outcome = 'success'
                    # Validate below, after recording the actual network attempt.
                    content_type = response.headers.get_content_type()
            finally:
                aqx_metrics.usage.record_upstream(source, application, outcome)
            # IGM's XYZ service labels its PNG payload as image/jpeg.
            expected = 'image/jpeg' if source == 'igm-it' else ('image/png' if source in ('slopes', 'swiss-slopes', 'basemap-at') else 'image/jpeg')
            if content_type != expected or len(data) > 2*1024*1024:
                raise TileError(502, 'Invalid upstream response')
            image = decode(data, source)
            atomic_write(target, data)
            return image
        except urllib.error.HTTPError as error:
            if error.code == 429:
                with fetch_rate_lock:
                    fetch_after = time.monotonic() + 60
            observe_tile_stage('upstream_fetch_error', upstream_started, level='error',
                               source=source, z=z, x=x, y=y, upstream_status=error.code)
            raise TileError(503, f'{source} upstream unavailable ({error.code})') from None
        except (urllib.error.URLError, TimeoutError) as error:
            reason = error.reason if isinstance(error, urllib.error.URLError) else error
            error_type = type(reason).__name__ if isinstance(reason, BaseException) else type(error).__name__
            observe_tile_stage('upstream_fetch_error', upstream_started, level='error',
                               source=source, z=z, x=x, y=y, error_type=error_type)
            raise TileError(503, 'Source temporarily unavailable') from None
        finally:
            fetch_slots.release()
            observe_tile_stage('upstream_fetch', upstream_started, source=source, z=z, x=x, y=y)


def observe_tile_stage(stage, started, **labels):
    print(json.dumps({'event': 'tile_stage', 'service': 'tiles', 'stage': stage,
                      'duration_ms': round((time.monotonic() - started) * 1000, 2),
                      **labels}, separators=(',', ':')), flush=True)


@contextmanager
def measured_slot(slot, stage, **labels):
    started = time.monotonic()
    slot.acquire()
    try:
        observe_tile_stage(stage + '_wait', started, **labels)
        started = time.monotonic()
        yield
    finally:
        slot.release()
        observe_tile_stage(stage + '_execution', started, **labels)


def measured_render(submitted, layer, z, x, y):
    labels = {'layer': layer, 'z': z, 'x': x, 'y': y}
    observe_tile_stage('render_queue_wait', submitted, **labels)
    started = time.monotonic()
    try:
        return render_local_png(layer, z, x, y)
    finally:
        observe_tile_stage('render_execution', started, **labels)


def tile_bounds(z,x,y, *, padding=0):
    n=2**z
    def latitude(row):
        return math.degrees(math.atan(math.sinh(math.pi*(1-2*row/n))))
    return (x-padding)/n*360-180, latitude(y+1+padding), (x+1+padding)/n*360-180, latitude(y-padding)


def render(layer,z,x,y, *, local_only=False):
    n=2**z
    if z < 3 or z > 16 or not (0 <= x < n and 0 <= y < n):
        raise TileError(404, 'Unsupported tile coordinates')
    tile_area = box(*tile_bounds(z,x,y))
    if not intersects(AREA, tile_area):
        raise TileError(404, 'Outside Sorbetto archive coverage')
    # IGN's small-scale overview covers Europe, including Italy. IGM does
    # not serve the lowest XYZ zooms; avoid making a whole overview fail.
    if z <= 5:
        return archive_tile('ign', z, x, y, local_only=local_only)
    if covers(SPAIN, tile_area):
        if layer in ('slopes', 'slopes-full'):
            return Image.new('RGBA', (256, 256))
        return archive_tile('ign-es', z, x, y, local_only=local_only)
    if (covers(ITALY, tile_area) and not intersects(FRANCE, tile_area)
            and not intersects(SWITZERLAND, tile_area) and not intersects(AUSTRIA, tile_area)):
        if layer in ('slopes', 'slopes-full'):
            return Image.new('RGBA', (256, 256))
        image = archive_tile('sorbetto', z, x, y) if z >= 12 else None
        return image if image is not None else archive_tile('igm-it', z, x, y, local_only=local_only)
    # Keep the existing IGN regional overview except where national WMTS sources
    # own pixels. This also handles broad low-zoom tiles crossing borders.
    if z < 12:
        if layer in ('slopes','slopes-full'):
            return Image.new('RGBA',(256,256))
        if (not intersects(SWITZERLAND, tile_area) and not intersects(AUSTRIA, tile_area)
                and not intersects(SPAIN, tile_area) and not intersects(ITALY, tile_area)):
            return archive_tile('ign',z,x,y,local_only=local_only)
        lon=(x+(np.arange(256)+.5)/256)/n*360-180
        lat=np.degrees(np.arctan(np.sinh(np.pi*(1-2*(y+(np.arange(256)+.5)/256)/n))))
        xx,yy=np.meshgrid(lon,lat)
        in_france=contains_xy(FRANCE,xx,yy)
        spanish=contains_xy(SPAIN,xx,yy)
        in_france &= ~spanish
        swiss=(contains_xy(SWITZERLAND,xx,yy)|contains_xy(SWITZERLAND_BORDER_GAP,xx,yy))&~in_france
        austrian=contains_xy(AUSTRIA,xx,yy)&~in_france
        italian=(contains_xy(ITALY,xx,yy)|contains_xy(ITALY_BORDER_GAP,xx,yy)|contains_xy(SWISS_ITALIAN_GAP,xx,yy))&~in_france&~swiss&~austrian&~spanish
        french=in_france|(contains_xy(FRANCE_MARITIME,xx,yy)&~italian&~swiss&~austrian&~spanish)
        pixels=np.zeros((256,256,4),dtype=np.uint8)
        if french.any():
            pixels[french]=np.asarray(archive_tile('ign',z,x,y,local_only=local_only))[french]
        if swiss.any():
            pixels[swiss]=np.asarray(archive_tile('swisstopo',z,x,y,local_only=local_only))[swiss]
        if austrian.any():
            pixels[austrian]=np.asarray(archive_tile('basemap-at',z,x,y,local_only=local_only))[austrian]
        if spanish.any():
            pixels[spanish]=np.asarray(archive_tile('ign-es',z,x,y,local_only=local_only))[spanish]
        if italian.any():
            pixels[italian]=np.asarray(archive_tile('igm-it',z,x,y,local_only=local_only))[italian]
        return Image.fromarray(pixels)
    if layer == 'topo' and covers(FRANCE, tile_area) and not intersects(SPAIN, tile_area):
        return archive_tile('ign', z, x, y, local_only=local_only)
    lon=(x+(np.arange(256)+.5)/256)/n*360-180
    lat=np.degrees(np.arctan(np.sinh(np.pi*(1-2*(y+(np.arange(256)+.5)/256)/n))))
    xx,yy=np.meshgrid(lon,lat)
    def mask(geometry):
        if covers(geometry, tile_area):
            return np.ones((256, 256), dtype=bool)
        if not intersects(geometry, tile_area):
            return np.zeros((256, 256), dtype=bool)
        return contains_xy(geometry, xx, yy)
    spanish=mask(SPAIN)
    in_france=mask(FRANCE)&~spanish
    swiss=(mask(SWITZERLAND)|mask(SWITZERLAND_BORDER_GAP))&~in_france
    austrian=mask(AUSTRIA)&~in_france
    italian=(mask(ITALY)|mask(ITALY_BORDER_GAP)|mask(SWISS_ITALIAN_GAP))&~in_france&~swiss&~austrian&~spanish
    in_maritime=mask(FRANCE_MARITIME)&~italian&~swiss&~austrian&~spanish
    french=in_france|in_maritime
    pixels=np.zeros((256,256,4),dtype=np.uint8)
    slope_future = None
    ign_future = None
    if layer == 'topo-slopes-full' and french.any() and not local_only:
        # These source tiles are independent. Fetch both while the bounded
        # archive pool and upstream limiter keep aggregate load controlled.
        ign_future = archive_pool.submit(archive_tile,'ign',z,x,y)
        slope_future = archive_pool.submit(archive_tile,'slopes',z,x,y)
    slope_only = layer in ('slopes','slopes-full')
    if not slope_only:
        if french.any():
            ign=np.asarray(ign_future.result() if ign_future else archive_tile('ign',z,x,y,local_only=local_only))
            pixels[french]=ign[french]
        if swiss.any():
            swiss_pixels=np.asarray(archive_tile('swisstopo',z,x,y,local_only=local_only))
            pixels[swiss]=swiss_pixels[swiss]
        if austrian.any():
            austria_pixels=np.asarray(archive_tile('basemap-at',z,x,y,local_only=local_only))
            pixels[austrian]=austria_pixels[austrian]
        if spanish.any():
            spain_pixels=np.asarray(archive_tile('ign-es',z,x,y,local_only=local_only))
            pixels[spanish]=spain_pixels[spanish]
        if italian.any():
            sor=archive_tile('sorbetto',z,x,y)
            if sor is None:
                sor=archive_tile('igm-it',z,x,y,local_only=local_only)
            pixels[italian]=np.asarray(sor)[italian]
    if not (french.any() or swiss.any() or austrian.any() or spanish.any() or italian.any()):
        raise TileError(404,'No source covers this tile')
    result=Image.fromarray(pixels)
    if layer in ('topo-slopes-full','slopes','slopes-full'):
        for source, area_mask in (('slopes', french), ('swiss-slopes', swiss)):
            if not area_mask.any():
                continue
            tile = slope_future.result() if source == 'slopes' and slope_future else archive_tile(source,z,x,y,local_only=local_only)
            slope=np.asarray(tile).copy()
            if layer == 'slopes':
                slope[:,:,3]=np.rint(slope[:,:,3].astype(float)*SLOPE_OVERLAY_OPACITY).astype(np.uint8)
            slope[~area_mask,3]=0
            if layer == 'topo-slopes-full':
                base_pixels=np.asarray(result).copy()
                strength=slope[:,:,3:4].astype(np.float32)/255
                base_rgb=base_pixels[:,:,:3].astype(np.float32)
                slope_rgb=slope[:,:,:3].astype(np.float32)
                base_pixels[:,:,:3]=np.rint(base_rgb*((1-strength)+strength*slope_rgb/255)).clip(0,255).astype(np.uint8)
                result=Image.fromarray(base_pixels)
            else:
                result=Image.alpha_composite(result,Image.fromarray(slope))
    return result


def store_cache(path,data):
    global cache_size
    with cache_lock:
        if shutil.disk_usage(DATA).free < MIN_FREE:
            return
        # FIFO eviction affects derivatives only, never the source archive.
        if cache_size + len(data) > CACHE_LIMIT:
            for entry in sorted(CACHE_ROOT.rglob('*.png'),key=lambda p:p.stat().st_mtime):
                size=entry.stat().st_size
                entry.unlink()
                cache_size-=size
                if cache_size+len(data)<=CACHE_LIMIT*.9:
                    break
        atomic_write(path,data)
        cache_size+=len(data)


def tinitaly_elevations(coordinates):
    """Read local ground heights for (lat, lon) pairs; NoData remains unknown."""
    values = [None] * len(coordinates)
    if not TINITALY_RASTERS or not coordinates:
        return values
    french = contains_xy(FRANCE, [lon for _, lon in coordinates], [lat for lat, _ in coordinates])
    italian = contains_xy(ITALY, [lon for _, lon in coordinates], [lat for lat, _ in coordinates])
    transformed = {}
    for path, bounds, crs in TINITALY_RASTERS:
        if crs not in transformed:
            x, y = transform_coordinates('EPSG:4326', crs,
                                         [lon for _, lon in coordinates],
                                         [lat for lat, _ in coordinates])
            transformed[crs] = list(zip(x, y))
        positions = transformed[crs]
        indices = [i for i, (x, y) in enumerate(positions)
                   if italian[i] and not french[i] and values[i] is None and
                   bounds.left <= x < bounds.right and bounds.bottom < y <= bounds.top]
        if not indices:
            continue
        with rasterio.open(path) as dem:
            for index, sample in zip(indices, dem.sample((positions[i] for i in indices), masked=True)):
                if not np.ma.is_masked(sample[0]):
                    value = float(sample[0])
                    if math.isfinite(value) and value != -9999 and -12000 < value < 9000:
                        values[index] = value
    return values


def sampled_path(path, samples):
    """Space profile samples by distance in a UTM zone near the path."""
    center_lat = sum(lat for lat, _ in path) / len(path)
    center_lon = sum(lon for _, lon in path) / len(path)
    zone = max(1, min(60, int((center_lon + 180) / 6) + 1))
    crs = f'EPSG:{(32600 if center_lat >= 0 else 32700) + zone}'
    x, y = transform_coordinates('EPSG:4326', crs,
                                 [lon for _, lon in path], [lat for lat, _ in path])
    distances = [0.0]
    for i in range(1, len(path)):
        distances.append(distances[-1] + math.hypot(x[i] - x[i-1], y[i] - y[i-1]))
    if distances[-1] == 0:
        raise ValueError('Empty profile path')
    sample_x, sample_y = [], []
    for i in range(samples):
        distance = distances[-1] * i / (samples - 1)
        segment = min(bisect_right(distances, distance), len(path) - 1)
        start = segment - 1
        fraction = ((distance - distances[start]) / (distances[segment] - distances[start])
                    if distances[segment] > distances[start] else 0)
        sample_x.append(x[start] + fraction * (x[segment] - x[start]))
        sample_y.append(y[start] + fraction * (y[segment] - y[start]))
    lon, lat = transform_coordinates(crs, 'EPSG:4326', sample_x, sample_y)
    return list(zip(lat, lon))


def local_profile(path, samples):
    if not TINITALY_RASTERS:
        return None
    coordinates = sampled_path(path, samples)
    heights = tinitaly_elevations(coordinates)
    if not all(value is not None for value in heights):
        return None
    return {'points': [{'lat': lat, 'lon': lon, 'elevation_m': elevation}
                       for (lat, lon), elevation in zip(coordinates, heights)],
            'source': 'TINITALY 1.1'}


def spain_profile(path, samples):
    coordinates = sampled_path(path, samples)
    if not all(contains_xy(SPAIN, [lon for _, lon in coordinates], [lat for lat, _ in coordinates])):
        return None
    if not FETCH_ENABLED:
        raise TileError(503, 'Elevation profile is not cached and upstream access is disabled')
    if shutil.disk_usage(DATA).free < MIN_FREE:
        raise TileError(507, 'Archive storage reserve reached')
    heights = spain_elevations(coordinates)
    return {'points': [{'lat': lat, 'lon': lon, 'elevation_m': height}
                       for (lat, lon), height in zip(coordinates, heights)],
            'source': SPAIN_ELEVATION_SOURCE}


def update_profile_source(result):
    sources = {point.get('_provider', 'IGN RGE ALTI') for point in result['points']
               if point['elevation_m'] is not None}
    if sources:
        result['source'] = ' + '.join(sorted(sources))
    return result


def merge_tinitaly(result):
    points = result['points']
    heights = tinitaly_elevations([(point['lat'], point['lon']) for point in points])
    for point, height in zip(points, heights):
        if height is not None:
            point['elevation_m'] = height
            point['_provider'] = 'TINITALY 1.1'
    return update_profile_source(result)


def merge_spain(result):
    points = result['points']
    spanish = contains_xy(SPAIN, [point['lon'] for point in points], [point['lat'] for point in points])
    selected = [point for point, inside in zip(points, spanish) if inside]
    if selected:
        heights = spain_elevations([(point['lat'], point['lon']) for point in selected])
        for point, height in zip(selected, heights):
            point['elevation_m'] = height
            point['_provider'] = SPAIN_ELEVATION_SOURCE
    return update_profile_source(result)


def geoadmin_height(lat, lon):
    global elevation_started
    with elevation_rate_lock:
        wait = elevation_started + ELEVATION_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        elevation_started = time.monotonic()
    eastings, northings = transform_coordinates('EPSG:4326', 'EPSG:2056', [lon], [lat])
    query = urllib.parse.urlencode({'easting': eastings[0], 'northing': northings[0], 'sr': 2056})
    try:
        with urllib.request.urlopen(f'{GEOADMIN_HEIGHT_URL}?{query}', timeout=15) as upstream:
            payload = upstream.read(65537)
            if len(payload) > 65536:
                raise ValueError('Height response too large')
        value = json.loads(payload).get('height')
        if isinstance(value, dict):
            value = value.get('COMB')
        if isinstance(value, str):
            value = float(value)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or not -12000 < value < 9000:
            return None
        return float(value)
    except urllib.error.HTTPError as error:
        raise TileError(503, f'GeoAdmin elevation upstream unavailable ({error.code})') from None
    except (urllib.error.URLError, TimeoutError):
        raise TileError(503, 'GeoAdmin elevation source temporarily unavailable') from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise TileError(502, 'Invalid GeoAdmin elevation response') from None


def geoadmin_profile(points):
    global elevation_started
    if not points or len(points) > 201:
        return False
    eastings, northings = transform_coordinates(
        'EPSG:4326', 'EPSG:2056', [point['lon'] for point in points], [point['lat'] for point in points])
    geometry = json.dumps({'type': 'LineString', 'coordinates': list(zip(eastings, northings))}, separators=(',', ':'))
    query = urllib.parse.urlencode({'geom': geometry, 'sr': 2056, 'nb_points': len(points), 'distinct_points': 'true'})
    with elevation_rate_lock:
        wait = elevation_started + ELEVATION_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        elevation_started = time.monotonic()
    try:
        # Keep dense profiles out of the URL (GeoAdmin rejects long GETs with 414).
        request = urllib.request.Request(GEOADMIN_PROFILE_URL, data=query.encode(),
                                         headers={'Content-Type': 'application/x-www-form-urlencoded'},
                                         method='POST')
        with urllib.request.urlopen(request, timeout=30) as upstream:
            payload = upstream.read(524289)
            if len(payload) > 524288:
                raise ValueError('Profile too large')
        data = json.loads(payload)
        values = data if isinstance(data, list) else data.get('profile', data.get('results', []))
        if not isinstance(values, list):
            raise ValueError('Invalid GeoAdmin profile')
        candidates = []
        for item in values:
            if not isinstance(item, dict):
                continue
            alts = item.get('alts') or {}
            height = alts.get('COMB') if isinstance(alts, dict) else None
            x, y = item.get('easting'), item.get('northing')
            if isinstance(height, (int, float)) and math.isfinite(height) and isinstance(x, (int, float)) and isinstance(y, (int, float)):
                candidates.append((x, y, float(height)))
        used = set()
        for point, east, north in zip(points, eastings, northings):
            available = [((x-east)**2 + (y-north)**2, i, height) for i, (x, y, height) in enumerate(candidates) if i not in used]
            closest = min(available) if available else None
            if closest and closest[0] <= 25:
                _, index, height = closest
                used.add(index)
                if point['elevation_m'] is None:
                    point['elevation_m'] = height
                    point['_provider'] = 'GeoAdmin COMB'
        return bool(used)
    except urllib.error.HTTPError as error:
        raise TileError(503, f'GeoAdmin profile upstream unavailable ({error.code})') from None
    except (urllib.error.URLError, TimeoutError):
        raise TileError(503, 'GeoAdmin profile source temporarily unavailable') from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise TileError(502, 'Invalid GeoAdmin profile response') from None


def spain_elevations(coordinates):
    """Fetch MDT05 ground heights for ordered (lat, lon) samples in one request."""
    global elevation_started
    geometry = 'MULTIPOINT (' + ','.join(f'({lon} {lat})' for lat, lon in coordinates) + ')'
    body = json.dumps({'inputs': {'geom': geometry, 'formato': 'wkt', 'crs': 4326,
                                 'withCoord': True, 'outputFormat': 'array'}}).encode()
    with elevation_rate_lock:
        wait = elevation_started + ELEVATION_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        elevation_started = time.monotonic()
    try:
        req = urllib.request.Request(SPAIN_ELEVATION_URL, data=body,
                                     headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
        with urllib.request.urlopen(req, timeout=30) as upstream:
            payload = upstream.read(131073)
            if len(payload) > 131072:
                raise ValueError('Spanish elevation response too large')
        rows = json.loads(payload)['values']
        if not isinstance(rows, list) or len(rows) != len(coordinates):
            raise ValueError('Invalid Spanish elevation count')
        heights = []
        for row, (lat, lon) in zip(rows, coordinates):
            if (not isinstance(row, list) or len(row) != 3
                    or not all(type(value) in (int, float) and math.isfinite(value) for value in row[:2])
                    or abs(row[0] - lon) > 1e-6 or abs(row[1] - lat) > 1e-6):
                raise ValueError('Spanish elevation coordinates do not match')
            height = row[2]
            if height is None or height in (-9999, -99999):
                heights.append(None)
            elif type(height) not in (int, float) or not math.isfinite(height) or not -500 < height < 9000:
                raise ValueError('Invalid Spanish elevation')
            else:
                heights.append(float(height))
        return heights
    except urllib.error.HTTPError as error:
        raise TileError(503, f'Spanish elevation upstream unavailable ({error.code})') from None
    except (urllib.error.URLError, TimeoutError):
        raise TileError(503, 'Spanish elevation source temporarily unavailable') from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise TileError(502, 'Invalid Spanish elevation response') from None


def ground_elevation(lat_e5, lon_e5):
    """Persist elevations with national providers and GeoAdmin fallback."""
    global elevation_started
    lat, lon = lat_e5 / 1e5, lon_e5 / 1e5
    spanish = bool(contains_xy(SPAIN, lon, lat))
    lock = elevation_locks[hash((lat_e5, lon_e5)) % len(elevation_locks)]
    with lock:
        with closing(sqlite3.connect(ELEVATION_DB, timeout=10)) as db:
            row = db.execute('SELECT elevation_m, source FROM elevations WHERE lat_e5=? AND lon_e5=?', (lat_e5, lon_e5)).fetchone()
            if row is not None and row[0] is not None and (not spanish or row[1] == SPAIN_ELEVATION_SOURCE):
                return row[0], 'HIT', row[1] or 'IGN RGE ALTI'
            if not FETCH_ENABLED:
                raise TileError(503, 'Elevation is not cached and upstream access is disabled')
            if shutil.disk_usage(DATA).free < MIN_FREE:
                raise TileError(507, 'Archive storage reserve reached')
            if spanish:
                elevation = spain_elevations([(lat, lon)])[0]
                db.execute('INSERT OR REPLACE INTO elevations VALUES (?, ?, ?, ?)',
                           (lat_e5, lon_e5, elevation, SPAIN_ELEVATION_SOURCE))
                db.commit()
                return elevation, 'MISS', SPAIN_ELEVATION_SOURCE
            with elevation_rate_lock:
                wait = elevation_started + ELEVATION_INTERVAL - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                elevation_started = time.monotonic()
            query = urllib.parse.urlencode({'lat': lat, 'lon': lon, 'resource': 'ign_rge_alti_wld'})
            try:
                with urllib.request.urlopen(f'{ELEVATION_URL}?{query}', timeout=10) as upstream:
                    payload = upstream.read(65537)
                    if len(payload) > 65536:
                        raise TileError(502, 'Invalid elevation response')
                values = json.loads(payload).get('elevations')
                if not isinstance(values, list) or len(values) != 1 or not isinstance(values[0], dict):
                    raise ValueError('Expected one elevation')
                elevation = values[0].get('z')
                if not isinstance(elevation, (int, float)) or not math.isfinite(elevation) or not -12000 < elevation < 9000:
                    elevation = None
            except urllib.error.HTTPError as error:
                raise TileError(503, f'Elevation upstream unavailable ({error.code})') from None
            except (urllib.error.URLError, TimeoutError):
                raise TileError(503, 'Elevation source temporarily unavailable') from None
            except (ValueError, KeyError, TypeError, AttributeError):
                raise TileError(502, 'Invalid elevation response') from None
            source = 'IGN RGE ALTI'
            if elevation is None:
                elevation = geoadmin_height(lat, lon)
                source = 'GeoAdmin COMB' if elevation is not None else None
            db.execute('INSERT OR REPLACE INTO elevations (lat_e5, lon_e5, elevation_m, source) VALUES (?, ?, ?, ?)', (lat_e5, lon_e5, elevation, source))
            db.commit()
            return elevation, 'MISS', source or 'IGN RGE ALTI + GeoAdmin'


def elevation_profile(a_lat, a_lon, b_lat, b_lon, samples):
    global elevation_started
    key = (round(a_lat * 1e5), round(a_lon * 1e5), round(b_lat * 1e5), round(b_lon * 1e5), samples)
    with closing(sqlite3.connect(ELEVATION_DB, timeout=10)) as db:
        row = db.execute('SELECT payload FROM elevation_profiles_v2 WHERE a_lat_e5=? AND a_lon_e5=? AND b_lat_e5=? AND b_lon_e5=? AND samples=? AND edition=?', (*key, ELEVATION_EDITION)).fetchone()
        if row:
            return json.loads(row[0]), 'HIT'
    result = local_profile([(a_lat, a_lon), (b_lat, b_lon)], samples)
    if result is None:
        result = spain_profile([(a_lat, a_lon), (b_lat, b_lon)], samples)
    if result is not None:
        with closing(sqlite3.connect(ELEVATION_DB, timeout=10)) as db:
            db.execute('INSERT OR IGNORE INTO elevation_profiles_v2 VALUES (?, ?, ?, ?, ?, ?, ?)', (*key, ELEVATION_EDITION, json.dumps(result)))
            db.commit()
        return result, 'MISS'
    if not FETCH_ENABLED:
        raise TileError(503, 'Elevation profile is not cached and upstream access is disabled')
    if shutil.disk_usage(DATA).free < MIN_FREE:
        raise TileError(507, 'Archive storage reserve reached')
    with elevation_rate_lock:
        wait = elevation_started + ELEVATION_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        elevation_started = time.monotonic()
    query = urllib.parse.urlencode({'lat': f'{key[0] / 1e5}|{key[2] / 1e5}', 'lon': f'{key[1] / 1e5}|{key[3] / 1e5}', 'resource': 'ign_rge_alti_wld', 'sampling': samples})
    try:
        with urllib.request.urlopen(f'{PROFILE_URL}?{query}', timeout=30) as upstream:
            payload = upstream.read(131073)
            if len(payload) > 131072:
                raise ValueError('Profile too large')
        values = json.loads(payload).get('elevations')
        # IGN can append the final sample twice; preserve the requested count.
        if isinstance(values, list) and len(values) == samples + 1 and values[-1] == values[-2]:
            values = values[:-1]
        if not isinstance(values, list) or len(values) != samples:
            raise ValueError('Invalid profile size')
        points = []
        for value in values:
            if not isinstance(value, dict):
                raise ValueError('Invalid profile point')
            lat, lon, altitude = value.get('lat'), value.get('lon'), value.get('z')
            if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (lat, lon)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError('Invalid profile coordinates')
            if not isinstance(altitude, (int, float)) or not math.isfinite(altitude) or not -12000 < altitude < 9000:
                altitude = None
            points.append({'lat': lat, 'lon': lon, 'elevation_m': altitude})
    except urllib.error.HTTPError as error:
        raise TileError(503, f'Elevation upstream unavailable ({error.code})') from None
    except (urllib.error.URLError, TimeoutError):
        raise TileError(503, 'Elevation source temporarily unavailable') from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise TileError(502, 'Invalid elevation profile response') from None
    result = merge_spain(merge_tinitaly({'points': points, 'source': 'IGN RGE ALTI'}))
    other_points = [point for point in points if point.get('_provider') != SPAIN_ELEVATION_SOURCE]
    if any(point['elevation_m'] is None for point in other_points):
        geoadmin_profile(other_points)
        update_profile_source(result)
    providers = [point.get('_provider', 'IGN RGE ALTI') for point in points]
    for point in points:
        point.pop('_provider', None)
    with closing(sqlite3.connect(ELEVATION_DB, timeout=10)) as db:
        db.execute('INSERT OR IGNORE INTO elevation_profiles_v2 VALUES (?, ?, ?, ?, ?, ?, ?)', (*key, ELEVATION_EDITION, json.dumps(result)))
        db.executemany('INSERT OR IGNORE INTO elevations (lat_e5, lon_e5, elevation_m, source) VALUES (?, ?, ?, ?)', ((round(p['lat'] * 1e5), round(p['lon'] * 1e5), p['elevation_m'], provider) for p, provider in zip(points, providers)))
        db.commit()
    return result, 'MISS'


def elevation_path_profile(path, samples):
    global elevation_started
    coordinates = [(round(lat * 1e5), round(lon * 1e5)) for lat, lon in path]
    key = hashlib.sha256(json.dumps([coordinates, samples], separators=(',', ':')).encode()).hexdigest()
    with closing(sqlite3.connect(ELEVATION_DB, timeout=10)) as db:
        row = db.execute('SELECT payload FROM elevation_path_profiles_v2 WHERE path_key=? AND edition=?', (key, ELEVATION_EDITION)).fetchone()
        if row:
            return json.loads(row[0]), 'HIT'
    result = local_profile(path, samples)
    if result is None:
        result = spain_profile(path, samples)
    if result is not None:
        with closing(sqlite3.connect(ELEVATION_DB, timeout=10)) as db:
            db.execute('INSERT OR IGNORE INTO elevation_path_profiles_v2 VALUES (?, ?, ?)', (key, ELEVATION_EDITION, json.dumps(result)))
            db.commit()
        return result, 'MISS'
    if not FETCH_ENABLED:
        raise TileError(503, 'Elevation profile is not cached and upstream access is disabled')
    if shutil.disk_usage(DATA).free < MIN_FREE:
        raise TileError(507, 'Archive storage reserve reached')
    with elevation_rate_lock:
        wait = elevation_started + ELEVATION_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        elevation_started = time.monotonic()
    query = urllib.parse.urlencode({
        'lat': '|'.join(str(lat / 1e5) for lat, _ in coordinates),
        'lon': '|'.join(str(lon / 1e5) for _, lon in coordinates),
        'resource': 'ign_rge_alti_wld', 'sampling': samples,
    })
    try:
        with urllib.request.urlopen(f'{PROFILE_URL}?{query}', timeout=30) as upstream:
            payload = upstream.read(131073)
            if len(payload) > 131072:
                raise ValueError('Profile too large')
        values = json.loads(payload).get('elevations')
        # IGN can append the final sample twice; preserve the requested count.
        if isinstance(values, list) and len(values) == samples + 1 and values[-1] == values[-2]:
            values = values[:-1]
        if not isinstance(values, list) or len(values) != samples:
            raise ValueError('Invalid profile size')
        points = []
        for value in values:
            if not isinstance(value, dict):
                raise ValueError('Invalid profile point')
            lat, lon, altitude = value.get('lat'), value.get('lon'), value.get('z')
            if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (lat, lon)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError('Invalid profile coordinates')
            if not isinstance(altitude, (int, float)) or not math.isfinite(altitude) or not -12000 < altitude < 9000:
                altitude = None
            points.append({'lat': lat, 'lon': lon, 'elevation_m': altitude})
    except urllib.error.HTTPError as error:
        raise TileError(503, f'Elevation upstream unavailable ({error.code})') from None
    except (urllib.error.URLError, TimeoutError):
        raise TileError(503, 'Elevation source temporarily unavailable') from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise TileError(502, 'Invalid elevation profile response') from None
    result = merge_spain(merge_tinitaly({'points': points, 'source': 'IGN RGE ALTI'}))
    other_points = [point for point in points if point.get('_provider') != SPAIN_ELEVATION_SOURCE]
    if any(point['elevation_m'] is None for point in other_points):
        geoadmin_profile(other_points)
        update_profile_source(result)
    for point in points:
        point.pop('_provider', None)
    with closing(sqlite3.connect(ELEVATION_DB, timeout=10)) as db:
        db.execute('INSERT OR IGNORE INTO elevation_path_profiles_v2 VALUES (?, ?, ?)', (key, ELEVATION_EDITION, json.dumps(result)))
        db.commit()
    return result, 'MISS'


@app.before_request
def count_interactive_tile():
    global prefetch_active_tiles
    g.request_started = time.monotonic()
    if request.endpoint == 'tile':
        with prefetch_condition:
            prefetch_active_tiles += 1


@app.after_request
def headers(response):
    global prefetch_active_tiles
    if request.endpoint == 'tile':
        with prefetch_condition:
            prefetch_active_tiles -= 1
            prefetch_condition.notify_all()
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Referrer-Policy']='no-referrer'
    observation = {'event': 'request_observation', 'service': 'tiles',
                   'route': request.endpoint or 'unmatched', 'status': response.status_code,
                   'duration_ms': round((time.monotonic() - g.request_started) * 1000, 2)}
    if request.endpoint in ('tile', 'athm_tile', 'radar_tile', 'radar_range_tile', 'snow_range_tile'):
        observation['zoom'] = request.view_args['z']
        observation['layer'] = (request.view_args['layer'] if request.endpoint == 'tile' else
                                'snow-range' if request.endpoint == 'snow_range_tile' else
                                'radar-range' if request.endpoint == 'radar_range_tile' else
                                'radar' if request.endpoint == 'radar_tile' else 'athm')
        observation['cache'] = response.headers.get('X-Tile-Cache', 'UNKNOWN')
    remote = bool(getattr(g, 'tile_remote_fetches', 0))
    response.headers['X-Tile-Source'] = 'remote' if remote else 'local'
    access_id = getattr(g, 'aqx_access_id', None)
    if access_id is not None and request.method == 'GET':
        layer = observation.get('layer', request.endpoint or 'other')
        # Traefik is the only public ingress; use its last forwarded hop,
        # never a caller-controlled first entry in an X-Forwarded-For chain.
        forwarded_ip = request.headers.get('X-Forwarded-For', request.remote_addr or '').split(',')[-1].strip()
        try:
            client_ip = str(ipaddress.ip_address(forwarded_ip))
        except ValueError:
            client_ip = None
        args = request.view_args or {}
        cell = aqx_metrics.coarse_cell(args.get('z'), args.get('x'), args.get('y'))
        aqx_metrics.usage.record(access_id, layer, response.status_code,
                                 response.calculate_content_length() or 0, cell, client_ip,
                                 *aqx_metrics.identify_client(request.headers.get('User-Agent', '')[:256],
                                                              g.aqx_application),
                                 cache=('remote' if remote else
                                        'error' if response.status_code >= 400 else
                                        'tiles_hit' if observation.get('cache') in ('HIT','REUSED') else
                                        'local_source') if 'zoom' in observation else None)
    print(json.dumps(observation, separators=(',', ':')), flush=True)
    if request.endpoint not in ('usage_metrics','health'):
        aqx_metrics.usage.observe_http(time.monotonic() - g.request_started)
    return response


@app.get('/_internal/metrics')
def usage_metrics():
    header = request.headers.get('Authorization', '')
    if not hmac.compare_digest(header.encode(), ('Bearer ' + TOKEN).encode()):
        abort(403)
    return Response(aqx_metrics.usage.render(), content_type='text/plain; version=0.0.4; charset=utf-8',
                    headers={'Cache-Control': 'no-store'})


@app.get('/healthz')
def health():
    healthy=(DATA/'.tiles-volume').is_file() and bool(SORBETTO_ARCHIVES) and bool(TINITALY_RASTERS)
    return {'status':'ok' if healthy else 'unavailable','version':CACHE_VERSION,'sorbetto_archives':len(SORBETTO_ARCHIVES),'tinitaly_rasters':len(TINITALY_RASTERS)}, 200 if healthy else 503


@app.get('/')
def index():
    return Response('''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>tiles.example.invalid</title><body style="font:18px system-ui;max-width:760px;margin:3em auto;padding:1em"><h1>Private France, Spain, Switzerland, Austria and Italy maps</h1><p>French IGN tiles load on demand throughout metropolitan France and Corsica. Spanish IGN MTN tiles load automatically within Spain, including its islands. Spanish point and profile elevations use IGN MDT05. Swiss swisstopo tiles load automatically within Switzerland; Austrian basemap.at tiles load automatically within Austria. All 16 Sorbetto 2512 regional MBTiles sectors are installed across the Western Alps. Elsewhere in Italy and wherever a Sorbetto tile is missing, the official IGM national WMTS loads automatically. TINITALY/1.1 provides local Italian terrain elevations. Import your private AQX file in AlpineQuest to connect.</p><p>Detailed maps: zooms 12–16. IGN regional overviews below zoom 12. Maps and AlpineQuest display the optional IGN slope product over the base map at 40%. The national IGN archive is not pre-seeded.</p><p>Original IGN and WMTS tiles are kept as they are requested; Sorbetto regional archives are installed in full.</p><p>France: © IGN. Spain: <a href="https://www.ign.es/">CC BY 4.0 ign.es</a> (MTN maps and MDT05 elevations). Switzerland: © swisstopo. Austria: <a href="https://basemap.at/">Data source: basemap.at</a>. Italy fallback: <a href="https://igmi.esercito.difesa.it/">IGM, CC BY 4.0</a>; national boundary: Istat, CC BY 4.0. Italy Western Alps: <a href="https://tartamillo.wordpress.com/sorbetto/">Sorbetto / tartamillo</a>, <a href="https://creativecommons.org/licenses/by-nc-sa/4.0/deed.it">CC BY-NC-SA 4.0 IT</a>. Source data: OpenStreetMap contributors, Regione Piemonte, Valle d’Aosta, Liguria, IGN France, Swisstopo, basemap.at, Statistik Austria and GeoSphere Austria. Modifications: national boundary clipping, metropolitan French coverage and slope product composition. <a href="https://www.geo.admin.ch/en/general-terms-of-use-fsdi">swisstopo terms</a>.</p><p><a href="/notices/licence">Sorbetto licence</a> · <a href="/notices/legend">Sorbetto legend</a> · <a href="https://data.geopf.fr/annexes/ressources/legendes/GEOGRAPHICALGRIDSYSTEMS.SLOPES.MOUNTAIN-legend.png">IGN slope legend</a> · <a href="https://api3.geo.admin.ch/rest/services/api/MapServer/ch.swisstopo.hangneigung-ueber_30/legend?lang=fr">swisstopo slope legend</a></p><p>Sorbetto includes its own slope colouring. Terrain slope information is not a current avalanche forecast.</p></body></html>''',mimetype='text/html')


@app.get('/notices/<name>')
def notices(name):
    files={'licence':'licence-2512.txt','legend':'legend-2512.txt'}
    if name not in files:
        abort(404)
    return send_file(DATA/'sources/sorbetto'/files[name],mimetype='text/plain')


def authorized():
    header = request.headers.get('Authorization', '')
    if hmac.compare_digest(header.encode('utf-8'), ('Bearer ' + TOKEN).encode('utf-8')):
        g.aqx_application = 'maps' if request.headers.get('X-B8N-Application') == 'maps' else 'internal'
        return True  # Dedicated server-to-server credential, never issued in AQX.
    if not header.startswith('Bearer ') or len(header) > 256:
        return False
    try:
        access = aqx_access.lookup_details(header[7:])
    except sqlite3.Error:
        return False
    if access is not None:
        g.aqx_access_id = access['id']
        g.aqx_application = access['application']
        return True
    return False


def read_radar_metadata():
    try:
        metadata = json.loads((RADAR_ROOT / 'latest.json').read_text())
        filename = metadata.get('filename', '')
        if not re.fullmatch(r'frame_[0-9]{8}T[0-9]{6}Z\.(?:h5|tif)', filename):
            return None
        if not (RADAR_ROOT / filename).is_file():
            return None
        valid_time = datetime.fromisoformat(metadata['validity_time'].replace('Z', '+00:00'))
        age = max(0, int((datetime.now(timezone.utc) - valid_time).total_seconds()))
        return {**metadata, 'age_seconds': age, 'stale': age > 900}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read_radar_history():
    try:
        history = json.loads((RADAR_ROOT / 'history.json').read_text())
    except (OSError, ValueError):
        history = []
    if not isinstance(history, list):
        return []
    frames = []
    for item in history:
        if not isinstance(item, dict):
            continue
        filename = item.get('filename', '')
        if not re.fullmatch(r'frame_[0-9]{8}T[0-9]{6}Z\.(?:h5|tif)', filename) or not (RADAR_ROOT / filename).is_file():
            continue
        try:
            valid_time = datetime.fromisoformat(item['validity_time'].replace('Z', '+00:00'))
        except (KeyError, ValueError, TypeError):
            continue
        frames.append({**item, 'validity_time': valid_time.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')})
    return sorted(frames, key=lambda frame: frame['validity_time'])


def read_radar_prefixes(source='paca'):
    root = RADAR_FRANCE_PREFIX_ROOT if source == 'france' else RADAR_PREFIX_ROOT
    try:
        version = root.stat()
    except OSError:
        return []
    # The ingestor publishes and prunes prefixes with directory entry changes.
    return radar_prefix_index(root, version.st_ino, version.st_mtime_ns, version.st_ctime_ns)


@lru_cache(maxsize=4)
def radar_prefix_index(root, _inode, _modified, _changed):
    frames = []
    for path in sorted(root.glob('prefix_*.tif')):
        match = re.fullmatch(r'prefix_([0-9]{8}T[0-9]{6}Z)\.tif', path.name)
        if not match:
            continue
        valid_time = datetime.strptime(match.group(1), '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
        frames.append({'filename': path.name, 'validity_time': valid_time.strftime('%Y-%m-%dT%H:%M:%SZ')})
    return frames


def open_radar_frame(path):
    path = Path(path)
    return rasterio.open(f'HDF5:"{path}"://dataset1/data1/data') if path.suffix == '.h5' else rasterio.open(path)


def attach_snow_estimates(lat, lon, source, period_seconds, samples, starts, ends):
    estimates = sample_snow_buckets(lat, lon, starts, ends, source, period_seconds)
    for sample, estimate in zip(samples, estimates):
        sample.update(estimate)
    return samples


precipitation_slots = threading.BoundedSemaphore(1)


@app.get('/precipitation/point')
def precipitation_point():
    if not authorized():
        abort(401)
    try:
        lat, lon = float(request.args['lat']), float(request.args['lon'])
        if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError()
        times = request.args.getlist('time')
        if len(times) > 24:
            raise ValueError()
        for stamp in times:
            value = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
            if value.tzinfo is None:
                raise ValueError()
    except (KeyError, ValueError):
        abort(400)
    if not precipitation_slots.acquire(blocking=False):
        return jsonify({'status': 'busy', 'frames': [], 'phases': {}}), 429
    try:
        return jsonify(point_precipitation(lat, lon, times))
    except AromeError as error:
        app.logger.warning('Precipitation model unavailable: %s', str(error))
        return jsonify({'status': 'unavailable', 'frames': [], 'phases': {}})
    except (ValueError, rasterio.errors.RasterioError) as error:
        app.logger.warning('Precipitation point processing failed: %s', type(error).__name__)
        return jsonify({'status': 'unavailable', 'frames': [], 'phases': {}}), 503
    finally:
        precipitation_slots.release()


@app.get('/radar/status')
def radar_status():
    if not authorized():
        return Response('Private radar service\n', 401, headers={'WWW-Authenticate': 'Bearer', 'Cache-Control': 'no-store'})
    metadata = read_radar_metadata()
    frames = read_radar_history()
    if frames:
        recent_cutoff = datetime.fromisoformat(frames[-1]['validity_time'].replace('Z', '+00:00')) - timedelta(hours=20)
        frames = [frame for frame in frames
                  if datetime.fromisoformat(frame['validity_time'].replace('Z', '+00:00')) >= recent_cutoff]
    range_prefixes = read_radar_prefixes()
    france_prefixes = read_radar_prefixes('france')
    range_frames = range_prefixes[1:]  # The first retained prefix is the subtraction baseline.
    latest_range_time = (datetime.fromisoformat(range_frames[-1]['validity_time'].replace('Z', '+00:00'))
                         if range_frames else None)
    range_frame_times = [datetime.fromisoformat(frame['validity_time'].replace('Z', '+00:00'))
                         for frame in range_frames]
    range_history_seconds = ((latest_range_time - datetime.fromisoformat(
        range_frames[0]['validity_time'].replace('Z', '+00:00'))).total_seconds()
        if len(range_frames) > 1 else 0)
    range_period_starts = {}
    range_periods = {}
    if latest_range_time:
        for seconds in RADAR_RANGE_PRESETS_SECONDS:
            target = latest_range_time - timedelta(seconds=seconds)
            index = bisect_right(range_frame_times, target) - 1
            if index >= 0:
                range_period_starts[str(seconds)] = range_frames[index]['validity_time']
    for seconds in RADAR_RANGE_PRESETS_SECONDS:
        window = build_cumulative_window(france_prefixes, range_prefixes, seconds)
        if not window:
            continue
        range_periods[str(seconds)] = window
    range_ready = len(range_frames) > 1
    response = jsonify({'available': metadata is not None, **(metadata or {}),
                        'history_hours': 20, 'frames': [frame['validity_time'] for frame in frames],
                        'range_latest_time': latest_range_time.strftime('%Y-%m-%dT%H:%M:%SZ') if latest_range_time else '',
                        'range_history_seconds': range_history_seconds,
                        'range_period_starts': range_period_starts,
                        'range_periods': range_periods,
                        'france_range_latest_time': france_prefixes[-1]['validity_time'] if france_prefixes else '',
                        'france_range_history_seconds': max(0, int((
                            datetime.fromisoformat(france_prefixes[-1]['validity_time'].replace('Z', '+00:00')) -
                            datetime.fromisoformat(france_prefixes[0]['validity_time'].replace('Z', '+00:00'))
                        ).total_seconds())) if len(france_prefixes) > 1 else 0,
                        'range_ready': range_ready, 'point_history_ready': radar_point_ready})
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Vary'] = 'Authorization'
    return response


def radar_point_history_window(lat, lon, source, start_stamp, end_stamp, period_seconds):
    prefixes = read_radar_prefixes(source)
    timestamps = [frame['validity_time'] for frame in prefixes]
    try:
        start_index, end_index = timestamps.index(start_stamp), timestamps.index(end_stamp)
    except ValueError:
        abort(404)
    if start_index > end_index:
        abort(400)

    root = RADAR_FRANCE_PREFIX_ROOT if source == 'france' else RADAR_PREFIX_ROOT
    period_end = datetime.fromisoformat(end_stamp.replace('Z', '+00:00'))
    bounds = histogram_bounds(period_end, period_seconds)
    period_start, period_end = bounds[0], bounds[-1]
    buckets = list(zip(bounds[:-1], bounds[1:]))
    bin_count = len(buckets)
    inside_source = contains_xy(PACA if source == 'paca' else FRANCE,lon,lat)
    totals = [0.0] * bin_count
    counts = [0] * bin_count
    cache_prefix = f'{source}:'

    point_values = {}

    def point_value(filename):
        if filename in point_values:
            return point_values[filename]
        cache_key = cache_prefix + filename
        dataset = radar_point_datasets.pop(cache_key, None)
        if dataset is None:
            dataset = open_radar_frame(root / filename)
        radar_point_datasets[cache_key] = dataset
        if len(radar_point_datasets) > RADAR_POINT_DATASET_LIMIT:
            _, oldest = radar_point_datasets.popitem(last=False)
            oldest.close()
        x, y = transform_coordinates('EPSG:4326', dataset.crs, [lon], [lat])
        value = next(dataset.sample([(x[0], y[0])]))[0]
        maximum = 2**32-1  # Both cumulative archives use uint32, not raw radar uint16.
        point_values[filename] = float(value) if 0 < value < maximum else 0.0
        return point_values[filename]

    with radar_point_lock:
        retained = {cache_prefix + frame['filename'] for frame in prefixes}
        for filename in list(radar_point_datasets):
            if filename.startswith(cache_prefix) and filename not in retained:
                radar_point_datasets.pop(filename).close()

        prefix_times = [datetime.fromisoformat(frame['validity_time'].replace('Z', '+00:00'))
                        for frame in prefixes]
        if period_seconds > 7 * 86400:
            start_index = max(0, bisect_right(prefix_times, period_start) - 1)

        def value_at(stamp):
            index = max(start_index,min(end_index,bisect_right(prefix_times,stamp)-1))
            value = point_value(prefixes[index]['filename'])
            if index < end_index and stamp > prefix_times[index]:
                fraction = (stamp-prefix_times[index]).total_seconds() / (prefix_times[index+1]-prefix_times[index]).total_seconds()
                value += (point_value(prefixes[index+1]['filename'])-value)*fraction
            return value
        available_start = max(period_start,prefix_times[start_index])
        interpolated = [False]*bin_count
        known_times = set(prefix_times)
        for bucket, (bucket_start, bucket_end) in enumerate(buckets):
            covered_start = max(available_start,bucket_start)
            covered_end = min(bucket_end,period_end)
            if covered_end<=covered_start or not inside_source:
                continue
            totals[bucket] = max(0,value_at(covered_end)-value_at(covered_start))/100
            counts[bucket] = 1
            interpolated[bucket] = covered_start not in known_times or covered_end not in known_times

    earliest_time = datetime.fromisoformat(prefixes[start_index]['validity_time'].replace('Z', '+00:00'))
    history_hours_available = max(0.0, min((period_end - period_start).total_seconds() / 3600,
                                           (period_end - earliest_time).total_seconds() / 3600))
    if not inside_source:history_hours_available=0
    samples = []
    for index, (bucket_start, bucket_end) in enumerate(buckets):
        bin_seconds = (bucket_end - bucket_start).total_seconds()
        covered_start = max(bucket_start,earliest_time,period_start)
        covered_end = min(bucket_end,period_end)
        available_seconds = max(0,(covered_end-covered_start).total_seconds()) if inside_source else 0
        partial_day = (period_seconds > 7 * 86400 and index == bin_count - 1
                       and bin_count > period_seconds // 86400)
        samples.append({'time':bucket_end.strftime('%Y-%m-%dT%H:%M:%SZ'),
                        'mm':round(totals[index],2), 'period_minutes':int(bin_seconds//60),
                        'interpolated':interpolated[index],
                        'observations':counts[index], 'available':available_seconds > 0,
                        'available_minutes':available_seconds/60,
                        'partial_history':0 < available_seconds < bin_seconds,
                        'partial_day':partial_day,
                        'coverage_start':covered_start.strftime('%Y-%m-%dT%H:%M:%SZ') if available_seconds else None,
                        'coverage_end':covered_end.strftime('%Y-%m-%dT%H:%M:%SZ') if available_seconds else None})
    attach_snow_estimates(lat, lon, source, period_seconds, samples,
                          bounds[:-1], bounds[1:])
    response = jsonify({'lat': lat, 'lon': lon, 'frames': samples,
                        'period_hours': round(period_seconds / 3600, 2),
                        'period_start': period_start.strftime('%Y-%m-%dT%H:%M:%SZ'),
                        'period_end': period_end.strftime('%Y-%m-%dT%H:%M:%SZ'),
                        'history_hours_available': round(history_hours_available, 2),
                        'source': source})
    response.headers['Cache-Control'] = 'private, max-age=60'
    response.headers['Vary'] = 'Authorization'
    return response


@app.get('/radar/point-history')
def radar_point_history():
    if not authorized():
        return Response('Private radar service\n', 401, headers={'WWW-Authenticate': 'Bearer', 'Cache-Control': 'no-store'})
    try:
        lat_values, lon_values = request.args.getlist('lat'), request.args.getlist('lon')
        if len(lat_values) != 1 or len(lon_values) != 1:
            abort(400)
        lat, lon = float(lat_values[0]), float(lon_values[0])
    except ValueError:
        abort(400)
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        abort(400)
    starts, ends = request.args.getlist('from'), request.args.getlist('to')
    sources, periods = request.args.getlist('source'), request.args.getlist('period_seconds')
    paca_starts, paca_ends = request.args.getlist('paca_from'), request.args.getlist('paca_to')
    if starts or ends or sources or periods or paca_starts or paca_ends:
        timestamp_pattern = r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z'
        if (len(starts) != 1 or len(ends) != 1 or len(sources) != 1 or len(periods) != 1 or
                sources[0] not in ('paca', 'france', 'auto') or
                not re.fullmatch(timestamp_pattern, starts[0]) or
                not re.fullmatch(timestamp_pattern, ends[0]) or starts[0] > ends[0]):
            abort(400)
        if (len(paca_starts) != len(paca_ends) or len(paca_starts) > 1 or
                (paca_starts and (sources[0] != 'auto' or
                                  not re.fullmatch(timestamp_pattern, paca_starts[0]) or
                                  not re.fullmatch(timestamp_pattern, paca_ends[0]) or
                                  paca_starts[0] > paca_ends[0]))):
            abort(400)
        try:
            period_seconds = int(periods[0])
        except ValueError:
            abort(400)
        if period_seconds not in RADAR_RANGE_PRESETS_SECONDS:
            abort(400)
        if sources[0] == 'auto':
            has_paca_window = bool(paca_starts)
            source = resolve_point_source('auto', contains_xy(PACA, lon, lat), has_paca_window)
            if source == 'paca':
                return radar_point_history_window(lat, lon, source, paca_starts[0], paca_ends[0], period_seconds)
            source = 'france'
        else:
            source = sources[0]
        return radar_point_history_window(lat, lon, source, starts[0], ends[0], period_seconds)
    if not contains_xy(PACA, lon, lat):
        return radar_point_history_france(lat, lon)
    frames = read_radar_history()
    range_prefixes = read_radar_prefixes()
    if not frames or len(range_prefixes) < 2:
        return jsonify({'lat': lat, 'lon': lon, 'frames': []})

    latest_time = datetime.fromisoformat(frames[-1]['validity_time'].replace('Z', '+00:00'))
    history_start = latest_time - timedelta(hours=24)
    prefix_times = [datetime.fromisoformat(frame['validity_time'].replace('Z', '+00:00'))
                    for frame in range_prefixes]
    earliest_time = min(first for first in (
        datetime.fromisoformat(frames[0]['validity_time'].replace('Z', '+00:00')), prefix_times[0]))
    history_hours_available = max(0.0, min(24.0, (latest_time - earliest_time).total_seconds() / 3600))
    bucket_times = [history_start + timedelta(hours=index) for index in range(24)]
    totals = [0.0] * 24
    counts = [0] * 24
    first_recent_time = datetime.fromisoformat(frames[0]['validity_time'].replace('Z', '+00:00'))

    def point_value(filename, root=RADAR_ROOT):
        dataset = radar_point_datasets.pop(filename, None)
        if dataset is None:
            dataset = open_radar_frame(root / filename)
        radar_point_datasets[filename] = dataset
        x, y = transform_coordinates('EPSG:4326', dataset.crs, [lon], [lat])
        value = next(dataset.sample([(x[0], y[0])]))[0]
        return float(value) if 0 < value < 65534 else 0.0

    with radar_point_lock:
        retained = {frame['filename'] for frame in frames}
        retained.update(frame['filename'] for frame in range_prefixes)
        for filename in list(radar_point_datasets):
            if filename not in retained:
                radar_point_datasets.pop(filename).close()

        for frame in frames:
            sample_time = datetime.fromisoformat(frame['validity_time'].replace('Z', '+00:00'))
            bucket = int((sample_time - history_start).total_seconds() // 3600)
            if 0 <= bucket < 24:
                totals[bucket] += point_value(frame['filename']) / 100
                counts[bucket] += 1

        for index in range(1, len(range_prefixes)):
            end_time = prefix_times[index]
            if end_time <= history_start or end_time >= first_recent_time:
                continue
            bucket = int((end_time - history_start).total_seconds() // 3600)
            if not 0 <= bucket < 24:
                continue
            end_value = point_value(range_prefixes[index]['filename'], RADAR_PREFIX_ROOT)
            start_value = point_value(range_prefixes[index - 1]['filename'], RADAR_PREFIX_ROOT)
            totals[bucket] += max(0.0, end_value - start_value) / 100
            counts[bucket] += 1

        while len(radar_point_datasets) > RADAR_POINT_DATASET_LIMIT:
            _, dataset = radar_point_datasets.popitem(last=False)
            dataset.close()

    samples = [{'time': bucket_times[index].strftime('%Y-%m-%dT%H:%M:%SZ'),
                'mm': round(totals[index], 2), 'period_minutes': 60,
                'observations': counts[index],
                'available': bucket_times[index] >= earliest_time and
                             bucket_times[index] + timedelta(hours=1) <= latest_time}
               for index in range(24)]
    attach_snow_estimates(lat, lon, 'paca', 86400, samples, bucket_times,
                          [time + timedelta(hours=1) for time in bucket_times])
    response = jsonify({'lat': lat, 'lon': lon, 'frames': samples, 'period_hours': 24,
                        'history_hours_available': round(history_hours_available, 2)})
    response.headers['Cache-Control'] = 'private, max-age=60'
    response.headers['Vary'] = 'Authorization'
    return response


def radar_point_history_france(lat, lon):
    if not contains_xy(FRANCE, lon, lat):
        return jsonify({'lat': lat, 'lon': lon, 'frames': [], 'period_hours': 24,
                        'history_hours_available': 0, 'source': 'france'})
    prefixes = read_radar_prefixes('france')
    if len(prefixes) < 2:
        return jsonify({'lat': lat, 'lon': lon, 'frames': [], 'period_hours': 24,
                        'history_hours_available': 0, 'source': 'france'})
    times = [datetime.fromisoformat(frame['validity_time'].replace('Z', '+00:00'))
             for frame in prefixes]
    latest_time = times[-1]
    history_start = latest_time - timedelta(hours=24)
    available_hours = max(0.0, min(24.0, (latest_time - times[0]).total_seconds() / 3600))
    bucket_times = [history_start + timedelta(hours=index) for index in range(24)]
    totals = [0.0] * 24
    counts = [0] * 24

    def point_value(filename):
        cache_key = f'france:{filename}'
        dataset = radar_point_datasets.pop(cache_key, None)
        if dataset is None:
            dataset = open_radar_frame(RADAR_FRANCE_PREFIX_ROOT / filename)
        radar_point_datasets[cache_key] = dataset
        x, y = transform_coordinates('EPSG:4326', dataset.crs, [lon], [lat])
        value = next(dataset.sample([(x[0], y[0])]))[0]
        return float(value) if 0 < value < 2**32 - 1 else 0.0

    with radar_point_lock:
        retained = {f"france:{frame['filename']}" for frame in prefixes}
        for filename in list(radar_point_datasets):
            if filename.startswith('france:') and filename not in retained:
                radar_point_datasets.pop(filename).close()
        for index in range(1, len(prefixes)):
            sample_time = times[index]
            bucket = int((sample_time - history_start).total_seconds() // 3600)
            if 0 <= bucket < 24:
                totals[bucket] += max(0.0, point_value(prefixes[index]['filename']) -
                                      point_value(prefixes[index - 1]['filename'])) / 100
                counts[bucket] += 1
        while len(radar_point_datasets) > RADAR_POINT_DATASET_LIMIT:
            _, dataset = radar_point_datasets.popitem(last=False)
            dataset.close()

    samples = [{'time': bucket_times[index].strftime('%Y-%m-%dT%H:%M:%SZ'),
                'mm': round(totals[index], 2), 'period_minutes': 60,
                'observations': counts[index],
                'available': bucket_times[index] >= times[0] and
                             bucket_times[index] + timedelta(hours=1) <= latest_time}
               for index in range(24)]
    attach_snow_estimates(lat, lon, 'france', 86400, samples, bucket_times,
                          [time + timedelta(hours=1) for time in bucket_times])
    response = jsonify({'lat': lat, 'lon': lon, 'frames': samples, 'period_hours': 24,
                        'history_hours_available': round(available_hours, 2), 'source': 'france'})
    response.headers['Cache-Control'] = 'private, max-age=60'
    response.headers['Vary'] = 'Authorization'
    return response


def warm_radar_point_datasets():
    global radar_point_ready
    frames = read_radar_history()
    with radar_point_lock:
        for frame in frames:
            filename = frame['filename']
            if filename not in radar_point_datasets:
                path = RADAR_ROOT / filename
                try:
                    radar_point_datasets[filename] = open_radar_frame(path)
                except (OSError, rasterio.errors.RasterioError):
                    app.logger.warning('Unable to warm a Météo-France radar frame')
                    continue
        while len(radar_point_datasets) > RADAR_POINT_DATASET_LIMIT:
            _, dataset = radar_point_datasets.popitem(last=False)
            dataset.close()
        radar_point_ready = True


threading.Thread(target=warm_radar_point_datasets, name='radar-point-warmup', daemon=True).start()


RADAR_INSTANT_STOPS = (
    (0.01, (183, 233, 255)), (0.1, (104, 190, 255)), (0.25, (24, 125, 242)),
    (0.5, (0, 191, 177)), (1, (37, 194, 73)), (2, (238, 222, 31)),
    (5, (255, 148, 26)), (10, (238, 54, 39)), (20, (191, 31, 145)),
)


def colorize_instant_radar(values, valid):
    rgba = np.zeros((256, 256, 4), dtype=np.uint8)
    if not valid.any():
        return rgba
    amount = np.log10(np.maximum(values[valid].astype(np.float32) / 100, RADAR_INSTANT_STOPS[0][0]))
    amounts = np.log10(np.asarray([stop[0] for stop in RADAR_INSTANT_STOPS], dtype=np.float32))
    for channel in range(3):
        colors = np.asarray([stop[1][channel] for stop in RADAR_INSTANT_STOPS], dtype=np.float32)
        rgba[valid, channel] = np.interp(amount, amounts, colors).astype(np.uint8)
    rgba[valid, 3] = 205
    return rgba


RADAR_RANGE_COLORSETS = (
    (10800, ((0.05, (183, 233, 255)), (0.1, (104, 190, 255)), (0.5, (24, 125, 242)),
             (1, (0, 191, 177)), (2, (37, 194, 73)), (5, (238, 222, 31)),
             (10, (255, 148, 26)), (20, (238, 54, 39)), (40, (191, 31, 145)))),
    (86400, ((0.1, (183, 233, 255)), (1, (104, 190, 255)), (5, (24, 125, 242)),
             (10, (0, 191, 177)), (20, (37, 194, 73)), (50, (238, 222, 31)),
             (100, (255, 148, 26)), (200, (238, 54, 39)), (400, (191, 31, 145)))),
    (604800, ((0.1, (183, 233, 255)), (1, (104, 190, 255)), (5, (24, 125, 242)),
              (10, (0, 191, 177)), (20, (37, 194, 73)), (50, (238, 222, 31)),
              (100, (255, 148, 26)), (200, (238, 54, 39)), (400, (191, 31, 145)))),
    (2592000, ((0.1, (183, 233, 255)), (5, (104, 190, 255)), (20, (24, 125, 242)),
               (50, (0, 191, 177)), (100, (37, 194, 73)), (200, (238, 222, 31)),
               (400, (255, 148, 26)), (800, (238, 54, 39)), (1600, (191, 31, 145)))),
    (float('inf'), ((1, (183, 233, 255)), (10, (104, 190, 255)), (50, (24, 125, 242)),
                    (100, (0, 191, 177)), (250, (37, 194, 73)), (500, (238, 222, 31)),
                    (1000, (255, 148, 26)), (2000, (238, 54, 39)), (4000, (191, 31, 145)))),
)


def radar_range_stops(duration_seconds):
    return next(stops for maximum, stops in RADAR_RANGE_COLORSETS if duration_seconds <= maximum)


def tile_transform(z, x, y):
    world = 20037508.342789244
    size = 2 * world / (2 ** z)
    left = -world + x * size
    top = world - y * size
    return from_bounds(left, top - size, left + size, top, 256, 256)


def save_radar_tile(cache_path, rgba):
    buffer = io.BytesIO()
    Image.fromarray(rgba).save(buffer, format='PNG', optimize=True)
    data = buffer.getvalue()
    atomic_write(cache_path, data)
    return data


def render_radar_png(frame, z, x, y):
    source_path = RADAR_ROOT / frame['filename']
    cache_path = RADAR_ROOT / 'tiles' / 'instant-paca-v1' / Path(frame['filename']).stem / str(z) / str(x) / f'{y}.png'
    try:
        return cache_path.read_bytes(), 'HIT'
    except FileNotFoundError:
        pass
    with radar_locks_guard:
        lock = radar_locks.setdefault(str(cache_path), threading.Lock())
    with lock:
        try:
            return cache_path.read_bytes(), 'HIT'
        except FileNotFoundError:
            pass
        transform = tile_transform(z, x, y)
        with measured_slot(radar_render_slots, 'radar_render'):
            with open_radar_frame(source_path) as source:
                with WarpedVRT(source, crs='EPSG:3857', transform=transform, width=256, height=256,
                               src_nodata=source.nodata or 65535, nodata=65535,
                               resampling=Resampling.nearest) as warped:
                    values = warped.read(1)
        valid = (values > 0) & (values < 65534)
        return save_radar_tile(cache_path, colorize_instant_radar(values, valid)), 'MISS'


@lru_cache(maxsize=1)
def radar_range_renderer():
    library = Path(os.getenv('RADAR_RENDER_LIBRARY', Path(__file__).with_name('libradar_render.so')))
    render = ctypes.CDLL(str(library)).render_radar_range
    render.argtypes = (
        ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_double,
        ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_float), ctypes.c_size_t,
        ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint8),
    )
    render.restype = ctypes.c_int
    return render


def render_radar_range_pixels(paths, fraction, bounds, stops, mask):
    color_stops = (ctypes.c_float * (4 * len(stops)))(
        *(component for amount, rgb in stops for component in (amount, *rgb))
    )
    rgba = np.zeros((256, 256, 4), dtype=np.uint8)
    next_prefix = os.fsencode(paths[2]) if len(paths) == 3 else None
    with rasterio.Env():
        status = radar_range_renderer()(
            os.fsencode(paths[0]), os.fsencode(paths[1]), next_prefix, fraction,
            (ctypes.c_double * 4)(*bounds), color_stops, len(stops), mask,
            rgba.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        )
    if status == 1:
        raise FileNotFoundError('Radar prefix expired during rendering')
    if status:
        raise OSError('Rust radar renderer could not read or reproject a prefix')
    return rgba


def render_radar_range_png(frames, start_index, end_index, z, x, y, period_seconds=None, exclude_paca=False):
    start, end = frames[start_index], frames[end_index]
    start_stamp = start['filename'][7:-4]
    end_stamp = end['filename'][7:-4]
    duration_seconds = (datetime.fromisoformat(end['validity_time'].replace('Z', '+00:00')) -
                        datetime.fromisoformat(start['validity_time'].replace('Z', '+00:00'))).total_seconds()
    stops = radar_range_stops(period_seconds or duration_seconds)
    scale_id = f'{len(stops)}-{int(stops[-1][0])}-baseline2-{int(period_seconds or duration_seconds)}' + ('-outside-paca' if exclude_paca else '')
    cache_key = f'{start_stamp}_{end_stamp}'
    source_name = frames[0].get('source', 'paca')
    cache_root = 'ranges-france-v1' if source_name == 'france' else 'ranges-paca-v2'
    prefix_root = RADAR_FRANCE_PREFIX_ROOT if source_name == 'france' else RADAR_PREFIX_ROOT
    cache_path = RADAR_ROOT / 'tiles' / cache_root / cache_key / scale_id / str(z) / str(x) / f'{y}.png'
    try:
        return cache_path.read_bytes(), 'HIT'
    except FileNotFoundError:
        pass
    with radar_locks_guard:
        lock = radar_locks.setdefault(str(cache_path), threading.Lock())
    with lock:
        try:
            return cache_path.read_bytes(), 'HIT'
        except FileNotFoundError:
            pass
        end_prefix = prefix_root / end['filename']
        if not end_prefix.is_file():
            raise FileNotFoundError('Radar cumulative prefixes are still being prepared')
        start_prefix = prefix_root / start['filename']
        if not start_prefix.is_file():
            raise FileNotFoundError('Radar subtraction baseline is not available')
        start_time = datetime.fromisoformat(start['validity_time'].replace('Z','+00:00'))
        end_time = datetime.fromisoformat(end['validity_time'].replace('Z','+00:00'))
        target_start = max(start_time,end_time-timedelta(seconds=period_seconds or duration_seconds))
        frame_times = [datetime.fromisoformat(frame['validity_time'].replace('Z','+00:00')) for frame in frames]
        baseline_index = max(start_index,bisect_right(frame_times,target_start)-1)
        start_prefix = prefix_root / frames[baseline_index]['filename']
        start_time = frame_times[baseline_index]
        fraction = 0
        paths = [start_prefix,end_prefix]
        if target_start>start_time and baseline_index<end_index:
            next_frame = frames[baseline_index+1]
            next_time = datetime.fromisoformat(next_frame['validity_time'].replace('Z','+00:00'))
            fraction = (target_start-start_time).total_seconds()/(next_time-start_time).total_seconds()
            paths.append(prefix_root / next_frame['filename'])
        transform = tile_transform(z, x, y)
        mask = None
        if exclude_paca or source_name == 'paca':
            regional = regional_mask(transform, PACA_GEOMETRY_JSON)
            mask = (~regional if exclude_paca else regional).tobytes()
        west, south, east, north = rasterio.transform.array_bounds(256, 256, transform)
        with measured_slot(radar_render_slots, 'radar_render'):
            rgba = radar_range_pool.submit(
                render_radar_range_pixels, paths, fraction, (west, south, east, north), stops, mask
            ).result()
        data = save_radar_tile(cache_path, rgba)
        return data, 'MISS'


@app.get('/radar/<int:z>/<int:x>/<int:y>.png')
def radar_tile(z, x, y):
    if not authorized():
        return Response('Private radar service\n', 401, headers={'WWW-Authenticate': 'Bearer', 'Cache-Control': 'no-store'})
    if z < 3 or z > 16 or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        abort(404)
    requested_time = request.args.get('at')
    if requested_time:
        frame = next((item for item in read_radar_history() if item['validity_time'] == requested_time), None)
        if frame is None:
            abort(404)
        frame = {**frame, 'stale': False}
    else:
        frame = read_radar_metadata()
    if frame is None:
        return Response('Radar data unavailable\n', 503, headers={'Cache-Control': 'no-store', 'Retry-After': '60'})
    try:
        data, cache_status = render_radar_png(frame, z, x, y)
        response = Response(data, mimetype='image/png')
        response.headers['Cache-Control'] = 'private, max-age=300'
        response.headers['Vary'] = 'Authorization'
        response.headers['X-Radar-Valid-Time'] = frame['validity_time']
        response.headers['X-Tile-Cache'] = cache_status
        response.set_etag(hashlib.sha256(data).hexdigest())
        return response.make_conditional(request)
    except (OSError, rasterio.errors.RasterioError):
        app.logger.error('Radar tile rendering failed')
        return Response('Radar tile unavailable\n', 503, headers={'Cache-Control': 'no-store', 'Retry-After': '60'})


@app.get('/radar-range/<int:z>/<int:x>/<int:y>.png')
def radar_range_tile(z, x, y):
    if not authorized():
        return Response('Private radar service\n', 401, headers={'WWW-Authenticate': 'Bearer', 'Cache-Control': 'no-store'})
    if z < 3 or z > 16 or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        abort(404)
    starts, ends = request.args.getlist('from'), request.args.getlist('to')
    timestamp_pattern = r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z'
    if len(starts) != 1 or len(ends) != 1 or not re.fullmatch(timestamp_pattern, starts[0]) or not re.fullmatch(timestamp_pattern, ends[0]):
        abort(400)
    source = request.args.get('source', 'paca')
    if source not in ('paca', 'france'):
        abort(400)
    frames = [{**frame, 'source': source} for frame in read_radar_prefixes(source)]
    timestamps = [frame['validity_time'] for frame in frames]
    try:
        start_index, end_index = timestamps.index(starts[0]), timestamps.index(ends[0])
    except ValueError:
        abort(404)
    if start_index > end_index:
        abort(400)
    try:
        periods = request.args.getlist('period_seconds')
        exclusions = request.args.getlist('exclude_paca')
        if len(periods) > 1 or len(exclusions) > 1 or (exclusions and exclusions[0] not in ('0','1')):
            abort(400)
        period_seconds = int(periods[0]) if periods else None
        if period_seconds is not None and period_seconds not in RADAR_RANGE_PRESETS_SECONDS:
            abort(400)
        exclude_paca = bool(exclusions and exclusions[0] == '1')
        if exclude_paca and source != 'france':
            abort(400)
    except ValueError:
        abort(400)
    try:
        data, cache_status = render_radar_range_png(frames, start_index, end_index, z, x, y,period_seconds,exclude_paca)
        response = Response(data, mimetype='image/png')
        response.headers['Cache-Control'] = 'private, max-age=300'
        response.headers['Vary'] = 'Authorization'
        response.headers['X-Radar-Period'] = f'{starts[0]}/{ends[0]}'
        response.headers['X-Radar-Frames'] = str(end_index - start_index + 1)
        response.headers['X-Tile-Cache'] = cache_status
        response.set_etag(hashlib.sha256(data).hexdigest())
        return response.make_conditional(request)
    except FileNotFoundError:
        return Response('Radar cumulative data is still preparing\n', 503,
                        headers={'Cache-Control': 'no-store', 'Retry-After': '60'})
    except (OSError, rasterio.errors.RasterioError):
        app.logger.error('Radar cumulative tile rendering failed')
        return Response('Radar cumulative tile unavailable\n', 503,
                        headers={'Cache-Control': 'no-store', 'Retry-After': '60'})


snow_depth = SnowDepth([rgb for _, rgb in RADAR_INSTANT_STOPS])
SNOW_DEPTH_SLOTS = threading.BoundedSemaphore(4)


@app.get('/snow-depth/<int:z>/<int:x>/<int:y>.png')
def snow_depth_tile(z, x, y):
    if not authorized():
        abort(401)
    if not (7 <= z <= 10 and 0 <= x < 2**z and 0 <= y < 2**z):
        abort(404)
    if not SNOW_DEPTH_SLOTS.acquire(blocking=False):
        return Response('Snow depth busy', status=503, headers={'Retry-After': '2', 'Cache-Control': 'no-store'})
    try:
        day, data = snow_depth.tile(z, x, y)
    except (OSError, ValueError):
        return Response('Snow depth unavailable', status=503, headers={'Cache-Control': 'no-store'})
    finally:
        SNOW_DEPTH_SLOTS.release()
    return Response(data, mimetype='image/png', headers={
        'Cache-Control': 'private, max-age=900', 'X-Snow-Depth-Date': day,
    })


@app.get('/snow-range/<int:z>/<int:x>/<int:y>.png')
def snow_range_tile(z, x, y):
    if not authorized():
        abort(401)
    if z < 3 or z > 16 or not (0 <= x < 2**z and 0 <= y < 2**z):
        abort(404)
    try:
        if any(len(request.args.getlist(key)) != 1 for key in ('from','to','source')):
            raise ValueError()
        source = request.args['source']
        if source not in ('france','paca'):
            raise ValueError()
        stamps = [request.args[key] for key in ('from','to')]
        if any(not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', stamp) for stamp in stamps):
            raise ValueError()
        start, end = [datetime.fromisoformat(stamp.replace('Z','+00:00')) for stamp in stamps]
        if not 0 < (end-start).total_seconds() <= 366*86400:
            raise ValueError()
        regional_start = regional_end = None
        if 'paca_from' in request.args or 'paca_to' in request.args:
            if source != 'france' or any(len(request.args.getlist(key)) != 1 for key in ('paca_from','paca_to')):
                raise ValueError()
            stamps = [request.args[key] for key in ('paca_from','paca_to')]
            if any(not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', stamp) for stamp in stamps):
                raise ValueError()
            regional_start,regional_end = [datetime.fromisoformat(stamp.replace('Z','+00:00')) for stamp in stamps]
            if not 0 < (regional_end-regional_start).total_seconds() <= 366*86400:
                raise ValueError()
    except (ValueError, KeyError):
        abort(400)
    coverage = {'main':snow_coverage(source,(end-start).total_seconds())}
    if regional_start:coverage['paca']=snow_coverage('paca',(regional_end-regional_start).total_seconds())
    revision = json.dumps(coverage,sort_keys=True)
    try:
        factor = 2**max(0,z-12)
        data = snow_png(start,end,source,tile_transform(min(z,12),x//factor,y//factor),
                        revision,factor,x%factor,y%factor,
                        regional_start,regional_end,PACA_GEOMETRY_JSON if regional_start else "")
        response = Response(data,mimetype='image/png')
        response.headers['Cache-Control'] = 'private, max-age=300'
        response.headers['Vary'] = 'Authorization'
        response.set_etag(hashlib.sha256(data).hexdigest())
        return response.make_conditional(request)
    except (OSError, rasterio.errors.RasterioError):
        app.logger.error('Snow tile rendering failed')
        return Response('Snow tile unavailable',503,headers={'Cache-Control':'no-store'})


@app.get('/elevation')
def elevation():
    if not authorized():
        return Response('Private elevation service\n',401,headers={'WWW-Authenticate':'Bearer','Cache-Control':'no-store'})
    try:
        lat = float(request.args['lat'])
        lon = float(request.args['lon'])
    except (KeyError, ValueError):
        abort(400)
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        abort(400)
    try:
        local = tinitaly_elevations([(lat, lon)])[0]
        if local is None:
            value, status, source = ground_elevation(round(lat * 1e5), round(lon * 1e5))
        else:
            value, status, source = local, 'LOCAL', 'TINITALY 1.1'
        response = jsonify({'elevation_m': value, 'source': source})
        response.headers['Cache-Control'] = 'private, max-age=86400'
        response.headers['Vary'] = 'Authorization'
        response.headers['X-Elevation-Cache'] = status
        return response
    except TileError as error:
        return Response(error.message+'\n',error.status,headers={'Cache-Control':'no-store','Retry-After':'60'})
    except (OSError, sqlite3.Error):
        app.logger.error('Elevation storage operation failed')
        return Response('Elevation storage unavailable\n',503,headers={'Cache-Control':'no-store'})


@app.get('/elevation-profile')
def profile():
    if not authorized():
        return Response('Private elevation service\n', 401, headers={'WWW-Authenticate':'Bearer','Cache-Control':'no-store'})
    try:
        a_lat, a_lon, b_lat, b_lon = (float(request.args[name]) for name in ('a_lat', 'a_lon', 'b_lat', 'b_lon'))
        samples = int(request.args.get('samples', '121'))
    except (KeyError, ValueError):
        abort(400)
    if not (all(math.isfinite(v) for v in (a_lat, a_lon, b_lat, b_lon)) and -90 <= a_lat <= 90 and -90 <= b_lat <= 90 and -180 <= a_lon <= 180 and -180 <= b_lon <= 180 and 2 <= samples <= 201):
        abort(400)
    try:
        result, status = elevation_profile(a_lat, a_lon, b_lat, b_lon, samples)
        response = jsonify(result)
        response.headers['Cache-Control'] = 'private, max-age=86400'
        response.headers['Vary'] = 'Authorization'
        response.headers['X-Elevation-Cache'] = status
        return response
    except TileError as error:
        return Response(error.message+'\n',error.status,headers={'Cache-Control':'no-store','Retry-After':'60'})
    except (OSError, sqlite3.Error):
        app.logger.error('Elevation profile storage operation failed')
        return Response('Elevation storage unavailable\n',503,headers={'Cache-Control':'no-store'})


@app.post('/elevation-path-profile')
def path_profile():
    if not authorized():
        return Response('Private elevation service\n', 401, headers={'WWW-Authenticate':'Bearer','Cache-Control':'no-store'})
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get('points'), list):
        abort(400)
    path = data['points']
    samples = data.get('samples', 201)
    if not (2 <= len(path) <= 200 and type(samples) is int and 2 <= samples <= 201 and
            all(isinstance(point, list) and len(point) == 2 and
                all(type(value) in (int, float) and math.isfinite(value) for value in point) and
                -90 <= point[0] <= 90 and -180 <= point[1] <= 180 for point in path) and
            len({(round(point[0] * 1e5), round(point[1] * 1e5)) for point in path}) >= 2):
        abort(400)
    try:
        result, status = elevation_path_profile(path, samples)
        response = jsonify(result)
        response.headers['Cache-Control'] = 'private, max-age=86400'
        response.headers['Vary'] = 'Authorization'
        response.headers['X-Elevation-Cache'] = status
        return response
    except TileError as error:
        return Response(error.message+'\n',error.status,headers={'Cache-Control':'no-store','Retry-After':'60'})
    except (OSError, sqlite3.Error):
        app.logger.error('Elevation path profile storage operation failed')
        return Response('Elevation storage unavailable\n',503,headers={'Cache-Control':'no-store'})


def render_local_png(layer, z, x, y):
    path = CACHE / f'{layer}/{z}/{x}/{y}.png'
    if layer == 'topo-slopes':
        with render_locks_guard:
            lock = render_locks.setdefault(str(path), threading.Lock())
        with lock:
            try:
                return path.read_bytes(), 'HIT'
            except FileNotFoundError:
                base_data, _ = render_local_png('topo', z, x, y)
                full_data, _ = render_local_png('topo-slopes-full', z, x, y)
                with Image.open(io.BytesIO(base_data)) as base_image:
                    base = base_image.convert('RGBA')
                with Image.open(io.BytesIO(full_data)) as full_image:
                    full = full_image.convert('RGBA')
                result = Image.blend(base, full, 0.4)
                if result.getextrema()[3] == (255, 255):
                    result = result.convert('RGB')
                buf = io.BytesIO()
                result.save(buf, format='PNG', compress_level=1)
                data = buf.getvalue()
                store_cache(path, data)
                return data, 'MISS'
    area = box(*tile_bounds(z, x, y))
    italian = (covers(ITALY, area) and not intersects(FRANCE, area)
               and not intersects(SWITZERLAND, area) and not intersects(AUSTRIA, area))
    canonical = 'topo' if layer == 'topo-slopes-full' and (z < 12 or italian) else layer
    source_path = CACHE / f'{canonical}/{z}/{x}/{y}.png'
    # Coalesce exact coordinates, never unrelated tiles sharing a lock stripe.
    with render_locks_guard:
        lock = render_locks.setdefault(str(source_path), threading.Lock())
    with lock:
        try:
            data, status = source_path.read_bytes(), 'HIT'
        except FileNotFoundError:
            result = render(canonical, z, x, y, local_only=True)
            data = None
            if italian and canonical == 'topo':
                # Geometry changes need not throw away unchanged Italian renders.
                # Trust an old edition only after comparing every decoded pixel
                # with today's source (also detects changed Sorbetto archives).
                for legacy in CACHE_ROOT.iterdir():
                    if legacy == CACHE or len(legacy.name) != 16:
                        continue
                    try:
                        candidate = (legacy / source_path.relative_to(CACHE)).read_bytes()
                        with Image.open(io.BytesIO(candidate)) as old_image:
                            if np.array_equal(np.asarray(old_image.convert('RGBA')),
                                              np.asarray(result.convert('RGBA'))):
                                data = candidate
                                break
                    except (OSError, ValueError):
                        continue
            if data is None:
                buf = io.BytesIO()
                # Opaque PNGs need no alpha channel; decoded RGBA pixels stay equal.
                if result.mode == 'RGBA' and result.getextrema()[3] == (255, 255):
                    result = result.convert('RGB')
                result.save(buf, format='PNG', compress_level=1)
                data, status = buf.getvalue(), 'MISS'
            else:
                status = 'REUSED'
            store_cache(source_path, data)
        if path != source_path and not path.is_file():
            store_cache(path, data)
        return data, status


def prefetch_plan(view):
    if not isinstance(view, dict):
        raise ValueError('Invalid viewport')
    keys = ('z', 'x0', 'x1', 'y0', 'y1', 'dx', 'dy')
    if any(type(view.get(key)) is not int for key in keys):
        raise ValueError('Invalid viewport')
    z, x0, x1, y0, y1, dx, dy = (view[key] for key in keys)
    if not (13 <= z <= 16 and 0 <= x0 <= x1 < 2**z and 0 <= y0 <= y1 < 2**z
            and x1 - x0 < 8 and y1 - y0 < 6 and abs(dx) <= 1 and abs(dy) <= 1):
        raise ValueError('Viewport outside limits')
    center_x, center_y = (x0 + x1) / 2, (y0 + y1) / 2
    ring = []
    for x in range(max(0, x0 - 1 - (dx < 0)), min(2**z, x1 + 2 + (dx > 0))):
        for y in range(max(0, y0 - 1 - (dy < 0)), min(2**z, y1 + 2 + (dy > 0))):
            if x0 <= x <= x1 and y0 <= y <= y1:
                continue
            if intersects(AREA, box(*tile_bounds(z, x, y))):
                ring.append((x, y))
    ring.sort(key=lambda point: (-(point[0] - center_x) * dx - (point[1] - center_y) * dy,
                                 abs(point[0] - center_x) + abs(point[1] - center_y)))
    ring = ring[:36]
    parents = list(dict.fromkeys(('topo', z - 1, x // 2, y // 2) for x, y in ring)) if z >= 15 else []
    return parents + [(layer, z, x, y) for x, y in ring for layer in ('topo', 'topo-slopes-full')]


def prefetch_worker():
    global prefetch_completed, prefetch_failed
    while True:
        with prefetch_condition:
            while not prefetch_stopping and (not prefetch_pending or prefetch_active_tiles):
                prefetch_condition.wait()
            if prefetch_stopping:
                return
            task = prefetch_pending.popleft()
            prefetch_inflight.add(task)
        layer, z, x, y = task
        try:
            if not (CACHE / layer / str(z) / str(x) / f'{y}.png').is_file():
                while True:
                    try:
                        render_local_png(layer, z, x, y)
                        break
                    except SourceMissing as missing:
                        archive_tile(*missing.coordinates)
            with prefetch_condition:
                prefetch_completed += 1
        except Exception:
            app.logger.exception('Background tile prefetch failed for %s/%s/%s/%s', *task)
            with prefetch_condition:
                prefetch_failed += 1
        finally:
            with prefetch_condition:
                prefetch_inflight.remove(task)
                prefetch_condition.notify_all()


@app.post('/prefetch')
def prefetch():
    if not authorized():
        return Response('Private tile service\n', 401, headers={'WWW-Authenticate': 'Bearer', 'Cache-Control': 'no-store'})
    try:
        plan = prefetch_plan(request.get_json(silent=True))
    except ValueError:
        return {'error': 'invalid_viewport'}, 400
    global prefetch_pending
    with prefetch_condition:
        prefetch_pending = deque(task for task in plan
                                 if task not in prefetch_inflight
                                 and not (CACHE / task[0] / str(task[1]) / str(task[2]) / f'{task[3]}.png').is_file())
        if not prefetch_threads:
            for i in range(2):
                worker = threading.Thread(target=prefetch_worker, name=f'prefetch-{i}', daemon=True)
                prefetch_threads.append(worker)
                worker.start()
        prefetch_condition.notify_all()
        queued = len(prefetch_pending)
    return {'queued': queued}, 202


@app.get('/prefetch/status')
def prefetch_status():
    if not authorized():
        return Response('Private tile service\n', 401, headers={'WWW-Authenticate': 'Bearer', 'Cache-Control': 'no-store'})
    with prefetch_condition:
        return {'pending': len(prefetch_pending), 'inflight': len(prefetch_inflight),
                'interactive': prefetch_active_tiles, 'completed': prefetch_completed,
                'failed': prefetch_failed}


@app.get('/ski-runs/<int:z>/<int:x>/<int:y>.png')
def ski_runs_tile(z, x, y):
    if not authorized():
        return Response('Private tile service\n', 401, headers={'WWW-Authenticate': 'Bearer', 'Cache-Control': 'no-store'})
    if not 12 <= z <= 16 or not (0 <= x < 2**z and 0 <= y < 2**z):
        abort(404)
    try:
        png = render_ski_runs(DATA / 'pistes/runs.sqlite', z, x, y, tile_bounds(z, x, y, padding=8/256))
    except sqlite3.Error:
        app.logger.exception('Ski runs index unavailable')
        return Response('Ski runs unavailable\n', 503, headers={'Cache-Control': 'no-store'})
    response = Response(png, mimetype='image/png', headers={
        'Cache-Control': 'private, max-age=3600', 'Vary': 'Authorization',
    })
    response.set_etag(hashlib.sha256(png).hexdigest())
    return response.make_conditional(request)


@app.get('/athm/<int:z>/<int:x>/<int:y>.png')
def athm_tile(z, x, y):
    if not authorized():
        return Response('Private tile service\n', 401, headers={'WWW-Authenticate': 'Bearer', 'Cache-Control': 'no-store'})
    if not 4 <= z <= 15 or not (0 <= x < 2**z and 0 <= y < 2**z):
        abort(404)
    tms_y = 2**z - 1 - y
    for archive in ATHM_ARCHIVES:
        try:
            with closing(sqlite3.connect(f'file:{archive}?mode=ro', uri=True)) as db:
                row = db.execute('SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?',
                                 (z, x, tms_y)).fetchone()
        except sqlite3.Error:
            app.logger.exception('ATHM archive unavailable: %s', archive.name)
            return Response('ATHM unavailable\n', 503, headers={'Cache-Control': 'no-store'})
        if row:
            response = Response(row[0], mimetype='image/png')
            response.headers['Cache-Control'] = 'private, max-age=86400'
            response.headers['Vary'] = 'Authorization'
            response.headers['X-Tile-Cache'] = 'MBTILES'
            response.set_etag(hashlib.sha256(row[0]).hexdigest())
            return response.make_conditional(request)
    return Response('ATHM tile not found\n', 404, headers={'Cache-Control': 'no-store'})


@app.get('/<layer>/<int:z>/<int:x>/<int:y>.png')
def tile(layer,z,x,y):
    if not authorized():
        return Response('Private tile service\n',401,headers={'WWW-Authenticate':'Bearer','Cache-Control':'no-store'})
    if layer not in ('topo','topo-slopes','topo-slopes-full','slopes','slopes-full'):
        abort(404)
    if z<3 or z>16 or not (0<=x<2**z and 0<=y<2**z):
        abort(404)
    key=f'{layer}/{z}/{x}/{y}.png'
    path=CACHE/key
    try:
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            data = None
        status = 'HIT'
        if data is None:
            while True:
                try:
                    data, status = render_pool.submit(measured_render, time.monotonic(), layer, z, x, y).result()
                    break
                except SourceMissing as missing:
                    # Fetch outside the render executor, preserving capacity for
                    # local Italy/IGN tiles while uncached IGN requests wait.
                    archive_tile(*missing.coordinates)
        response=Response(data,mimetype='image/png')
        response.headers['Cache-Control']='private, max-age=86400'
        response.headers['Vary']='Authorization'
        response.headers['X-Tile-Cache']=status
        response.headers['X-Tile-Edition']=CACHE_VERSION
        response.set_etag(hashlib.sha256(data).hexdigest())
        return response.make_conditional(request)
    except TileError as error:
        return Response(error.message+'\n',error.status,headers={'Cache-Control':'no-store','Retry-After':'60'})
    except OSError:
        app.logger.error('Tile storage operation failed')
        return Response('Tile storage unavailable\n',503,headers={'Cache-Control':'no-store'})


# The viewer follows this pointer rather than assuming a hard-coded edition.
# Publish only after the service and its data have initialized successfully.
atomic_write(CACHE_ROOT / 'active-edition', CACHE_VERSION.encode())
