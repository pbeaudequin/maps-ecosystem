"""Public API contract: five-year public history, durable cache and demand-only refresh."""
import importlib.util
import json
from datetime import datetime, timezone
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import pytest

PUBLIC = {
    'id': 123, 'date': 1794092400000, 'massif': 'Test', 'sommet': 'Sommet',
    'itineraire': '', 'description': 'Neige <b>fraiche</b>.', 'latitude': 45.133095,
    'longitude': 6.859761, 'orientation': 'N', 'altitude_depart': 3050, 'isPrivate': False,
}
HISTORY = json.dumps([PUBLIC]).encode()



@pytest.fixture
def source():
    state = {'body': HISTORY, 'hits': 0, 'pages': 0, 'status': 200, 'page_ok': True}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/explore':
                state['pages'] += 1
                self.send_response(200)
                self.send_header('Set-Cookie', 'session=anonymous; Path=/')
                self.end_headers()
                self.wfile.write(b'<body data-tk="public-parameter">' if state['page_ok'] else b'<html>Maintenance</html>')
                return
            if self.path != '/explore/avalanches?t=public-parameter' or 'session=anonymous' not in self.headers.get('Cookie', ''):
                self.send_response(404)
                self.end_headers()
                return
            state['hits'] += 1
            self.send_response(state['status'])
            self.end_headers()
            self.wfile.write(state['body'])

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state['url'] = f'http://127.0.0.1:{server.server_port}/explore'
    yield state
    server.shutdown()
    server.server_close()


@pytest.fixture
def maps(tmp_path, monkeypatch, source):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    token = tmp_path / 'token'
    token.write_text('test-token')
    monkeypatch.setenv('TILES_TOKEN_FILE', str(token))
    monkeypatch.setenv('AVALANCHE_CACHE_DIR', str(tmp_path / 'cache'))
    spec = importlib.util.spec_from_file_location('maps_avalanche_test', Path(__file__).parents[1] / 'app.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.avalanches, 'EXPLORE_URL', source['url'])
    return module


def get(maps):
    return maps.app.test_client().get('/api/avalanches')


def wait_refresh(maps):
    import fcntl
    with (maps.AVALANCHE_CACHE_DIR / 'refresh.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)


def test_lazy_history_and_cache_survives_restart(maps, source, monkeypatch):
    assert source['hits'] == source['pages'] == 0
    assert maps.app.test_client().get('/healthz').status_code == 200
    assert source['hits'] == 0
    response = get(maps)
    assert response.status_code == 200
    data = response.json
    feature = data['features'][0]
    assert feature['geometry'] == {'type': 'Point', 'coordinates': [6.859761, 45.133095]}
    assert feature['properties']['occurred_at'] == '2026-11-07T23:00:00Z'
    assert feature['properties']['url'] == 'https://www.data-avalanche.org/avalanche/123'
    assert feature['properties']['description'] == 'Neige fraiche.'
    assert feature['properties']['altitude_m'] == 3050
    assert data['stale'] is False
    assert data['coverage'] == 'five_years'
    assert source['hits'] == 1
    for _ in range(3):
        assert get(maps).json == data
    assert source['hits'] == 1
    assert source['pages'] == 1
    assert list(maps.AVALANCHE_CACHE_DIR.glob('*.json'))
    # Reload the module: no in-memory cache can hide a missing disk write.
    import importlib
    importlib.reload(maps.avalanches)
    monkeypatch.setattr(maps.avalanches, 'EXPLORE_URL', source['url'])
    assert get(maps).json == data
    assert source['hits'] == 1


def test_refresh_at_24h_only_when_requested(maps, source, monkeypatch):
    clock = [1_800_000_000.0]
    monkeypatch.setattr(maps.avalanches, 'time', lambda: clock[0])
    first = get(maps).json
    clock[0] += 86399
    assert get(maps).json['fetched_at'] == first['fetched_at']
    assert source['hits'] == 1
    clock[0] += 1
    assert source['hits'] == 1  # Expiry alone does no network work.
    assert get(maps).json['fetched_at'] == first['fetched_at']
    wait_refresh(maps)
    assert get(maps).json['fetched_at'] != first['fetched_at']
    assert source['hits'] == 2


def test_failure_preserves_cache_and_throttles_attempts(maps, source, monkeypatch):
    clock = [1_800_000_000.0]
    monkeypatch.setattr(maps.avalanches, 'time', lambda: clock[0])
    first = get(maps).json
    clock[0] += 86400
    source['status'] = 503
    failed = get(maps)
    wait_refresh(maps)
    assert failed.status_code == 200
    assert failed.json['stale'] is True
    assert failed.json['features'] == first['features']
    assert failed.json['fetched_at'] == first['fetched_at']
    assert get(maps).json == failed.json
    assert source['hits'] == 2
    clock[0] += 86400
    source['status'] = 200
    assert get(maps).json['stale'] is True
    wait_refresh(maps)
    assert get(maps).json['stale'] is False
    assert source['hits'] == 3


def test_cold_failure_is_explicit_and_throttled(maps, source):
    source['status'] = 503
    assert get(maps).status_code == 503
    assert get(maps).json['error'] == 'source_unavailable'
    assert source['hits'] == 1


def test_concurrent_requests_make_one_fetch(maps, source):
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda _: get(maps), range(8)))
    assert all(response.status_code in (200, 503) for response in responses)
    assert any(response.status_code == 200 for response in responses)
    assert get(maps).status_code == 200
    assert source['hits'] == 1


def test_bad_json_never_replaces_good_cache(maps, source, monkeypatch):
    clock = [1_800_000_000.0]
    monkeypatch.setattr(maps.avalanches, 'time', lambda: clock[0])
    first = get(maps).json
    clock[0] += 86400
    source['body'] = b'<html>Maintenance</html>'
    assert get(maps).json['features'] == first['features']
    wait_refresh(maps)
    assert get(maps).json['stale'] is True


@pytest.mark.parametrize('change', [
    {'latitude':999}, {'id':'javascript:alert(1)'}, {'date':None},
])
def test_invalid_public_history_never_silently_drops_records(maps, source, change):
    source['body'] = json.dumps([{**PUBLIC, **change}]).encode()
    assert get(maps).status_code == 503


def test_valid_empty_history_is_not_an_error(maps, source):
    source['body'] = b'[]'
    assert get(maps).status_code == 200
    assert get(maps).json['features'] == []


def test_five_calendar_year_window_and_confidential_events(maps, source, monkeypatch):
    now = datetime(2026, 11, 14, 21, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(maps.avalanches, 'time', lambda: now)
    cutoff = datetime(2021, 11, 13, 23, tzinfo=timezone.utc).timestamp() * 1000
    source['body'] = json.dumps([
        {**PUBLIC, 'id':1, 'date':cutoff - 1},  # Before 14 Nov in Paris.
        {**PUBLIC, 'id':2, 'date':cutoff},
        {**PUBLIC, 'id':3, 'date':now * 1000 + 1},  # Future event.
        {**PUBLIC, 'id':4, 'isPrivate':True, 'description':'CONFIDENTIAL'},
        {**PUBLIC, 'id':5, 'isPrivate':None},
        {**PUBLIC, 'id':6, 'isPrivate':'false'},
        PUBLIC,
    ]).encode()
    data = get(maps).json
    assert {f['id'] for f in data['features']} == {'2', '123'}
    assert data['coverage_start'] == '2021-11-13T23:00:00Z'
    assert 'CONFIDENTIAL' not in json.dumps(data)
    persisted = (maps.AVALANCHE_CACHE_DIR / 'history.json').read_text()
    assert 'CONFIDENTIAL' not in persisted
    assert not (maps.AVALANCHE_CACHE_DIR / 'observations.json').exists()


def test_source_schema_failure_preserves_previous_snapshot(maps, source, monkeypatch):
    clock = [1_800_000_000.0]
    monkeypatch.setattr(maps.avalanches, 'time', lambda: clock[0])
    first = get(maps).json
    clock[0] += 86400
    source['page_ok'] = False
    failed = get(maps).json
    wait_refresh(maps)
    assert failed['stale'] is True
    assert failed['features'] == first['features']
    assert source['hits'] == 1
    assert source['pages'] == 2
    get(maps)
    assert source['pages'] == 2


def test_leap_day_window(maps):
    now = datetime(2024, 2, 29, 12, tzinfo=timezone.utc).timestamp()
    start = maps.avalanches.iso_time(maps.avalanches.history_start(now))
    assert start == '2019-02-27T23:00:00Z'


def test_expired_observations_return_immediately_during_one_slow_refresh(maps, source, monkeypatch):
    clock = [1_800_000_000.0]
    monkeypatch.setattr(maps.avalanches, 'time', lambda: clock[0])
    first = get(maps).json
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow_fetch(now):
        calls.append(now)
        entered.set()
        assert release.wait(5)
        return first['features']

    monkeypatch.setattr(maps.avalanches, 'fetch_history', slow_fetch)
    clock[0] += 86400
    try:
        response = get(maps)
        assert response.status_code == 200
        assert response.json['features'] == first['features']
        assert response.json['stale'] is True
        assert entered.wait(2)
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(lambda _: get(maps), range(16)))
        assert all(response.status_code == 200 for response in responses)
        assert len(calls) == 1
    finally:
        release.set()
        wait_refresh(maps)
    assert get(maps).json['stale'] is False
