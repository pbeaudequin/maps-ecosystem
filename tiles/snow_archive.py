"""Sparse AROME-PI snowfall increments and point sampling."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import threading
import json
from collections import OrderedDict

import numpy as np
import rasterio
from rasterio.warp import transform

ROOT = Path('/data/radar/snow')
FRANCE_ROOT = ROOT / 'france-hourly'
PACA_ROOT = ROOT / 'paca-daily'
EVENT_PATTERN = re.compile(r'event_([0-9]{8}T[0-9]{6}Z)\.tif')
STRIPE_MIN_LAT = 37.5
STRIPE_MAX_LAT = 55.4
_datasets = OrderedDict()
_lock = threading.Lock()


def france_stripe(lat):
    index = max(0, min(17, int((lat - STRIPE_MIN_LAT) // 1)))
    south = STRIPE_MIN_LAT + index
    return FRANCE_ROOT / f'stripe-{index:02d}', south, min(south + 1, STRIPE_MAX_LAT)


def events(root):
    result = []
    for path in sorted(Path(root).glob('event_*.tif')):
        match = EVENT_PATTERN.fullmatch(path.name)
        if not match:
            continue
        stamp = datetime.strptime(match.group(1), '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
        result.append((stamp, path))
    return result


def _sample(path, lat, lon):
    key = str(path)
    with _lock:
        dataset = _datasets.pop(key, None)
        if dataset is None:
            dataset = rasterio.open(path)
        _datasets[key] = dataset
        xs, ys = transform('EPSG:4326', dataset.crs, [lon], [lat])
        value = next(dataset.sample([(xs[0], ys[0])], indexes=1, masked=True))[0]
        if np.ma.is_masked(value):
            return None
        number = float(value)
        while len(_datasets) > 64:
            _, old = _datasets.popitem(last=False)
            old.close()
        return number if np.isfinite(number) and number >= 0 else None


def sample_buckets(lat, lon, starts, ends, source, period_seconds):
    """Return model snowfall water-equivalent amounts for chart intervals.

    Only wet hourly France or wet daily PACA rasters are retained. Dry periods
    are represented by coverage metadata, not zero-filled raster files.
    """
    if source == 'paca' and period_seconds > 604800:
        root = PACA_ROOT
        coverage_root = PACA_ROOT
        resolution_minutes = 1440
    else:
        root, _, _ = france_stripe(lat)
        coverage_root = FRANCE_ROOT
        resolution_minutes = 60
    stored = events(root)
    latest_path = coverage_root / 'coverage.json'
    try:
        coverage = json.loads(latest_path.read_text())
        archive_start = datetime.fromisoformat(coverage['start'].replace('Z', '+00:00'))
        archive_end = datetime.fromisoformat(coverage['end'].replace('Z', '+00:00'))
    except (OSError, ValueError, KeyError, TypeError):
        return [{'snow_mm': 0.0, 'snow_available': False,
                 'snow_period_minutes': resolution_minutes} for _ in ends]
    missing_days = set(coverage.get('missing_days', []))
    results = []
    for start, end in zip(starts, ends):
        available = start >= archive_start and end <= archive_end
        if available and resolution_minutes == 1440:
            day = start.date()
            while datetime.combine(day, datetime.min.time(), timezone.utc) < end:
                if day.isoformat() in missing_days:
                    available = False
                    break
                day += timedelta(days=1)
        total = 0.0
        if available:
            for stamp, path in stored:
                duration = 3600 if resolution_minutes == 60 else 86400
                interval_start = stamp.timestamp() - duration
                interval_end = stamp.timestamp()
                overlap = max(0.0, min(end.timestamp(), interval_end) -
                              max(start.timestamp(), interval_start))
                if overlap:
                    value = _sample(path, lat, lon)
                    if value is not None:
                        total += value / 100 * overlap / duration
        results.append({'snow_mm': round(total, 2), 'snow_available': available,
                        'snow_period_minutes': resolution_minutes})
    return results
