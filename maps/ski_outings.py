"""Public ski outing feeds and their attributed geometry."""
from functools import lru_cache
from html import unescape
import json
import math
import re
from datetime import datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from snapshot_cache import SnapshotCache


SOURCES = {
    'c2c': 'Camptocamp', 'skitour': 'Skitour', 'gulliver': 'Gulliver',
    'gipfelbuch': 'Gipfelbuch', 'bivouak': 'Bivouak',
    'skitourenportal': 'Skitourenportal', 'onice': 'On-Ice',
}
PARTNERS = tuple(source for source in SOURCES if source != 'c2c')
TRACK_SOURCES = ('skitour', 'gulliver')
BASE = 'https://api.camptocamp.org'
WEB = {
    'c2c': 'https://www.camptocamp.org', 'skitour': 'https://skitour.fr',
    'gulliver': 'https://www.gulliver.it', 'gipfelbuch': 'https://www.gipfelbuch.ch',
    'bivouak': 'https://www.bivouak.net', 'skitourenportal': 'https://skitourenportal.eu',
    'onice': 'http://www.on-ice.it',
}
OUTING_ID = re.compile(rf"({'|'.join(SOURCES)}):([1-9][0-9]{{0,9}}(?:-[0-9]{{1,10}})?)")
PAGE_LIMIT = 100
PARTNER_PAGE_LIMIT = 300
MAX_PAGES = 20
MONTH_DAYS = 30
SNOW_QUALITY = {
    'excellent': (5, '🤩', 'Excellente'), 'good': (4, '🙂', 'Bonne'),
    'average': (3, '😐', 'Moyenne'), 'poor': (2, '🙁', 'Mauvaise'), 'awful': (1, '😣', 'Très mauvaise'),
}
SKITOUR_SKIABILITY = {'mauvaise': 1, 'médiocre': 2, 'correcte': 3, 'bonne': 4, 'excellente': 5}


class SkiCache(SnapshotCache):
    refresh_ahead = 0
    retry_delay = 300


def read_url(url, limit):
    request = Request(url, headers={'User-Agent': 'maps.example.invalid ski outings'})
    with urlopen(request, timeout=6) as response:
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError('Ski source response too large')
    return payload


def get_json(path, params=None):
    query = '?' + urlencode(params) if params else ''
    return json.loads(read_url(BASE + path + query, 3 * 1024 * 1024))


def position(coordinates, projected):
    x, y = coordinates[:2]
    if projected:
        x, y = math.degrees(x / 6378137), math.degrees(math.atan(math.sinh(y / 6378137)))
    if not (-180 <= x <= 180 and -90 <= y <= 90):
        raise ValueError('Invalid ski coordinate')
    return [x, y]


def geojson(raw):
    return json.loads(raw) if isinstance(raw, str) else raw


def origin_link(source, url):
    if not isinstance(url, str):
        return None
    target = urlsplit(url)
    origin = urlsplit(WEB[source])
    allowed_schemes = ('https', 'http') if source == 'onice' else ('https',)
    if (target.scheme in allowed_schemes and not target.username and not target.password and
            target.netloc.lower().removeprefix('www.') == origin.netloc.removeprefix('www.')):
        return url
    return None


def route_ids(routes, source):
    ids = set()
    for route in routes:
        if source == 'c2c':
            identifier = str(route.get('document_id', ''))
            if re.fullmatch(r'[1-9][0-9]{0,9}', identifier):
                ids.add(identifier)
        else:
            match = re.fullmatch(r'skitour:([1-9][0-9]{0,9})', str(route.get('id', '')))
            if match:
                ids.add(match[1])
    return ids


def catalogue(source, items):
    outings = {}
    for item in items:
        native = source == 'c2c'
        identifier = f"c2c:{item['document_id']}" if native else item['id']
        match = OUTING_ID.fullmatch(identifier)
        if not match or match[1] != source:
            raise ValueError('Invalid outing identifier')
        geometry = item.get('geometry') or {}
        geom = geojson(geometry.get('geom')) or {}
        title = item.get('title')
        if native:
            locales = item.get('locales') or []
            title = next((locale['title'] for locale in locales if locale.get('title')), None)
        rating = item.get('rating') or {}
        published = item.get('date_end') or item.get('date')
        if not isinstance(published, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', published):
            raise ValueError('Invalid outing date')
        routes = route_ids(item.get('routes') or [], source) if source == 'skitour' else set()
        has_position = geom.get('type') == 'Point'
        url = origin_link(source, item.get('url'))
        if source in ('c2c', 'skitour'):
            url = f"{WEB[source]}/{'outings' if native else 'sorties'}/{match[2]}"
        outings[identifier] = {
            'id': identifier, 'source': source, 'title': title or SOURCES[source],
            'url': url, 'date': published,
            'point': position(geom['coordinates'], True) if has_position else None,
            'point_quality': geometry.get('quality'),
            'ski_rating': item.get('ski_rating') if native else rating.get('raw'),
            'rating_system': 'c2c_ski' if native else rating.get('system'),
            'ski_rating_min': item.get('ski_rating') if native else rating.get('ski_rating_min'),
            'ski_rating_max': item.get('ski_rating') if native else rating.get('ski_rating_max'),
            'labande_rating': item.get('labande_global_rating'),
            'condition_rating': item.get('condition_rating'),
            'height_diff_up': item.get('height_diff_up'),
            'has_track': bool(geometry.get('has_geom_detail') if native else
                              source in TRACK_SOURCES and item.get('has_track')),
            'topo_id': next(iter(routes)) if len(routes) == 1 else None,
        }
    return list(outings.values())


def fetch_catalogue(feed):
    today = datetime.now(ZoneInfo('Europe/Paris')).date()
    partners = feed == 'partners'
    limit = PARTNER_PAGE_LIMIT if partners else PAGE_LIMIT
    params = {'act': 'skitouring', 'pl': 'fr', 'limit': limit,
              'date': f'{today - timedelta(days=MONTH_DAYS - 1)},{today}'}
    path, key = ('/partner-outings', 'items') if partners else ('/outings', 'documents')
    if partners:
        params['sources'] = ','.join(PARTNERS)
    outings: list[dict] = []
    for page in range(MAX_PAGES):
        payload = get_json(path, {**params, 'offset': page * limit})
        items = payload[key]
        outings.extend(items)
        if len(outings) >= payload['total']:
            if not partners:
                return {'outings': catalogue('c2c', outings)}
            source_states = {entry['source']: entry.get('status') for entry in payload['sources']
                             if entry['source'] in PARTNERS}
            return {'source_states': source_states, 'outings': [
                item for source in PARTNERS
                for item in catalogue(source, [row for row in outings if row['source'] == source])
            ]}
        if not items:
            break
    raise ValueError('Incomplete ski outing catalogue')


@lru_cache(maxsize=256)
def snow_report(source, identifier, hour):
    """Read the contributor's explicit value. The hour bounds the in-memory cache."""
    if source == 'c2c':
        quality = SNOW_QUALITY.get(get_json(f'/outings/{identifier}').get('snow_quality'))
        if not quality:
            return None
        level, icon, label = quality
        return {'icon': icon, 'label': f'Qualité de neige Camptocamp · {label}', 'level': level}
    if source != 'skitour':
        return None
    raw = read_url(f"{WEB[source]}/sorties/{identifier}", 1024 * 1024).decode('utf-8', errors='replace')
    match = re.search(r'<strong>\s*Skiabilité\s*:\s*</strong>\s*([^<]+)', raw)
    if not match:
        return None
    label = unescape(match[1]).strip()
    if not label or len(label) > 40:
        return None
    first = label.split()[0]
    icon = first if not any(char.isalnum() for char in first) and len(first) <= 5 else '❄'
    category = label.removeprefix(icon).strip().lower()
    return {'icon': icon, 'label': f'Skiabilité Skitour · {label}', 'level': SKITOUR_SKIABILITY.get(category)}


def line_geometry(raw, projected):
    geometry = geojson(raw) or {}
    kind = geometry.get('type')
    if kind not in ('LineString', 'MultiLineString'):
        return None
    lines = geometry['coordinates'] if kind == 'MultiLineString' else [geometry['coordinates']]
    coordinates = [[position(point, projected) for point in line] for line in lines if len(line) >= 2]
    return {'type': 'MultiLineString', 'coordinates': coordinates} if coordinates else None


def topo_gpx(identifier):
    try:
        raw = read_url(f"{WEB['skitour']}/topos/gpx/{identifier}.gpx", 1024 * 1024)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise
    if b'<!' in raw or b'\x00' in raw:
        raise ValueError('Invalid topo GPX')
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as error:
        raise ValueError('Invalid topo GPX') from error
    if root.tag.split('}')[-1] != 'gpx':
        return None
    lines = [[(float(point.attrib['lon']), float(point.attrib['lat']))
              for point in element.findall(f'{{*}}{tag}')]
             for path, tag in (('./{*}trk/{*}trkseg', 'trkpt'), ('./{*}rte', 'rtept'))
             for element in root.findall(path)]
    return line_geometry({'type': 'MultiLineString', 'coordinates': lines}, False)


def track(source, identifier, *, topo=False, topo_id=None):
    native = source == 'c2c'
    gpx_url = None
    if native:
        document = get_json(f'/outings/{identifier}')
        if topo:
            ids = route_ids(document.get('associations', {}).get('routes', []), source)
            if len(ids) != 1:
                return None
            topo_id = next(iter(ids))
            document = get_json(f'/routes/{topo_id}')
        geometry = line_geometry((document.get('geometry') or {}).get('geom_detail'), True)
        author = (document.get('author') or {}).get('name')
        license_data = document.get('license') or {}
        share_alike = topo or license_data.get('id') == 'CC-BY-SA-3.0'
        license_name = 'CC BY-SA 3.0' if share_alike else 'CC BY-NC-ND 3.0'
        url = f"{WEB[source]}/routes/{topo_id}" if topo else f"{WEB[source]}/outings/{identifier}"
        kind = 'routes' if topo else 'outings'
        credit_url = f"{WEB[source]}/{kind}/history/{topo_id if topo else identifier}/fr"
        simplified = False
    elif topo:
        if source != 'skitour' or not topo_id:
            return None
        geometry = topo_gpx(topo_id)
        author, license_name = None, 'CC BY-SA 4.0'
        url = f"{WEB[source]}/topos/{topo_id}"
        credit_url = url
        simplified = False
    elif source in TRACK_SOURCES:
        document = get_json(f'/partner-outings/{source}:{identifier}/track')
        geometry = line_geometry(document.get('geometry'), False)
        properties = document['properties']
        author = properties.get('author')
        if source == 'skitour':
            license_name = 'CC BY-NC-ND 4.0'
            url = f"{WEB[source]}/sorties/{identifier}"
            gpx_url = f"{WEB[source]}/sorties/gpx/{identifier}.gpx"
        else:
            license_name = 'CC BY-NC-ND'
            url = origin_link(source, properties.get('url')) or WEB[source]
            gpx_url = origin_link(source, properties.get('gpx_url'))
        credit_url = url
        simplified = bool(properties.get('simplified'))
    else:
        return None
    if geometry is None:
        return None
    credit = ' / '.join(filter(None, (author, SOURCES[source])))
    _, license_code, *version = license_name.split()
    license_url = (f'https://creativecommons.org/licenses/{license_code.lower()}/{version[0]}/' if version else
                   'https://github.com/c2corg/v6_api/blob/master/docs/partner-outings.md#gpx-tracks')
    return {'geometry': geometry, 'attribution': credit, 'credit_url': credit_url,
            'license': license_name, 'license_url': license_url, 'url': url, 'simplified': simplified,
            'gpx_url': gpx_url}
