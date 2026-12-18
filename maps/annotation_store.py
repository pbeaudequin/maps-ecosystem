"""Georeferenced Excalidraw scenes and immutable, revocable read-only snapshots.

Kept in a hidden directory so trace_store's orphan cleanup cannot remove scenes.
All writes share its process-safe lock; no external resources or binary assets.
"""
import base64
import hashlib
import xml.etree.ElementTree as ET
import json
import math
import secrets
import re
from pathlib import Path

import trace_store

MAX_DOCUMENT_BYTES = 2 * 1024 * 1024
MAX_STORE_BYTES = 100 * 1024 * 1024
MAX_DOCUMENTS = 1000
TYPES = {'rectangle', 'ellipse', 'diamond', 'line', 'arrow', 'freedraw', 'text', 'frame'}


def validate(value):
    try:
        raw = json.dumps(value, allow_nan=False, ensure_ascii=False).encode()
    except (ValueError, TypeError, RecursionError):
        raise trace_store.InvalidTrace('invalid_annotations')
    if len(raw) > MAX_DOCUMENT_BYTES or not isinstance(value, dict):
        raise trace_store.InvalidTrace('annotations_too_large')
    origin, elements = value.get('origin'), value.get('elements')
    if (value.get('schema') != 1 or value.get('projection') != 'EPSG:3857' or
            value.get('referenceZoom') != 15 or not trace_store._valid_point(origin) or
            abs(origin[0]) > 85 or not isinstance(elements, list) or len(elements) > 2000):
        raise trace_store.InvalidTrace('invalid_annotations')
    ids = set()
    for element in elements:
        if (not isinstance(element, dict) or element.get('type') not in TYPES or
                not isinstance(element.get('id'), str) or not 1 <= len(element['id']) <= 128 or
                element['id'] in ids or element.get('link') or element.get('fileId')):
            raise trace_store.InvalidTrace('invalid_annotation_element')
        ids.add(element['id'])
        for key in ('x', 'y', 'width', 'height', 'angle'):
            number = element.get(key)
            if type(number) not in (float, int) or not math.isfinite(number) or abs(number) > 100_000_000:
                raise trace_store.InvalidTrace('invalid_annotation_geometry')
        if element['width'] < 0 or element['height'] < 0:
            raise trace_store.InvalidTrace('invalid_annotation_geometry')
        if 'points' in element and (not isinstance(element['points'], list) or
                len(element['points']) > 20_000 or any(not isinstance(p, list) or len(p) != 2 or
                any(type(n) not in (float, int) or not math.isfinite(n) or abs(n) > 100_000_000 for n in p)
                for p in element['points'])):
            raise trace_store.InvalidTrace('invalid_annotation_geometry')
        if element['type'] == 'text' and (not isinstance(element.get('text'), str) or len(element['text']) > 50_000):
            raise trace_store.InvalidTrace('invalid_annotation_text')
    return {key: value[key] for key in ('schema', 'projection', 'referenceZoom', 'origin', 'elements')}


def _path(root, trace_id):
    if not trace_store.TRACE_ID.fullmatch(trace_id):
        raise trace_store.TraceNotFound('trace_not_found')
    return Path(root) / '.annotations' / f'{trace_id}.json'


def _read(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {'revision': 0, 'document': None, 'share': None}
    except (OSError, ValueError) as error:
        raise trace_store.TraceStoreUnavailable('annotation_store_unavailable') from error


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
    files = list(path.parent.glob('*.json'))
    total = sum(p.stat().st_size for p in files if p != path)
    if total + len(raw) > MAX_STORE_BYTES or (not path.exists() and len(files) >= MAX_DOCUMENTS):
        raise trace_store.TraceStoreFull('annotation_store_full')
    trace_store._atomic_json(path, value)


def get(root, trace_id):
    preview = trace_store.get_preview(root, trace_id)
    with trace_store._locked(Path(root)):
        value = _read(_path(root, trace_id))
    return {key: value.get(key) for key in ('revision', 'document')} | {
        'traceRevision': preview['revision'], 'shareUrl': f"/s/{value['share']['token']}" if value.get('share') else None}


def save(root, trace_id, document, revision):
    document = validate(document)
    if type(revision) is not int or revision < 0:
        raise trace_store.InvalidTrace('invalid_revision')
    trace_store.get_preview(root, trace_id)
    with trace_store._locked(Path(root)):
        path = _path(root, trace_id)
        value = _read(path)
        if value['revision'] != revision:
            raise trace_store.TraceConflict(value['revision'])
        value.update(revision=revision + 1, document=document)
        _write(path, value)
    return {'revision': value['revision']}


def share(root, trace_id, revision):
    preview = trace_store.get_preview(root, trace_id)
    gpx, filename = (trace_store.get_imported_gpx if preview.get('kind') == 'imported_gpx'
                     else trace_store.get_gpx)(root, trace_id)
    if trace_store.get_preview(root, trace_id)['revision'] != preview['revision']:
        raise trace_store.TraceConflict(preview['revision'])
    with trace_store._locked(Path(root)):
        path = _path(root, trace_id)
        value = _read(path)
        if type(revision) is not int or revision != value['revision'] or not value['document']:
            raise trace_store.TraceConflict(value['revision'])
        previous = value.get('share')
        token = secrets.token_urlsafe(24)
        value['share'] = {'token': token, 'document': value['document'], 'traceRevision': preview['revision'],
                          'name': preview['name'], 'gpx': ET.tostring(ET.fromstring(gpx), encoding='unicode'), 'filename': filename,
                          'sha256': hashlib.sha256(gpx).hexdigest()}
        # Preserve exact GPX bytes, including encoding/BOM, in the download.
        value['share']['gpxBytes'] = base64.b64encode(gpx).decode('ascii')
        _write(path, value)
        index = path.parent / '.shares'
        index.mkdir(exist_ok=True)
        trace_store._atomic_json(index / f'{token}.json', {'id': trace_id})
        if previous:
            (index / f"{previous['token']}.json").unlink(missing_ok=True)
    return {'url': f'/s/{token}'}


def revoke(root, trace_id):
    trace_store.get_preview(root, trace_id)
    with trace_store._locked(Path(root)):
        path = _path(root, trace_id)
        value = _read(path)
        if value.get('share'):
            (path.parent / '.shares' / f"{value['share']['token']}.json").unlink(missing_ok=True)
        value['share'] = None
        _write(path, value)


def public(root, token):
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{32}', token):
        raise trace_store.TraceNotFound('share_not_found')
    index = Path(root) / '.annotations' / '.shares' / f'{token}.json'
    indexed = _read(index)
    if not isinstance(indexed.get('id'), str):
        raise trace_store.TraceNotFound('share_not_found')
    path = _path(root, indexed['id'])
    value = _read(path).get('share')
    if value and secrets.compare_digest(value['token'], token):
        trace_store.get_preview(root, path.stem)  # Deletion/expiry revokes public access too.
        return value
    raise trace_store.TraceNotFound('share_not_found')


def delete(root, trace_id):
    with trace_store._locked(Path(root)):
        path = _path(root, trace_id)
        value = _read(path)
        if value.get('share'):
            (path.parent / '.shares' / f"{value['share']['token']}.json").unlink(missing_ok=True)
        path.unlink(missing_ok=True)
