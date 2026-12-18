import copy
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.parse import parse_qs
from http.server import BaseHTTPRequestHandler, HTTPServer
import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform as transform_coordinates


class ElevationProfilesTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        (root / '.tiles-volume').touch()
        (root / 'access-token').write_text('test-token-' * 4)
        (root / 'ign-url').write_text('https://data.geopf.fr/test')
        (root / 'boundaries').mkdir()
        boundary = {'type': 'FeatureCollection', 'features': []}
        (root / 'boundaries/france-alpine-regions.geojson').write_text(json.dumps(boundary))
        archives = root / 'sources/sorbetto'
        archives.mkdir(parents=True)
        with closing(sqlite3.connect(archives / 'test.mbtiles')) as db:
            db.execute('CREATE TABLE metadata(name TEXT, value TEXT)')
            db.execute("INSERT INTO metadata VALUES ('bounds', '6,43,9,47')")
            db.commit()
        terrain = root / 'sources/tinitaly-1.1'
        terrain.mkdir()
        with rasterio.open(terrain / 'susa.tif', 'w', driver='GTiff', width=900, height=200,
                           count=1, dtype='float32', crs='EPSG:32632',
                           transform=from_origin(340000, 5001000, 10, 10), nodata=-9999) as dem:
            dem.write(np.full((200, 900), 1200, dtype='float32'), 1)
        x, y = transform_coordinates('EPSG:4326', 'EPSG:32632', [7.35887], [45.50199])
        with rasterio.open(terrain / 'gran-paradiso.tif', 'w', driver='GTiff', width=100, height=100,
                           count=1, dtype='float32', crs='EPSG:32632',
                           transform=from_origin(x[0] - 500, y[0] + 500, 10, 10), nodata=-9999) as dem:
            dem.write(np.full((100, 100), 2221, dtype='float32'), 1)
        previous = dict(os.environ)
        try:
            os.environ.update(TILES_DATA=str(root), TILES_SECRETS=str(root), TILES_MIN_FREE_BYTES='0')
            spec = importlib.util.spec_from_file_location('tiles_app', Path(__file__).with_name('app.py'))
            self.service = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.service)
        finally:
            os.environ.clear()
            os.environ.update(previous)
        self.addCleanup(self.service.archive_pool.shutdown)
        self.service.ELEVATION_INTERVAL = 0
        self.client = self.service.app.test_client()
        self.headers = {'Authorization': 'Bearer ' + 'test-token-' * 4}
        self.points = [{'lat': 44.14922 + (44.14024 - 44.14922) * i / 200,
                        'lon': 7.25417 + (7.26325 - 7.25417) * i / 200,
                        'z': 2390.26 - i} for i in range(201)]
        self.upstream_points = copy.deepcopy(self.points)
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'elevations': test.upstream_points}).encode())

            def log_message(self, *args):
                pass

        server = HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.service.PROFILE_URL = f'http://127.0.0.1:{server.server_port}/elevationLine.json'

    def request_profile(self, endpoint):
        if endpoint == 'path':
            return self.client.post('/elevation-path-profile', headers=self.headers, json={
                'points': [[44.14922, 7.25417], [44.14024, 7.26325]], 'samples': 201})
        return self.client.get('/elevation-profile', headers=self.headers, query_string={
            'a_lat': 44.14922, 'a_lon': 7.25417, 'b_lat': 44.14024, 'b_lon': 7.26325, 'samples': 201})

    def test_large_geoadmin_fallback_uses_post_and_preserves_all_samples(self):
        requests = []

        class GeoAdminHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(414)
                self.end_headers()

            def do_POST(self):
                fields = parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
                coordinates = json.loads(fields['geom'][0])['coordinates']
                requests.append((self.path, fields, coordinates, self.headers['Content-Type']))
                payload = [{'easting': east, 'northing': north, 'alts': {'COMB': 2000 + i}}
                           for i, (east, north) in enumerate(coordinates)]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def log_message(self, *args):
                pass

        server = HTTPServer(('127.0.0.1', 0), GeoAdminHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.service.GEOADMIN_PROFILE_URL = f'http://127.0.0.1:{server.server_port}/profile.json'
        self.upstream_points = [{**point, 'z': -99999} for point in self.points]
        for endpoint in ('path', 'line'):
            with self.subTest(endpoint=endpoint):
                response = self.request_profile(endpoint)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(len(response.json['points']), 201)
                self.assertEqual([point['elevation_m'] for point in response.json['points']], list(range(2000, 2201)))
                self.assertIn('GeoAdmin COMB', response.json['source'])
                cached = self.request_profile(endpoint)
                self.assertEqual(cached.headers['X-Elevation-Cache'], 'HIT')
        self.assertEqual(len(requests), 2)
        for url, fields, coordinates, content_type in requests:
            self.assertEqual(url, '/profile.json')
            self.assertEqual(fields['nb_points'], ['201'])
            self.assertEqual(fields['sr'], ['2056'])
            self.assertEqual(fields['distinct_points'], ['true'])
            self.assertEqual(content_type, 'application/x-www-form-urlencoded')
            self.assertEqual(len(coordinates), 201)

    def test_extra_duplicate_endpoint_returns_requested_profile_and_caches_it(self):
        # given: IGN sometimes appends the endpoint twice for sampling=201
        self.upstream_points.append(copy.deepcopy(self.points[-1]))
        for endpoint in ('path', 'line'):
            with self.subTest(endpoint=endpoint):
                # when
                response = self.request_profile(endpoint)
                # then: preserve every distinct sample and cache the normalized response
                self.assertEqual(response.status_code, 200)
                expected = [{'lat': p['lat'], 'lon': p['lon'], 'elevation_m': p['z']} for p in self.points]
                self.assertEqual(response.json, {'points': expected, 'source': 'IGN RGE ALTI'})
                self.assertEqual(response.headers['X-Elevation-Cache'], 'MISS')
                cached = self.request_profile(endpoint)
                self.assertEqual(cached.json, response.json)
                self.assertEqual(cached.headers['X-Elevation-Cache'], 'HIT')

    def test_correctly_sized_profile_preserves_every_sample(self):
        # given: even identical adjacent samples are valid at the requested size
        self.upstream_points[-1] = copy.deepcopy(self.upstream_points[-2])
        for endpoint in ('path', 'line'):
            with self.subTest(endpoint=endpoint):
                # when
                response = self.request_profile(endpoint)
                # then
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json['points'], [
                    {'lat': p['lat'], 'lon': p['lon'], 'elevation_m': p['z']}
                    for p in self.upstream_points])

    def test_invalid_profiles_remain_errors(self):
        # given: only the single exact duplicate endpoint is safe to discard
        cases = {
            'extra distinct point': self.points + [{'lat': 44.1, 'lon': 7.3, 'z': 2000}],
            'conflicting endpoint elevation': self.points + [{**self.points[-1], 'z': 2000}],
            'two extra duplicates': self.points + [self.points[-1], self.points[-1]],
            'missing point': self.points[:-1],
            'invalid point': self.points[:-1] + [None],
            'invalid coordinates after deduplication': self.points[:-1] + [
                {'lat': 'bad', 'lon': 7.3, 'z': 2000}] * 2,
            'missing elevations': None,
        }
        for name, points in cases.items():
            self.upstream_points = points
            for endpoint in ('path', 'line'):
                with self.subTest(case=name, endpoint=endpoint):
                    # when
                    response = self.request_profile(endpoint)
                    # then: a rejected result must not become a successful cache hit
                    self.assertEqual(response.status_code, 502)
                    self.assertEqual(response.text, 'Invalid elevation profile response\n')

    def test_italian_point_overrides_old_cached_ign_null(self):
        with closing(sqlite3.connect(self.service.ELEVATION_DB)) as db:
            db.execute('INSERT INTO elevations (lat_e5, lon_e5, elevation_m) VALUES (?, ?, ?)', (4550199, 735887, None))
            db.commit()
        response = self.client.get('/elevation?lat=45.50199&lon=7.35887', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {'elevation_m': 2221, 'source': 'TINITALY 1.1'})

    def test_italian_overlay_profile_uses_local_dem_without_ign(self):
        self.service.PROFILE_URL = 'http://127.0.0.1:1/unavailable'
        response = self.client.post('/elevation-path-profile', headers=self.headers, json={
            'points': [[45.137, 7.047], [45.137, 7.055]], 'samples': 201})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json['points']), 201)
        self.assertEqual(response.json['source'], 'TINITALY 1.1')
        self.assertTrue(all(point['elevation_m'] == 1200 for point in response.json['points']))

    def test_cross_border_overlay_profile_combines_dem_and_ign(self):
        self.upstream_points = [
            {'lat': 45.137, 'lon': 7.047 - 0.347 * i / 200,
             'z': -99999 if i < 40 else 1000 + i / 2}
            for i in range(201)
        ]
        response = self.client.post('/elevation-path-profile', headers=self.headers, json={
            'points': [[45.137, 7.047], [45.137, 6.7]], 'samples': 201})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['source'], 'IGN RGE ALTI + TINITALY 1.1')
        self.assertEqual(response.json['points'][0]['elevation_m'], 1200)
        self.assertEqual(response.json['points'][150]['elevation_m'], 1075)
        self.assertEqual(response.json['points'][-1]['elevation_m'], 1100)


if __name__ == '__main__':
    unittest.main()
