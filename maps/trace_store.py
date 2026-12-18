"""Small file-backed store for saved, editable Maps traces."""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import tempfile
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path


MAX_GPX_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
MIN_FREE_BYTES = 10 * 1024 * 1024 * 1024
MAX_TRACE_RECORDS = 5_000
MAX_GEOMETRY_POINTS = 50_000
MAX_ANCHORS = 10_000
MAX_PREVIEW_POINTS = 400
MAX_REVISIONS = 5
RETENTION_DAYS = 180
GPX_NAMESPACE = 'http://www.topografix.com/GPX/1/1'
TRACE_ID = re.compile(r'^[A-Za-z0-9_-]{22}$')
CLIENT_KEY = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
EARTH_RADIUS_M = 6_371_000


class TraceStoreError(Exception):
    pass


class InvalidTrace(TraceStoreError):
    pass


class TraceNotFound(TraceStoreError):
    pass


class TraceConflict(TraceStoreError):
    def __init__(self, current_revision):
        super().__init__('revision_conflict')
        self.current_revision = current_revision


class TraceStoreFull(TraceStoreError):
    pass


class TraceStoreUnavailable(TraceStoreError):
    pass


def _now():
    return datetime.now(timezone.utc)


def _stamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def _valid_point(point):
    return (isinstance(point, list) and len(point) == 2 and
            all(type(value) in (int, float) and math.isfinite(value) for value in point) and
            -90 <= point[0] <= 90 and -180 <= point[1] <= 180)


def validate_trace(value):
    if not isinstance(value, dict) or value.get('version') != 2:
        raise InvalidTrace('unsupported_trace')
    name = value.get('name')
    anchors = value.get('points')
    names = value.get('pointNames')
    segments = value.get('segments')
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise InvalidTrace('invalid_name')
    if not (isinstance(anchors, list) and 2 <= len(anchors) <= MAX_ANCHORS and
            all(_valid_point(point) for point in anchors)):
        raise InvalidTrace('invalid_points')
    if not (isinstance(names, list) and len(names) == len(anchors) and
            all(isinstance(item, str) and len(item) <= 100 for item in names)):
        raise InvalidTrace('invalid_point_names')
    if not (isinstance(segments, list) and len(segments) == len(anchors) - 1):
        raise InvalidTrace('invalid_segments')
    clean_segments = []
    geometry_count = 1
    geometry = [anchors[0]]
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict) or segment.get('mode') not in ('direct', 'routed'):
            raise InvalidTrace('invalid_segments')
        points = segment.get('points')
        if not (isinstance(points, list) and len(points) >= 2 and
                all(_valid_point(point) for point in points)):
            raise InvalidTrace('invalid_segments')
        if points[0] != anchors[index] or points[-1] != anchors[index + 1]:
            raise InvalidTrace('discontinuous_trace')
        if segment['mode'] == 'direct' and len(points) != 2:
            raise InvalidTrace('invalid_direct_segment')
        geometry_count += len(points) - 1
        if geometry_count > MAX_GEOMETRY_POINTS:
            raise InvalidTrace('trace_too_large')
        geometry.extend(points[1:])
        clean_segments.append({'mode': segment['mode'], 'points': [list(point) for point in points]})
    clean = {
        'version': 2,
        'name': name.strip(),
        'points': [list(point) for point in anchors],
        'pointNames': [item.strip() for item in names],
        'segments': clean_segments,
    }
    return clean, geometry


def _distance(a, b):
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlat, dlon = lat2-lat1, math.radians(b[1]-a[1])
    h = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1, h)))


def _project(point, reference_latitude):
    return (EARTH_RADIUS_M * math.radians(point[1]) * math.cos(math.radians(reference_latitude)),
            EARTH_RADIUS_M * math.radians(point[0]))


def simplify_geometry(points, maximum=MAX_PREVIEW_POINTS):
    if maximum < 2:
        raise ValueError('maximum must be at least 2')
    if len(points) <= maximum:
        return [list(point) for point in points]
    if maximum == 2:
        return [list(points[0]), list(points[-1])]
    latitude = sum(point[0] for point in points) / len(points)
    projected = [_project(point, latitude) for point in points]
    bucket = (len(projected)-2)/(maximum-2)
    selected = [0]
    previous = 0
    for index in range(maximum-2):
        average_start = min(len(projected)-1, math.floor((index+1)*bucket)+1)
        average_end = min(len(projected), math.floor((index+2)*bucket)+1)
        if average_start >= average_end:
            average_start, average_end = len(projected)-1, len(projected)
        average = (sum(projected[i][0] for i in range(average_start, average_end))/(average_end-average_start),
                   sum(projected[i][1] for i in range(average_start, average_end))/(average_end-average_start))
        start = min(len(projected)-2, math.floor(index*bucket)+1)
        end = min(len(projected)-1, math.floor((index+1)*bucket)+1)
        anchor = projected[previous]
        best_area, best = -1, start
        for candidate in range(start, max(start+1, end)):
            point = projected[candidate]
            area = abs((anchor[0]-average[0])*(point[1]-anchor[1]) -
                       (anchor[0]-point[0])*(average[1]-anchor[1]))
            if area > best_area:
                best_area, best = area, candidate
        selected.append(best)
        previous = best
    selected.append(len(projected)-1)
    return [list(points[index]) for index in selected]


def _gpx_bytes(name, geometry):
    ET.register_namespace('', GPX_NAMESPACE)
    root = ET.Element(f'{{{GPX_NAMESPACE}}}gpx', {'version': '1.1', 'creator': 'maps.example.invalid'})
    track = ET.SubElement(root, f'{{{GPX_NAMESPACE}}}trk')
    ET.SubElement(track, f'{{{GPX_NAMESPACE}}}name').text = name
    segment = ET.SubElement(track, f'{{{GPX_NAMESPACE}}}trkseg')
    for lat, lon in geometry:
        ET.SubElement(segment, f'{{{GPX_NAMESPACE}}}trkpt',
                      {'lat': f'{lat:.6f}', 'lon': f'{lon:.6f}'})
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def _preview(name, geometry, metadata):
    points = simplify_geometry(geometry)
    latitudes = [point[0] for point in geometry]
    longitudes = [point[1] for point in geometry]
    return {
        'id': metadata['id'], 'revision': metadata['revision'], 'name': name,
        'created_at': metadata['created_at'], 'updated_at': metadata['updated_at'],
        'expires_at': metadata['expires_at'], 'point_count': len(geometry),
        'distance_m': round(sum(_distance(geometry[i-1], geometry[i]) for i in range(1, len(geometry))), 1),
        'bounds': [min(latitudes), min(longitudes), max(latitudes), max(longitudes)],
        'points': points,
    }


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')


def _write_file(path, data):
    with path.open('wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _atomic_json(path, value):
    fd, name = tempfile.mkstemp(prefix='.manifest-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(_json_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextmanager
def _locked(root):
    root.mkdir(parents=True, exist_ok=True)
    try:
        with (root / '.lock').open('a+b') as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            yield
    except OSError as error:
        raise TraceStoreUnavailable('store_unavailable') from error


def _manifest(path):
    try:
        value = json.loads((path / 'manifest.json').read_text(encoding='utf-8'))
        if value.get('schema') == 1 and value.get('id') == path.name and isinstance(value.get('revisions'), list):
            return value
    except (OSError, ValueError, AttributeError):
        pass
    return None


def _remove_orphans(root, keep_expired=False):
    now = _now()
    for directory in root.iterdir():
        if not directory.is_dir() or directory.name.startswith('.'):
            continue
        manifest = _manifest(directory)
        if not manifest:
            shutil.rmtree(directory, ignore_errors=True)
            continue
        try:
            expires = (None if manifest.get('kind') == 'imported_gpx' and manifest.get('expires_at') is None
                       else datetime.fromisoformat(manifest['expires_at'].replace('Z', '+00:00')))
        except (KeyError, ValueError, TypeError, AttributeError):
            shutil.rmtree(directory, ignore_errors=True)
            continue
        if not keep_expired and expires is not None and expires <= now:
            shutil.rmtree(directory, ignore_errors=True)
            continue
        valid = {f"rev-{entry['revision']}" for entry in manifest['revisions']}
        for child in directory.iterdir():
            if child.is_dir() and child.name not in valid:
                shutil.rmtree(child, ignore_errors=True)


def _total_size(root):
    return sum(path.stat().st_size for path in root.rglob('*')
               if path.is_file() and path.name != '.lock' and not path.name.startswith('.manifest-'))


def _latest(manifest):
    return next((item for item in manifest['revisions'] if item['revision'] == manifest['current_revision']), None)


def _response(manifest, revision=None):
    revision = revision or manifest['current_revision']
    entry = next((item for item in manifest['revisions'] if item['revision'] == revision), None)
    if not entry:
        raise TraceNotFound('trace_not_found')
    return {
        'id': manifest['id'], 'revision': revision, 'name': entry['name'],
        'created_at': manifest['created_at'], 'updated_at': entry['created_at'],
        'expires_at': manifest['expires_at'], 'point_count': entry['point_count'],
        'distance_m': entry['distance_m'], 'bounds': entry['bounds'],
        'gpx_bytes': entry['gpx_bytes'], 'storage_bytes': entry['storage_bytes'],
        'kind': manifest.get('kind', 'editable'),
    }


def _check_capacity(root, additional):
    try:
        disk_free = shutil.disk_usage(root).free
        used = _total_size(root)
    except OSError as error:
        raise TraceStoreUnavailable('store_unavailable') from error
    if disk_free - additional < MIN_FREE_BYTES or used + additional > MAX_TOTAL_BYTES:
        raise TraceStoreFull('trace_store_full')


def _prepare_revision(trace, trace_id, revision, created_at, expires_at):
    model, geometry = validate_trace(trace)
    gpx = _gpx_bytes(model['name'], geometry)
    if len(gpx) > MAX_GPX_BYTES:
        raise InvalidTrace('gpx_too_large')
    metadata = {'id': trace_id, 'revision': revision,
                'created_at': created_at, 'updated_at': created_at, 'expires_at': expires_at}
    preview = _preview(model['name'], geometry, metadata)
    model_data, preview_data = _json_bytes(model), _json_bytes(preview)
    storage_bytes = len(gpx) + len(model_data) + len(preview_data)
    entry = {
        'revision': revision, 'name': model['name'], 'created_at': created_at,
        'point_count': len(geometry), 'distance_m': preview['distance_m'],
        'bounds': preview['bounds'], 'gpx_bytes': len(gpx), 'storage_bytes': storage_bytes,
        'sha256': hashlib.sha256(gpx).hexdigest(),
    }
    return model, model_data, gpx, preview, preview_data, entry


def _write_revision(directory, revision, files):
    staging = directory / f'.staging-{revision}-{secrets.token_hex(4)}'
    destination = directory / f'rev-{revision}'
    staging.mkdir()
    try:
        if files[0] is not None:
            _write_file(staging / 'model.json', files[0])
        _write_file(staging / 'trace.gpx', files[1])
        _write_file(staging / 'preview.json', files[2])
        os.replace(staging, destination)
    except OSError as error:
        shutil.rmtree(staging, ignore_errors=True)
        raise TraceStoreUnavailable('store_unavailable') from error
    return destination


def create(root, trace, client_key):
    if not isinstance(client_key, str) or not CLIENT_KEY.fullmatch(client_key):
        raise InvalidTrace('invalid_client_key')
    root = Path(root)
    with _locked(root):
        _remove_orphans(root)
        for directory in root.iterdir():
            manifest = _manifest(directory) if directory.is_dir() and not directory.name.startswith('.') else None
            if manifest and manifest.get('client_key') == client_key:
                return _response(manifest), False
        count = sum(1 for directory in root.iterdir()
                    if directory.is_dir() and _manifest(directory))
        if count >= MAX_TRACE_RECORDS:
            raise TraceStoreFull('trace_store_full')
        trace_id = secrets.token_urlsafe(16)
        created_at = _stamp(_now())
        expires_at = _stamp(_now() + timedelta(days=RETENTION_DAYS))
        model, model_data, gpx, preview, preview_data, entry = _prepare_revision(
            trace, trace_id, 1, created_at, expires_at)
        _check_capacity(root, len(gpx) + len(model_data) + len(preview_data))
        directory = root / trace_id
        directory.mkdir()
        try:
            _write_revision(directory, 1, (model_data, gpx, preview_data))
            manifest = {
                'schema': 1, 'id': trace_id, 'client_key': client_key,
                'created_at': created_at, 'updated_at': created_at, 'expires_at': expires_at,
                'current_revision': 1, 'revisions': [entry], 'operations': [],
            }
            _atomic_json(directory / 'manifest.json', manifest)
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return _response(manifest), True


def _imported_geometry(gpx):
    if not gpx or len(gpx) > MAX_GPX_BYTES:
        raise InvalidTrace('gpx_too_large')
    try:
        document = ET.fromstring(gpx)
    except ET.ParseError as error:
        raise InvalidTrace('invalid_gpx') from error
    def local_name(element):
        return element.tag.rsplit('}', 1)[-1]
    if local_name(document) != 'gpx':
        raise InvalidTrace('invalid_gpx')
    segments = []
    for element in document.iter():
        if local_name(element) not in ('trkseg', 'rte'):
            continue
        points = []
        for point in element:
            if local_name(point) not in ('trkpt', 'rtept'):
                continue
            try:
                coordinates = [float(point.attrib['lat']), float(point.attrib['lon'])]
            except (KeyError, ValueError) as error:
                raise InvalidTrace('invalid_gpx') from error
            if not _valid_point(coordinates):
                raise InvalidTrace('invalid_gpx')
            points.append(coordinates)
        if len(points) >= 2:
            segments.append(points)
    if sum(map(len, segments)) > MAX_GEOMETRY_POINTS or len(segments) > MAX_PREVIEW_POINTS or not segments:
        raise InvalidTrace('invalid_gpx')
    return segments


def create_imported(root, filename, gpx, client_key):
    if not isinstance(client_key, str) or not CLIENT_KEY.fullmatch(client_key):
        raise InvalidTrace('invalid_client_key')
    if not isinstance(filename, str) or not filename.lower().endswith('.gpx'):
        raise InvalidTrace('invalid_filename')
    segments = _imported_geometry(gpx)
    name = filename.replace('\\', '/').split('/')[-1][:-4].strip()[:100] or 'Trace importée'
    geometry = [point for segment in segments for point in segment]
    root = Path(root)
    with _locked(root):
        _remove_orphans(root)
        for directory in root.iterdir():
            manifest = _manifest(directory) if directory.is_dir() and not directory.name.startswith('.') else None
            if manifest and manifest.get('client_key') == client_key:
                return _response(manifest), False
        count = sum(1 for directory in root.iterdir()
                    if directory.is_dir() and _manifest(directory))
        if count >= MAX_TRACE_RECORDS:
            raise TraceStoreFull('trace_store_full')
        trace_id = secrets.token_urlsafe(16)
        created_at = _stamp(_now())
        expires_at = None
        metadata = {'id': trace_id, 'revision': 1, 'created_at': created_at,
                    'updated_at': created_at, 'expires_at': expires_at}
        preview = _preview(name, geometry, metadata)
        preview['kind'] = 'imported_gpx'
        preview['distance_m'] = round(sum(
            _distance(segment[index-1], segment[index])
            for segment in segments for index in range(1, len(segment))), 1)
        preview['segments'] = [simplify_geometry(segment, max(2, MAX_PREVIEW_POINTS // len(segments)))
                               for segment in segments]
        preview_data = _json_bytes(preview)
        storage_bytes = len(gpx) + len(preview_data)
        _check_capacity(root, storage_bytes)
        entry = {'revision': 1, 'name': name, 'created_at': created_at,
                 'point_count': len(geometry), 'distance_m': preview['distance_m'],
                 'bounds': preview['bounds'], 'gpx_bytes': len(gpx),
                 'storage_bytes': storage_bytes, 'sha256': hashlib.sha256(gpx).hexdigest()}
        directory = root / trace_id
        directory.mkdir()
        try:
            _write_revision(directory, 1, (None, gpx, preview_data))
            manifest = {'schema': 1, 'id': trace_id, 'kind': 'imported_gpx',
                        'client_key': client_key, 'created_at': created_at,
                        'updated_at': created_at, 'expires_at': expires_at,
                        'current_revision': 1, 'revisions': [entry], 'operations': []}
            _atomic_json(directory / 'manifest.json', manifest)
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return _response(manifest), True


def update(root, trace_id, trace, revision, operation_id):
    if not TRACE_ID.fullmatch(trace_id):
        raise TraceNotFound('trace_not_found')
    if type(revision) is not int or revision < 1 or not isinstance(operation_id, str) or not CLIENT_KEY.fullmatch(operation_id):
        raise InvalidTrace('invalid_revision')
    root = Path(root)
    with _locked(root):
        _remove_orphans(root)
        directory = root / trace_id
        manifest = _manifest(directory)
        if not manifest:
            raise TraceNotFound('trace_not_found')
        if manifest.get('kind') == 'imported_gpx':
            raise InvalidTrace('not_editable')
        previous_operation = next((item for item in manifest['operations'] if item['id'] == operation_id), None)
        if previous_operation:
            return _response(manifest, previous_operation['revision']), False
        if revision != manifest['current_revision']:
            raise TraceConflict(manifest['current_revision'])
        next_revision = revision + 1
        created_at = _stamp(_now())
        expires_at = _stamp(_now() + timedelta(days=RETENTION_DAYS))
        model, model_data, gpx, preview, preview_data, entry = _prepare_revision(
            trace, trace_id, next_revision, created_at, expires_at)
        retained = [item for item in manifest['revisions'] if item['revision'] >= next_revision - MAX_REVISIONS + 1]
        removed_bytes = sum(item['storage_bytes'] for item in manifest['revisions'] if item not in retained)
        _check_capacity(root, len(gpx) + len(model_data) + len(preview_data) - removed_bytes)
        _write_revision(directory, next_revision, (model_data, gpx, preview_data))
        manifest['current_revision'] = next_revision
        manifest['updated_at'] = created_at
        manifest['expires_at'] = expires_at
        manifest['revisions'] = (retained + [entry])[-MAX_REVISIONS:]
        retained_revisions = {item['revision'] for item in manifest['revisions']}
        manifest['operations'] = ([item for item in manifest['operations'] if item['revision'] in retained_revisions] +
                                  [{'id': operation_id, 'revision': next_revision}])[-20:]
        _atomic_json(directory / 'manifest.json', manifest)
        valid = {f"rev-{item['revision']}" for item in manifest['revisions']}
        for child in directory.iterdir():
            if child.is_dir() and child.name not in valid:
                shutil.rmtree(child, ignore_errors=True)
        return _response(manifest), True


def list_traces(root):
    root = Path(root)
    with _locked(root):
        _remove_orphans(root)
        items = []
        for directory in root.iterdir():
            manifest = _manifest(directory) if directory.is_dir() and not directory.name.startswith('.') else None
            if manifest:
                items.append(_response(manifest))
        return sorted(items, key=lambda item: item['updated_at'], reverse=True)


def _read_revision_file(root, trace_id, filename, allow_imported=False):
    if not TRACE_ID.fullmatch(trace_id):
        raise TraceNotFound('trace_not_found')
    root = Path(root)
    with _locked(root):
        _remove_orphans(root)
        directory = root / trace_id
        manifest = _manifest(directory)
        if not manifest:
            raise TraceNotFound('trace_not_found')
        if manifest.get('kind') == 'imported_gpx' and (filename == 'model.json' or
                                                       (filename == 'trace.gpx' and not allow_imported)):
            raise TraceNotFound('trace_not_found')
        revision = manifest['current_revision']
        revision_dir = directory / f'rev-{revision}'
        try:
            data = (revision_dir / filename).read_bytes()
        except (OSError, ValueError) as error:
            raise TraceStoreUnavailable('trace_store_corrupt') from error
        return _response(manifest), data


def get_preview(root, trace_id):
    _metadata, data = _read_revision_file(root, trace_id, 'preview.json')
    return json.loads(data)


def get_model(root, trace_id):
    metadata, data = _read_revision_file(root, trace_id, 'model.json')
    return {'id': trace_id, 'revision': metadata['revision'], 'trace': json.loads(data)}


def get_gpx(root, trace_id):
    metadata, data = _read_revision_file(root, trace_id, 'trace.gpx')
    slug = re.sub(r'[^A-Za-z0-9_-]+', '-', metadata['name']).strip('-') or 'trace'
    return data, f'{slug}.gpx'


def get_imported_gpx(root, trace_id):
    metadata, data = _read_revision_file(root, trace_id, 'trace.gpx', allow_imported=True)
    if metadata['kind'] != 'imported_gpx':
        raise TraceNotFound('trace_not_found')
    slug = re.sub(r'[^A-Za-z0-9_-]+', '-', metadata['name']).strip('-') or 'trace'
    return data, f'{slug}.gpx'


def delete(root, trace_id):
    if not TRACE_ID.fullmatch(trace_id):
        raise TraceNotFound('trace_not_found')
    root = Path(root)
    with _locked(root):
        directory = root / trace_id
        if not _manifest(directory):
            raise TraceNotFound('trace_not_found')
        shutil.rmtree(directory)
