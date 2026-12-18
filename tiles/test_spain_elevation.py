"""Spanish MDT05 integration through a controlled HTTP process endpoint."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
import threading

import pytest

pytest_plugins = ['test_tile_delivery']


@pytest.fixture
def spain(service):
    app = service.service
    state = {'requests': [], 'status': 200, 'values': None, 'french': []}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({'elevations': state['french']}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            state['requests'].append(payload)
            inputs = payload['inputs']
            # Coordinates are echoed in provider order, just like the live API.
            geometry = inputs['geom'].split('((')[1].split('))')[0]
            coordinates = [[float(n) for n in pair.strip(' ()').split()]
                           for pair in geometry.split(',')]
            values = state['values'] if state['values'] is not None else [
                [lon, lat, 1800 + i] for i, (lon, lat) in enumerate(coordinates)]
            body = json.dumps({'id': 'GetElevacion', 'values': values}).encode()
            self.send_response(state['status'])
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    app.SPAIN_ELEVATION_URL = f'http://127.0.0.1:{server.server_port}/getElevation/execution'
    app.ELEVATION_URL = app.PROFILE_URL = app.GEOADMIN_HEIGHT_URL = app.GEOADMIN_PROFILE_URL = 'http://127.0.0.1:1/unavailable'
    try:
        yield service, state
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def test_spanish_point_uses_mdt05_and_reuses_cache_instead_of_older_provider(spain):
    service, state = spain
    # given: an existing non-Spanish value must not mask the new provider
    with closing(sqlite3.connect(service.service.ELEVATION_DB)) as db:
        db.execute('INSERT INTO elevations VALUES (?, ?, ?, ?)', (4263100, 65700, 900, 'GeoAdmin COMB'))
        db.commit()
    # when
    response = service.client.get('/elevation?lat=42.631&lon=.657', headers=service.headers)
    # then
    assert response.status_code == 200
    assert response.json == {'elevation_m': 1800, 'source': 'IGN España MDT05'}
    assert response.headers['X-Elevation-Cache'] == 'MISS'
    service.service.FETCH_ENABLED = False
    cached = service.client.get('/elevation?lat=42.631&lon=.657', headers=service.headers)
    assert cached.json == response.json
    assert cached.headers['X-Elevation-Cache'] == 'HIT'
    assert len(state['requests']) == 1
    assert state['requests'][0]['inputs']['crs'] == 4326


@pytest.mark.parametrize('endpoint', ['line', 'path'])
def test_spanish_profile_returns_requested_samples_and_caches_complete_mdt05_results(spain, endpoint):
    service, state = spain
    # given: a Spanish trace with no French or GeoAdmin service available
    def request():
        if endpoint == 'path':
            return service.client.post('/elevation-path-profile', headers=service.headers,
                                       json={'points': [[42.65, .65], [42.631, .657]], 'samples': 5})
        return service.client.get('/elevation-profile', headers=service.headers,
                                  query_string={'a_lat':42.65,'a_lon':.65,'b_lat':42.631,'b_lon':.657,'samples':5})
    # when
    response = request()
    # then: return exactly the requested samples in path order, with provenance
    assert response.status_code == 200
    assert response.json['source'] == 'IGN España MDT05'
    assert [p['elevation_m'] for p in response.json['points']] == [1800,1801,1802,1803,1804]
    assert response.json['points'][0]['lat'] == pytest.approx(42.65)
    assert response.json['points'][-1]['lon'] == pytest.approx(.657)
    service.service.FETCH_ENABLED = False
    cached = request()
    assert cached.json == response.json
    assert cached.headers['X-Elevation-Cache'] == 'HIT'
    assert len(state['requests']) == 1


@pytest.mark.parametrize('endpoint', ['line', 'path'])
def test_pyrenees_profile_replaces_spanish_samples_and_preserves_french_samples(spain, endpoint):
    service, state = spain
    # given: a profile across the border with plausible but wrong French heights in Spain
    state['french'] = [{'lat': 43 - i * .05, 'lon': -.75, 'z': 1000 + i} for i in range(5)]
    service.service.PROFILE_URL = service.service.SPAIN_ELEVATION_URL.rsplit('/',2)[0] + '/french'
    # when
    if endpoint == 'path':
        response = service.client.post('/elevation-path-profile', headers=service.headers,
                                       json={'points': [[43,-.75],[42.8,-.75]], 'samples':5})
    else:
        response = service.client.get('/elevation-profile', headers=service.headers,
                                      query_string={'a_lat':43,'a_lon':-.75,'b_lat':42.8,'b_lon':-.75,'samples':5})
    # then: country selection applies to every sample, even a non-null old-provider value
    assert response.status_code == 200
    assert [p['elevation_m'] for p in response.json['points']] == [1000,1800,1801,1802,1803]
    assert response.json['source'] == 'IGN España MDT05 + IGN RGE ALTI'
    assert len(state['requests']) == 1


@pytest.mark.parametrize('values,status,expected', [
    ([[.657,42.631,None]], 200, 200),
    ([[.657,42.631,-9999]], 200, 200),
    ([[.657,42.631,1800]], 503, 503),
    ([], 200, 502),
    ([[42.631,.657,1800]], 200, 502),
])
def test_spanish_no_data_stays_unknown_and_invalid_responses_are_not_cached(spain, values, status, expected):
    service, state = spain
    # given: no-data, an upstream failure, or malformed provider output
    state.update(values=values, status=status)
    # when
    response = service.client.get('/elevation?lat=42.631&lon=.657', headers=service.headers)
    # then: never turn missing/misaligned values into an elevation
    assert response.status_code == expected
    if expected == 200:
        assert response.json == {'elevation_m':None,'source':'IGN España MDT05'}
    state.update(values=None, status=200)
    retry = service.client.get('/elevation?lat=42.631&lon=.657', headers=service.headers)
    assert retry.status_code == 200
    assert retry.json['elevation_m'] == 1800
    assert retry.headers['X-Elevation-Cache'] == 'MISS'
