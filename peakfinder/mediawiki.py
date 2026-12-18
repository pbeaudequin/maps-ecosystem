"""Match a named terrain landmark with a nearby Wikimedia article."""
import json
import math
import re
import unicodedata
from functools import lru_cache
from html import unescape
from urllib.error import URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from typing import Any

HEADERS = {'User-Agent': 'Horizon b8n (http://localhost:18081/)', 'Accept': 'application/json'}
ARTICLE_PARAMS = {
    'prop': 'coordinates|extracts|pageimages|info|pageprops',
    'inprop': 'url',
    'exintro': 1,
    'explaintext': 1,
    'exsentences': 2,
    'piprop': 'thumbnail|name',
    'pilicense': 'free',
    'pithumbsize': 640,
    'ppprop': 'disambiguation',
}


def wiki_pages(host: str, **params: Any) -> list[dict]:
    query = {'action': 'query', 'format': 'json', 'formatversion': 2, **params}
    request = Request(f'https://{host}/w/api.php?{urlencode(query)}', headers=HEADERS)
    with urlopen(request, timeout=4) as response:
        payload = response.read(500_001)
    if len(payload) > 500_000:
        raise ValueError('Wikimedia response too large')
    data = json.loads(payload)
    if 'error' in data:
        raise ValueError('Invalid Wikimedia response')
    return data.get('query', {}).get('pages', [])


def name_key(name: str) -> str:
    name = re.sub(r'\s*\([^)]*\)\s*$', '', name)
    normalized = unicodedata.normalize('NFKD', name.casefold())
    return ''.join(char for char in normalized if char.isalnum())


def distance_km(lat: float, lon: float, point: dict) -> float:
    p, q = math.radians(lat), math.radians(point['lat'])
    dlon = math.radians(point['lon'] - lon)
    haversine = math.sin((q - p) / 2) ** 2 + math.cos(p) * math.cos(q) * math.sin(dlon / 2) ** 2
    return 12_742.0176 * math.asin(math.sqrt(min(1.0, haversine)))


def nearby_article(pages: list[dict], lat: float, lon: float, radius: float, name: str = '') -> dict | None:
    for article in pages:
        if article.get('missing') or 'disambiguation' in article.get('pageprops', {}):
            continue
        if name and name_key(article.get('title', '')) != name_key(name):
            continue
        if any(distance_km(lat, lon, coord) <= radius for coord in article.get('coordinates', [])):
            return article
    return None


def https_url(url: str, hostname: str) -> bool:
    info = urlsplit(url)
    return info.scheme == 'https' and info.netloc == hostname


def photo_for(article: dict) -> dict | None:
    file_name = article.get('pageimage', '')
    source = article.get('thumbnail', {}).get('source', '')
    if not file_name or not any(https_url(source, host) for host in ('upload.wikimedia.org', 'thumb.wikimedia.org')):
        return None
    file_page = 'https://commons.wikimedia.org/wiki/File:' + quote(file_name.replace(' ', '_'))
    try:
        pages = wiki_pages(
            'commons.wikimedia.org', titles='File:' + file_name, prop='imageinfo',
            iiprop='extmetadata', iiextmetadatafilter='Artist|LicenseShortName',
        )
        records = pages[0].get('imageinfo', []) if pages else []
        if not records:
            return None
    except (URLError, TimeoutError, ValueError):
        return None
    metadata = records[0].get('extmetadata', {})
    artist = unescape(re.sub(r'<[^>]+>', '', metadata.get('Artist', {}).get('value', '')))
    license_name = metadata.get('LicenseShortName', {}).get('value', '')
    credit = ' · '.join(part for part in (' '.join(artist.split())[:120], license_name) if part)
    return {'src': source, 'url': file_page, 'credit': credit or 'Wikimedia Commons'}


@lru_cache(maxsize=256)
def describe_place(name: str, lat: float, lon: float, kind: str, hour: int) -> dict | None:
    radius = 4.0 if kind == 'city' else 1.5
    reachable = False
    for language in ('fr', 'en'):
        host = f'{language}.wikipedia.org'
        try:
            pages = wiki_pages(host, titles=name, redirects=1, **ARTICLE_PARAMS)
            reachable = True
            article = nearby_article(pages, lat, lon, radius)
            if not article and language == 'fr':
                pages = wiki_pages(host, generator='geosearch', ggscoord=f'{lat}|{lon}',
                                   ggsradius=round(radius * 1000), ggslimit=12, **ARTICLE_PARAMS)
                article = nearby_article(pages, lat, lon, radius, name)
        except (URLError, TimeoutError, ValueError):
            continue
        if article and https_url(article.get('fullurl', ''), host):
            excerpt = ' '.join(article.get('extract', '').split())
            if len(excerpt) > 380:
                excerpt = excerpt[:379].rsplit(' ', 1)[0] + '…'
            return {
                'description': excerpt,
                'article': article['fullurl'],
                'language': language,
                'photo': photo_for(article),
            }
    if not reachable:
        raise OSError('Wikimedia is unavailable')
    return None
