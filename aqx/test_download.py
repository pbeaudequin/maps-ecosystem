"""Exercise the real HTTP contract using disposable credentials and a registry."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import urlencode
from xml.etree import ElementTree as ET

import aqx_access
import server


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        original = aqx_access.DB_PATH
        self.addCleanup(setattr, aqx_access, 'DB_PATH', original)
        aqx_access.DB_PATH = Path(self.temp.name) / 'access.sqlite'
        aqx_access.initialize()
        self.http = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

    def request(self, method='GET', path='/', fields=None, user='demo', admin=False, origin=None):
        conn = http.client.HTTPConnection(*self.http.server_address, timeout=3)
        self.addCleanup(conn.close)
        headers = {'Remote-User': user, 'Remote-Groups': 'admins' if admin else ''}
        if origin:
            headers['Origin'] = origin
        body = None
        if fields is not None:
            body = urlencode(fields)
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        return response, response.read()

    def download(self, name='Camille <&>'):
        response, body = self.request('POST', '/download', {'name': name, 'csrf': server.csrf('demo')})
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader('Cache-Control'), 'private, no-store')
        self.assertIn('attachment', response.getheader('Content-Disposition'))
        root = ET.fromstring(body)
        source = root.find("source[@id='B8NAlpsATHMV1']")
        self.assertEqual(source.get('overscales'), '4')
        self.assertEqual(source.find('zoom-levels').get('z'), '4-15')
        pistes = root.find("source[@id='B8NSkiRunsV1']")
        self.assertEqual(pistes.get('layer'), 'true')
        self.assertEqual(pistes.find('zoom-levels').get('z'), '12-16')
        return root.find('source/zoom-levels/header').text.removeprefix('Authorization: Bearer ')

    def test_cartograph_download_and_revocation(self):
        response, body = self.request('POST', '/download', {
            'name': 'Camille · iPhone', 'format': 'cartograph', 'csrf': server.csrf('demo')})
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader('Content-Disposition'), 'attachment; filename="b8n.onlinemap"')
        self.assertEqual(response.getheader('Cache-Control'), 'private, no-store')
        definition = json.loads(body)
        self.assertEqual(definition['version'], 3)
        maps = definition['maps']
        self.assertEqual(len(maps), 3)
        self.assertEqual([m['url'] for m in maps], [
            'http://localhost:18082/topo-slopes/{z}/{x}/{y}.png',
            'http://localhost:18082/athm/{z}/{x}/{y}.png',
            'http://localhost:18082/ski-runs/{z}/{x}/{y}.png'])
        self.assertEqual([(m['minZoom'], m['maxZoom']) for m in maps], [(3, 16), (4, 15), (12, 16)])
        self.assertEqual(len({m['unique_id'] for m in maps}), 3)
        for m in maps:
            self.assertTrue(m['enable_tile_download'])
            self.assertEqual(m['projection'], 'EPSG_4326')
            self.assertEqual(m['folder_key'], definition['folders'][0]['key'])
            self.assertTrue(m['attribution'])
            self.assertEqual(maps[0]['headers'], m['headers'])
        token = maps[0]['headers'][0]['value'].removeprefix('Bearer ')
        self.assertEqual(maps[0]['headers'][0]['key'], 'Authorization')
        access_id = aqx_access.lookup(token)
        self.assertIsNotNone(access_id)
        with aqx_access.connect() as db:
            self.assertNotIn(token, str([tuple(r) for r in db.execute('SELECT * FROM accesses')]))
        other = self.download('Other')
        self.request('POST', f'/admin/{access_id}/disable', {'csrf': server.csrf('test-admin')},
                     user='test-admin', admin=True)
        self.assertIsNone(aqx_access.lookup(token))
        self.assertIsNotNone(aqx_access.lookup(other))

    def test_invalid_format_creates_no_access(self):
        response, _ = self.request('POST', '/download', {
            'name': 'Camille', 'format': 'unknown', 'csrf': server.csrf('demo')})
        self.assertEqual(response.status, 400)
        self.assertEqual(aqx_access.list_accesses(), [])

    def test_duplicate_names_across_formats_and_disabled_access(self):
        token = self.download('Camille Pixel')
        for name in ('Camille Pixel', '  camille   PIXEL  '):
            response, body = self.request('POST', '/download', {
                'name': name, 'format': 'cartograph', 'csrf': server.csrf('demo')})
            self.assertEqual(response.status, 409)
            self.assertIn('déjà utilisé'.encode(), body)
        aqx_access.set_enabled(aqx_access.lookup(token), False)
        self.assertEqual(self.request('POST', '/download', {
            'name': 'Camille Pixel', 'csrf': server.csrf('demo')})[0].status, 409)
        self.assertEqual(len(aqx_access.list_accesses()), 1)

    def test_concurrent_downloads_create_only_one_access(self):
        barrier = threading.Barrier(6)
        def download():
            conn = http.client.HTTPConnection(*self.http.server_address, timeout=10)
            try:
                barrier.wait(timeout=5)
                conn.request('POST', '/download', urlencode({
                    'name': 'Same name', 'csrf': server.csrf('demo')}),
                    {'Remote-User': 'demo', 'Content-Type': 'application/x-www-form-urlencoded'})
                response = conn.getresponse()
                response.read()
                return response.status
            finally:
                conn.close()
        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(lambda _: download(), range(6)))
        self.assertEqual(sorted(statuses), [200, 409, 409, 409, 409, 409])
        self.assertEqual(len(aqx_access.list_accesses()), 1)

    def test_admin_rename_preserves_access_and_usage(self):
        token, other = self.download('Camille'), self.download('Other')
        access_id = aqx_access.lookup(token)
        aqx_access.record_uses({access_id: (aqx_access.now(), aqx_access.now(), '203.0.113.1')})
        path = f'/admin/{access_id}/rename'
        fields = {'name': 'Camille iPhone', 'csrf': server.csrf('test-admin')}
        self.assertEqual(self.request('POST', path, fields)[0].status, 403)
        self.assertEqual(self.request('POST', path, {'name': 'Camille iPhone'},
                                     user='test-admin', admin=True)[0].status, 403)
        response, _ = self.request('POST', path, fields, user='test-admin', admin=True)
        self.assertEqual(response.status, 303)
        self.assertEqual(aqx_access.lookup(token), access_id)
        row = next(r for r in aqx_access.list_accesses() if r['id'] == access_id)
        self.assertEqual((row['name'], row['last_ip'], row['application']),
                         ('Camille iPhone', '203.0.113.1', 'alpinequest'))
        self.assertEqual(self.request('POST', path, {**fields, 'name': ' OTHER '},
                                     user='test-admin', admin=True)[0].status, 409)
        self.assertEqual(self.request('POST', path, {**fields, 'name': ' '},
                                     user='test-admin', admin=True)[0].status, 400)
        self.assertEqual(self.request('POST', '/admin/999/rename', fields,
                                     user='test-admin', admin=True)[0].status, 404)
        self.assertIsNotNone(aqx_access.lookup(other))

    def test_admin_can_delete_access_with_csrf_and_confirmation_cta(self):
        token, other = self.download('Camille'), self.download('Other')
        access_id = aqx_access.lookup(token)
        _, body = self.request(path='/admin', user='test-admin', admin=True)
        self.assertIn(f'action="/admin/{access_id}/delete"'.encode(), body)
        self.assertIn(b'confirm(', body)
        path = f'/admin/{access_id}/delete'
        fields = {'csrf': server.csrf('test-admin')}
        self.assertEqual(self.request('POST', path, fields)[0].status, 403)
        self.assertEqual(self.request('POST', path, {'csrf': 'invalid'},
                                      user='test-admin', admin=True)[0].status, 403)
        response, _ = self.request('POST', path, fields, user='test-admin', admin=True)
        self.assertEqual(response.status, 303)
        self.assertIsNone(aqx_access.lookup(token))
        self.assertNotIn(access_id, [row['id'] for row in aqx_access.list_accesses()])
        self.assertIsNotNone(aqx_access.lookup(other))
        self.assertEqual(self.request('POST', path, fields, user='test-admin', admin=True)[0].status, 404)
    def test_unique_downloads_hash_only_and_legacy_name(self):
        first, second = self.download(), self.download('Camille second')
        self.assertNotEqual(first, second)
        self.assertIsNotNone(aqx_access.lookup(first))
        aqx_access.import_legacy('old-secret' * 6)
        aqx_access.import_legacy('old-secret' * 6)
        rows = aqx_access.list_accesses()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]['name'], 'Imported device')
        self.assertTrue(all(row['first_used_at'] is None for row in rows))
        with aqx_access.connect() as db:
            serialized = str([tuple(row) for row in db.execute('SELECT * FROM accesses')])
        self.assertNotIn(first, serialized)
        self.assertNotIn(second, serialized)

    def test_no_anonymous_download_or_demo_admin(self):
        self.assertEqual(self.request(user='')[0].status, 401)
        for path in ('/admin', '/admin/', '/admin?x=1'):
            self.assertEqual(self.request(path=path)[0].status, 403)
        self.assertEqual(self.request('POST', '/admin/1/disable', {'csrf': server.csrf('demo')})[0].status, 403)
        self.assertEqual(self.request(path='/admin', user='test-admin', admin=True)[0].status, 200)

    def test_csrf_and_validation(self):
        for name in ('', '   ', 'x' * 81, 'bad\nname'):
            response, _ = self.request('POST', '/download', {'name': name, 'csrf': server.csrf('demo')})
            self.assertEqual(response.status, 400)
        self.assertEqual(self.request('POST', '/download', {'name': 'Camille'})[0].status, 403)
        self.assertEqual(self.request('POST', '/download', {'name': 'Camille', 'csrf': server.csrf('demo')}, origin='https://evil.example')[0].status, 403)
        self.assertEqual(aqx_access.list_accesses(), [])

    def test_admin_escape_and_revocation_preserve_other_access(self):
        first, second = self.download(), self.download('Other')
        access_id = aqx_access.lookup(first)
        self.assertEqual(aqx_access.lookup_details(first)['application'], 'alpinequest')
        aqx_access.record_uses({access_id: (aqx_access.now(), aqx_access.now(), None)})
        _, body = self.request(path='/admin', user='test-admin', admin=True)
        self.assertIn(b'Camille &lt;&amp;&gt;', body)
        self.assertIn(b'<table>', body)
        self.assertIn(b'Derni', body)
        self.assertNotIn(first.encode(), body)
        response, _ = self.request('POST', f'/admin/{access_id}/disable', {'csrf': server.csrf('test-admin')}, user='test-admin', admin=True)
        self.assertEqual(response.status, 303)
        self.assertIsNone(aqx_access.lookup(first))
        self.assertIsNotNone(aqx_access.lookup(second))
        self.request('POST', f'/admin/{access_id}/enable', {'csrf': server.csrf('test-admin')}, user='test-admin', admin=True)
        self.assertEqual(aqx_access.lookup(first), access_id)

    def test_health_head_missing_registry(self):
        self.assertEqual(self.request('HEAD')[1], b'')
        self.assertEqual(self.request(path='/healthz', user='')[0].status, 200)
        aqx_access.DB_PATH = Path(self.temp.name) / 'missing.sqlite'
        self.assertEqual(self.request(path='/healthz')[0].status, 503)
        self.assertEqual(self.request('POST', '/download', {'name': 'Camille', 'csrf': server.csrf('demo')})[0].status, 503)

    def test_existing_registry_migrates_without_changing_credentials(self):
        with aqx_access.connect() as db:
            db.execute('DROP TABLE accesses')
            db.execute('CREATE TABLE accesses (id INTEGER PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL, created_at TEXT NOT NULL, first_used_at TEXT, last_used_at TEXT, enabled INTEGER NOT NULL DEFAULT 1)')
            db.execute('INSERT INTO accesses(name,token_hash,created_at) VALUES(?,?,?)', ('Imported device', aqx_access.digest('old'), aqx_access.now()))
        aqx_access.initialize()
        self.assertEqual(aqx_access.lookup('old'), 1)
        self.assertIsNone(aqx_access.list_accesses()[0]['last_ip'])
        aqx_access.record_uses({1: (aqx_access.now(), aqx_access.now(), '203.0.113.1')})
        self.assertEqual(aqx_access.list_accesses()[0]['last_ip'], '203.0.113.1')
