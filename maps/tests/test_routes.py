"""Maps API checks; the route fixture is served over a real local HTTP connection."""
import importlib.util
import json
import threading
from io import BytesIO
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest


@pytest.fixture
def maps_app(tmp_path, monkeypatch):
    token = tmp_path / 'token'
    token.write_text('local-test-token')
    monkeypatch.setenv('TILES_TOKEN_FILE', str(token))
    spec = importlib.util.spec_from_file_location('maps_app', Path(__file__).parents[1] / 'app.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import aqx_metrics
    monkeypatch.setattr(aqx_metrics, 'usage', aqx_metrics.Metrics())
    return module


def test_health_remains_available_without_an_upstream(maps_app):
    # Given an app with no upstream running; when its health is requested.
    response = maps_app.app.test_client().get('/healthz')
    # Then health stays independent of map and routing data.
    assert response.status_code == 200
    assert response.json == {'status': 'ok'}
    import aqx_metrics
    assert sum(aqx_metrics.usage.http_bins)==0


def test_qr_endpoint_renders_same_host_trace_and_direct_gpx_links(maps_app):
    target = 'https://maps.test/?lat=45.1&lon=7.1&z=14&owner=pdf-1&name=Trace&trk=~_p~iF~ps|U'
    client = maps_app.app.test_client()
    response = client.post('/qr.svg', json={'url': target}, base_url='https://maps.test')
    assert response.status_code == 200
    assert response.mimetype == 'image/svg+xml'
    assert b'<svg' in response.data

    download = 'https://maps.test/api/traces/AbcdefghijklmnopQRSTUV/gpx'
    direct = client.post('/qr.svg', json={'url': download}, base_url='https://maps.test')
    assert direct.status_code == 200
    assert direct.mimetype == 'image/svg+xml'

    external = 'https://example.com/?lat=45.1&lon=7.1&z=14&owner=pdf-1&name=Trace&trk=~_p~iF~ps|U'
    rejected = client.post('/qr.svg', json={'url': external}, base_url='https://maps.test')
    assert rejected.status_code == 400


def test_saved_trace_reuses_its_id_and_latest_revision_drives_preview_and_gpx(maps_app, tmp_path, monkeypatch):
    monkeypatch.setattr(maps_app, 'TRACE_STORE_DIR', tmp_path / 'traces')
    trace = {
        'version': 2, 'name': 'Arête nord',
        'points': [[45.9237, 6.8694], [45.925, 6.872]], 'pointNames': ['', 'Sommet'],
        'segments': [{'mode': 'routed', 'points': [[45.9237, 6.8694], [45.9242, 6.8703], [45.925, 6.872]]}],
    }
    client = maps_app.app.test_client()
    first = client.post('/api/traces', json={'trace': trace, 'client_key': 'editor-trace-1'})
    assert first.status_code == 201
    saved = first.json
    assert saved['revision'] == 1
    assert len(saved['id']) >= 20

    retry = client.post('/api/traces', json={'trace': trace, 'client_key': 'editor-trace-1'})
    assert retry.status_code == 200
    assert retry.json['id'] == saved['id']
    assert retry.json['revision'] == 1

    edited = {**trace, 'name': 'Arête nord · corrigée'}
    updated = client.put(f"/api/traces/{saved['id']}", json={
        'trace': edited, 'revision': 1, 'operation_id': 'save-edit-1',
    })
    assert updated.status_code == 200
    assert updated.json['id'] == saved['id']
    assert updated.json['revision'] == 2

    preview = client.get(f"/api/traces/{saved['id']}/preview")
    assert preview.status_code == 200
    assert preview.json['name'] == edited['name']
    assert preview.json['revision'] == 2
    assert preview.json['points'] == trace['segments'][0]['points']
    model = client.get(f"/api/traces/{saved['id']}/model")
    assert model.json['trace'] == edited
    gpx = client.get(f"/api/traces/{saved['id']}/gpx")
    assert gpx.status_code == 200
    assert gpx.mimetype == 'application/gpx+xml'
    assert 'Arête nord · corrigée'.encode() in gpx.data
    assert b'45.924200' in gpx.data

    conflict = client.put(f"/api/traces/{saved['id']}", json={
        'trace': trace, 'revision': 1, 'operation_id': 'stale-edit',
    })
    assert conflict.status_code == 409


def test_imported_gpx_is_saved_with_original_content_and_private_download(maps_app, tmp_path, monkeypatch):
    monkeypatch.setattr(maps_app, 'TRACE_STORE_DIR', tmp_path / 'traces')
    original = (b'<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1">'
                b'<wpt lat="45" lon="6"><name>Camp</name></wpt><trk><name>Alps</name>'
                b'<trkseg><trkpt lat="45" lon="6"><ele>1500</ele><time>2026-01-01T08:00:00Z</time></trkpt>'
                b'<trkpt lat="45.01" lon="6.01"><ele>1700</ele></trkpt></trkseg>'
                b'<trkseg><trkpt lat="45.02" lon="6.02"><ele>1800</ele></trkpt>'
                b'<trkpt lat="45.03" lon="6.03"><ele>1600</ele></trkpt></trkseg></trk></gpx>')
    client = maps_app.app.test_client()
    def upload():
        return client.post('/api/imports', data={
            'file': (BytesIO(original), 'Traversée.gpx'), 'client_key': 'import-one',
        }, content_type='multipart/form-data')

    created = upload()
    assert created.status_code == 201
    trace_id = created.json['id']
    assert created.json['kind'] == 'imported_gpx'
    assert created.json['expires_at'] is None
    assert upload().json['id'] == trace_id
    listed = client.get('/api/traces').json['traces']
    assert len(listed) == 1 and listed[0]['id'] == trace_id
    preview = client.get(f'/api/traces/{trace_id}/preview').json
    assert preview['point_count'] == 4 and len(preview['segments']) == 2
    assert preview['distance_m'] == listed[0]['distance_m']
    assert client.get(f'/api/imports/{trace_id}/gpx').data == original
    assert client.get(f'/api/traces/{trace_id}/gpx').status_code == 404
    assert client.get(f'/api/traces/{trace_id}/model').status_code == 404


def test_invalid_imported_gpx_is_rejected_without_creating_a_saved_trace(maps_app, tmp_path, monkeypatch):
    monkeypatch.setattr(maps_app, 'TRACE_STORE_DIR', tmp_path / 'traces')
    invalid = b'<gpx><trk><trkseg><trkpt lat="95" lon="6"/><trkpt lat="45" lon="6.1"/></trkseg></trk></gpx>'
    client = maps_app.app.test_client()
    response = client.post('/api/imports', data={
        'file': (BytesIO(invalid), 'invalid.gpx'), 'client_key': 'invalid-import',
    }, content_type='multipart/form-data')
    assert response.status_code == 400
    assert client.get('/api/traces').json['traces'] == []


def test_athm_overlay_is_proxied_with_the_private_upstream_token(maps_app):
    png = b'\x89PNG\r\n\x1a\nathm-test-tile'

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != '/athm/14/8528/5938.png' or self.headers.get('Authorization') != 'Bearer local-test-token' or self.headers.get('X-B8N-Application') != 'maps':
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.send_header('X-Tile-Source','remote')
            self.end_headers()
            self.wfile.write(png)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    maps_app.UPSTREAM = f'http://127.0.0.1:{server.server_port}'
    try:
        client = maps_app.app.test_client()
        response = client.get('/tiles/athm/14/8528/5938.png')
        assert response.status_code == 200
        assert response.data == png
        import aqx_metrics
        assert aqx_metrics.usage.cache_counts[('maps','maps','athm','remote')] == [1,len(png)]
        assert response.content_type == 'image/png'
        assert client.get('/tiles/athm/16/8528/5938.png').status_code == 404
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def test_radar_point_history_proxy_forwards_the_paca_companion_window(maps_app):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.queries.append(parse_qs(urlparse(self.path).query))
            self.server.authorizations.append(self.headers.get('Authorization'))
            body = json.dumps({'source': 'paca', 'frames': []}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.queries, server.authorizations = [], []
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    maps_app.UPSTREAM = f'http://127.0.0.1:{server.server_port}'
    try:
        response = maps_app.app.test_client().get('/radar/point-history', query_string={
            'lat': '43.9', 'lon': '6.1', 'source': 'auto',
            'from': '2026-11-03T20:00:00Z', 'to': '2026-11-04T20:00:00Z',
            'period_seconds': '86400', 'paca_from': '2026-11-03T20:00:00Z',
            'paca_to': '2026-11-04T20:00:00Z',
        })
        assert response.status_code == 200
        assert server.queries == [{
            'lat': ['43.9'], 'lon': ['6.1'], 'source': ['auto'],
            'from': ['2026-11-03T20:00:00Z'], 'to': ['2026-11-04T20:00:00Z'],
            'period_seconds': ['86400'], 'paca_from': ['2026-11-03T20:00:00Z'],
            'paca_to': ['2026-11-04T20:00:00Z'],
        }]
        assert server.authorizations == ['Bearer local-test-token']
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


@pytest.fixture
def router(maps_app):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(self.server.payload).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.payload = {
        'type': 'FeatureCollection', 'features': [{
            'type': 'Feature', 'properties': {'track-length': '220'},
            'geometry': {'type': 'LineString', 'coordinates': [
                [6.865, 45.924, 1040], [6.866, 45.9245, 1050], [6.867, 45.925, 1060],
            ]},
        }],
    }
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    maps_app.ROUTER_UPSTREAM = f'http://127.0.0.1:{server.server_port}'
    yield server
    server.shutdown()
    server.server_close()
    worker.join()


def test_route_returns_the_full_path_in_map_coordinate_order(maps_app, router):
    # Given two requested points near a path; when routing through the HTTP adapter.
    response = maps_app.app.test_client().post('/route', json={
        'points': [[45.924, 6.865], [45.925, 6.867]],
    })
    # Then all path bends survive, with latitude first and no fabricated elevations.
    assert response.status_code == 200
    assert response.json['points'] == [[45.924, 6.865], [45.9245, 6.866], [45.925, 6.867]]
    assert response.json['distance_m'] == pytest.approx(220)


def test_route_accepts_an_85_km_leg_with_a_110_km_walking_path(maps_app, router):
    # A real BRouter trip from Grenoble to Annecy has this length and can take 5 s.
    router.payload['features'][0]['properties']['track-length'] = '110539'
    router.payload['features'][0]['geometry']['coordinates'] = [
        [5.7245, 45.1885], [5.9, 45.5], [6.1294, 45.8992],
    ]
    response = maps_app.app.test_client().post('/route', json={
        'points': [[45.1885, 5.7245], [45.8992, 6.1294]],
    })
    assert response.status_code == 200
    assert response.json['distance_m'] == pytest.approx(110539)


def test_route_rejects_points_too_far_from_each_other_before_calling_the_engine(maps_app):
    # Given two endpoints across the country; when requesting a live-preview leg.
    response = maps_app.app.test_client().post('/route', json={'points': [[45,6], [49,2]]})
    # Then a bounded editor request fails explicitly, without reaching any upstream.
    assert response.status_code == 400
    assert response.json == {'error': 'too_far'}


@pytest.mark.parametrize('points', [None, [], [[45,6]], [[True,6],[45.1,6]], [[91,6],[45,6]], [[45,6],[45,6]], [[45,'6'],[45.1,6]]])
def test_invalid_route_endpoints_are_rejected_without_an_upstream(maps_app, points):
    # Given malformed or degenerate endpoints; when submitted to the route API.
    response = maps_app.app.test_client().post('/route', json={'points': points})
    # Then the caller gets a bounded validation error.
    assert response.status_code == 400
    assert response.json['error'] in ('invalid_points', 'same_point')


def test_points_far_from_the_returned_network_are_not_silently_snapped(maps_app, router):
    # Given valid nearby endpoints that the engine attaches over 500 metres away.
    response = maps_app.app.test_client().post('/route', json={'points': [[45.93,6.87],[45.931,6.872]]})
    # Then the client can ask the user to move the point instead of accepting a hidden jump.
    assert response.status_code == 422
    assert response.json == {'error': 'off_network'}


@pytest.fixture
def geocoder(maps_app):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.queries.append(parse_qs(urlparse(self.path).query))
            self.server.authorizations.append(self.headers.get('Authorization'))
            self.send_response(self.server.status)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(self.server.payload).encode())

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.status = 200
    server.queries = []
    server.authorizations = []
    server.payload = {'features': [
        {'geometry': {'type': 'Point', 'coordinates': [6.8694, 45.9237]},
         'properties': {'name': 'Chamonix-Mont-Blanc', 'county': 'Haute-Savoie', 'country': 'France'}},
        {'geometry': {'type': 'Point', 'coordinates': [6, 95]}, 'properties': {'name': 'Invalid'}},
    ]}
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    maps_app.SEARCH_UPSTREAM = f'http://127.0.0.1:{server.server_port}'
    yield server
    server.shutdown()
    server.server_close()
    worker.join()


def test_place_search_normalizes_results_biases_near_map_and_caches(maps_app, geocoder):
    # Given a real local geocoder returning one valid place and an invalid coordinate.
    client = maps_app.app.test_client()
    # When requesting the same completion twice, including URL-special characters.
    for _ in range(2):
        response = client.get('/search', query_string={'q': 'Cham & Lac', 'lat': '45.92', 'lon': '6.86'})
        # Then the public response exposes safe map coordinates and readable context.
        assert response.status_code == 200
        assert response.json == {'results': [{'name': 'Chamonix-Mont-Blanc', 'detail': 'Haute-Savoie, France', 'lat': 45.9237, 'lon': 6.8694}]}
    assert len(geocoder.queries) == 1
    assert geocoder.queries[0]['q'] == ['cham & lac']
    assert geocoder.queries[0]['lat'] == ['45.92']
    assert geocoder.queries[0]['lon'] == ['6.86']
    assert geocoder.queries[0]['lang'] == ['fr']
    assert geocoder.queries[0]['limit'] == ['12']
    assert geocoder.authorizations == [None]


@pytest.mark.parametrize('query', [
    {}, {'q': 'ab'}, {'q': 'x' * 121}, {'q': 'Paris', 'lat': '45'},
    {'q': 'Paris', 'lat': 'nan', 'lon': '6'}, {'q': 'Paris', 'lat': '45', 'lon': '181'},
])
def test_search_rejects_invalid_requests_without_contacting_provider(maps_app, geocoder, query):
    response = maps_app.app.test_client().get('/search', query_string=query)
    assert response.status_code == 400
    assert geocoder.queries == []


@pytest.mark.parametrize('primary_status, expected_fallback_calls', [(200, 0), (429, 1), (503, 1)])
def test_search_uses_fallback_only_when_primary_fails(maps_app, geocoder, monkeypatch,
                                                      primary_status, expected_fallback_calls):
    calls = []
    real_urlopen = maps_app.urlopen

    def urlopen(request, **kwargs):
        if request.full_url.startswith('https://api.overpass.ch/'):
            calls.append(request.full_url)
            assert request.get_header('Referer') == 'http://localhost:18080/'
            assert urlparse(request.full_url).path == '/v1/test-key/geocode/api'
            if primary_status != 200:
                raise maps_app.HTTPError(request.full_url, primary_status, '', {}, None)
            return BytesIO(b'{"features": []}')
        return real_urlopen(request, **kwargs)

    monkeypatch.setattr(maps_app, 'OVERPASS_SEARCH_UPSTREAM',
                        'https://api.overpass.ch/v1/test-key/geocode')
    monkeypatch.setattr(maps_app, 'urlopen', urlopen)
    response = maps_app.app.test_client().get('/search?q=Zermatt')
    assert response.status_code == 200
    assert len(calls) == 1
    assert len(geocoder.queries) == expected_fallback_calls
    if expected_fallback_calls:
        assert response.json['results'][0]['name'] == 'Chamonix-Mont-Blanc'
    else:
        assert response.json == {'results': []}


def test_search_provider_failure_can_be_retried_and_empty_results_are_valid(maps_app, geocoder):
    client = maps_app.app.test_client()
    geocoder.status = 429
    assert client.get('/search?q=Paris').status_code == 503
    geocoder.status = 200
    geocoder.payload = {'features': []}
    response = client.get('/search?q=Paris')
    assert response.status_code == 200
    assert response.json == {'results': []}
    assert len(geocoder.queries) == 2


def test_search_malformed_provider_response_is_not_an_empty_success(maps_app, geocoder):
    geocoder.payload = {'unexpected': []}
    response = maps_app.app.test_client().get('/search?q=Paris')
    assert response.status_code == 502
    assert response.json == {'error': 'invalid_search'}


def test_search_distinguishes_versailles_commune_from_its_arrondissement(maps_app, geocoder):
    # Given the two distinct OSM areas returned by Photon under the same place name.
    geocoder.payload = {'features': [
        {'geometry': {'type': 'Point', 'coordinates': [2.1266886, 48.8035403]},
         'properties': {'name': 'Versailles', 'countrycode': 'FR', 'country': 'France',
                        'county': 'Yvelines', 'state': 'Île-de-France',
                        'osm_key': 'place', 'osm_value': 'town', 'extra': {'admin_level': '8'}}},
        {'geometry': {'type': 'Point', 'coordinates': [2.0932001, 48.7953816]},
         'properties': {'name': 'Versailles', 'countrycode': 'FR', 'country': 'France',
                        'county': 'Yvelines', 'state': 'Île-de-France',
                        'osm_key': 'boundary', 'osm_value': 'administrative', 'extra': {'admin_level': '7'}}},
    ]}
    # When completing the place name through the public Maps API.
    response = maps_app.app.test_client().get('/search?q=Versailles')
    # Then the nature of each area is visible and its own destination is preserved.
    assert response.status_code == 200
    assert response.json['results'] == [
        {'name': 'Versailles', 'detail': 'Commune · Yvelines, Île-de-France, France',
         'lat': 48.8035403, 'lon': 2.1266886},
        {'name': 'Versailles', 'detail': 'Arrondissement · Yvelines, Île-de-France, France',
         'lat': 48.7953816, 'lon': 2.0932001},
    ]


def test_rendered_tile_is_available_without_the_tile_service(maps_app, tmp_path):
    # Given an edition with a rendered tile and an unavailable upstream.
    cache = tmp_path / 'cache'
    edition = '0123456789abcdef'
    tile = cache / edition / 'topo/14/8528/5938.png'
    tile.parent.mkdir(parents=True)
    tile.write_bytes(b'cached-png-fixture')
    (cache / 'active-edition').write_text(edition)
    maps_app.TILE_CACHE = cache
    maps_app.UPSTREAM = 'http://127.0.0.1:1'
    client = maps_app.app.test_client()
    # When the browser requests and then revalidates the tile.
    response = client.get('/tiles/topo/14/8528/5938.png')
    assert response.status_code == 200
    assert response.data == b'cached-png-fixture'
    assert response.headers['X-Tile-Cache'] == 'HIT'
    assert response.headers['Cache-Control'] == 'private, max-age=86400'
    assert 'Authorization' in response.headers['Vary']
    revalidated = client.get('/tiles/topo/14/8528/5938.png',
                             headers={'If-None-Match': response.headers['ETag']})
    assert revalidated.status_code == 304
    import aqx_metrics
    assert aqx_metrics.usage.counts[('maps','maps','topo','success')] == [1,len(response.data)]
    assert aqx_metrics.usage.counts[('maps','maps','topo','not_modified')] == [1,0]
    assert aqx_metrics.usage.cache_counts[('maps','maps','topo','maps_hit')] == [2,len(response.data)]
    assert aqx_metrics.usage.pending == {}
    assert client.get('/_internal/metrics').status_code == 403
    metrics = client.get('/_internal/metrics',headers={'Authorization':'Bearer local-test-token'})
    assert metrics.status_code == 200 and 'application="maps"' in metrics.text
    assert sum(aqx_metrics.usage.http_bins)==2


def test_tile_cache_follows_the_active_edition(maps_app, tmp_path):
    # Given two editions of the same tile.
    maps_app.TILE_CACHE = tmp_path
    for edition, body in [('a' * 16, b'old'), ('b' * 16, b'new')]:
        tile = tmp_path / edition / 'topo/6/32/22.png'
        tile.parent.mkdir(parents=True)
        tile.write_bytes(body)
    (tmp_path / 'active-edition').write_text('b' * 16)
    # Then only the active render is returned.
    response = maps_app.app.test_client().get('/tiles/topo/6/32/22.png')
    assert response.status_code == 200
    assert response.data == b'new'


def test_ready_reports_only_published_topo_tiles(maps_app, tmp_path):
    maps_app.TILE_CACHE = tmp_path
    edition = '0123456789abcdef'
    (tmp_path / 'active-edition').write_text(edition)
    tile = tmp_path / edition / 'topo/16/33245/23369.png'
    tile.parent.mkdir(parents=True)
    tile.write_bytes(b'published')
    client = maps_app.app.test_client()

    assert client.get('/ready/16/33245/23369').json == {'ready': True}
    assert client.get('/ready/16/33245/23370').json == {'ready': False}
    assert client.get('/ready/14/8311/5842').status_code == 404


def test_preview_reads_archived_parent_without_fetching(maps_app, tmp_path):
    parent = tmp_path / '11/1043/727.jpg'
    parent.parent.mkdir(parents=True)
    parent.write_bytes(b'jpeg-fixture')
    maps_app.IGN_SOURCES = tmp_path
    maps_app.UPSTREAM = 'http://127.0.0.1:1'
    client = maps_app.app.test_client()

    response = client.get('/preview/11/1043/727.jpg')
    assert response.status_code == 200
    assert response.data == b'jpeg-fixture'
    assert response.headers['Content-Type'] == 'image/jpeg'
    assert response.headers['Cache-Control'] == 'private, max-age=86400'
    assert 'Authorization' in response.headers['Vary']
    assert client.get('/preview/11/1043/728.jpg').status_code == 404
    assert client.get('/preview/12/2086/1454.jpg').status_code == 404


def test_snow_tile_proxy_preserves_window_and_png(maps_app):
    png = b'\x89PNG\r\n\x1a\nsnow-test-tile'
    calls=[]
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append((urlparse(self.path),self.headers.get('Authorization')))
            self.send_response(200)
            self.send_header('Content-Type','image/png')
            self.end_headers()
            self.wfile.write(png)
        def log_message(self,*_args):
            pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    worker=threading.Thread(target=server.serve_forever,daemon=True)
    worker.start()
    maps_app.UPSTREAM=f'http://127.0.0.1:{server.server_port}'
    try:
        client=maps_app.app.test_client()
        url='/tiles/snow-range/14/8505/5838.png?source=france&from=2026-11-11T10:00:00Z&to=2026-11-12T10:00:00Z'
        response=client.get(url)
        assert response.status_code==200
        assert response.data==png
        assert calls[0][0].path=='/snow-range/14/8505/5838.png'
        assert parse_qs(calls[0][0].query)=={'source':['france'],'from':['2026-11-11T10:00:00Z'],'to':['2026-11-12T10:00:00Z']}
        assert calls[0][1]=='Bearer local-test-token'
        assert client.get(url.replace('source=france','source=other')).status_code==400
        assert len(calls)==1
        regional=client.get(url+'&paca_from=2026-11-11T10:30:00Z&paca_to=2026-11-12T10:30:00Z')
        assert regional.status_code==200
        assert parse_qs(calls[-1][0].query)['paca_from']==['2026-11-11T10:30:00Z']
        assert parse_qs(calls[-1][0].query)['paca_to']==['2026-11-12T10:30:00Z']
        assert client.get(url+'&paca_from=2026-11-11T10:30:00Z').status_code==400
        assert len(calls)==2
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def test_slow_snow_requests_cannot_exhaust_map_workers(maps_app):
    from concurrent.futures import ThreadPoolExecutor
    from threading import BoundedSemaphore,Event
    entered,release=Event(),Event()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            entered.set()
            release.wait(4)
            self.send_response(200);self.end_headers();self.wfile.write(b'PNG fixture')
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    maps_app.UPSTREAM=f'http://127.0.0.1:{server.server_port}'
    maps_app.SNOW_TILE_PROXY_SLOTS=BoundedSemaphore(1)
    url='/tiles/snow-range/14/8505/5838.png?source=france&from=2026-11-11T10:00:00Z&to=2026-11-12T10:00:00Z'
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending=pool.submit(maps_app.app.test_client().get,url)
            try:
                assert entered.wait(2)
                client=maps_app.app.test_client()
                assert client.get(url).status_code==503
                assert client.get('/healthz').status_code==200
                assert client.get('/').status_code==200
            finally:release.set()
            assert pending.result(timeout=2).status_code==200
        assert maps_app.app.test_client().get(url).status_code==200
    finally:
        release.set();server.shutdown();server.server_close();thread.join()


def test_radar_tile_proxy_preserves_requested_scale_and_regional_mask(maps_app):
    calls=[]
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(parse_qs(urlparse(self.path).query))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'PNG fixture')
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    maps_app.UPSTREAM=f'http://127.0.0.1:{server.server_port}'
    try:
        client=maps_app.app.test_client()
        url='/tiles/radar-range/14/8505/5838.png?source=france&from=2026-11-05T10:55:00Z&to=2026-11-12T10:55:00Z&period_seconds=1209600&exclude_paca=1'
        assert client.get(url).status_code==200
        assert calls[0]['period_seconds']==['1209600']
        assert calls[0]['exclude_paca']==['1']
        for bad in [url+'&period_seconds=86400',url.replace('exclude_paca=1','exclude_paca=2'),url.replace('source=france','source=paca')]:
            assert client.get(bad).status_code==400
        assert len(calls)==1
    finally:
        server.shutdown();server.server_close();thread.join()


def test_vigilance_loads_only_on_consultation_and_survives_worker_restart(maps_app, tmp_path, monkeypatch):
    from vigilance_cache import VigilanceCache
    calls = []
    value = {'type': 'FeatureCollection', 'features': [{'type': 'Feature'}], 'updated_at': '2026-11-15T16:00:00Z'}
    cache = VigilanceCache(tmp_path / 'vigilance', lambda: calls.append(1) or value)
    monkeypatch.setattr(maps_app, 'vigilance_cache', cache)
    client = maps_app.app.test_client()
    assert client.get('/healthz').status_code == 200
    assert calls == []
    first = client.get('/vigilance')
    assert first.status_code == 200
    assert first.json['cache']['stale'] is False
    assert first.headers['Cache-Control'] == 'private, no-store'
    monkeypatch.setattr(maps_app, 'vigilance_cache', VigilanceCache(tmp_path / 'vigilance', lambda: pytest.fail('cached')))
    assert client.get('/vigilance').json['features'] == value['features']
    assert calls == [1]


def test_vigilance_without_cache_returns_503_when_source_fails(maps_app, tmp_path, monkeypatch):
    from vigilance_cache import VigilanceCache

    def unavailable():
        raise TimeoutError('source timed out')

    monkeypatch.setattr(maps_app, 'vigilance_cache', VigilanceCache(tmp_path / 'vigilance', unavailable))
    response = maps_app.app.test_client().get('/vigilance')
    assert response.status_code == 503
    assert response.json == {'error': 'source_unavailable'}


def test_latest_bra_reuses_persistent_snapshot_and_exposes_cache_age(maps_app, tmp_path, monkeypatch):
    calls = []
    feature = {'properties': {'code': 8, 'title': 'Belledonne'}, 'geometry': {
        'type': 'MultiPolygon', 'coordinates': [[[[6, 45], [7, 45], [7, 46], [6, 46], [6, 45]]]]}}
    monkeypatch.setattr(maps_app, 'BRA_CACHE_DIR', tmp_path)
    monkeypatch.setattr(maps_app.bra, 'massifs', lambda _root: [feature])
    monkeypatch.setattr(maps_app.bra, 'latest_bulletin', lambda *_: calls.append(1) or {
        'massif': 'Belledonne', 'risk_max': 3, 'pdf_path': '2026/11/15/pdf/BELLEDONNE.pdf'})
    client = maps_app.app.test_client()
    first = client.get('/bra/latest?lat=45.2&lon=6.2')
    assert first.status_code == 200
    assert first.json['bulletin']['cache']['stale'] is False
    assert first.json['bulletin']['pdf_url'] == '/bra/source/2026/11/15/pdf/BELLEDONNE.pdf'
    maps_app.latest_bra_caches.clear()  # Simulate worker recreation, retain disk.
    assert client.get('/bra/latest?lat=45.2&lon=6.2').json == first.json
    assert len(calls) == 1


def test_deep_link_embeds_bounded_current_edition_tile_readiness(maps_app, tmp_path, monkeypatch):
    monkeypatch.setattr(maps_app, 'TILE_CACHE', tmp_path)
    edition = '0123456789abcdef'
    (tmp_path / 'active-edition').write_text(edition)
    # The synthetic centre maps to x=y=32768 at z16.
    present = tmp_path / edition / 'topo/16/32768/32768.png'
    present.parent.mkdir(parents=True)
    present.write_bytes(b'cached PNG')
    old = tmp_path / 'fedcba9876543210/topo/16/32769/32768.png'
    old.parent.mkdir(parents=True)
    old.write_bytes(b'old edition')
    with maps_app.app.test_request_context('/?lat=0&lon=0&z=16'):
        value = maps_app.initial_topo_readiness(edition)
    assert value == {'z': 16, 'bounds': [32764, 32764, 32772, 32772], 'ready': ['32768:32768']}
    html = maps_app.app.test_client().get('/?lat=0&lon=0&z=16').text
    assert 'window.topoReadiness=' in html
    assert '32768:32768' in html
    assert '32769:32768' not in html


@pytest.mark.parametrize('query', ['lat=0&lon=0&z=14', 'lat=nan&lon=0&z=16',
                                  'lat=90&lon=0&z=16', 'lat=0&lon=181&z=16',
                                  'lat=0&lat=1&lon=0&z=16', 'lat=0&lon=0&z=15.5', ''])
def test_invalid_or_low_zoom_views_do_not_scan_tile_cache(maps_app, query):
    with maps_app.app.test_request_context('/?' + query):
        assert maps_app.initial_topo_readiness('0123456789abcdef') is None


def test_deep_link_without_rendered_tiles_marks_covered_area_cold(maps_app):
    with maps_app.app.test_request_context('/?lat=45&lon=6&z=15'):
        value = maps_app.initial_topo_readiness('')
    assert value['ready'] == []
    assert value['z'] == 15
    left, top, right, bottom = value['bounds']
    assert (right - left + 1) * (bottom - top + 1) == 81


@pytest.mark.parametrize(('layer', 'query', 'upstream_status', 'status', 'mimetype'), [
    ('topo', '?fallback=osm', 404, 200, 'image/svg+xml'),
    ('topo', '', 404, 404, 'text/html'),
    ('topo', '?fallback=osm', 503, 503, 'text/html'),
    ('topo-slopes-full', '?fallback=osm', 404, 404, 'text/html'),
])
def test_osm_fallback_applies_only_to_uncovered_interactive_topo(
    maps_app, tmp_path, monkeypatch, layer, query, upstream_status, status, mimetype
):
    from urllib.error import HTTPError

    def unavailable(request, timeout):
        raise HTTPError(request.full_url, upstream_status, 'Test upstream', {}, None)

    monkeypatch.setattr(maps_app, 'TILE_CACHE', tmp_path)
    monkeypatch.setattr(maps_app, 'urlopen', unavailable)
    result = maps_app.app.test_client().get(f'/tiles/{layer}/8/70/90.png{query}')
    assert result.status_code == status
    assert result.mimetype == mimetype


def test_terrain_relay_bounds_and_validates_webp(maps_app, monkeypatch):
    requests = []
    payload = b'RIFF\x04\x00\x00\x00WEBPterrain'

    def fake_urlopen(request, timeout):
        requests.append((request.full_url, timeout))
        return BytesIO(payload)

    monkeypatch.setattr(maps_app, 'urlopen', fake_urlopen)
    client = maps_app.app.test_client()
    response = client.get('/terrain/12/2123/1473.webp')
    assert response.status_code == 200
    assert response.mimetype == 'image/webp'
    assert response.data == payload
    assert response.headers['Cache-Control'] == 'private, max-age=86400'
    assert requests == [('https://tiles.mapterhorn.com/12/2123/1473.webp', 10)]
    assert client.get('/terrain/12/4096/0.webp').status_code == 404
    assert client.get('/terrain/18/0/0.webp').status_code == 404
    assert len(requests) == 1

    monkeypatch.setattr(maps_app, 'urlopen', lambda *_args, **_kwargs: BytesIO(b'invalid'))
    assert client.get('/terrain/12/1/1.webp').status_code == 502


def test_search_groups_nearby_duplicates_before_limiting_results(maps_app, geocoder):
    places = [('Castellane', 'Marseille', 43.2858551), ('CASTELLANE', 'Marseille', 43.2849648),
              ('Castellane', 'Marseille', 43.30), ('Castellane', 'Autre ville', 43.2858551)]
    places.extend((name, 'Marseille', 43.28) for name in ('A', 'B', 'C', 'D'))
    geocoder.payload = {'features': [
        {'geometry': {'type': 'Point', 'coordinates': [5.384, lat]},
         'properties': {'name': name, 'city': city}} for name, city, lat in places
    ]}
    results = maps_app.app.test_client().get('/search?q=Castellane').json['results']
    assert [(r['name'], r['detail'], r['lat']) for r in results] == places[:1] + places[2:7]


def test_local_client_configuration_can_be_replaced_without_source_changes(maps_app, tmp_path, monkeypatch):
    configuration = tmp_path / 'client.json'
    configuration.write_text(json.dumps({
        'annualPilot': {'name': 'Public demo', 'lat': 45.9, 'lon': 6.8, 'tilePath': '/assets/annual-sun/pilot'},
        'weatherPlaces': {'demo': {'name': 'Public demo', 'lat': 45.9, 'lon': 6.8}},
    }))
    monkeypatch.setenv('MAPS_CLIENT_CONFIG', str(configuration))
    monkeypatch.setenv('HORIZON_PUBLIC_ORIGIN', 'https://horizon.example.test')
    client = maps_app.app.test_client()
    for path in ('/', '/meteo'):
        response = client.get(path)
        assert response.status_code == 200
        assert 'window.mapsConfig=' in response.text
        assert 'https://horizon.example.test' in response.text
        assert 'Public demo' in response.text
