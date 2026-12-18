"""Browser viewer; Traefik protects Maps except for capability-based GPX downloads."""
import os
import hmac
import aqx_metrics
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode, quote, urlsplit, parse_qs
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from flask import Flask, Response, abort, g, request, send_file, redirect
import qrcode
from qrcode.image.svg import SvgPathImage
import math
import json
import re
from datetime import date, datetime, timedelta
from threading import BoundedSemaphore, Lock
from functools import lru_cache
from time import monotonic, time
from zoneinfo import ZoneInfo
import bra
import avalanches
import ski_outings
import ski_archive
import sqlite3
import winter_tracks
import ski_runs
import aineva
from snapshot_cache import SnapshotCache
import trace_store
import annotation_store
from vigilance_cache import VigilanceCache
from bra_cache import LatestBraCache

app = Flask(__name__, static_url_path='/assets', static_folder=str(Path(__file__).parent / 'static'))
app.config['MAX_CONTENT_LENGTH'] = 11 * 1024 * 1024


@app.before_request
def start_observation():
    g.request_started = monotonic()
TILE_CACHE = Path(os.environ.get('TILES_CACHE_DIR', '/data/tile-cache'))
IGN_SOURCES = Path(os.environ.get('IGN_SOURCES_DIR', '/data/ign-sources'))
STRAVA_SKI_DIR = Path(os.environ.get('STRAVA_SKI_DIR', '/data/strava-ski'))
BRA_CACHE_DIR = Path(os.environ.get('BRA_CACHE_DIR', '/data/bra'))
AVALANCHE_CACHE_DIR = Path(os.environ.get('AVALANCHE_CACHE_DIR', '/data/avalanches'))
TRACE_STORE_DIR = Path(os.environ.get('TRACE_STORE_DIR', '/data/traces'))
UPSTREAM = os.environ.get('TILES_UPSTREAM', 'http://b8n-tiles:8000')
SOLAR_UPSTREAM = os.environ.get('SOLAR_UPSTREAM', 'http://b8n-solar:8000')
TOKEN = Path(os.environ.get('TILES_TOKEN_FILE', '/run/secrets/access-token')).read_text().strip()
ROUTER_UPSTREAM = os.environ.get('ROUTER_UPSTREAM', 'http://b8n-router:17777')
ROUTE_SLOTS = BoundedSemaphore(2)
SEARCH_UPSTREAM = os.environ.get('SEARCH_UPSTREAM', 'https://photon.komoot.io')
OVERPASS_KEY_FILE = os.environ.get('OVERPASS_CH_API_KEY_FILE')
OVERPASS_KEY = Path(OVERPASS_KEY_FILE).read_text().strip() if OVERPASS_KEY_FILE else None
OVERPASS_SEARCH_UPSTREAM = (
    f'https://api.overpass.ch/v1/{quote(OVERPASS_KEY, safe="")}/geocode' if OVERPASS_KEY else None
)
SEARCH_SLOTS = BoundedSemaphore(2)


def fetch_search_features(base_url, params, timeout, *, referer=None):
    headers = {'User-Agent': 'maps.example.invalid place-search', 'Accept': 'application/json'}
    if referer:
        headers['Referer'] = referer
    req = Request(f'{base_url}/api?{urlencode(params)}', headers=headers)
    with urlopen(req, timeout=timeout) as upstream:
        raw = upstream.read(200_001)
    if len(raw) > 200_000:
        raise ValueError('Search response too large')
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get('features'), list):
        raise ValueError('Invalid search response')
    return data['features']


@lru_cache(maxsize=256)
def search_places(query, lat, lon, time_bucket):
    params = {'q': query, 'limit': 12, 'lang': 'fr'}
    if lat is not None:
        params.update(lat=lat, lon=lon)
    if not SEARCH_SLOTS.acquire(blocking=False):
        abort(429)
    try:
        data = None
        if OVERPASS_SEARCH_UPSTREAM:
            try:
                data = fetch_search_features(OVERPASS_SEARCH_UPSTREAM, params, timeout=2,
                                             referer=os.getenv('MAPS_PUBLIC_ORIGIN', 'http://localhost:18080').rstrip('/') + '/')
            except (URLError, TimeoutError, ValueError, TypeError):
                pass
        if data is None:
            data = fetch_search_features(SEARCH_UPSTREAM, params, timeout=6)
        results = []
        for feature in data:
            if not isinstance(feature, dict):
                continue
            geometry, props = feature.get('geometry'), feature.get('properties')
            if not isinstance(geometry, dict) or not isinstance(props, dict):
                continue
            coords = geometry.get('coordinates')
            if not (geometry.get('type') == 'Point' and isinstance(coords, list) and len(coords) >= 2 and
                    all(type(value) in (int, float) and math.isfinite(value) for value in coords[:2]) and
                    -180 <= coords[0] <= 180 and -90 <= coords[1] <= 90):
                continue
            labels = {key: value.strip()[:160] for key, value in props.items() if isinstance(value, str)}
            name = labels.get('name') or labels.get('street') or labels.get('city')
            if not name:
                continue
            context = []
            seen = {name.casefold()}
            for key in ('city', 'county', 'state', 'country'):
                value = labels.get(key)
                if value and value.casefold() not in seen:
                    context.append(value)
                    seen.add(value.casefold())
            extra = props.get('extra')
            area = ''
            if labels.get('countrycode') == 'FR' and isinstance(extra, dict):
                area = {'7': 'Arrondissement', '8': 'Commune'}.get(str(extra.get('admin_level')), '')
            detail = ' · '.join(part for part in (area, ', '.join(context)) if part)
            if any(r['name'].casefold() == name.casefold() and r['detail'].casefold() == detail.casefold()
                   and ground_distance((r['lat'], r['lon']), (coords[1], coords[0])) <= 250
                   for r in results):
                continue
            results.append({'name': name, 'detail': detail, 'lat': coords[1], 'lon': coords[0]})
            if len(results) == 6:
                break
        return results
    finally:
        SEARCH_SLOTS.release()


latest_bra_caches = {}
latest_bra_lock = Lock()


def latest_bulletin_for_massif(code):
    with latest_bra_lock:
        cache = latest_bra_caches.get(code)
        if cache is None:
            def load():
                feature = next((feature for feature in bra.massifs(BRA_CACHE_DIR)
                                if feature['properties']['code'] == code), None)
                if not feature:
                    return {'bulletin': None}
                try:
                    return {'bulletin': bra.live_bulletin(BRA_CACHE_DIR, feature)}
                except (OSError, ValueError, KeyError, TypeError):
                    return {'bulletin': bra.latest_bulletin(BRA_CACHE_DIR, feature, date.today())}
            cache = LatestBraCache(BRA_CACHE_DIR / 'latest-live' / str(code), load)
            latest_bra_caches[code] = cache
    snapshot = cache.get()
    item = snapshot['bulletin']
    return {**item, 'cache': snapshot['cache']} if item else None


@app.get('/search')
def search():
    query = ' '.join(request.args.get('q', '').split()).casefold()
    if not 3 <= len(query) <= 120:
        return {'error': 'invalid_query'}, 400
    lat = lon = None
    if 'lat' in request.args or 'lon' in request.args:
        try:
            lat, lon = float(request.args['lat']), float(request.args['lon'])
            if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError('Invalid centre')
            lat, lon = round(lat, 3), round(lon, 3)
        except (KeyError, ValueError):
            return {'error': 'invalid_centre'}, 400
    try:
        return {'results': search_places(query, lat, lon, int(monotonic() // 600))}
    except (URLError, TimeoutError):
        return {'error': 'unavailable'}, 503
    except (ValueError, TypeError):
        return {'error': 'invalid_search'}, 502


def ground_distance(a, b):
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(math.radians(b[1]-a[1])/2)**2
    return 12742000 * math.asin(math.sqrt(min(1, h)))


@app.post('/route')
def route():
    data = request.get_json(silent=True)
    points = data.get('points') if isinstance(data, dict) else None
    if not (isinstance(points, list) and len(points) == 2 and
            all(isinstance(point, list) and len(point) == 2 and
                all(type(value) in (int, float) and math.isfinite(value) for value in point) and
                -90 <= point[0] <= 90 and -180 <= point[1] <= 180 for point in points)):
        return {'error': 'invalid_points'}, 400
    distance = ground_distance(*points)
    if distance > 100000:
        return {'error': 'too_far'}, 400
    if distance < 1:
        return {'error': 'same_point'}, 400
    query = urlencode({
        'lonlats': '|'.join(f'{lon:.6f},{lat:.6f}' for lat, lon in points),
        'profile': 'hiking-mountain', 'alternativeidx': 0, 'format': 'geojson',
    })
    if not ROUTE_SLOTS.acquire(blocking=False):
        return {'error': 'busy'}, 429
    try:
        with urlopen(f'{ROUTER_UPSTREAM}/brouter?{query}', timeout=10) as upstream:
            raw = upstream.read(2_000_001)
            if len(raw) > 2_000_000:
                return {'error': 'route_too_large'}, 422
            result = json.loads(raw)
        feature = next(feature for feature in result['features']
                       if feature['geometry']['type'] == 'LineString')
        path = [[point[1], point[0]] for point in feature['geometry']['coordinates']]
        length = float(feature['properties']['track-length'])
        if not (2 <= len(path) <= 20000 and math.isfinite(length) and 0 < length <= 200000 and
                all(all(type(value) in (int, float) and math.isfinite(value) for value in point) and
                    -90 <= point[0] <= 90 and -180 <= point[1] <= 180 for point in path)):
            return {'error': 'invalid_route'}, 502
        if max(ground_distance(points[0], path[0]), ground_distance(points[1], path[-1])) > 500:
            return {'error': 'off_network'}, 422
        return {'points': path, 'distance_m': length}
    except HTTPError as error:
        message = error.read(2048).decode(errors='replace').lower()
        if 'not found' in message and '.rd5' in message:
            return {'error': 'outside_coverage'}, 422
        if error.code >= 500 or 'timeout' in message or 'lookup version' in message:
            return {'error': 'unavailable'}, 503
        return {'error': 'no_route'}, 422
    except (URLError, TimeoutError):
        return {'error': 'unavailable'}, 503
    except (ValueError, KeyError, TypeError, IndexError, StopIteration):
        return {'error': 'invalid_route'}, 502
    finally:
        ROUTE_SLOTS.release()

@app.after_request
def headers(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Frame-Options'] = 'DENY'
    if request.endpoint in ('tile', 'preview', 'sunshine_overlay', 'terrain_tile') and response.status_code in (200, 304):
        response.headers['Cache-Control'] = 'private, max-age=86400'
        response.vary.add('Authorization')
    else:
        response.headers['Cache-Control'] = 'private, no-store'
    observation = {'event': 'request_observation', 'service': 'maps',
                   'route': request.endpoint or 'unmatched', 'status': response.status_code,
                   'duration_ms': round((monotonic() - g.request_started) * 1000, 2)}
    if request.endpoint in ('tile', 'preview'):
        observation['zoom'] = request.view_args['z']
        if request.endpoint == 'tile':
            observation['layer'] = request.view_args['layer']
        observation['cache'] = response.headers.get('X-Tile-Cache',
                                                     'LOCAL' if request.endpoint == 'preview' and response.status_code in (200, 304) else 'UNKNOWN')
    if request.endpoint in ('tile','preview','elevation','elevation_profile','elevation_path_profile',
                            'precipitation_point','radar_status','radar_point_history'):
        args = request.view_args or {}
        is_tile = request.endpoint in ('tile','preview')
        cache = None
        if is_tile:
            cache = ('maps_hit' if getattr(g,'maps_cache_hit',False) else
                     'remote' if response.headers.get('X-Tile-Source') == 'remote' else
                     'error' if response.status_code >= 400 else
                     'local_source' if request.endpoint == 'preview' else
                     'tiles_hit' if response.headers.get('X-Tile-Cache') in ('HIT','REUSED') else
                     'local_source' if response.headers.get('X-Tile-Source') == 'local' or response.headers.get('X-Tile-Cache') == 'MBTILES' else 'unknown')
        aqx_metrics.usage.record('maps', observation.get('layer',request.endpoint), response.status_code,
            response.content_length if response.content_length is not None else (response.calculate_content_length() or 0),
            aqx_metrics.coarse_cell(args.get('z'),args.get('x'),args.get('y')) if is_tile else None,
            application='maps',client_source='web',cache=cache)
    print(json.dumps(observation, separators=(',', ':')), flush=True)
    if request.endpoint not in ('usage_metrics','health'):
        aqx_metrics.usage.observe_http(monotonic() - g.request_started)
    return response

def tile_edition():
    try:
        edition = (TILE_CACHE / 'active-edition').read_text().strip()
        if len(edition) == 16 and all(c in '0123456789abcdef' for c in edition):
            return edition
    except FileNotFoundError:
        pass
    return ''


def initial_topo_readiness(edition):
    """Bounded filesystem lookups replace per-tile HTTP checks on deep links."""
    try:
        if any(len(request.args.getlist(key)) != 1 for key in ('lat', 'lon', 'z')):
            return None
        lat, lon, zoom = (float(request.args[key]) for key in ('lat', 'lon', 'z'))
        if (not all(math.isfinite(value) for value in (lat, lon, zoom)) or
                not -85 <= lat <= 85 or not -180 <= lon <= 180 or zoom not in (15, 16)):
            return None
    except (KeyError, ValueError):
        return None
    z = int(zoom)
    n = 2 ** z
    x = math.floor((lon + 180) / 360 * n) % n
    y = math.floor((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    left, top, right, bottom = max(0, x - 4), max(0, y - 4), min(n - 1, x + 4), min(n - 1, y + 4)
    ready = []
    if edition:
        root = TILE_CACHE / edition / 'topo' / str(z)
        ready = [f'{tx}:{ty}' for ty in range(top, bottom + 1) for tx in range(left, right + 1)
                 if (root / str(tx) / f'{ty}.png').is_file()]
    return {'z': z, 'bounds': [left, top, right, bottom], 'ready': ready}


def render_maps_page(filename):
    static = Path(app.static_folder)
    html = (static / filename).read_text()
    for component in ('place-search', 'radar-period-slider'):
        html = html.replace(f'<!-- {component} -->', (static / f'{component}.html').read_text(), 1)
    return html


def client_config():
    # Deployment-specific locations and labels reside outside this repository.
    config = {
        'horizonOrigin': os.getenv('HORIZON_PUBLIC_ORIGIN', 'http://localhost:18081'),
        'tilesOrigin': os.getenv('TILES_PUBLIC_ORIGIN', 'http://localhost:18082'),
        'annualPilot': None,
    }
    config_file = os.getenv('MAPS_CLIENT_CONFIG')
    if config_file:
        config.update(json.loads(Path(config_file).read_text()))
    return json.dumps(config).replace('<', '\\u003c')


@app.get('/')
def index():
    html = render_maps_page('index.html')
    edition = tile_edition()
    version = (f'<script>window.tileEdition={json.dumps(edition)};'
               f'window.topoReadiness={json.dumps(initial_topo_readiness(edition))};'
               f'window.mapsConfig={client_config()};Object.assign(window,window.mapsConfig);</script>')
    return Response(html.replace('</head>', version + '</head>', 1), mimetype='text/html')


@app.get('/meteo')
def weather_page():
    html = render_maps_page('meteo.html')
    config = f'<script>window.mapsConfig={client_config()};</script>'
    return Response(html.replace('</head>', config + '</head>', 1), mimetype='text/html')


@app.get('/_internal/metrics')
def usage_metrics():
    if not hmac.compare_digest(request.headers.get('Authorization','').encode(),('Bearer '+TOKEN).encode()):
        abort(403)
    return Response(aqx_metrics.usage.render(service='maps'),content_type='text/plain; version=0.0.4; charset=utf-8')


@app.get('/healthz')
def health():
    return {'status': 'ok'}


def trace_store_error(error):
    if isinstance(error, trace_store.InvalidTrace):
        return {'error': str(error)}, 400
    if isinstance(error, trace_store.TraceNotFound):
        return {'error': 'trace_not_found'}, 404
    if isinstance(error, trace_store.TraceConflict):
        return {'error': 'revision_conflict', 'current_revision': error.current_revision}, 409
    if isinstance(error, trace_store.TraceStoreFull):
        return {'error': 'trace_store_full'}, 507
    return {'error': 'trace_store_unavailable'}, 503


@app.route('/api/traces/<trace_id>/annotations', methods=['GET', 'PUT'])
def trace_annotations(trace_id):
    try:
        if request.method == 'GET':
            return annotation_store.get(TRACE_STORE_DIR, trace_id)
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return {'error': 'invalid_annotations'}, 400
        return annotation_store.save(TRACE_STORE_DIR, trace_id, payload.get('document'), payload.get('revision'))
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.route('/api/traces/<trace_id>/annotations/share', methods=['POST', 'DELETE'])
def share_annotations(trace_id):
    try:
        if request.method == 'DELETE':
            annotation_store.revoke(TRACE_STORE_DIR, trace_id)
            return '', 204
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return {'error': 'invalid_revision'}, 400
        return annotation_store.share(TRACE_STORE_DIR, trace_id, payload.get('revision')), 201
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.get('/s/<token>')
def shared_annotations_page(token):
    try:
        annotation_store.public(TRACE_STORE_DIR, token)
        return send_file(Path(app.static_folder) / 'annotation-share.html')
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.get('/s/<token>/data')
def shared_annotations_data(token):
    try:
        snapshot = annotation_store.public(TRACE_STORE_DIR, token)
        return {key: snapshot[key] for key in ('document', 'name', 'gpx', 'traceRevision')}
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.get('/s/<token>/gpx')
def shared_annotations_gpx(token):
    try:
        import base64
        snapshot = annotation_store.public(TRACE_STORE_DIR, token)
        return Response(base64.b64decode(snapshot['gpxBytes']), mimetype='application/gpx+xml',
                        headers={'Content-Disposition': f'attachment; filename="{snapshot["filename"]}"'})
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.get('/s/assets/<path:asset>')
def shared_annotations_asset(asset):
    # Explicit static allowlist: no private application endpoints or resources.
    if (asset in ('vendor/leaflet.js', 'vendor/leaflet.css', 'annotation-share.js', 'annotations.css') or
            (asset.startswith('annotations/') and '..' not in asset.split('/'))):
        from flask import send_from_directory
        return send_from_directory(app.static_folder, asset)
    abort(404)


@app.after_request
def annotation_response_headers(response):
    if request.path.startswith('/s/') or '/annotations' in request.path:
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return response


@app.get('/api/traces')
def list_saved_traces():
    try:
        return {'traces': trace_store.list_traces(TRACE_STORE_DIR)}
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.post('/api/traces')
def create_saved_trace():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return {'error': 'invalid_trace'}, 400
    try:
        result, created = trace_store.create(TRACE_STORE_DIR, payload.get('trace'), payload.get('client_key'))
        return result, 201 if created else 200
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.post('/api/imports')
def save_imported_gpx():
    uploaded = request.files.get('file')
    if uploaded is None:
        return {'error': 'invalid_gpx'}, 400
    try:
        result, created = trace_store.create_imported(
            TRACE_STORE_DIR, uploaded.filename, uploaded.stream.read(trace_store.MAX_GPX_BYTES + 1),
            request.form.get('client_key'))
        return result, 201 if created else 200
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.put('/api/traces/<trace_id>')
def update_saved_trace(trace_id):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return {'error': 'invalid_trace'}, 400
    try:
        result, _updated = trace_store.update(
            TRACE_STORE_DIR, trace_id, payload.get('trace'), payload.get('revision'), payload.get('operation_id'))
        return result
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.get('/api/traces/<trace_id>/preview')
def saved_trace_preview(trace_id):
    try:
        return trace_store.get_preview(TRACE_STORE_DIR, trace_id)
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.get('/api/traces/<trace_id>/model')
def saved_trace_model(trace_id):
    try:
        return trace_store.get_model(TRACE_STORE_DIR, trace_id)
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.get('/api/traces/<trace_id>/gpx')
def saved_trace_gpx(trace_id):
    try:
        data, filename = trace_store.get_gpx(TRACE_STORE_DIR, trace_id)
        return Response(data, mimetype='application/gpx+xml',
                        headers={'Content-Disposition': f'attachment; filename="{filename}"',
                                 'Cache-Control': 'private, no-store'})
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.get('/api/imports/<trace_id>/gpx')
def imported_gpx(trace_id):
    try:
        data, filename = trace_store.get_imported_gpx(TRACE_STORE_DIR, trace_id)
        return Response(data, mimetype='application/gpx+xml',
                        headers={'Content-Disposition': f'attachment; filename="{filename}"',
                                 'Cache-Control': 'private, no-store'})
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.delete('/api/traces/<trace_id>')
def delete_saved_trace(trace_id):
    try:
        trace_store.delete(TRACE_STORE_DIR, trace_id)
        annotation_store.delete(TRACE_STORE_DIR, trace_id)
        return '', 204
    except trace_store.TraceStoreError as error:
        return trace_store_error(error)


@app.post('/qr.svg')
def qr_svg():
    payload = request.get_json(silent=True)
    target = payload.get('url', '') if isinstance(payload, dict) else ''
    if not isinstance(target, str):
        abort(400)
    parsed = urlsplit(target)
    params = parse_qs(parsed.query)
    direct_gpx = bool(re.fullmatch(r'/api/traces/[A-Za-z0-9_-]{22}/gpx', parsed.path)) and not params
    compact_map = (parsed.path == '/' and {'lat', 'lon', 'z', 'owner', 'name', 'trk'}.issubset(params) and
                   params['trk'][0].startswith('~'))
    if (len(target) > 7800 or parsed.scheme not in ('http', 'https') or
            parsed.netloc.lower() != request.host.lower() or
            parsed.username or parsed.password or parsed.fragment or
            not (direct_gpx or compact_map)):
        abort(400)
    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_L, border=4, box_size=5)
    code.add_data(target)
    try:
        code.make(fit=True)
    except qrcode.exceptions.DataOverflowError:
        abort(400)
    output = BytesIO()
    code.make_image(image_factory=SvgPathImage).save(output)
    return Response(output.getvalue(), mimetype='image/svg+xml',
                    headers={'Cache-Control': 'private, no-store'})


@app.get('/alpinequest')
def alpinequest_config():
    return redirect(os.getenv('AQX_PUBLIC_URL', 'http://localhost:18084/'), code=302)


@app.get('/strava-ski')
def strava_ski_list():
    try:
        return Response((STRAVA_SKI_DIR / 'manifest.json').read_bytes(), mimetype='application/json')
    except FileNotFoundError:
        return {'error': 'strava_ski_unavailable'}, 503


@app.get('/strava-ski/overview.json')
def strava_ski_overview():
    try:
        return send_file(STRAVA_SKI_DIR / 'overview.json', mimetype='application/json')
    except FileNotFoundError:
        return {'error': 'strava_ski_unavailable'}, 503


@app.get('/strava-ski/<activity_id>.gpx')
def strava_ski_track(activity_id):
    if not re.fullmatch(r'[0-9]+', activity_id):
        abort(404)
    try:
        return send_file(STRAVA_SKI_DIR / f'{activity_id}.gpx', mimetype='application/gpx+xml')
    except FileNotFoundError:
        abort(404)


@app.post('/bra')
def avalanche_bulletins():
    data = request.get_json(silent=True)
    points = data.get('points') if isinstance(data, dict) else None
    try:
        trip_date = date.fromisoformat(data.get('date', ''))
    except (AttributeError, TypeError, ValueError):
        trip_date = None
    if not (trip_date and date(2016, 3, 1) <= trip_date <= date.today() + timedelta(days=2) and
            isinstance(points, list) and 1 <= len(points) <= 201 and
            all(isinstance(point, list) and len(point) == 2 and
                all(type(value) in (int, float) and math.isfinite(value) for value in point) and
                41 <= point[0] <= 51 and -5 <= point[1] <= 10 for point in points)):
        return {'error': 'invalid_request'}, 400
    try:
        features = bra.locate(points, bra.massifs(BRA_CACHE_DIR))
        selected_features = features[:6]
        results = []
        for feature in selected_features:
            if data.get('mode') == 'latest':
                result = latest_bulletin_for_massif(feature['properties']['code'])
            else:
                result = bra.bulletin(BRA_CACHE_DIR, feature, trip_date)
                if not result and trip_date >= date.today() - timedelta(days=1):
                    current = latest_bulletin_for_massif(feature['properties']['code'])
                    if current and current.get('valid_until', '')[:10] == trip_date.isoformat():
                        result = current
            if result and result.get('pdf_path'):
                result['pdf_url'] = f"/bra/source/{quote(result.pop('pdf_path'), safe='/')}"
            if result:
                results.append(result)
        return {'date': trip_date.isoformat(), 'mode': 'latest' if data.get('mode') == 'latest' else 'dated',
                'massifs': [feature['properties']['title'] for feature in selected_features],
                'omitted_massifs': [feature['properties']['title'] for feature in features[6:]],
                'bulletins': results}
    except (OSError, ValueError, KeyError, TypeError, TimeoutError):
        return {'error': 'source_unavailable'}, 503



def current_vigilance_snapshot():
    from datetime import datetime, timezone
    from unicodedata import normalize
    from concurrent.futures import ThreadPoolExecutor

    api_key = Path('/run/secrets/meteo-france-vigilance-token').read_text().strip()
    if not api_key:
        raise ValueError('Missing Météo-France API key')

    def get_json(url, authenticated=False):
        headers = {'User-Agent': 'maps.example.invalid vigilance map', 'Accept': 'application/json'}
        if authenticated:
            headers['apikey'] = api_key
        with urlopen(Request(url, headers=headers), timeout=15) as upstream:
            raw = upstream.read(12_000_001)
        if len(raw) > 12_000_000:
            raise ValueError('Vigilance response too large')
        return json.loads(raw)

    root = 'https://public-api.meteofrance.fr/public/DPVigilance/v1'
    carte = get_json(root + '/cartevigilance/encours', authenticated=True)
    product = carte.get('product') or {}
    periods = product.get('periods') or []
    today = next((item for item in periods if item.get('echeance') == 'J'), None)
    if today is None:
        raise ValueError('Missing current vigilance period')
    product_time = (carte.get('meta') or {}).get('product_datetime')
    if not product_time:
        raise ValueError('Missing vigilance product timestamp')

    def fetch_text():
        try:
            return get_json(root + '/textesvigilance/encours', authenticated=True)
        except (OSError, ValueError, TypeError):
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        geometry_url = ('https://etalab-datasets.geo.data.gouv.fr/contours-administratifs/'
                        '2025/geojson/departements-1000m.geojson')
        geo_future = pool.submit(vigilance_cache.geometry, lambda: get_json(geometry_url))
        text_future = pool.submit(fetch_text)
        geo, text_product = geo_future.result(), text_future.result()
    if not isinstance(geo, dict) or not isinstance(geo.get('features'), list):
        raise ValueError('Invalid department geometry')

    text_synced = bool(text_product and (text_product.get('meta') or {}).get('product_datetime') == product_time)
    text_by_code = {}
    if text_synced:
        for department in ((text_product.get('product') or {}).get('text_bloc_items') or []):
            code = str(department.get('domain_id', ''))
            paragraphs = []
            for block in department.get('bloc_items') or []:
                for text_item in block.get('text_items') or []:
                    for term in text_item.get('term_items') or []:
                        if term.get('term_names') not in ('J', 'Aujourd’hui', "Aujourd'hui"):
                            continue
                        for part in term.get('subdivision_text') or []:
                            if not isinstance(part, dict):
                                continue
                            heading = str(part.get('bold_text') or part.get('underline_text') or '').strip()
                            body = part.get('text') or []
                            if isinstance(body, str):
                                body = [body]
                            value = ' '.join(str(line).strip() for line in body if str(line).strip())
                            value = ' '.join(item for item in (heading, value) if item)
                            if value:
                                paragraphs.append(value[:1200])
            if paragraphs:
                text_by_code[code] = paragraphs[:12]

    phenomena = {1: 'Vent', 2: 'Pluie-inondation', 3: 'Orages', 4: 'Crues', 5: 'Neige-verglas', 6: 'Avalanches', 7: 'Canicule', 8: 'Grand froid', 9: 'Vagues-submersion'}
    levels = {1: 'vert', 2: 'jaune', 3: 'orange', 4: 'rouge'}
    moment = datetime.now(timezone.utc)
    period_start = datetime.fromisoformat(today['begin_validity_time'].replace('Z', '+00:00'))
    period_end = datetime.fromisoformat(today['end_validity_time'].replace('Z', '+00:00'))
    departments = {}
    for domain in (today.get('timelaps') or {}).get('domain_ids') or []:
        code = str(domain.get('domain_id', ''))
        hazards = []
        for item in domain.get('phenomenon_items') or []:
            phenomenon_id = int(item.get('phenomenon_id', 0))
            intervals = item.get('timelaps_items') or []
            active = []
            for interval in intervals:
                begin = datetime.fromisoformat(interval['begin_time'].replace('Z', '+00:00'))
                end = datetime.fromisoformat(interval['end_time'].replace('Z', '+00:00'))
                color_id = int(interval.get('color_id', 1))
                if begin <= moment < end and color_id > 1:
                    active.append({'begin_time': begin.isoformat(), 'end_time': end.isoformat(), 'color_id': color_id})
            if not intervals and int(item.get('phenomenon_max_color_id', 1)) > 1 and period_start <= moment < period_end:
                active.append({'begin_time': period_start.isoformat(), 'end_time': period_end.isoformat(), 'color_id': int(item['phenomenon_max_color_id'])})
            for hazard in active:
                hazard.update(name=phenomena.get(phenomenon_id, 'Phénomène météo'), color=levels.get(hazard['color_id'], 'vert'))
                hazards.append(hazard)
        maximum = int(domain.get('max_color_id', 1))
        departments[code] = {'color_id': maximum, 'color': levels.get(maximum, 'vert'), 'hazards': hazards}

    def slug(name):
        plain = normalize('NFKD', str(name)).encode('ascii', 'ignore').decode().lower()
        return re.sub(r'-+', '-', re.sub(r'[^a-z0-9]+', '-', plain)).strip('-')

    result = []
    for feature in geo['features']:
        props = feature.get('properties') or {}
        code, name = str(props.get('code', '')), props.get('nom', '')
        current = departments.get(code, {'color_id': 1, 'color': 'vert', 'hazards': []})
        result.append({'type': 'Feature', 'geometry': feature.get('geometry'), 'properties': {
            'code': code, 'name': name, **current, 'bulletin': text_by_code.get(code, []),
            'official_url': f'https://vigilance.meteofrance.fr/fr/{slug(name)}?a=dept{code}&b='}})
    return {'type': 'FeatureCollection', 'features': result, 'updated_at': product_time, 'text_synced': text_synced}


vigilance_cache = VigilanceCache(
    os.environ.get('VIGILANCE_CACHE_DIR', '/data/vigilance'), current_vigilance_snapshot)


@app.get('/vigilance')
def vigilance():
    try:
        return vigilance_cache.get(), 200, {'Cache-Control': 'private, no-store'}
    except (OSError, ValueError, KeyError, TypeError, TimeoutError):
        return {'error': 'source_unavailable'}, 503


@app.get('/api/avalanches')
def avalanche_observations():
    try:
        data = avalanches.observations(AVALANCHE_CACHE_DIR)
        return data, 200, {'Cache-Control': 'private, no-store'}
    except (avalanches.SourceUnavailable, OSError, ValueError, KeyError, TypeError):
        return {'error': 'source_unavailable'}, 503, {'Cache-Control': 'private, no-store'}



ski_cache_root = Path(os.environ.get('SKI_OUTINGS_CACHE_DIR', '/data/ski-outings')) / 'month-ranges'
ski_caches = {
    feed: ski_outings.SkiCache(ski_cache_root / feed, lambda feed=feed: ski_outings.fetch_catalogue(feed))
    for feed in ('c2c', 'partners')
}
ski_archive_root = Path(os.environ.get('SKI_OUTINGS_CACHE_DIR', '/data/ski-outings'))
ski_archive_cache = ski_archive.archive_cache(ski_archive_root, 24)
ski_archive_caches = {
    region: (ski_archive_cache if region == ski_archive.DEFAULT_REGION else
             ski_archive.archive_cache(ski_archive_root, 24, region))
    for region in ski_archive.REGIONS
}
ign_winter_tracks = winter_tracks.WinterTracks(ski_archive_root / 'ign-winter' / 'tracks.sqlite')
ski_track_slots = BoundedSemaphore(6)
ski_snow_slots = BoundedSemaphore(2)


@app.get('/api/ski-outings')
def recent_ski_outings():
    sources = {}
    outings = []
    for feed, cache in ski_caches.items():
        feed_sources = ski_outings.PARTNERS if feed == 'partners' else (feed,)
        try:
            snapshot = cache.get()
            states = snapshot.get('source_states', {})
            for source in feed_sources:
                upstream = states.get(source, 'unknown' if feed == 'partners' else 'ok')
                sources[source] = {**snapshot['cache'], 'upstream_status': upstream}
            outings.extend(snapshot['outings'])
        except (OSError, ValueError, KeyError, TypeError):
            sources.update({source: {'unavailable': True} for source in feed_sources})
    status = 503 if all(item.get('unavailable') for item in sources.values()) else 200
    return {'outings': sorted(outings, key=lambda item: item['date'], reverse=True),
            'sources': sources}, status, {'Cache-Control': 'private, no-store'}


@app.get('/api/ski-runs')
def visible_ski_runs():
    try:
        west, south, east, north = map(float, request.args.get('bbox', '').split(','))
    except ValueError:
        abort(400)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        abort(400)
    try:
        features = ski_runs.visible(west, south, east, north)
    except sqlite3.Error:
        return {'error': 'pistes_unavailable'}, 503
    if features is None:
        return {'zoom_required': True}
    return Response('{"type":"FeatureCollection","features":[' + ','.join(features) + ']}',
                    mimetype='application/json', headers={'Cache-Control': 'private, max-age=3600'})


@app.get('/api/winter-tracks')
def visible_winter_tracks():
    try:
        west, south, east, north = map(float, request.args.get('bbox', '').split(','))
    except ValueError:
        abort(400)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        abort(400)
    ign_winter_tracks.refresh_if_due()
    try:
        return ign_winter_tracks.visible((west, south, east, north))
    except sqlite3.Error:
        return {'error': 'archive_unavailable'}, 503


@app.get('/api/winter-tracks/<source_id>/profile')
def winter_track_profile(source_id):
    try:
        lines = ign_winter_tracks.profile(source_id)
    except sqlite3.Error:
        return {'error': 'archive_unavailable'}, 503
    if lines is None:
        abort(404)
    return {'lines': lines}


@app.get('/api/ski-track-archive')
def ski_track_archive():
    try:
        years = int(request.args.get('months', '12'))
    except ValueError:
        abort(400)
    if years not in (12, 24):
        abort(400)
    region = request.args.get('region', ski_archive.DEFAULT_REGION)
    if region not in ski_archive.REGIONS:
        abort(400)
    try:
        cache = ski_archive_cache if region == ski_archive.DEFAULT_REGION else ski_archive_caches[region]
        snapshot = cache.get()
    except (OSError, ValueError, KeyError, TypeError):
        return {'error': 'source_unavailable'}, 503, {'Cache-Control': 'private, no-store'}
    if years == 12:
        start = ski_archive.period_start(datetime.now(ZoneInfo('Europe/Paris')).date(), 12).isoformat()
        snapshot = {**snapshot, 'outings': [item for item in snapshot['outings']
                                            if isinstance(item.get('date'), str) and item['date'] >= start],
                    'from': start}
    return snapshot, 200, {'Cache-Control': 'private, no-store'}


@app.get('/api/ski-outings/<outing>/snow')
def ski_outing_snow(outing):
    match = ski_outings.OUTING_ID.fullmatch(outing)
    if not match or match[1] not in ('c2c', 'skitour') or not match[2].isdigit():
        abort(404)
    if not ski_snow_slots.acquire(blocking=False):
        return {'error': 'busy'}, 503
    try:
        report = ski_outings.snow_report(*match.groups(), int(time()) // 3600)
    except (OSError, ValueError, KeyError, TypeError):
        return {'error': 'source_unavailable'}, 503
    finally:
        ski_snow_slots.release()
    return {'snow': report}, 200, {'Cache-Control': 'private, max-age=900'}


@app.get('/api/ski-outings/<outing>/track')
def ski_outing_track(outing):
    match = ski_outings.OUTING_ID.fullmatch(outing)
    if not match:
        abort(404)
    source, identifier = match.groups()
    topo = request.args.get('topo') == '1'
    if not ski_track_slots.acquire(blocking=False):
        return {'error': 'busy'}, 503
    try:
        topo_id = None
        if topo and source == 'skitour':
            item = next((item for item in ski_caches['partners'].get()['outings'] if item['id'] == outing), {})
            topo_id = item.get('topo_id')
        result = ski_outings.track(source, identifier, topo=topo, topo_id=topo_id)
    except HTTPError as error:
        if error.code == 404:
            abort(404)
        return {'error': 'source_unavailable'}, 503
    except (OSError, ValueError, KeyError, TypeError):
        return {'error': 'source_unavailable'}, 503
    finally:
        ski_track_slots.release()
    if not result:
        abort(404)
    return result, 200, {'Cache-Control': 'private, max-age=900'}


def italian_bulletin_for_point(lat, lon):
    feature = aineva.locate(lat, lon)
    if feature is None:
        return None, None
    now = datetime.now(aineva.ITALY)
    day = now.date().isoformat()
    with latest_bra_lock:
        cache = italian_bulletin_caches.get(day)
        if cache is None:
            cache = SnapshotCache(BRA_CACHE_DIR / 'aineva' / day, lambda: aineva.load_day(day))
            italian_bulletin_caches.clear()
            italian_bulletin_caches[day] = cache
    return feature, aineva.select(cache.get(), feature, now)


italian_bulletin_caches = {}


@app.get('/bra/latest')
def latest_avalanche_bulletin():
    try:
        lat, lon = float(request.args['lat']), float(request.args['lon'])
    except (KeyError, TypeError, ValueError):
        return {'error': 'invalid_location'}, 400
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return {'error': 'invalid_location'}, 400
    if not (40 <= lat <= 52 and -6 <= lon <= 19):
        return {'massif': None, 'bulletin': None}
    try:
        italian_area, result = italian_bulletin_for_point(lat, lon)
        if italian_area is not None:
            title = result['massif'] if result else italian_area['id']
            return {'massif': title, 'provider': aineva.provider(italian_area), 'bulletin': result}
        if not (41 <= lat <= 51 and -5 <= lon <= 10):
            return {'massif': None, 'bulletin': None}
        features = bra.locate([[lat, lon]], bra.massifs(BRA_CACHE_DIR))
        if not features:
            return {'massif': None, 'bulletin': None}
        feature = features[0]
        result = latest_bulletin_for_massif(
            feature['properties']['code'])
        if result:
            result = dict(result)
            if result.get('pdf_path'):
                result['pdf_url'] = f"/bra/source/{quote(result.pop('pdf_path'), safe='/')}"
        return {'massif': feature['properties']['title'], 'bulletin': result}
    except (OSError, ValueError, KeyError, TypeError, TimeoutError):
        return {'error': 'source_unavailable'}, 503


@app.get('/bra/source/<path:source>')
def avalanche_source(source):
    if not (re.fullmatch(r'live/[0-9]{1,2}/[0-9]{14}\.pdf', source) or re.fullmatch(r'20\d\d/(0[1-9]|1[0-2])/[0-3]\d/pdf/[A-Za-z0-9%._-]+\.pdf', source)):
        abort(404)
    try:
        return send_file(BRA_CACHE_DIR / source, mimetype='application/pdf', as_attachment=False)
    except FileNotFoundError:
        abort(404)


@app.get('/elevation')
def elevation():
    try:
        lat = float(request.args['lat'])
        lon = float(request.args['lon'])
    except (KeyError, ValueError):
        abort(400)
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        abort(400)
    query = urlencode({'lat': round(lat, 5), 'lon': round(lon, 5)})
    req = Request(f'{UPSTREAM}/elevation?{query}', headers={'Authorization': f'Bearer {TOKEN}'})
    try:
        with urlopen(req, timeout=15) as upstream:
            return Response(upstream.read(), mimetype='application/json')
    except HTTPError as error:
        return Response('Elevation unavailable', status=error.code)
    except (URLError, TimeoutError):
        return Response('Elevation service unavailable', status=503)


@app.get('/elevation-profile')
def elevation_profile():
    try:
        coordinates = {name: float(request.args[name]) for name in ('a_lat', 'a_lon', 'b_lat', 'b_lon')}
        samples = int(request.args.get('samples', '121'))
    except (KeyError, ValueError):
        abort(400)
    if not (all(math.isfinite(value) for value in coordinates.values()) and
            -90 <= coordinates['a_lat'] <= 90 and -90 <= coordinates['b_lat'] <= 90 and
            -180 <= coordinates['a_lon'] <= 180 and -180 <= coordinates['b_lon'] <= 180 and
            2 <= samples <= 201):
        abort(400)
    query = urlencode({**{name: round(value, 5) for name, value in coordinates.items()}, 'samples': samples})
    req = Request(f'{UPSTREAM}/elevation-profile?{query}', headers={'Authorization': f'Bearer {TOKEN}'})
    try:
        with urlopen(req, timeout=40) as upstream:
            return Response(upstream.read(), mimetype='application/json')
    except HTTPError as error:
        return Response('Elevation unavailable', status=error.code)
    except (URLError, TimeoutError):
        return Response('Elevation service unavailable', status=503)


@app.post('/elevation-path-profile')
def elevation_path_profile():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get('points'), list):
        abort(400)
    path = data['points']
    samples = data.get('samples', 201)
    if not (2 <= len(path) <= 200 and type(samples) is int and 2 <= samples <= 201 and
            all(isinstance(point, list) and len(point) == 2 and
                all(type(value) in (int, float) and math.isfinite(value) for value in point) and
                -90 <= point[0] <= 90 and -180 <= point[1] <= 180 for point in path) and
            len({(round(point[0] * 1e5), round(point[1] * 1e5)) for point in path}) >= 2):
        abort(400)
    body = json.dumps({'points': path, 'samples': samples}).encode()
    req = Request(f'{UPSTREAM}/elevation-path-profile', data=body,
                  headers={'Authorization': f'Bearer {TOKEN}', 'Content-Type': 'application/json'}, method='POST')
    try:
        with urlopen(req, timeout=70) as upstream:
            return Response(upstream.read(), mimetype='application/json')
    except HTTPError as error:
        return Response('Elevation unavailable', status=error.code)
    except (URLError, TimeoutError):
        return Response('Elevation service unavailable', status=503)

@app.get('/precipitation/point')
def precipitation_point():
    try:
        lat, lon = float(request.args['lat']), float(request.args['lon'])
        if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError()
        times = request.args.getlist('time')
        if len(times) > 24 or any(not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', stamp) for stamp in times):
            raise ValueError()
    except (KeyError, ValueError):
        abort(400)
    query = urlencode([('lat', lat), ('lon', lon), *[('time', stamp) for stamp in times]])
    req = Request(f'{UPSTREAM}/precipitation/point?{query}',
                  headers={'Authorization': f'Bearer {TOKEN}'})
    try:
        with urlopen(req, timeout=100) as upstream:
            return Response(upstream.read(64000), mimetype='application/json',
                            headers={'Cache-Control': 'private, max-age=300'})
    except HTTPError as error:
        return Response('{"status":"unavailable","frames":[],"phases":{}}',
                        status=429 if error.code == 429 else 503, mimetype='application/json')
    except (URLError, TimeoutError):
        return Response('{"status":"unavailable","frames":[],"phases":{}}',
                        status=503, mimetype='application/json')


@app.get('/radar/status')
def radar_status():
    req = Request(f'{UPSTREAM}/radar/status', headers={'Authorization': f'Bearer {TOKEN}'})
    try:
        with urlopen(req, timeout=10) as upstream:
            return Response(upstream.read(), mimetype='application/json', headers={'Cache-Control': 'no-store'})
    except HTTPError as error:
        return Response('Radar status unavailable', status=error.code)
    except (URLError, TimeoutError):
        return Response('Radar status unavailable', status=503)


@app.get('/radar/point-history')
def radar_point_history():
    values = []
    for name, limit in (('lat', 90), ('lon', 180)):
        raw = request.args.getlist(name)
        if len(raw) != 1:
            abort(400)
        try:
            value = float(raw[0])
        except ValueError:
            abort(400)
        if not math.isfinite(value) or not -limit <= value <= limit:
            abort(400)
        values.append(value)
    query = {'lat': values[0], 'lon': values[1]}
    starts, ends = request.args.getlist('from'), request.args.getlist('to')
    sources, periods = request.args.getlist('source'), request.args.getlist('period_seconds')
    paca_starts, paca_ends = request.args.getlist('paca_from'), request.args.getlist('paca_to')
    if starts or ends or sources or periods or paca_starts or paca_ends:
        timestamp_pattern = r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z'
        if (len(starts) != 1 or len(ends) != 1 or len(sources) != 1 or len(periods) != 1 or
                sources[0] not in ('paca', 'france', 'auto') or
                not re.fullmatch(timestamp_pattern, starts[0]) or
                not re.fullmatch(timestamp_pattern, ends[0]) or starts[0] > ends[0]):
            abort(400)
        if (len(paca_starts) != len(paca_ends) or len(paca_starts) > 1 or
                (paca_starts and (sources[0] != 'auto' or
                                  not re.fullmatch(timestamp_pattern, paca_starts[0]) or
                                  not re.fullmatch(timestamp_pattern, paca_ends[0]) or
                                  paca_starts[0] > paca_ends[0]))):
            abort(400)
        try:
            period_seconds = int(periods[0])
        except ValueError:
            abort(400)
        if period_seconds not in (3600, 10800, 21600, 43200, 86400, 259200,
                                  604800, 1209600, 2592000, 7776000, 15552000,
                                  23328000, 31536000):
            abort(400)
        query.update({'source': sources[0], 'from': starts[0], 'to': ends[0],
                      'period_seconds': period_seconds})
        if paca_starts:
            query.update({'paca_from': paca_starts[0], 'paca_to': paca_ends[0]})
    req = Request(f'{UPSTREAM}/radar/point-history?{urlencode(query)}',
                  headers={'Authorization': f'Bearer {TOKEN}'})
    try:
        with urlopen(req, timeout=20) as upstream:
            payload = upstream.read(256_001)
            if len(payload) > 256_000:
                return Response('Radar history response too large', status=502)
            return Response(payload, mimetype='application/json',
                            headers={'Cache-Control': 'private, max-age=60'})
    except HTTPError as error:
        return Response('Radar history unavailable', status=error.code)
    except (URLError, TimeoutError):
        return Response('Radar history unavailable', status=503)


TERRAIN_SLOTS = BoundedSemaphore(4)


@app.get('/terrain/<int:z>/<int:x>/<int:y>.webp')
def terrain_tile(z, x, y):
    # Fixed upstream and bounded coordinates keep this private relay from being
    # used as a general HTTP proxy. Browser requests remain on maps.example.invalid.
    if not (0 <= z <= 17 and 0 <= x < 2**z and 0 <= y < 2**z):
        abort(404)
    if not TERRAIN_SLOTS.acquire(timeout=10):
        return Response('Terrain busy', 503, headers={'Retry-After': '3'})
    try:
        req = Request(f'https://tiles.mapterhorn.com/{z}/{x}/{y}.webp',
                      headers={'User-Agent': 'maps.example.invalid terrain relay'})
        with urlopen(req, timeout=10) as upstream:
            data = upstream.read(2_000_001)
        if len(data) > 2_000_000 or data[:4] != b'RIFF' or data[8:12] != b'WEBP':
            return Response('Invalid terrain tile', 502)
        return Response(data, mimetype='image/webp')
    except (HTTPError, URLError, TimeoutError, OSError):
        return Response('Terrain unavailable', 503)
    finally:
        TERRAIN_SLOTS.release()


SNOW_TILE_PROXY_SLOTS = BoundedSemaphore(4)


@app.get('/tiles/<layer>/<int:z>/<int:x>/<int:y>.png')
def tile(layer, z, x, y):
    if (layer not in ('topo', 'topo-slopes', 'topo-slopes-full', 'slopes-full', 'athm', 'radar', 'radar-range', 'snow-range', 'snow-depth') or
            not (4 <= z <= 15 if layer == 'athm' else 3 <= z <= 16) or
            not (0 <= x < 2**z and 0 <= y < 2**z)):
        abort(404)
    # Read immutable, atomically published PNGs without entering the render queue.
    # Traefik authenticates this route, including filesystem hits and 304s.
    if layer not in ('athm', 'radar', 'snow-range', 'snow-depth'):
        try:
            edition = tile_edition()
            if edition:
                response = send_file(TILE_CACHE / edition / layer / str(z) / str(x) / f'{y}.png',
                                     mimetype='image/png', conditional=True)
                g.maps_cache_hit = True
                response.headers['X-Tile-Cache'] = 'HIT'
                response.headers['X-Tile-Edition'] = edition
                return response
        except FileNotFoundError:
            pass  # A miss or concurrent eviction falls back to the compositor.
    upstream_url = f'{UPSTREAM}/{layer}/{z}/{x}/{y}.png'
    if layer == 'radar' and 'at' in request.args:
        requested_times = request.args.getlist('at')
        if len(requested_times) != 1 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', requested_times[0]):
            abort(400)
        upstream_url += '?' + urlencode({'at': requested_times[0]})
    elif layer in ('radar-range','snow-range'):
        from_times, to_times = request.args.getlist('from'), request.args.getlist('to')
        sources = request.args.getlist('source')
        timestamp_pattern = r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z'
        if (len(from_times) != 1 or len(to_times) != 1 or
                not re.fullmatch(timestamp_pattern, from_times[0]) or
                not re.fullmatch(timestamp_pattern, to_times[0]) or from_times[0] > to_times[0] or
                len(sources) > 1 or (sources and sources[0] not in ('paca', 'france'))):
            abort(400)
        query = {'source': sources[0] if sources else 'paca', 'from': from_times[0], 'to': to_times[0]}
        if layer == 'radar-range':
            periods, exclusions = request.args.getlist('period_seconds'),request.args.getlist('exclude_paca')
            if len(periods)>1 or len(exclusions)>1 or (exclusions and exclusions[0] not in ('0','1')):
                abort(400)
            if periods:
                if periods[0] not in {str(value) for value in (3600,10800,21600,43200,86400,259200,604800,1209600,2592000,7776000,15552000,23328000,31536000)}:
                    abort(400)
                query['period_seconds']=periods[0]
            if exclusions:
                if exclusions[0]=='1' and query['source']!='france':abort(400)
                query['exclude_paca']=exclusions[0]
        if layer == 'snow-range' and ('paca_from' in request.args or 'paca_to' in request.args):
            regional = [request.args.getlist(key) for key in ('paca_from','paca_to')]
            if (query['source'] != 'france' or any(len(values) != 1 or not re.fullmatch(timestamp_pattern,values[0]) for values in regional)
                    or regional[0][0] >= regional[1][0]):
                abort(400)
            query.update(paca_from=regional[0][0],paca_to=regional[1][0])
        upstream_url += '?' + urlencode(query)
    req = Request(upstream_url, headers={'Authorization': f'Bearer {TOKEN}', 'X-B8N-Application': 'maps'})
    snow_slot = layer in ('snow-range', 'snow-depth')
    if snow_slot and not SNOW_TILE_PROXY_SLOTS.acquire(blocking=False):
        return Response('Snow overlay busy',503,headers={'Retry-After':'3','Cache-Control':'no-store'})
    try:
        with urlopen(req, timeout=90) as upstream:
            return Response(upstream.read(), mimetype='image/png', headers={
                name: upstream.headers[name] for name in ('ETag', 'X-Tile-Cache', 'X-Tile-Source', 'X-Tile-Edition', 'X-Radar-Valid-Time', 'X-Radar-Period', 'X-Radar-Frames', 'X-Snow-Depth-Date', 'Cache-Control')
                if name in upstream.headers
            })
    except HTTPError as error:
        if layer == 'topo' and error.code == 404 and request.args.get('fallback') == 'osm':
            return Response('<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"/>',
                            mimetype='image/svg+xml', headers={'Cache-Control': 'private, max-age=300'})
        return Response('Carte indisponible', status=error.code, headers={'X-Tile-Source':error.headers.get('X-Tile-Source','unknown')})
    except (URLError, TimeoutError):
        return Response('Service de cartes indisponible', status=503)
    finally:
        if snow_slot:SNOW_TILE_PROXY_SLOTS.release()


@app.get('/ready/<int:z>/<int:x>/<int:y>')
def tile_ready(z, x, y):
    if not 15 <= z <= 16 or not (0 <= x < 2**z and 0 <= y < 2**z):
        abort(404)
    edition = tile_edition()
    return {'ready': bool(edition and (TILE_CACHE / edition / 'topo' / str(z) / str(x) / f'{y}.png').is_file())}


@app.post('/prefetch')
def prefetch():
    viewport = request.get_json(silent=True)
    if not isinstance(viewport, dict):
        return {'error': 'invalid_viewport'}, 400
    req = Request(f'{UPSTREAM}/prefetch', data=json.dumps(viewport).encode(), method='POST',
                  headers={'Authorization': f'Bearer {TOKEN}', 'Content-Type': 'application/json'})
    try:
        with urlopen(req, timeout=3) as upstream:
            return Response(upstream.read(1024), status=upstream.status, mimetype='application/json')
    except HTTPError as error:
        return {'error': 'invalid_viewport' if error.code == 400 else 'prefetch_unavailable'}, error.code
    except (URLError, TimeoutError):
        return {'error': 'prefetch_unavailable'}, 503


@app.get('/preview/<int:z>/<int:x>/<int:y>.jpg')
def preview(z, x, y):
    if not 3 <= z <= 11 or not (0 <= x < 2**z and 0 <= y < 2**z):
        abort(404)
    try:
        response = send_file(IGN_SOURCES / str(z) / str(x) / f'{y}.jpg',
                             mimetype='image/jpeg', conditional=True)
        response.headers['X-Preview-Zoom'] = str(z)
        return response
    except FileNotFoundError:
        abort(404)


@app.get('/sunshine/v1/<int:zoom>/<int:x>/<int:y>/<period>.png')
def sunshine_overlay(zoom, x, y, period):
    if (zoom != 14 or not 0 <= x < 2**zoom or not 0 <= y < 2**zoom
            or period not in {'year', 'winter', 'spring', 'summer', 'autumn'}):
        abort(404)
    req = Request(
        f'{SOLAR_UPSTREAM}/sunshine/v1/{zoom}/{x}/{y}/{period}.png',
        headers={'Authorization': f'Bearer {TOKEN}', 'X-B8N-Application': 'maps'},
    )
    try:
        with urlopen(req, timeout=4) as upstream:
            headers = {'X-Sunshine-Cache': upstream.headers.get('X-Sunshine-Cache', 'UNKNOWN')}
            if upstream.status == 202:
                headers['Retry-After'] = upstream.headers.get('Retry-After', '2')
                return Response(status=202, headers=headers)
            data = upstream.read(131_073)
            if upstream.status != 200 or len(data) > 131_072:
                return Response(status=502)
            return Response(data, mimetype='image/png', headers=headers)
    except HTTPError as error:
        return Response(status=error.code, headers={
            'Retry-After': error.headers.get('Retry-After', '15'),
            'X-Sunshine-Cache': error.headers.get('X-Sunshine-Cache', 'UNAVAILABLE'),
        })
    except (URLError, TimeoutError):
        return Response(status=503, headers={'Retry-After': '15', 'X-Sunshine-Cache': 'UNAVAILABLE'})


@app.post('/api/horizon/panorama', defaults={'resource': 'panorama'})
@app.get('/api/horizon/place-details', defaults={'resource': 'place-details'})
def horizon_context(resource):
    if resource == 'panorama':
        if request.content_length is None or request.content_length > 512:
            abort(400)
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or set(payload) != {'lat', 'lon', 'height_m', 'radius_km'}:
            abort(400)
        req = Request('http://b8n-peakfinder:8000/api/panorama', data=json.dumps(payload).encode(),
                      headers={'Content-Type': 'application/json'}, method='POST')
        timeout = 100
    else:
        query = urlencode({key: request.args.get(key, '') for key in ('name', 'kind', 'lat', 'lon')})
        if len(query) > 1600:
            abort(400)
        req = Request(f'http://b8n-peakfinder:8000/api/place-details?{query}')
        timeout = 12
    try:
        with urlopen(req, timeout=timeout) as upstream:
            data = upstream.read(1_000_001)
            if len(data) > 1_000_000:
                return {'error': 'horizon_response_too_large'}, 502
            return Response(data, mimetype='application/json', headers={
                'Cache-Control': upstream.headers.get('Cache-Control', 'no-store'),
            })
    except HTTPError as error:
        return Response(error.read(4000), status=error.code, mimetype='application/json')
    except (URLError, TimeoutError):
        return {'error': 'horizon_unavailable'}, 503


@app.post('/solar/route-exposure')
def solar_route_exposure():
    if request.content_length is None or request.content_length > 24000:
        abort(400)
    samples = request.get_json(silent=True)
    if not isinstance(samples, list) or not 1 <= len(samples) <= 200:
        abort(400)
    req = Request(f'{SOLAR_UPSTREAM}/route-exposure', data=json.dumps(samples).encode(),
                  headers={'Authorization': f'Bearer {TOKEN}',
                           'Content-Type': 'application/json',
                           'X-B8N-Application': 'maps'}, method='POST')
    try:
        with urlopen(req, timeout=105) as upstream:
            return Response(upstream.read(16000), mimetype='application/json')
    except HTTPError as error:
        return Response('Solar exposure unavailable', status=error.code)
    except (URLError, TimeoutError):
        return Response('Solar exposure unavailable', status=503)


@app.get('/solar/<int:zoom>/<int:x>/<int:y>/<day>/<int:minute>.png')
def solar_overlay(zoom, x, y, day, minute):
    try:
        selected = date.fromisoformat(day)
    except ValueError:
        abort(400)
    if (not 2000 <= selected.year <= 2099 or not 12 <= zoom <= 16
            or not 0 <= x < 2**zoom or not 0 <= y < 2**zoom
            or not 0 <= minute < 1440 or minute % 5):
        abort(400)
    upstream_url = f'{SOLAR_UPSTREAM}/solar/{zoom}/{x}/{y}/{selected.isoformat()}/{minute}.png'
    req = Request(upstream_url, headers={
        'Authorization': f'Bearer {TOKEN}',
        'X-B8N-Application': 'maps',
    })
    try:
        with urlopen(req, timeout=105) as upstream:
            data = upstream.read(1_000_001)
            if len(data) > 1_000_000:
                return Response('Solar tile too large\n', status=502)
            return Response(data, mimetype='image/png', headers={
                'Cache-Control': upstream.headers.get('Cache-Control', 'private, max-age=86400'),
                'X-Solar-Cache': upstream.headers.get('X-Solar-Cache', 'UNKNOWN'),
            })
    except HTTPError as error:
        return Response('Solar tile unavailable\n', status=error.code,
                        headers={
                            'Cache-Control': 'no-store',
                            'Retry-After': error.headers.get('Retry-After', '10'),
                        })
    except (URLError, TimeoutError):
        return Response('Solar tile service unavailable\n', status=503,
                        headers={'Retry-After': '10', 'Cache-Control': 'no-store'})
