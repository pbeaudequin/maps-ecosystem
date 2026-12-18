"""Private same-origin bridge from Horizon to the local solar terrain service."""
import json
import math
import os
from time import monotonic
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from flask import Flask, Response, jsonify, request, send_from_directory

from mediawiki import describe_place

TOKEN = Path(os.environ.get('SOLAR_TOKEN_FILE', '/run/secrets/access-token')).read_text().strip()
if len(TOKEN) < 32:
    raise RuntimeError('Missing service token')
SOLAR_UPSTREAM = os.environ.get('SOLAR_UPSTREAM', 'http://b8n-solar:8000')
MAPS_UPSTREAM = os.environ.get('MAPS_UPSTREAM', 'http://b8n-maps:8000')
STATIC = Path(__file__).parent / 'static'
app = Flask(__name__, static_folder=str(STATIC), static_url_path='/assets')
app.config['MAX_CONTENT_LENGTH'] = 32768


@app.get('/healthz')
def health():
    return {'status': 'ok'}


@app.get('/')
def index():
    html = (STATIC / 'index.html').read_text()
    origin = json.dumps(os.getenv('MAPS_PUBLIC_ORIGIN', 'http://localhost:18080')).replace('<', '\\u003c')
    return Response(html.replace('</head>', f'<script>window.mapsOrigin={origin};</script></head>'), mimetype='text/html')


@app.post('/api/panorama')
def panorama():
    try:
        body = request.get_json(force=True)
        lat, lon = float(body['lat']), float(body['lon'])
        radius = int(body.get('radius_km', 40))
        height = float(body['height_m']) if 'height_m' in body else None
        if height is not None and not 0 <= height <= 10_000:
            raise ValueError
        if not (-85 <= lat <= 85 and -180 <= lon <= 180 and radius in (20, 40, 80)):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return jsonify({'error': 'invalid_parameters'}), 400
    payload = {'lat': lat, 'lon': lon, 'radius_km': radius}
    if height is not None:
        payload['height_m'] = height
    upstream = Request(f'{SOLAR_UPSTREAM}/peakfinder', data=json.dumps(payload).encode(), method='POST', headers={
        'Authorization': f'Bearer {TOKEN}', 'Content-Type': 'application/json',
        'X-B8N-Application': 'horizon',
    })
    try:
        with urlopen(upstream, timeout=180) as response:
            data = response.read(1_000_001)
            if len(data) > 1_000_000:
                return jsonify({'error': 'response_too_large'}), 502
            return Response(data, mimetype='application/json', headers={
                'Cache-Control': response.headers.get('Cache-Control', 'private, max-age=86400'),
            })
    except HTTPError as error:
        return Response(error.read(4000), status=error.code, mimetype='application/json',
                        headers={'Cache-Control': 'no-store'})
    except (URLError, TimeoutError):
        return jsonify({'error': 'terrain_service_unavailable'}), 503


@app.post('/api/<any(summits,shadows):calculation>')
def panorama_detail(calculation):
    body = request.get_json()
    if not isinstance(body, dict):
        return jsonify({'error': 'invalid_parameters'}), 400
    upstream = Request(
        f'{SOLAR_UPSTREAM}/peakfinder/{calculation}',
        data=json.dumps(body).encode(),
        method='POST',
        headers={
            'Authorization': f'Bearer {TOKEN}',
            'Content-Type': 'application/json',
            'X-B8N-Application': 'horizon',
        },
    )
    try:
        with urlopen(upstream, timeout=32) as response:
            data = response.read(1_000_001)
            if len(data) > 1_000_000:
                return jsonify({'error': 'response_too_large'}), 502
            return Response(data, mimetype='application/json')
    except HTTPError as error:
        return Response(error.read(4000), status=error.code, mimetype='application/json')
    except (URLError, TimeoutError):
        return jsonify({'error': 'terrain_service_unavailable'}), 503


@app.post('/api/sunpath')
def sunpath():
    try:
        body = request.get_json(force=True)
        lat, lon = float(body['lat']), float(body['lon'])
        day = str(body['date'])
        minute = int(body['minute'])
        horizon = body['horizon']
        if not (-85 <= lat <= 85 and -180 <= lon <= 180 and len(day) == 10
                and 0 <= minute < 1440 and isinstance(horizon, list) and len(horizon) == 720):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return jsonify({'error': 'invalid_parameters'}), 400
    upstream = Request(f'{SOLAR_UPSTREAM}/sunpath', data=json.dumps({
        'lat': lat, 'lon': lon, 'date': day, 'minute': minute, 'horizon': horizon,
    }).encode(), method='POST', headers={
        'Authorization': f'Bearer {TOKEN}', 'Content-Type': 'application/json',
        'X-B8N-Application': 'horizon',
    })
    try:
        with urlopen(upstream, timeout=10) as response:
            return Response(response.read(256_000), mimetype='application/json',
                            headers={'Cache-Control': 'no-store'})
    except HTTPError as error:
        return Response(error.read(4000), status=error.code, mimetype='application/json')
    except (URLError, TimeoutError):
        return jsonify({'error': 'solar_service_unavailable'}), 503


@app.get('/api/place-details')
def place_details():
    name = ' '.join(request.args.get('name', '').split())
    kind = request.args.get('kind', '')
    try:
        lat = float(request.args['lat'])
        lon = float(request.args['lon'])
        if not 1 <= len(name) <= 200 or not (-85 <= lat <= 85 and -180 <= lon <= 180):
            raise ValueError
        if kind not in {'summit', 'hut', 'pass', 'lake', 'viewpoint', 'city'}:
            raise ValueError
    except (KeyError, ValueError):
        return {'error': 'invalid_parameters'}, 400
    try:
        detail = describe_place(name, round(lat, 5), round(lon, 5), kind, int(monotonic() // 3600))
    except OSError:
        return {'error': 'wikimedia_unavailable'}, 503
    return {'details': detail}, 200, {'Cache-Control': 'private, max-age=3600'}


@app.get('/search')
def search():
    query = request.args.get('q', '').strip()
    if not 3 <= len(query) <= 120:
        return {'error': 'invalid_query'}, 400
    params = {'q': query}
    for key in ('lat', 'lon'):
        if key in request.args:
            params[key] = request.args[key]
    upstream = Request(f'{MAPS_UPSTREAM}/search?{urlencode(params)}', headers={'Accept': 'application/json'})
    try:
        with urlopen(upstream, timeout=10) as response:
            data = response.read(64_001)
            if len(data) > 64_000:
                return {'error': 'response_too_large'}, 502
            return Response(data, mimetype='application/json')
    except HTTPError as error:
        return Response(error.read(4000), status=error.code, mimetype='application/json')
    except (URLError, TimeoutError):
        return {'error': 'search_unavailable'}, 503


@app.get('/map/tiles/topo/<int:z>/<int:x>/<int:y>.png')
def map_tile(z, x, y):
    if not 3 <= z <= 16 or not 0 <= x < 2**z or not 0 <= y < 2**z:
        return '', 404
    try:
        with urlopen(f'{MAPS_UPSTREAM}/tiles/topo/{z}/{x}/{y}.png', timeout=30) as response:
            data = response.read(1_000_001)
            if len(data) > 1_000_000:
                return '', 502
            return Response(data, mimetype='image/png', headers={
                'Cache-Control': response.headers.get('Cache-Control', 'private, max-age=3600'),
            })
    except HTTPError as error:
        return Response(error.read(1000), status=error.code,
                        headers={'Cache-Control': 'no-store'})
    except (URLError, TimeoutError):
        return '', 503


@app.post('/api/render')
def render():
    try:
        body = request.get_json(force=True)
        lat, lon = float(body['lat']), float(body['lon'])
        radius = int(body.get('radius_km', 40))
        heading = float(body.get('heading', 0))
        day = str(body['date'])
        minute = int(body['minute'])
        if not (-85 <= lat <= 85 and -180 <= lon <= 180 and radius in (20, 40, 80)
                and math.isfinite(heading) and len(day) == 10 and 0 <= minute < 1440):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return jsonify({'error': 'invalid_parameters'}), 400
    upstream = Request(f'{SOLAR_UPSTREAM}/panorama.png', data=json.dumps({
        'lat': lat, 'lon': lon, 'radius_km': radius, 'heading': heading,
        'date': day, 'minute': minute,
    }).encode(), method='POST', headers={
        'Authorization': f'Bearer {TOKEN}', 'Content-Type': 'application/json',
        'X-B8N-Application': 'horizon',
    })
    try:
        with urlopen(upstream, timeout=180) as response:
            data = response.read(8_000_001)
            if len(data) > 8_000_000:
                return jsonify({'error': 'image_too_large'}), 502
            return Response(data, mimetype='image/png', headers={
                'Cache-Control': 'no-store',
                'X-Horizon-Metadata': response.headers.get('X-Horizon-Metadata', ''),
            })
    except HTTPError as error:
        return Response(error.read(4000), status=error.code, mimetype='application/json')
    except (URLError, TimeoutError):
        return jsonify({'error': 'terrain_service_unavailable'}), 503
