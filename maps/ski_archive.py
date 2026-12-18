"""Cached, attributed Camptocamp ski tracks for regional ski archives."""
import calendar
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

import ski_outings
from snapshot_cache import SnapshotCache


REGIONS = {
    'aravis': {'bbox': (699086, 5732404, 740275, 5794784)},
    'mercantour': {'bbox': (712445, 5403748, 868292, 5543147)},
}
DEFAULT_REGION = 'aravis'
SKI_GRADES = ('1.1', '1.2', '1.3', '2.1', '2.2', '2.3', '3.1', '3.2',
              '3.3', '4.1', '4.2', '4.3', '5.1', '5.2', '5.3', '5.4', '5.5', '5.6')


class ArchiveCache(SnapshotCache):
    ttl = 86400
    refresh_ahead = 0
    retry_delay = 900

    def _expires_at(self, snapshot):
        if not snapshot['data'].get('with_gain'):
            return snapshot['fetched_at']
        return super()._expires_at(snapshot)


def _coordinates(geom):
    if not isinstance(geom, dict) or geom.get('type') not in ('LineString', 'MultiLineString'):
        return []
    lines = [geom.get('coordinates', [])] if geom['type'] == 'LineString' else geom.get('coordinates', [])
    result = []
    for line in lines:
        if not isinstance(line, list) or len(line) < 2:
            continue
        points = []
        for point in line:
            if not isinstance(point, list) or len(point) < 2:
                continue
            x, y = point[:2]
            lon = math.degrees(x / 6378137)
            lat = math.degrees(math.atan(math.sinh(y / 6378137)))
            if -180 <= lon <= 180 and -90 <= lat <= 90:
                points.append([round(lon, 6), round(lat, 6)])
        if len(points) > 1:
            result.append(points)
    return result


def _fetch_window(start, end, region=DEFAULT_REGION):
    params = {
        'bbox': ','.join(map(str, REGIONS[region]['bbox'])), 'act': 'skitouring', 'trk': 'true',
        'date': f'{start.isoformat()},{end.isoformat()}', 'pl': 'fr',
    }
    response = ski_outings.get_json('/outings/map/tracks', {**params, 'recent': 100})
    documents = response.get('documents')
    if not isinstance(documents, list):
        raise ValueError('Invalid Camptocamp track archive')
    gains = {}
    if documents:
        metadata = ski_outings.get_json('/outings', {**params, 'limit': 500, 'sort': '-date_end'})
        gains = {document['document_id']: document.get('height_diff_up')
                 for document in metadata['documents']}
    outings = []
    for document in documents:
        if not isinstance(document, dict):
            continue
        geometry = document.get('geometry') or {}
        raw = geometry.get('geom_detail')
        if isinstance(raw, str):
            raw = json.loads(raw)
        lines = _coordinates(raw)
        grade = document.get('ski_rating')
        if not lines or (grade is not None and str(grade) not in SKI_GRADES):
            continue
        gain = gains.get(document.get('document_id'))
        outings.append({
            'id': str(document.get('document_id', '')),
            'title': str(document.get('title') or 'Sortie Camptocamp')[:240],
            'date': document.get('date_end') or document.get('date_start'),
            'grade': str(grade) if grade is not None else None,
            'height_diff_up': gain if type(gain) is int and gain >= 0 else None,
            'lines': lines,
        })
    return outings, bool(response.get('truncated'))


def fetch_archive(years, today=None, region=DEFAULT_REGION):
    if years not in (12, 24):
        raise ValueError('Unsupported archive period')
    if region not in REGIONS:
        raise ValueError('Unsupported archive region')
    today = today or datetime.now(ZoneInfo('Europe/Paris')).date()
    start = period_start(today, years)
    windows = []
    cursor = start
    while cursor <= today:
        boundary = min(today, cursor + timedelta(days=365))
        windows.append((cursor, boundary))
        cursor = boundary + timedelta(days=1)
    results = {}
    truncated = False
    for window_start, window_end in windows:
        if region == DEFAULT_REGION:
            items, limited = _fetch_window(window_start, window_end)
        else:
            items, limited = _fetch_window(window_start, window_end, region)
        truncated |= limited
        for item in items:
            results[item['id']] = item
    return {'outings': sorted(results.values(), key=lambda item: item['date'] or '', reverse=True),
            'truncated': truncated, 'from': start.isoformat(), 'to': today.isoformat(), 'with_gain': True}


def archive_cache(directory, years, region=DEFAULT_REGION):
    if region not in REGIONS:
        raise ValueError('Unsupported archive region')
    cache_path = Path(directory) / 'archive'
    if region == DEFAULT_REGION:
        cache_path /= f'{years}-months'
    else:
        cache_path = cache_path / region / f'{years}-months'
    return ArchiveCache(cache_path, lambda: fetch_archive(years, region=region))


def period_start(today, months):
    month = today.month - months
    year = today.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    return today.replace(year=year, month=month, day=min(today.day, calendar.monthrange(year, month)[1]))
