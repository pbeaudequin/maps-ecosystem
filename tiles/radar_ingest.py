"""Collect and retain Météo-France radar data for PACA."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import rasterio
import numpy as np
from rasterio.mask import mask
from rasterio.warp import transform as transform_coordinates, transform_geom
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

API_ROOT = 'https://public-api.meteofrance.fr/public/DPRadar/v1'
API_KEY_FILE = Path('/run/secrets/meteo-france-radar-token')
RADAR_DIR = Path(os.getenv('RADAR_DATA_DIR', '/data/radar'))
MAX_PRODUCT_BYTES = 32 * 1024 * 1024
POLL_SECONDS = 60
HISTORY_HOURS = 20
FRAME_RETENTION_HOURS = HISTORY_HOURS + 1
RANGE_RETENTION_DAYS = 365
FRANCE_RETENTION_HOURS = 7 * 24
RECENT_PREFIX_HOURS = HISTORY_HOURS + 1  # Keep a baseline before the full recent window.
RADAR_STORAGE_BUDGET_BYTES = 2_000_000_000
RADAR_STORAGE_TARGET_BYTES = 1_800_000_000
RANGE_TILE_CACHE_BYTES = 64 * 1024 * 1024
INSTANT_TILE_CACHE_BYTES = 128 * 1024 * 1024
PACA_BOUNDARY = Path(__file__).parent / 'boundaries/france-metropolitan-regions.geojson'
PREFIX_DIR = RADAR_DIR / 'prefix-paca'
PREFIX_STATE = RADAR_DIR / 'prefix-paca-state.json'
FRANCE_PREFIX_DIR = RADAR_DIR / 'prefix-france'
FRANCE_ACTIVE_PREFIX = RADAR_DIR / 'france-hourly-active.tif'
PACA_GEOMETRY = None
FRANCE_GEOMETRY = None
FRAME_PATTERN = re.compile(r'frame_[0-9]{8}T[0-9]{6}Z\.(?:h5|tif)')


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.radar-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def request(url, api_key, accept):
    if urlparse(url).hostname != 'public-api.meteofrance.fr':
        raise ValueError('Unexpected Météo-France API host')
    req = Request(url, headers={'apikey': api_key, 'Accept': accept})
    return urlopen(req, timeout=45)


def find_products(value):
    if isinstance(value, dict):
        if value.get('validity_time') and value.get('href'):
            yield value
        for child in value.values():
            yield from find_products(child)
    elif isinstance(value, list):
        for child in value:
            yield from find_products(child)


def latest_product(api_key):
    catalog_url = f'{API_ROOT}/mosaiques/METROPOLE/observations/LAME_D_EAU'
    with request(catalog_url, api_key, 'application/json') as response:
        catalog = json.load(response)
    products = [item for item in find_products(catalog)
                if 'maille=500' in item['href'] and item.get('type') == 'application/x-hdf']
    if not products:
        raise RuntimeError('No 500 m Météo-France radar mosaic is available')
    return max(products, key=lambda item: item['validity_time'])


def validate_product(path):
    subdataset = f'HDF5:"{path}"://dataset1/data1/data'
    with rasterio.open(subdataset) as dataset:
        if (dataset.driver not in ('HDF5Image', 'HDF5') or dataset.count != 1 or dataset.crs is None or
                not (1000 <= dataset.width <= 5000 and 1000 <= dataset.height <= 5000)):
            raise RuntimeError('Météo-France rainfall grid has unexpected dimensions or projection')


def paca_geometry():
    global PACA_GEOMETRY
    if PACA_GEOMETRY is None:
        boundary = json.loads(PACA_BOUNDARY.read_text())
        feature = next((item for item in boundary.get('features', [])
                        if item.get('properties', {}).get('name') == 'Provence-Alpes-Côte d’Azur'), None)
        if feature is None:
            raise RuntimeError('PACA boundary is missing from the regional boundary data')
        PACA_GEOMETRY = feature['geometry']
    return PACA_GEOMETRY


def france_geometry():
    global FRANCE_GEOMETRY
    if FRANCE_GEOMETRY is None:
        boundary = json.loads(PACA_BOUNDARY.read_text())
        FRANCE_GEOMETRY = mapping(unary_union([shape(feature['geometry'])
                                               for feature in boundary.get('features', [])]))
        if not FRANCE_GEOMETRY.get('coordinates'):
            raise RuntimeError('Metropolitan France boundary is missing from the regional data')
    return FRANCE_GEOMETRY


def open_frame(path):
    path = Path(path)
    return rasterio.open(f'HDF5:"{path}"://dataset1/data1/data') if path.suffix == '.h5' else rasterio.open(path)


def write_paca_frame(source_path, output_path):
    output_path = Path(output_path)
    fd, temporary = tempfile.mkstemp(prefix='.radar-frame-', suffix='.tif', dir=output_path.parent)
    os.close(fd)
    try:
        with open_frame(source_path) as source:
            geometry = transform_geom('EPSG:4326', source.crs, paca_geometry())
            values, transform = mask(source, [geometry], crop=True, filled=True, nodata=65535)
            profile = source.profile.copy()
            profile.update(driver='GTiff', count=1, width=values.shape[2], height=values.shape[1],
                           dtype=source.dtypes[0], transform=transform, nodata=65535,
                           tiled=True, blockxsize=256, blockysize=256, compress='DEFLATE',
                           predictor=2, zlevel=6)
        with rasterio.open(temporary, 'w', **profile) as output:
            output.write(values[0], 1)
        os.replace(temporary, output_path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def write_prefix(path, values, source, tags=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.radar-prefix-', suffix='.tif', dir=path.parent)
    os.close(fd)
    try:
        with rasterio.open(temporary, 'w', driver='GTiff', width=source.width, height=source.height,
                           count=1, dtype='uint32', crs=source.crs, transform=source.transform,
                           tiled=True, blockxsize=256, blockysize=256, compress='DEFLATE',
                           predictor=2, zlevel=9) as output:
            output.write(values, 1)
            if tags:
                output.update_tags(**tags)
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def prefix_files():
    return sorted(PREFIX_DIR.glob('prefix_*.tif'))


def prefix_time(path):
    match = re.fullmatch(r'prefix_([0-9]{8}T[0-9]{6}Z)\.tif', path.name)
    return datetime.strptime(match.group(1), '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc) if match else None


def france_prefix_files():
    return sorted(FRANCE_PREFIX_DIR.glob('prefix_*.tif'))


def prune_france_prefixes():
    paths = france_prefix_files()
    if not paths:
        return
    latest = prefix_time(paths[-1])
    cutoff = latest - timedelta(hours=FRANCE_RETENTION_HOURS)
    older = [(path, prefix_time(path)) for path in paths if prefix_time(path) < cutoff]
    keep_baseline = older[-1][0] if older else None
    for path in paths:
        stamp = prefix_time(path)
        if stamp < cutoff and path != keep_baseline:
            path.unlink(missing_ok=True)
    range_root = RADAR_DIR / 'tiles' / 'ranges-france-v1'
    valid_stamps = {path.stem[7:] for path in france_prefix_files()}
    if range_root.is_dir():
        for directory in range_root.iterdir():
            match = re.fullmatch(r'([0-9]{8}T[0-9]{6}Z)_([0-9]{8}T[0-9]{6}Z)', directory.name)
            if match and (match.group(1) not in valid_stamps or match.group(2) not in valid_stamps):
                shutil.rmtree(directory, ignore_errors=True)
        prune_png_cache(range_root, RANGE_TILE_CACHE_BYTES)


def same_radar_grid(reference, incoming_shape, incoming_transform, incoming_crs):
    if reference.shape != incoming_shape:
        return False
    height, width = incoming_shape
    columns = (0, width, 0, width)
    rows = (0, 0, height, height)
    xs, ys = zip(*(incoming_transform * pixel for pixel in zip(columns, rows)))
    xs, ys = transform_coordinates(incoming_crs, reference.crs, xs, ys)
    to_reference_pixel = ~reference.transform
    # Météo-France can vary the false easting and northing between mosaics.
    # Compare physical grid alignment to one thousandth of a pixel.
    for column, row, x, y in zip(columns, rows, xs, ys):
        mapped_column, mapped_row = to_reference_pixel * (x, y)
        if not (abs(mapped_column - column) <= 0.001 and abs(mapped_row - row) <= 0.001):
            return False
    return True


def finish_france_hour():
    if not FRANCE_ACTIVE_PREFIX.is_file():
        return
    with rasterio.open(FRANCE_ACTIVE_PREFIX) as active:
        tags = active.tags()
        last_validity = tags.get('validity_time')
        values = active.read(1)
        profile = active.profile.copy()
    if not last_validity:
        raise RuntimeError('France hourly radar accumulator is missing its validity time')
    stamp = datetime.fromisoformat(last_validity.replace('Z', '+00:00')).astimezone(timezone.utc)
    output_path = FRANCE_PREFIX_DIR / f'prefix_{stamp.strftime("%Y%m%dT%H%M%SZ")}.tif'
    if output_path.is_file():
        FRANCE_ACTIVE_PREFIX.unlink(missing_ok=True)
        return

    previous = france_prefix_files()
    if previous:
        with rasterio.open(previous[-1]) as source:
            total = source.read(1)
            if not same_radar_grid(source, values.shape, profile['transform'], profile['crs']):
                raise RuntimeError('France cumulative radar grid changed unexpectedly')
            profile.update(transform=source.transform, crs=source.crs)
        np.add(total, values, out=total, casting='unsafe')
    else:
        total = values

    class PrefixSource:
        width = profile['width']
        height = profile['height']
        crs = profile['crs']
        transform = profile['transform']

    write_prefix(output_path, total, PrefixSource, {'validity_time': last_validity})
    FRANCE_ACTIVE_PREFIX.unlink(missing_ok=True)
    prune_france_prefixes()


def accumulate_france_frame(source_path, validity_time):
    stamp = datetime.fromisoformat(validity_time.replace('Z', '+00:00')).astimezone(timezone.utc)
    hour_start = stamp.replace(minute=0, second=0, microsecond=0)
    with open_frame(source_path) as source:
        geometry = transform_geom('EPSG:4326', source.crs, france_geometry())
        cropped, transform = mask(source, [geometry], crop=True, filled=True, nodata=65535)
        frame_values = cropped[0].astype(np.uint32)
        frame_values[frame_values >= 65534] = 0
        frame_profile = source.profile.copy()
        frame_profile.update(width=frame_values.shape[1], height=frame_values.shape[0],
                             transform=transform, dtype='uint32', nodata=65535)

    current_values = None
    current_hour = None
    current_validity = None
    if FRANCE_ACTIVE_PREFIX.is_file():
        with rasterio.open(FRANCE_ACTIVE_PREFIX) as active:
            tags = active.tags()
            current_validity = tags.get('validity_time')
            try:
                current_hour = datetime.fromisoformat(tags['hour_start'].replace('Z', '+00:00'))
            except (KeyError, ValueError):
                current_hour = None
            if current_hour == hour_start:
                if current_validity and current_validity >= validity_time:
                    return
                current_values = active.read(1)
                if not same_radar_grid(active, frame_values.shape, transform, frame_profile['crs']):
                    raise RuntimeError('France hourly radar grid changed unexpectedly')
                frame_profile.update(transform=active.transform, crs=active.crs)
            else:
                finish_france_hour()

    if current_values is None:
        current_values = np.zeros(frame_values.shape, dtype=np.uint32)
    np.add(current_values, frame_values, out=current_values, casting='unsafe')

    class ActiveSource:
        width = frame_profile['width']
        height = frame_profile['height']
        crs = frame_profile['crs']
        transform = frame_profile['transform']

    if not current_validity and not france_prefix_files():
        baseline_path = FRANCE_PREFIX_DIR / f'prefix_{hour_start.strftime("%Y%m%dT%H%M%SZ")}.tif'
        if not baseline_path.exists():
            write_prefix(baseline_path, np.zeros(frame_values.shape, dtype=np.uint32), ActiveSource,
                         {'validity_time': hour_start.strftime('%Y-%m-%dT%H:%M:%SZ'), 'baseline': 'true'})

    write_prefix(FRANCE_ACTIVE_PREFIX, current_values, ActiveSource,
                 {'hour_start': hour_start.strftime('%Y-%m-%dT%H:%M:%SZ'),
                  'validity_time': validity_time})


def prune_png_cache(root, maximum_bytes):
    if not root.is_dir():
        return
    files = sorted((path for path in root.rglob('*.png') if path.is_file()),
                   key=lambda path: path.stat().st_mtime)
    size = sum(path.stat().st_size for path in files)
    for path in files:
        if size <= maximum_bytes:
            break
        try:
            size -= path.stat().st_size
            path.unlink(missing_ok=True)
        except OSError:
            continue


def prune_range_cache(valid_stamps):
    range_root = RADAR_DIR / 'tiles' / 'ranges-paca-v2'
    if not range_root.is_dir():
        return
    for directory in range_root.iterdir():
        match = re.fullmatch(r'([0-9]{8}T[0-9]{6}Z)_([0-9]{8}T[0-9]{6}Z)', directory.name)
        if match and (match.group(1) not in valid_stamps or match.group(2) not in valid_stamps):
            shutil.rmtree(directory, ignore_errors=True)
    prune_png_cache(range_root, RANGE_TILE_CACHE_BYTES)
    prune_png_cache(RADAR_DIR / 'tiles' / 'instant-paca-v1', INSTANT_TILE_CACHE_BYTES)


def prune_prefixes(frames):
    prune_france_prefixes()
    paths = prefix_files()
    if not paths:
        return
    latest = prefix_time(paths[-1])
    retention_cutoff = latest - timedelta(days=RANGE_RETENTION_DAYS)
    recent_cutoff = latest - timedelta(hours=RECENT_PREFIX_HOURS)
    times = [(path, prefix_time(path)) for path in paths]
    keep = {path.name for path, stamp in times
            if stamp >= retention_cutoff and (stamp >= recent_cutoff or stamp.minute == 0)}
    older = [(path, stamp) for path, stamp in times if stamp < retention_cutoff]
    if older:
        keep.add(older[-1][0].name)
    recent_predecessors = [(path, stamp) for path, stamp in times if stamp < recent_cutoff]
    if recent_predecessors:
        keep.add(recent_predecessors[-1][0].name)
    for path, stamp in times:
        if path.name not in keep:
            path.unlink(missing_ok=True)

    paths = prefix_files()
    valid_stamps = {stamp.strftime('%Y%m%dT%H%M%SZ') for path in paths if (stamp := prefix_time(path))}
    prune_range_cache(valid_stamps)

    def storage_size():
        return sum(path.stat().st_size for path in RADAR_DIR.rglob('*') if path.is_file())

    # Retain the longest contiguous history that fits, with headroom for a new
    # downloaded product and atomic temporary files.
    while storage_size() > RADAR_STORAGE_TARGET_BYTES and len(paths) > 2:
        paths[0].unlink(missing_ok=True)
        paths = prefix_files()
        valid_stamps = {stamp.strftime('%Y%m%dT%H%M%SZ') for path in paths if (stamp := prefix_time(path))}
        prune_range_cache(valid_stamps)

    france_paths = france_prefix_files()
    while storage_size() > RADAR_STORAGE_TARGET_BYTES and len(france_paths) > 2:
        france_paths[0].unlink(missing_ok=True)
        france_paths = france_prefix_files()
        prune_france_prefixes()

    # If prefixes alone cannot return the directory below its target, shorten
    # the fine-grained timeline, oldest frames first, while preserving latest.
    remaining_frames = list(frames)
    removed_frames = set()
    for frame in remaining_frames[:-1]:
        if storage_size() <= RADAR_STORAGE_TARGET_BYTES:
            break
        filename = frame['filename']
        (RADAR_DIR / filename).unlink(missing_ok=True)
        shutil.rmtree(RADAR_DIR / 'tiles' / 'instant-paca-v1' / Path(filename).stem, ignore_errors=True)
        removed_frames.add(filename)
    if removed_frames:
        remaining_frames = [frame for frame in remaining_frames if frame['filename'] not in removed_frames]
        atomic_write(RADAR_DIR / 'history.json', json.dumps(remaining_frames, separators=(',', ':')).encode())
    if storage_size() > RADAR_STORAGE_BUDGET_BYTES:
        raise RuntimeError('Radar archive exceeded its 2 GB storage budget')


def ensure_prefixes():
    try:
        frames = json.loads((RADAR_DIR / 'history.json').read_text())
    except (OSError, ValueError):
        return
    frames = [frame for frame in frames if isinstance(frame, dict) and
              FRAME_PATTERN.fullmatch(frame.get('filename', '')) and
              (RADAR_DIR / frame['filename']).is_file()]
    frames.sort(key=lambda frame: frame['validity_time'])
    if not frames:
        return

    try:
        state = json.loads(PREFIX_STATE.read_text())
    except (OSError, ValueError):
        state = {}
    if (state.get('validity_time') == frames[-1]['validity_time'] and
            (PREFIX_DIR / f'prefix_{frames[-1]["filename"][6:-4]}.tif').is_file()):
        prune_prefixes(frames)
        return

    values = None
    start_index = 0
    try:
        prefix_stamp = datetime.fromisoformat(state['validity_time'].replace('Z', '+00:00')).strftime('%Y%m%dT%H%M%SZ')
        prefix_path = PREFIX_DIR / f'prefix_{prefix_stamp}.tif'
        if prefix_path.is_file():
            with rasterio.open(prefix_path) as prefix:
                values = prefix.read(1)
            start_index = next((i for i, frame in enumerate(frames)
                                if frame['validity_time'] > state['validity_time']), len(frames))
    except (OSError, ValueError, KeyError, TypeError, rasterio.errors.RasterioError):
        values = None
        start_index = 0

    for frame in frames[start_index:]:
        source_path = RADAR_DIR / frame['filename']
        with open_frame(source_path) as source:
            if source_path.suffix == '.h5':
                geometry = transform_geom('EPSG:4326', source.crs, paca_geometry())
                data, affine = mask(source, [geometry], crop=True, filled=True, nodata=65535)
                data = data[0]
                frame_profile = source.profile.copy()
                frame_profile.update(width=data.shape[1], height=data.shape[0], transform=affine)
            else:
                data = source.read(1)
                frame_profile = source.profile.copy()
            data[data >= 65534] = 0
            if values is None:
                values = data.astype(np.uint32)
            else:
                np.add(values, data, out=values, casting='unsafe')
            prefix_path = PREFIX_DIR / f'prefix_{frame["filename"][6:-4]}.tif'
            if values.shape != (frame_profile['height'], frame_profile['width']):
                raise RuntimeError('PACA radar frame dimensions changed unexpectedly')
            class PrefixSource:
                width = frame_profile['width']
                height = frame_profile['height']
                crs = frame_profile['crs']
                transform = frame_profile['transform']
            write_prefix(prefix_path, values, PrefixSource)
        state = {'validity_time': frame['validity_time']}
        atomic_write(PREFIX_STATE, json.dumps(state, separators=(',', ':')).encode())

    prune_prefixes(frames)


def migrate_legacy_frames():
    history_path = RADAR_DIR / 'history.json'
    try:
        history = json.loads(history_path.read_text())
    except (OSError, ValueError):
        history = []
    latest_path = RADAR_DIR / 'latest.json'
    try:
        latest = json.loads(latest_path.read_text())
    except (OSError, ValueError):
        latest = {}

    replacements = {}
    for source_path in sorted(RADAR_DIR.glob('frame_*.h5')):
        target_path = source_path.with_suffix('.tif')
        if not target_path.is_file():
            write_paca_frame(source_path, target_path)
        replacements[source_path.name] = target_path.name
        source_path.unlink(missing_ok=True)
        shutil.rmtree(RADAR_DIR / 'tiles' / 'instant-log-v2' / source_path.stem, ignore_errors=True)

    if replacements:
        for item in history if isinstance(history, list) else []:
            if isinstance(item, dict) and item.get('filename') in replacements:
                item['filename'] = replacements[item['filename']]
        if latest.get('filename') in replacements:
            latest['filename'] = replacements[latest['filename']]
        atomic_write(history_path, json.dumps(history, separators=(',', ':')).encode())
        atomic_write(latest_path, json.dumps(latest, separators=(',', ':')).encode())


def clean_legacy_layout():
    shutil.rmtree(RADAR_DIR / 'prefix', ignore_errors=True)
    (RADAR_DIR / 'prefix-state.json').unlink(missing_ok=True)
    shutil.rmtree(RADAR_DIR / 'tiles' / 'instant-log-v2', ignore_errors=True)
    shutil.rmtree(RADAR_DIR / 'tiles' / 'ranges', ignore_errors=True)


def publish_history(newest=None):
    history_path = RADAR_DIR / 'history.json'
    latest_path = RADAR_DIR / 'latest.json'
    try:
        history = json.loads(history_path.read_text())
    except (OSError, ValueError):
        history = []
    if not isinstance(history, list):
        history = []
    try:
        latest = json.loads(latest_path.read_text())
        history.append(latest)
    except (OSError, ValueError):
        pass
    for path in RADAR_DIR.glob('frame_*'):
        match = FRAME_PATTERN.fullmatch(path.name)
        if match:
            stamp = path.name[6:-4]
            valid_time = datetime.strptime(stamp, '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
            history.append({'filename': path.name, 'validity_time': valid_time.strftime('%Y-%m-%dT%H:%M:%SZ')})
    if newest:
        history.append(newest)

    entries = {}
    for item in history:
        if not isinstance(item, dict):
            continue
        filename = item.get('filename', '')
        if not FRAME_PATTERN.fullmatch(filename):
            continue
        path = RADAR_DIR / filename
        if not path.is_file():
            continue
        try:
            valid_time = datetime.fromisoformat(item['validity_time'].replace('Z', '+00:00')).astimezone(timezone.utc)
        except (KeyError, ValueError, TypeError):
            continue
        entries[filename] = ({**item, 'validity_time': valid_time.strftime('%Y-%m-%dT%H:%M:%SZ')}, valid_time)

    if not entries:
        latest_path.unlink(missing_ok=True)
        atomic_write(history_path, b'[]')
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(hours=FRAME_RETENTION_HOURS)
    retained = sorted((item for item, valid_time in entries.values() if valid_time >= cutoff),
                      key=lambda item: item['validity_time'])
    retained_names = {item['filename'] for item in retained}
    atomic_write(history_path, json.dumps(retained, separators=(',', ':')).encode())
    atomic_write(latest_path, json.dumps(retained[-1], separators=(',', ':')).encode())

    for old in RADAR_DIR.glob('frame_*'):
        if not FRAME_PATTERN.fullmatch(old.name):
            continue
        if old.name not in retained_names:
            old.unlink(missing_ok=True)
            shutil.rmtree(RADAR_DIR / 'tiles' / 'instant-paca-v1' / old.stem, ignore_errors=True)
    return retained


def collect():
    api_key = API_KEY_FILE.read_text().strip()
    if len(api_key) < 100:
        raise RuntimeError('Météo-France API key is missing or invalid')
    product = latest_product(api_key)
    valid_time = datetime.fromisoformat(product['validity_time'].replace('Z', '+00:00'))
    stamp = valid_time.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    filename = f'frame_{stamp}.tif'
    metadata = {
        'validity_time': valid_time.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'filename': filename,
        'source': 'Météo-France',
        'product': 'LAME_D_EAU',
        'resolution_m': 500,
        'period_minutes': 5,
    }
    RADAR_DIR.mkdir(parents=True, exist_ok=True)
    latest_path = RADAR_DIR / 'latest.json'
    try:
        current = json.loads(latest_path.read_text())
    except (OSError, ValueError):
        current = {}
    if (RADAR_DIR / filename).is_file():
        publish_history(metadata)
        ensure_prefixes()
        return current if current.get('validity_time', '') >= metadata['validity_time'] else metadata, False

    url = product['href']
    if urlparse(url).hostname != 'public-api.meteofrance.fr':
        raise ValueError('Unexpected Météo-France product host')
    temporary = None
    try:
        with request(url, api_key, 'application/x-hdf') as response:
            fd, temporary = tempfile.mkstemp(prefix='.radar-download-', suffix='.h5', dir=RADAR_DIR)
            total = 0
            with os.fdopen(fd, 'wb') as stream:
                while block := response.read(1024 * 1024):
                    total += len(block)
                    if total > MAX_PRODUCT_BYTES:
                        raise RuntimeError('Météo-France radar mosaic exceeded its size limit')
                    stream.write(block)
                stream.flush()
                os.fsync(stream.fileno())
        validate_product(temporary)
        accumulate_france_frame(temporary, metadata['validity_time'])
        write_paca_frame(temporary, RADAR_DIR / filename)
        os.unlink(temporary)
        temporary = None
        publish_history(metadata)
        ensure_prefixes()
        clean_legacy_layout()
        return metadata, True
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def healthy():
    try:
        metadata = json.loads((RADAR_DIR / 'latest.json').read_text())
        filename = metadata['filename']
        valid_time = datetime.fromisoformat(metadata['validity_time'].replace('Z', '+00:00'))
        age = (datetime.now(timezone.utc) - valid_time).total_seconds()
        return (FRAME_PATTERN.fullmatch(filename) is not None and
                (RADAR_DIR / filename).is_file() and 0 <= age < 1200)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--healthcheck', action='store_true')
    args = parser.parse_args()
    if args.healthcheck:
        raise SystemExit(0 if healthy() else 1)
    try:
        migrate_legacy_frames()
        publish_history()
        ensure_prefixes()
        prune_france_prefixes()
        clean_legacy_layout()
    except (OSError, ValueError, RuntimeError, rasterio.errors.RasterioError) as error:
        print(f'Radar archive initialization failed: {type(error).__name__}', flush=True)
        if args.once:
            raise SystemExit(1)
    if args.once:
        try:
            metadata, updated = collect()
            print(json.dumps({'event': 'radar_frame', 'updated': updated,
                              'validity_time': metadata['validity_time']}), flush=True)
            return
        except (OSError, ValueError, RuntimeError, HTTPError, URLError, TimeoutError, rasterio.errors.RasterioError) as error:
            print(f'Radar collection failed: {type(error).__name__}', flush=True)
            raise SystemExit(1)
    while True:
        try:
            metadata, updated = collect()
            print(json.dumps({'event': 'radar_frame', 'updated': updated,
                              'validity_time': metadata['validity_time']}), flush=True)
        except (OSError, ValueError, RuntimeError, HTTPError, URLError, TimeoutError) as error:
            print(f'Radar collection failed: {type(error).__name__}', flush=True)
            try:
                publish_history()
                ensure_prefixes()
                prune_france_prefixes()
                clean_legacy_layout()
            except (OSError, ValueError, RuntimeError, rasterio.errors.RasterioError):
                pass
        time.sleep(POLL_SECONDS)


if __name__ == '__main__':
    main()
