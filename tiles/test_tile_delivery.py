"""Tile delivery against real temporary archives and a controlled HTTP upstream."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import sqlite3
import threading

import numpy as np
from PIL import Image
import pytest

import test_elevation_profiles as fixtures


@pytest.fixture
def service():
    fixture = fixtures.ElevationProfilesTest()
    fixture.setUp()
    app = fixture.service
    fixture.addCleanup(app.render_pool.shutdown)
    pixels = np.zeros((256, 256, 3), dtype=np.uint8)
    pixels[:, :, 0] = np.arange(256, dtype=np.uint8)
    pixels[:, :, 1] = np.arange(256, dtype=np.uint8)[:, None]
    buf = io.BytesIO()
    Image.fromarray(pixels).save(buf, format='JPEG')
    fixture.jpeg = buf.getvalue()
    with closing(sqlite3.connect(app.SORBETTO_ARCHIVES[0][0])) as db:
        db.execute('CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)')
        db.execute('INSERT INTO tiles VALUES (14, 8528, ?, ?)', (2**14 - 1 - 5938, fixture.jpeg))
        db.commit()
    yield fixture
    fixture.doCleanups()


def test_italian_layers_preserve_source_pixels_and_cache_the_render(service):
    expected = np.asarray(Image.open(io.BytesIO(service.jpeg)).convert('RGBA'))
    for layer in ('topo', 'topo-slopes'):
        url = f'/{layer}/14/8528/5938.png'
        response = service.client.get(url, headers=service.headers)
        assert response.status_code == 200
        assert response.headers['X-Tile-Cache'] == 'MISS'
        assert np.array_equal(np.asarray(Image.open(io.BytesIO(response.data)).convert('RGBA')), expected)
        repeat = service.client.get(url, headers=service.headers)
        assert repeat.headers['X-Tile-Cache'] == 'HIT'
        assert repeat.data == response.data
    assert service.client.get(url).status_code == 401


def test_alpinequest_tile_is_preblended_at_maps_product_opacity(service):
    import math
    app = service.service
    z, lat, lon = 14, 45.5, 6.5
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z)
    base_path = app.DATA / f'sources/ign/{z}/{x}/{y}.jpg'
    slope_path = app.DATA / f'sources/slopes/{z}/{x}/{y}.png'
    base_path.parent.mkdir(parents=True, exist_ok=True)
    slope_path.parent.mkdir(parents=True, exist_ok=True)
    base_path.write_bytes(service.jpeg)
    slope = np.zeros((256, 256, 4), dtype=np.uint8)
    slope[:, :, :3] = (255, 0, 0)
    slope[:, :, 3] = 255
    Image.fromarray(slope).save(slope_path, format='PNG')
    app.FETCH_ENABLED = False

    base_response = service.client.get(f'/topo/{z}/{x}/{y}.png', headers=service.headers)
    full_response = service.client.get(f'/topo-slopes-full/{z}/{x}/{y}.png', headers=service.headers)
    aqx_response = service.client.get(f'/topo-slopes/{z}/{x}/{y}.png', headers=service.headers)
    assert base_response.status_code == full_response.status_code == aqx_response.status_code == 200
    base = Image.open(io.BytesIO(base_response.data)).convert('RGBA')
    full = Image.open(io.BytesIO(full_response.data)).convert('RGBA')
    actual = Image.open(io.BytesIO(aqx_response.data)).convert('RGBA')
    expected = Image.blend(base, full, 0.4)
    assert np.array_equal(np.asarray(actual), np.asarray(expected))
    assert not np.array_equal(np.asarray(actual), np.asarray(base))
    assert not np.array_equal(np.asarray(actual), np.asarray(full))


def test_local_render_finishes_while_an_upstream_download_is_waiting(service):
    entered, release = threading.Event(), threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            entered.set()
            if not release.wait(5):
                self.send_error(504)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'image/jpeg')
            self.end_headers()
            self.wfile.write(service.jpeg)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    service.service.IGN_TEMPLATE = f'http://127.0.0.1:{server.server_port}/{{$z}}/{{$x}}/{{$y}}'
    service.service.FETCH_INTERVAL = 0
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            slow = pool.submit(service.service.app.test_client().get,
                               '/topo/14/8280/5861.png', headers=service.headers)
            try:
                assert entered.wait(2), 'fixture download did not start'
                local = pool.submit(service.service.app.test_client().get,
                                    '/topo/14/8528/5938.png', headers=service.headers)
                response = local.result(timeout=1)
                assert response.status_code == 200
                assert response.headers['X-Tile-Cache'] == 'MISS'
                assert not slow.done(), 'upstream fixture stopped waiting unexpectedly'
            finally:
                release.set()
            assert slow.result(timeout=2).status_code == 200
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        worker.join()


def test_viewport_prefetch_archives_and_renders_a_neighbor_before_it_is_visited(service):
    app = service.service
    slope = io.BytesIO()
    Image.new('RGBA', (256, 256)).save(slope, format='PNG')

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            image = slope.getvalue() if self.path.startswith('/slopes/') else service.jpeg
            self.send_response(200)
            self.send_header('Content-Type', 'image/png' if self.path.startswith('/slopes/') else 'image/jpeg')
            self.end_headers()
            self.wfile.write(image)

        def log_message(self, *_args):
            pass

    upstream = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    upstream_thread.start()
    app.IGN_TEMPLATE = f'http://127.0.0.1:{upstream.server_port}/ign/{{$z}}/{{$x}}/{{$y}}'
    app.SLOPES_TEMPLATE = f'http://127.0.0.1:{upstream.server_port}/slopes/{{$z}}/{{$x}}/{{$y}}'
    app.FETCH_INTERVAL = 0
    target = app.CACHE / 'topo/14/8282/5861.png'
    original = app.DATA / 'sources/ign/14/8282/5861.jpg'
    assert not target.exists() and not original.exists()
    try:
        response = service.client.post('/prefetch', headers=service.headers,
                                       json={'z': 14, 'x0': 8280, 'x1': 8280,
                                             'y0': 5861, 'y1': 5861, 'dx': 1, 'dy': 0})
        assert response.status_code == 202
        with app.prefetch_condition:
            assert app.prefetch_condition.wait_for(target.is_file, timeout=8)
        assert original.is_file()
        cached = service.client.get('/topo/14/8282/5861.png', headers=service.headers)
        assert cached.status_code == 200
        assert cached.headers['X-Tile-Cache'] == 'HIT'
        assert service.client.post('/prefetch', json={}).status_code == 401
    finally:
        with app.prefetch_condition:
            app.prefetch_stopping = True
            app.prefetch_pending.clear()
            app.prefetch_condition.notify_all()
        for thread in app.prefetch_threads:
            thread.join(timeout=5)
        upstream.shutdown()
        upstream.server_close()
        upstream_thread.join()


def test_new_view_discards_unstarted_tiles_from_the_previous_prefetch(service):
    app = service.service
    started, release = threading.Event(), threading.Event()

    def render(layer, z, x, y):
        if x == 8282 and y == 5861:
            started.set()
            assert release.wait(5)
        path = app.CACHE / layer / str(z) / str(x) / f'{y}.png'
        app.atomic_write(path, b'prefetched')
        return b'prefetched', 'MISS'

    app.render_local_png = render
    old = {'z': 14, 'x0': 8280, 'x1': 8280, 'y0': 5861, 'y1': 5861, 'dx': 1, 'dy': 0}
    new = {**old, 'x0': 8290, 'x1': 8290}
    try:
        assert service.client.post('/prefetch', headers=service.headers, json=old).status_code == 202
        assert started.wait(2)
        assert service.client.post('/prefetch', headers=service.headers, json=new).status_code == 202
        release.set()
        new_neighbor = app.CACHE / 'topo/14/8292/5861.png'
        with app.prefetch_condition:
            assert app.prefetch_condition.wait_for(new_neighbor.is_file, timeout=5)
        assert not (app.CACHE / 'topo/14/8282/5860.png').exists()
    finally:
        release.set()
        with app.prefetch_condition:
            app.prefetch_stopping = True
            app.prefetch_pending.clear()
            app.prefetch_condition.notify_all()
        for thread in app.prefetch_threads:
            thread.join(timeout=5)


@pytest.mark.parametrize('unchanged', [True, False])
def test_old_italian_render_is_reused_only_when_every_pixel_matches(service, unchanged):
    old = service.service.CACHE_ROOT / ('f' * 16) / 'topo/14/8528/5938.png'
    old.parent.mkdir(parents=True)
    image = Image.open(io.BytesIO(service.jpeg)).convert('RGBA')
    if not unchanged:
        image.putpixel((0, 0), (255, 0, 255, 255))
    image.save(old, format='PNG', compress_level=9)
    response = service.client.get('/topo/14/8528/5938.png', headers=service.headers)
    assert response.status_code == 200
    assert response.headers['X-Tile-Cache'] == ('REUSED' if unchanged else 'MISS')
    expected = Image.open(io.BytesIO(service.jpeg)).convert('RGBA')
    actual = Image.open(io.BytesIO(response.data)).convert('RGBA')
    assert np.array_equal(np.asarray(actual), np.asarray(expected))
    if unchanged:
        assert response.data == old.read_bytes()


def test_concurrent_corsica_renders_preserve_source_pixels(service):
    app = service.service
    coordinates = [(14, x, y) for x in range(8610, 8614) for y in range(6063, 6067)]
    for z, x, y in coordinates:
        target = app.DATA / f'sources/ign/{z}/{x}/{y}.jpg'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(service.jpeg)
    expected = np.asarray(Image.open(io.BytesIO(service.jpeg)).convert('RGBA'))
    ready = threading.Barrier(len(coordinates))

    def render(coordinate):
        ready.wait(timeout=10)
        return np.asarray(app.render('topo', *coordinate, local_only=True))

    with ThreadPoolExecutor(max_workers=len(coordinates)) as pool:
        results = list(pool.map(render, coordinates))
    for result in results:
        assert np.array_equal(result, expected)


@pytest.mark.parametrize('z,lat,lon', [(14, 42.65, .65), (8, 40.4, -3.7),
                                        (14, 39.6, 2.8), (14, 28.27, -16.64)])
def test_spanish_topo_uses_archived_ign_spain_pixels_without_french_slopes(service, z, lat, lon):
    # given: Spanish mainland/island tiles exist locally, and upstream is disabled
    import math
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z)
    app = service.service
    target = app.DATA / f'sources/ign-es/{z}/{x}/{y}.jpg'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(service.jpeg)
    app.FETCH_ENABLED = False
    expected = np.asarray(Image.open(io.BytesIO(service.jpeg)).convert('RGBA'))
    # when: both base-map modes render the same Spanish topography
    for layer in ('topo', 'topo-slopes'):
        response = service.client.get(f'/{layer}/{z}/{x}/{y}.png', headers=service.headers)
        # then: preserve the original pixels and cache the result
        assert response.status_code == 200
        assert np.array_equal(np.asarray(Image.open(io.BytesIO(response.data)).convert('RGBA')), expected)
        repeat = service.client.get(f'/{layer}/{z}/{x}/{y}.png', headers=service.headers)
        assert repeat.headers['X-Tile-Cache'] == 'HIT'


def test_spanish_tile_download_uses_mtn_wmts_and_archives_the_original(service):
    from urllib.parse import parse_qs, urlsplit
    app = service.service
    queries = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            queries.append(parse_qs(urlsplit(self.path).query))
            self.send_response(200)
            self.send_header('Content-Type', 'image/jpeg')
            self.end_headers()
            self.wfile.write(service.jpeg)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    app.SPAIN_TEMPLATE = app.SPAIN_TEMPLATE.replace('https://www.ign.es/wmts/mapa-raster',
                                                   f'http://127.0.0.1:{server.server_port}/wmts')
    app.FETCH_INTERVAL = 0
    try:
        # when: the first Spanish tile is fetched using the official WMTS parameters
        response = service.client.get('/topo/14/8221/6042.png', headers=service.headers)
        assert response.status_code == 200
        assert queries == [{'SERVICE':['WMTS'],'REQUEST':['GetTile'],'VERSION':['1.0.0'],
                            'LAYER':['MTN'],'STYLE':['default'],'FORMAT':['image/jpeg'],
                            'TILEMATRIXSET':['GoogleMapsCompatible'],'TILEMATRIX':['14'],
                            'TILECOL':['8221'],'TILEROW':['6042']}]
        # then: the immutable original supports another rendering without network access
        assert (app.DATA / 'sources/ign-es/14/8221/6042.jpg').read_bytes() == service.jpeg
        app.FETCH_ENABLED = False
        assert service.client.get('/topo-slopes/14/8221/6042.png', headers=service.headers).status_code == 200
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


@pytest.mark.parametrize('z', [8, 12])
def test_pyrenees_tile_keeps_spanish_and_french_pixels_on_their_own_sides(service, z):
    import math
    app = service.service
    x = int((-.75 + 180) / 360 * 2**z)
    y = int((1 - math.asinh(math.tan(math.radians(42.98))) / math.pi) / 2 * 2**z)
    colors = {'ign': (20,180,40), 'ign-es': (180,30,20)}
    for source, color in colors.items():
        buf = io.BytesIO()
        Image.new('RGB', (256,256), color).save(buf, format='JPEG')
        target = app.DATA / f'sources/{source}/{z}/{x}/{y}.jpg'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(buf.getvalue())
        colors[source] = np.asarray(Image.open(io.BytesIO(buf.getvalue())).convert('RGBA'))
    app.FETCH_ENABLED = False
    # when: a tile straddles the Pyrenees at overview or detailed zoom
    response = service.client.get(f'/topo/{z}/{x}/{y}.png', headers=service.headers)
    assert response.status_code == 200
    pixels = np.asarray(Image.open(io.BytesIO(response.data)).convert('RGBA'))
    lon = (x + (np.arange(256) + .5) / 256) / 2**z * 360 - 180
    lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (y + (np.arange(256) + .5) / 256) / 2**z))))
    xx, yy = np.meshgrid(lon, lat)
    spanish = app.contains_xy(app.SPAIN, xx, yy)
    french = app.contains_xy(app.FRANCE, xx, yy) & ~spanish
    # then: no whole-tile source switch or spill over the national border
    assert spanish.any() and french.any()
    assert np.array_equal(pixels[spanish], colors['ign-es'][spanish])
    assert np.array_equal(pixels[french], colors['ign'][french])


def test_italian_border_uses_sorbetto_despite_maritime_buffer(service):
    import math
    app = service.service
    z, lon = 13, 7.54
    italian_lat, french_lat = 44.148, 44.14
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - math.asinh(math.tan(math.radians(italian_lat))) / math.pi) / 2 * 2**z)
    ign = io.BytesIO()
    sorbetto = io.BytesIO()
    Image.new('RGB', (256, 256), (220, 40, 40)).save(ign, format='JPEG')
    Image.new('RGB', (256, 256), (40, 40, 220)).save(sorbetto, format='JPEG')
    target = app.DATA / f'sources/ign/{z}/{x}/{y}.jpg'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(ign.getvalue())
    with closing(sqlite3.connect(app.SORBETTO_ARCHIVES[0][0])) as db:
        db.execute('INSERT INTO tiles VALUES (?, ?, ?, ?)',
                   (z, x, 2**z - 1 - y, sorbetto.getvalue()))
        db.commit()
    slope = app.DATA / f'sources/slopes/{z}/{x}/{y}.png'
    slope.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGBA', (256, 256), (255, 0, 0, 255)).save(slope)
    app.FETCH_ENABLED = False

    response = service.client.get(f'/topo/{z}/{x}/{y}.png', headers=service.headers)
    slope_response = service.client.get(f'/slopes-full/{z}/{x}/{y}.png', headers=service.headers)
    product_response = service.client.get(f'/topo-slopes-full/{z}/{x}/{y}.png', headers=service.headers)
    assert response.status_code == slope_response.status_code == product_response.status_code == 200
    pixels = Image.open(io.BytesIO(response.data)).convert('RGBA')
    slopes = Image.open(io.BytesIO(slope_response.data)).convert('RGBA')
    product = Image.open(io.BytesIO(product_response.data)).convert('RGBA')
    source_pixels = {
        'italian': Image.open(io.BytesIO(sorbetto.getvalue())).convert('RGBA'),
        'french': Image.open(io.BytesIO(ign.getvalue())).convert('RGBA'),
    }
    for side, lat in (('italian', italian_lat), ('french', french_lat)):
        px = int(((lon + 180) / 360 * 2**z - x) * 256)
        py = int(((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z - y) * 256)
        assert pixels.getpixel((px, py)) == source_pixels[side].getpixel((px, py))
        if side == 'italian':
            assert slopes.getpixel((px, py))[3] == 0
            assert product.getpixel((px, py)) == pixels.getpixel((px, py))


def test_swiss_border_uses_swisstopo_and_swiss_slopes_despite_maritime_buffer(service):
    import math
    app = service.service
    z, lat, lon = 13, 46.14253, 6.0329
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z)
    px = int(((lon + 180) / 360 * 2**z - x) * 256)
    py = int(((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z - y) * 256)
    for source, color in (('ign', (220, 40, 40)), ('swisstopo', (40, 40, 220))):
        buf = io.BytesIO()
        Image.new('RGB', (256, 256), color).save(buf, format='JPEG')
        target = app.DATA / f'sources/{source}/{z}/{x}/{y}.jpg'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(buf.getvalue())
        if source == 'swisstopo':
            swiss_pixel = Image.open(io.BytesIO(buf.getvalue())).convert('RGBA').getpixel((px, py))
    slope = app.DATA / f'sources/slopes/{z}/{x}/{y}.png'
    slope.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGBA', (256, 256), (255, 0, 0, 255)).save(slope)
    swiss_slope = app.DATA / f'sources/swiss-slopes/{z}/{x}/{y}.png'
    swiss_slope.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGBA', (256, 256), (0, 255, 0, 255)).save(swiss_slope)
    app.FETCH_ENABLED = False

    base = service.client.get(f'/topo/{z}/{x}/{y}.png', headers=service.headers)
    slopes = service.client.get(f'/slopes-full/{z}/{x}/{y}.png', headers=service.headers)
    product = service.client.get(f'/topo-slopes-full/{z}/{x}/{y}.png', headers=service.headers)
    assert base.status_code == slopes.status_code == product.status_code == 200
    base_pixel = Image.open(io.BytesIO(base.data)).convert('RGBA').getpixel((px, py))
    slope_pixel = Image.open(io.BytesIO(slopes.data)).convert('RGBA').getpixel((px, py))
    product_pixel = Image.open(io.BytesIO(product.data)).convert('RGBA').getpixel((px, py))
    assert base_pixel == swiss_pixel
    assert slope_pixel == (0, 255, 0, 255)
    assert product_pixel != base_pixel
    assert product_pixel[0] < base_pixel[0]
    assert product_pixel[1] == base_pixel[1]
    assert product_pixel[2] < base_pixel[2]


@pytest.mark.parametrize('lat,lon,source', [
    (44.148, 7.54, 'igm-it'),
    (46.14253, 6.0329, 'swisstopo'),
])
def test_border_overview_uses_neighboring_country_source_despite_maritime_buffer(
        service, lat, lon, source):
    import math
    app = service.service
    z = 11
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z)
    px = int(((lon + 180) / 360 * 2**z - x) * 256)
    py = int(((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z - y) * 256)
    for tile_source, color in (('ign', (220, 40, 40)), (source, (40, 40, 220))):
        suffix = 'png' if tile_source == 'igm-it' else 'jpg'
        buf = io.BytesIO()
        Image.new('RGB', (256, 256), color).save(buf, format=suffix.upper().replace('JPG', 'JPEG'))
        target = app.DATA / f'sources/{tile_source}/{z}/{x}/{y}.{suffix}'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(buf.getvalue())
        if tile_source == source:
            expected = Image.open(io.BytesIO(buf.getvalue())).convert('RGBA').getpixel((px, py))
    app.FETCH_ENABLED = False

    response = service.client.get(f'/topo/{z}/{x}/{y}.png', headers=service.headers)
    assert response.status_code == 200
    assert Image.open(io.BytesIO(response.data)).convert('RGBA').getpixel((px, py)) == expected


@pytest.mark.parametrize('lat,lon,neighbor', [
    (45.8344503, 6.8687909, 'sorbetto'),
    (47.025191, 6.6571767, 'swisstopo'),
])
def test_french_pixels_keep_ign_where_national_contours_overlap(service, lat, lon, neighbor):
    import math
    app = service.service
    z = 14
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z)
    px = int(((lon + 180) / 360 * 2**z - x) * 256)
    py = int(((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z - y) * 256)
    ign = io.BytesIO()
    other = io.BytesIO()
    Image.new('RGB', (256, 256), (220, 40, 40)).save(ign, format='JPEG')
    Image.new('RGB', (256, 256), (40, 40, 220)).save(other, format='JPEG')
    target = app.DATA / f'sources/ign/{z}/{x}/{y}.jpg'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(ign.getvalue())
    if neighbor == 'sorbetto':
        with closing(sqlite3.connect(app.SORBETTO_ARCHIVES[0][0])) as db:
            db.execute('INSERT INTO tiles VALUES (?, ?, ?, ?)',
                       (z, x, 2**z - 1 - y, other.getvalue()))
            db.commit()
    else:
        target = app.DATA / f'sources/swisstopo/{z}/{x}/{y}.jpg'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(other.getvalue())
    app.FETCH_ENABLED = False

    response = service.client.get(f'/topo/{z}/{x}/{y}.png', headers=service.headers)
    assert response.status_code == 200
    expected = Image.open(io.BytesIO(ign.getvalue())).convert('RGBA').getpixel((px, py))
    assert Image.open(io.BytesIO(response.data)).convert('RGBA').getpixel((px, py)) == expected


@pytest.mark.parametrize('lat,lon,neighbor', [
    (44.22676578733046, 7.04448938369751, 'sorbetto'),
    (46.30948482766312, 6.2413716316223145, 'swisstopo'),
])
def test_border_disagreement_gap_uses_neighbor_map_without_french_slopes(
        service, lat, lon, neighbor):
    import math
    app = service.service
    z = 15
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z)
    px = int(((lon + 180) / 360 * 2**z - x) * 256)
    py = int(((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z - y) * 256)
    ign = io.BytesIO()
    other = io.BytesIO()
    Image.new('RGB', (256, 256), (220, 40, 40)).save(ign, format='JPEG')
    Image.new('RGB', (256, 256), (40, 40, 220)).save(other, format='JPEG')
    target = app.DATA / f'sources/ign/{z}/{x}/{y}.jpg'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(ign.getvalue())
    if neighbor == 'sorbetto':
        with closing(sqlite3.connect(app.SORBETTO_ARCHIVES[0][0])) as db:
            db.execute('INSERT INTO tiles VALUES (?, ?, ?, ?)',
                       (z, x, 2**z - 1 - y, other.getvalue()))
            db.commit()
    else:
        target = app.DATA / f'sources/swisstopo/{z}/{x}/{y}.jpg'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(other.getvalue())
        swiss_slope = app.DATA / f'sources/swiss-slopes/{z}/{x}/{y}.png'
        swiss_slope.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGBA', (256, 256), (0, 255, 0, 255)).save(swiss_slope)
    slope = app.DATA / f'sources/slopes/{z}/{x}/{y}.png'
    slope.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGBA', (256, 256), (255, 0, 0, 255)).save(slope)
    app.FETCH_ENABLED = False

    base = service.client.get(f'/topo/{z}/{x}/{y}.png', headers=service.headers)
    slopes = service.client.get(f'/slopes-full/{z}/{x}/{y}.png', headers=service.headers)
    assert base.status_code == slopes.status_code == 200
    expected = Image.open(io.BytesIO(other.getvalue())).convert('RGBA').getpixel((px, py))
    assert Image.open(io.BytesIO(base.data)).convert('RGBA').getpixel((px, py)) == expected
    slope_pixel = Image.open(io.BytesIO(slopes.data)).convert('RGBA').getpixel((px, py))
    assert slope_pixel == ((0, 255, 0, 255) if neighbor == 'swisstopo' else (0, 0, 0, 0))


@pytest.mark.parametrize('lat,lon', [
    (45.9863, 7.55),       # Col Collon
    (46.500959, 9.447315),  # Wider disagreement near Splügen
])
def test_swiss_italian_border_gap_uses_italian_map(service, lat, lon):
    import math
    app = service.service
    z = 16
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z)
    px = int(((lon + 180) / 360 * 2**z - x) * 256)
    py = int(((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z - y) * 256)
    for source, color, suffix in (('swisstopo', (40, 40, 220), 'jpg'),
                                   ('igm-it', (220, 40, 40), 'png')):
        target = app.DATA / f'sources/{source}/{z}/{x}/{y}.{suffix}'
        target.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (256, 256), color).save(target)
    app.FETCH_ENABLED = False

    response = service.client.get(f'/topo/{z}/{x}/{y}.png', headers=service.headers)
    assert response.status_code == 200
    pixel = Image.open(io.BytesIO(response.data)).convert('RGBA').getpixel((px, py))
    assert pixel == (220, 40, 40, 255)


@pytest.mark.parametrize('z,lat,lon', [(14,46.55,11.85),(14,42.47,13.56),
                                        (14,37.75,15),(9,40,9),(14,44.3,7.5)])
def test_italian_gap_uses_archived_igm_topography_for_both_map_modes(service, z, lat, lon):
    # given: a missing Sorbetto tile, including islands, overview and an archive hole
    import math
    app = service.service
    x = int((lon + 180) / 360 * 2**z)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**z)
    target = app.DATA / f'sources/igm-it/{z}/{x}/{y}.png'
    target.parent.mkdir(parents=True, exist_ok=True)
    igm_png = io.BytesIO()
    Image.open(io.BytesIO(service.jpeg)).convert('RGB').save(igm_png, format='PNG')
    target.write_bytes(igm_png.getvalue())
    app.FETCH_ENABLED = False
    expected = np.asarray(Image.open(io.BytesIO(service.jpeg)).convert('RGBA')).copy()
    lon_grid = (x + (np.arange(256) + .5) / 256) / 2**z * 360 - 180
    lat_grid = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (y + (np.arange(256) + .5) / 256) / 2**z))))
    xx, yy = np.meshgrid(lon_grid, lat_grid)
    inside = app.contains_xy(app.ITALY, xx, yy)
    expected[~inside] = 0
    # when / then: preserve national pixels and clip islands at their coastline
    for layer in ('topo','topo-slopes'):
        response = service.client.get(f'/{layer}/{z}/{x}/{y}.png', headers=service.headers)
        assert response.status_code == 200
        assert np.array_equal(np.asarray(Image.open(io.BytesIO(response.data)).convert('RGBA')), expected)
        assert service.client.get(f'/{layer}/{z}/{x}/{y}.png', headers=service.headers).headers['X-Tile-Cache'] == 'HIT'


def test_snow_tile_route_authentication_validation_and_rendered_amounts(service, tmp_path, monkeypatch):
    import json
    import rasterio
    from rasterio.transform import from_bounds
    from rasterio.warp import transform_bounds
    import snow_tiles

    app = service.service
    root = tmp_path/'snow'
    stripe = root/'stripe-08'
    stripe.mkdir(parents=True)
    coverage = {'start':'2026-11-11T10:00:00Z','end':'2026-11-12T10:00:00Z'}
    (root/'coverage.json').write_text(json.dumps(coverage))
    monkeypatch.setattr(snow_tiles.archive,'FRANCE_ROOT',root)
    snow_tiles.snow_png.cache_clear()
    snow_tiles._snow_grid.cache_clear()
    z,x,y = 14,8505,5838
    transform = app.tile_transform(12,x//4,y//4)
    from rasterio.transform import array_bounds
    west,south,east,north = transform_bounds('EPSG:3857','EPSG:4326',*array_bounds(256,256,transform))
    # Tile at the Mont-Blanc test latitude, with snow on the left only.
    with rasterio.open(stripe/'event_20261112T100000Z.tif','w',driver='GTiff',width=8,height=8,count=1,dtype='uint32',crs='EPSG:4326',transform=from_bounds(west,south,east,north,8,8),nodata=0) as ds:
        values=np.zeros((8,8),dtype=np.uint32)
        values[:,:3]=200
        ds.write(values,1)
    url=f'/snow-range/{z}/{x}/{y}.png?source=france&from=2026-11-11T10:00:00Z&to=2026-11-12T10:00:00Z'
    assert service.client.get(url).status_code == 401
    for invalid in [url+'&from=2026-11-11T10:00:00Z',url.replace('source=france','source=other'),url.replace('2026-11-12T10:00:00Z','2026-11-10T10:00:00Z')]:
        assert service.client.get(invalid,headers=service.headers).status_code == 400
    class RadarQueueUnavailable:
        def acquire(self):
            raise AssertionError('snow must not enter the radar render queue')
    monkeypatch.setattr(app,'radar_render_slots',RadarQueueUnavailable())
    response = service.client.get(url,headers=service.headers)
    assert response.status_code == 200
    rgba=np.asarray(Image.open(io.BytesIO(response.data)).convert('RGBA'))
    assert rgba[:,:120,3].any()
    assert not rgba[:,140:,3].any()
    assert service.client.get(url,headers={**service.headers,'If-None-Match':response.headers['ETag']}).status_code == 304


def test_aqx_access_revokes_cached_and_conditional_tiles_without_affecting_other_users(service, monkeypatch, tmp_path):
    import aqx_access
    import aqx_metrics
    monkeypatch.setattr(aqx_metrics, 'usage', aqx_metrics.Metrics())
    monkeypatch.setattr(aqx_access, 'DB_PATH', tmp_path / 'access.sqlite')
    aqx_access.initialize()
    legacy = 'legacy-pixel-' * 5
    aqx_access.import_legacy(legacy)
    personal = aqx_access.issue('Camille')
    other = aqx_access.issue('Other')
    url = '/topo/14/8528/5938.png'
    headers = {'Authorization': f'Bearer {personal}', 'X-B8N-Application': 'maps', 'X-Forwarded-For': '1.2.3.4, 203.0.113.42'}
    first = service.client.get(url, headers=headers)
    assert first.status_code == 200
    repeat = service.client.get(url, headers=headers)
    assert repeat.status_code == 200 and repeat.headers['X-Tile-Cache'] == 'HIT'
    aqx_metrics.usage.flush_metadata()
    row = next(row for row in aqx_access.list_accesses() if row['name'] == 'Camille')
    assert row['first_used_at'] and row['last_used_at']
    metrics = service.client.get('/_internal/metrics', headers=service.headers)
    assert metrics.status_code == 200
    assert f'key_id="{row["id"]}",application="unknown",layer="topo",outcome="success"}} 2' in metrics.text
    assert service.client.get('/_internal/metrics', headers=headers).status_code == 403
    assert row['last_ip'] == '203.0.113.42'
    ipv6 = service.client.get(url, headers={**headers, 'X-Forwarded-For': '2001:db8::5'})
    assert ipv6.status_code == 200
    aqx_metrics.usage.flush_metadata()
    assert next(access for access in aqx_access.list_accesses() if access['id'] == row['id'])['last_ip'] == '2001:db8::5'
    aqx_access.set_enabled(row['id'], False)
    assert service.client.get(url, headers=headers).status_code == 401
    assert service.client.get(url, headers={**headers, 'If-None-Match': repeat.headers['ETag']}).status_code == 401
    assert service.client.get(url, headers={'Authorization': f'Bearer {other}'}).status_code == 200
    assert service.client.get(url, headers={'Authorization': f'Bearer {legacy}'}).status_code == 200
    # Service requests never contribute to personal metrics.
    assert service.client.get(url, headers=service.headers).status_code == 200
    aqx_metrics.usage.flush_metadata()
    pixel = next(row for row in aqx_access.list_accesses() if row['name'] == 'Imported device')
    assert pixel['first_used_at']
    aqx_access.set_enabled(pixel['id'], False)
    assert service.client.get(url, headers={'Authorization': f'Bearer {legacy}'}).status_code == 401
    assert service.client.get(url, headers=service.headers).status_code == 200
    monkeypatch.setattr(aqx_access, 'DB_PATH', tmp_path / 'missing.sqlite')
    assert service.client.get(url, headers={'Authorization': f'Bearer {other}'}).status_code == 401
    assert service.client.get(url, headers=service.headers).status_code == 200


def test_aqx_metrics_use_detected_client_or_issued_format_without_version_cardinality(service, monkeypatch, tmp_path):
    import aqx_access
    import aqx_metrics
    monkeypatch.setattr(aqx_access, 'DB_PATH', tmp_path / 'access.sqlite')
    monkeypatch.setattr(aqx_metrics, 'usage', aqx_metrics.Metrics())
    aqx_access.initialize()
    personal = aqx_access.issue('Cartograph client', 'cartograph')
    headers = {'Authorization': f'Bearer {personal}'}
    url = '/topo/14/8528/5938.png'
    assert service.client.get(url, headers=headers).status_code == 200
    detected = service.client.get(url, headers={**headers, 'User-Agent': 'AlpineQuest/2.3.4 Android'})
    assert detected.status_code == 200
    text = service.client.get('/_internal/metrics', headers=service.headers).text
    assert 'application="cartograph",layer="topo",outcome="success"} 1' in text
    assert 'application="alpinequest",layer="topo",outcome="success"} 1' in text
    assert 'client_version="2.3.4",source="user_agent"} 1' in text
    assert all('client_version' not in line for line in text.splitlines() if line.startswith('aqx_geo_'))
    with aqx_access.connect() as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='usage_daily'").fetchone() is None


def test_real_remote_fetch_is_distinct_from_local_source_and_render_cache(service, monkeypatch):
    import aqx_metrics
    monkeypatch.setattr(aqx_metrics,'usage',aqx_metrics.Metrics())
    app=service.service
    requests=[]
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header('Content-Type','image/jpeg')
            self.end_headers()
            self.wfile.write(service.jpeg)
        def log_message(self,*_): pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    app.IGN_TEMPLATE=f'http://127.0.0.1:{server.server_port}/{{$z}}/{{$x}}/{{$y}}'
    app.FETCH_INTERVAL=0
    url='/topo/14/8282/5861.png'
    headers={**service.headers,'X-B8N-Application':'maps'}
    try:
        remote=service.client.get(url,headers=headers)
        assert remote.status_code==200 and remote.headers['X-Tile-Source']=='remote'
        assert len(requests)==1
        assert aqx_metrics.usage.upstream_counts[('ign','maps','success')]==1
        # Re-rendering with the archived original is a MISS without remote I/O.
        (app.CACHE/'topo/14/8282/5861.png').unlink()
        local=service.client.get(url,headers=headers)
        assert local.status_code==200 and local.headers['X-Tile-Source']=='local'
        assert local.headers['X-Tile-Cache']=='MISS'
        hit=service.client.get(url,headers=headers)
        assert hit.headers['X-Tile-Cache']=='HIT' and hit.headers['X-Tile-Source']=='local'
        assert len(requests)==1
        # Maps is counted at its client-facing edge, never twice at Tiles.
        assert aqx_metrics.usage.counts=={}
    finally:
        server.shutdown();server.server_close();worker.join()
