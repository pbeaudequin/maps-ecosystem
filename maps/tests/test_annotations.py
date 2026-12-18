"""Annotation persistence and public snapshot contracts over the Flask API."""
from copy import deepcopy
from io import BytesIO

pytest_plugins = ['test_routes']


def setup_trace(maps_app, tmp_path, monkeypatch):
    monkeypatch.setattr(maps_app, 'TRACE_STORE_DIR', tmp_path / 'traces')
    client = maps_app.app.test_client()
    gpx = b'<gpx><trk><trkseg><trkpt lat="45" lon="6"/><trkpt lat="45.01" lon="6.01"/></trkseg></trk></gpx>'
    saved = client.post('/api/imports', data={'file': (BytesIO(gpx), 'Alps.gpx'), 'client_key': 'annotations-test'}).json
    return client, saved['id'], gpx


def document():
    return {'schema': 1, 'projection': 'EPSG:3857', 'referenceZoom': 15, 'origin': [45, 6],
            'elements': [{'id': 'zone', 'type': 'ellipse', 'x': 10, 'y': 20, 'width': 100, 'height': 60,
                          'angle': 0, 'version': 1, 'isDeleted': False}]}


def test_roundtrip_conflict_and_immutable_revocable_share(maps_app, tmp_path, monkeypatch):
    client, trace_id, gpx = setup_trace(maps_app, tmp_path, monkeypatch)
    endpoint = f'/api/traces/{trace_id}/annotations'
    assert client.get(endpoint).json['revision'] == 0
    scene = document()
    saved = client.put(endpoint, json={'revision': 0, 'document': scene})
    assert saved.status_code == 200
    assert saved.json['revision'] == 1
    assert client.get(endpoint).json['document'] == scene
    assert client.put(endpoint, json={'revision': 0, 'document': scene}).status_code == 409
    shared = client.post(endpoint + '/share', json={'revision': 1})
    assert shared.status_code == 201
    url = shared.json['url']
    assert client.get(url).status_code == 200
    assert client.get(url + '/data').json['document'] == scene
    assert client.get(url + '/gpx').data == gpx
    changed = deepcopy(scene)
    changed['elements'][0]['x'] = 99
    assert client.put(endpoint, json={'revision': 1, 'document': changed}).status_code == 200
    assert client.get(url + '/data').json['document'] == scene
    assert client.put(url + '/data', json={'document': changed}).status_code == 405
    assert client.delete(endpoint + '/share').status_code == 204
    assert client.get(url + '/data').status_code == 404


def test_invalid_scene_missing_trace_and_deleted_trace(maps_app, tmp_path, monkeypatch):
    client, trace_id, _ = setup_trace(maps_app, tmp_path, monkeypatch)
    endpoint = f'/api/traces/{trace_id}/annotations'
    bad = document()
    bad['elements'][0]['type'] = 'embeddable'
    assert client.put(endpoint, json={'revision': 0, 'document': bad}).status_code == 400
    bad = document()
    bad['origin'] = [999, 6]
    assert client.put(endpoint, json={'revision': 0, 'document': bad}).status_code == 400
    assert client.put(endpoint, json={'revision': True, 'document': document()}).status_code == 400
    assert client.get('/api/traces/abcdefghijklmnopqrstuv/annotations').status_code == 404
    client.put(endpoint, json={'revision': 0, 'document': document()})
    url = client.post(endpoint + '/share', json={'revision': 1}).json['url']
    client.delete(f'/api/traces/{trace_id}')
    assert client.get(url + '/data').status_code == 404
    assert client.get(endpoint).status_code == 404


def test_share_rotation_headers_and_asset_allowlist(maps_app, tmp_path, monkeypatch):
    client, trace_id, _ = setup_trace(maps_app, tmp_path, monkeypatch)
    endpoint = f'/api/traces/{trace_id}/annotations'
    client.put(endpoint, json={'revision': 0, 'document': document()})
    first = client.post(endpoint + '/share', json={'revision': 1}).json['url']
    second = client.post(endpoint + '/share', json={'revision': 1}).json['url']
    assert first != second
    assert client.get(first + '/data').status_code == 404
    result = client.get(second + '/data')
    assert result.status_code == 200
    assert result.cache_control.no_store
    assert result.headers['Referrer-Policy'] == 'no-referrer'
    assert client.get('/s/assets/annotation-share.js').status_code == 200
    assert client.get('/s/assets/app.js').status_code == 404
    assert client.get('/s/assets/annotations/../app.js').status_code == 404
    assert client.get('/s/' + 'é' * 32 + '/data').status_code == 404


def test_drawn_trace_snapshot_keeps_original_gpx_after_update(maps_app, tmp_path, monkeypatch):
    monkeypatch.setattr(maps_app, 'TRACE_STORE_DIR', tmp_path / 'traces')
    client = maps_app.app.test_client()
    trace = {'version': 2, 'name': 'Drawn', 'points': [[45, 6], [45.01, 6.01]],
             'pointNames': ['', ''], 'segments': [{'mode': 'direct', 'points': [[45, 6], [45.01, 6.01]]}]}
    saved = client.post('/api/traces', json={'trace': trace, 'client_key': 'drawn-annotations'}).json
    endpoint = f"/api/traces/{saved['id']}"
    client.put(endpoint + '/annotations', json={'revision': 0, 'document': document()})
    original = client.get(endpoint + '/gpx').data
    url = client.post(endpoint + '/annotations/share', json={'revision': 1}).json['url']
    assert client.put(endpoint, json={'trace': {**trace, 'name': 'Changed'}, 'revision': 1, 'operation_id': 'edit-trace'}).status_code == 200
    assert client.get(url + '/gpx').data == original
    assert client.get(url + '/data').json['traceRevision'] == 1
    assert client.get(endpoint + '/annotations').json['document'] == document()


def test_annotation_quota_returns_storage_error_without_losing_scene(maps_app, tmp_path, monkeypatch):
    client, trace_id, _ = setup_trace(maps_app, tmp_path, monkeypatch)
    endpoint = f'/api/traces/{trace_id}/annotations'
    scene = document()
    client.put(endpoint, json={'revision': 0, 'document': scene})
    monkeypatch.setattr(maps_app.annotation_store, 'MAX_STORE_BYTES', 1)
    changed = deepcopy(scene)
    changed['elements'][0]['x'] = 42
    assert client.put(endpoint, json={'revision': 1, 'document': changed}).status_code == 507
    assert client.get(endpoint).json['document'] == scene
