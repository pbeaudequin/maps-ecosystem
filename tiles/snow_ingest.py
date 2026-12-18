"""Archive AROME-PI hourly snowfall only where model values are nonzero."""
from datetime import datetime, timedelta, timezone
import argparse
import json
import os
from pathlib import Path
import tempfile
import time
from xml.etree import ElementTree as ET

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.io import MemoryFile

from arome_pi import AromeError, AromePI, coverage_ids, _limited
from radar_ingest import france_geometry, paca_geometry, atomic_write
from snow_archive import FRANCE_ROOT, PACA_ROOT, STRIPE_MIN_LAT, STRIPE_MAX_LAT

TOKEN_FILE = Path('/run/secrets/meteo-france-arome-pi-token')
STATE_ROOT = Path('/data/radar/snow/state')
PACA_BOUNDS = (42.5, 45.5, 3.5, 8.5)  # lat min/max, lon min/max
SNOW_PREFIX = 'TOTAL_SNOW_PRECIPITATION__GROUND_OR_WATER_SURFACE___'
RUN_INTERVAL = timedelta(hours=1)
POLL_SECONDS = 60
FRANCE_KEEP = timedelta(days=7)
PACA_KEEP = timedelta(days=365)
client = AromePI(str(TOKEN_FILE))
NS = {'r': 'http://www.opengis.net/gml/3.3/rgrid'}


def stamp(value):
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def filename_time(value):
    return value.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def atomic_json(path, value):
    atomic_write(Path(path), json.dumps(value, separators=(',', ':')).encode())


def read_state(path):
    try:
        value = json.loads(Path(path).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def snow_runs(ids):
    runs = {}
    for identifier in ids:
        if not identifier.startswith(SNOW_PREFIX) or not identifier.endswith('_PT1H'):
            continue
        value = identifier[len(SNOW_PREFIX):-5]
        try:
            run = datetime.strptime(value, '%Y-%m-%dT%H.%M.%SZ').replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        runs[run] = identifier
    return runs


def time_coefficients(xml):
    root = ET.fromstring(xml)
    for axis in root.findall('.//r:GeneralGridAxis', NS):
        if axis.findtext('r:gridAxesSpanned', namespaces=NS) == 'time':
            return [int(float(item)) for item in
                    axis.findtext('r:coefficients', '', NS).split()]
    return []


def model_values(coverage_id, lat_bounds, lon_bounds):
    body = _limited(client.field, coverage_id,
                    ['time(3600)', f'lat({lat_bounds[0]},{lat_bounds[1]})',
                     f'long({lon_bounds[0]},{lon_bounds[1]})'])
    with MemoryFile(body) as memory:
        with memory.open() as dataset:
            raw = dataset.read(1, masked=True)
            values = np.asarray(raw.filled(0), dtype=np.float64)
            values[~np.isfinite(values) | (values < 0) | (values >= 9990)] = 0
            return np.rint(values * 100).astype(np.uint32), dataset.profile.copy()


def mask_geometry(values, profile, geometry):
    outside = geometry_mask([geometry], values.shape, profile['transform'], invert=False)
    values[outside] = 0
    return values


def write_sparse_event(path, values, profile, interval_start, interval_end):
    if not np.any(values):
        Path(path).unlink(missing_ok=True)
        return False
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.snow-event-', suffix='.tif', dir=path.parent)
    os.close(fd)
    try:
        output_profile = profile.copy()
        output_profile.update(driver='GTiff', count=1, dtype='uint32', nodata=0,
                              tiled=True, blockxsize=256, blockysize=256,
                              compress='DEFLATE', predictor=2, zlevel=6)
        with rasterio.open(temporary, 'w', **output_profile) as output:
            output.write(values, 1)
            output.update_tags(interval_start=stamp(interval_start),
                               interval_end=stamp(interval_end),
                               snow_density_kg_m3='100')
        os.replace(temporary, path)
        return True
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def add_daily_paca(values, profile, interval_start, interval_end):
    state_path = STATE_ROOT / 'paca-active.json'
    state = read_state(state_path)
    active_path = PACA_ROOT / 'active-day.tif'
    active_day = interval_start.date().isoformat()

    if state.get('day') and state['day'] != active_day:
        finish_paca_day(state, active_path, state_path)
        state = {}

    last = datetime.fromisoformat(state['last_end'].replace('Z', '+00:00')) if state.get('last_end') else None
    if last and interval_end <= last:
        return
    continuous = state.get('continuous', True)
    if last and interval_end - last != RUN_INTERVAL:
        continuous = False

    if active_path.is_file():
        with rasterio.open(active_path) as active:
            accumulated = active.read(1)
            if (accumulated.shape != values.shape or active.transform != profile['transform'] or
                    active.crs != profile['crs']):
                raise RuntimeError('PACA snowfall grid changed unexpectedly')
        np.add(accumulated, values, out=accumulated, casting='unsafe')
    else:
        accumulated = values.copy()
    if np.any(accumulated):
        write_sparse_event(active_path, accumulated, profile, interval_start, interval_end)
    else:
        active_path.unlink(missing_ok=True)

    state = {'day': active_day, 'hours': int(state.get('hours', 0)) + 1,
             'continuous': continuous, 'last_end': stamp(interval_end)}
    atomic_json(state_path, state)


def finish_paca_day(state, active_path, state_path):
    day = datetime.fromisoformat(state['day']).replace(tzinfo=timezone.utc)
    day_end = day + timedelta(days=1)
    coverage_path = PACA_ROOT / 'coverage.json'
    coverage = read_state(coverage_path)
    if state.get('hours') == 24 and state.get('continuous'):
        if active_path.is_file():
            event = PACA_ROOT / f'event_{filename_time(day_end)}.tif'
            if not event.is_file():
                with rasterio.open(active_path) as active:
                    daily = active.read(1)
                    profile = active.profile.copy()
                write_sparse_event(event, daily, profile, day, day_end)
        if not coverage.get('start'):
            coverage['start'] = stamp(day)
        coverage['end'] = stamp(day_end)
    else:
        missing = set(coverage.get('missing_days', []))
        missing.add(day.strftime('%Y-%m-%d'))
        coverage['missing_days'] = sorted(missing)
    retention_start = day_end - PACA_KEEP
    coverage['missing_days'] = [value for value in coverage.get('missing_days', [])
                                if value >= retention_start.date().isoformat()]
    if coverage:
        atomic_json(coverage_path, coverage)
    active_path.unlink(missing_ok=True)
    state_path.unlink(missing_ok=True)
    for path in PACA_ROOT.glob('hour_*.tif'):
        path.unlink(missing_ok=True)


def prune_events(root, cutoff):
    for path in Path(root).glob('event_*.tif'):
        try:
            value = datetime.strptime(path.stem[6:], '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if value < cutoff:
            path.unlink(missing_ok=True)


def process_run(run, coverage_id, archive_start):
    interval_start = run
    interval_end = run + RUN_INTERVAL
    if interval_end <= archive_start:
        return
    for index in range(18):
        south = STRIPE_MIN_LAT + index
        north = min(south + 1, STRIPE_MAX_LAT)
        root = FRANCE_ROOT / f'stripe-{index:02d}'
        root.mkdir(parents=True, exist_ok=True)
        event = root / f'event_{filename_time(interval_end)}.tif'
        if not event.is_file():
            values, profile = model_values(coverage_id, (south, north), (-12.0, 16.0))
            mask_geometry(values, profile, france_geometry())
            write_sparse_event(event, values, profile, interval_start, interval_end)

    paca_dir = PACA_ROOT
    paca_dir.mkdir(parents=True, exist_ok=True)
    hourly = paca_dir / f'hour_{filename_time(interval_end)}.tif'
    if not hourly.is_file():
        values, profile = model_values(coverage_id,
                                       (PACA_BOUNDS[0], PACA_BOUNDS[1]),
                                       (PACA_BOUNDS[2], PACA_BOUNDS[3]))
        mask_geometry(values, profile, paca_geometry())
        if np.any(values):
            write_sparse_event(hourly, values, profile, interval_start, interval_end)
    else:
        with rasterio.open(hourly) as dataset:
            values = dataset.read(1)
            profile = dataset.profile.copy()
    if not hourly.is_file():
        # A dry hour still advances the daily completeness marker without a raster.
        values = np.zeros((0, 0), dtype=np.uint32)
        profile = None
    if profile is not None:
        add_daily_paca(values, profile, interval_start, interval_end)
    else:
        # Keep a compact per-hour marker for dry intervals; the active day's
        # hour count is advanced without creating a zero raster.
        state_path = STATE_ROOT / 'paca-active.json'
        state = read_state(state_path)
        active_day = interval_start.date().isoformat()
        if state.get('day') and state['day'] != active_day:
            finish_paca_day(state, paca_dir / 'active-day.tif', state_path)
            state = {}
        last = datetime.fromisoformat(state['last_end'].replace('Z', '+00:00')) if state.get('last_end') else None
        continuous = state.get('continuous', True)
        if last and interval_end - last != RUN_INTERVAL:
            continuous = False
        state = {'day': active_day, 'hours': int(state.get('hours', 0)) + 1,
                 'continuous': continuous, 'last_end': stamp(interval_end)}
        atomic_json(state_path, state)

    france_coverage = FRANCE_ROOT / 'coverage.json'
    current = read_state(france_coverage)
    if not current:
        current = {'start': stamp(archive_start)}
    current['end'] = stamp(interval_end)
    atomic_json(france_coverage, current)
    prune_events(FRANCE_ROOT, interval_end - FRANCE_KEEP)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--healthcheck', action='store_true')
    args = parser.parse_args()
    STATE_ROOT.mkdir(parents=True, exist_ok=True)
    FRANCE_ROOT.mkdir(parents=True, exist_ok=True)
    PACA_ROOT.mkdir(parents=True, exist_ok=True)
    heartbeat = STATE_ROOT / 'heartbeat.json'
    if args.healthcheck:
        try:
            data = json.loads(heartbeat.read_text())
            age = (datetime.now(timezone.utc) -
                   datetime.fromisoformat(data['time'].replace('Z', '+00:00'))).total_seconds()
            return 0 if 0 <= age <= 600 else 1
        except (OSError, ValueError, KeyError, TypeError):
            return 1
    state_path = STATE_ROOT / 'runs.json'
    state = read_state(state_path)
    if not state.get('archive_start'):
        start = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        state = {'archive_start': stamp(start), 'last_run': ''}
        atomic_json(state_path, state)
    archive_start = datetime.fromisoformat(state['archive_start'].replace('Z', '+00:00'))
    last_run = datetime.fromisoformat(state['last_run'].replace('Z', '+00:00')) if state.get('last_run') else None
    last_catalogue = 0.0
    ids = []
    while True:
        try:
            if time.monotonic() - last_catalogue >= 300:
                ids = _limited(client.catalogue)
                last_catalogue = time.monotonic()
            runs = snow_runs(ids)
            ready = sorted(run for run in runs if run + RUN_INTERVAL <= datetime.now(timezone.utc)
                           and run + RUN_INTERVAL > archive_start
                           and (last_run is None or run > last_run))
            for run in ready:
                process_run(run, runs[run], archive_start)
                last_run = run
                state['last_run'] = stamp(run)
                atomic_json(state_path, state)
                prune_events(PACA_ROOT, run + RUN_INTERVAL - PACA_KEEP)
            atomic_json(heartbeat, {'time': stamp(datetime.now(timezone.utc))})
            time.sleep(POLL_SECONDS)
        except (AromeError, OSError, ValueError, RuntimeError, ET.ParseError,
                rasterio.errors.RasterioError) as error:
            print(f'AROME snowfall archive retry: {type(error).__name__}', flush=True)
            atomic_json(heartbeat, {'time': stamp(datetime.now(timezone.utc))})
            time.sleep(300)


if __name__ == '__main__':
    raise SystemExit(main())
