"""Public AINEVA bulletins and EAWS microregions for the Italian map preview."""
from datetime import datetime
from functools import lru_cache
import gzip
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

from bra import download, in_massif

ARCHIVE = 'https://bollettini.aineva.it/albina_files'
ITALY = ZoneInfo('Europe/Rome')
RISK = {'low': 1, 'moderate': 2, 'considerable': 3, 'high': 4, 'very_high': 5}
HTML_BREAK = re.compile(r'<br\s*/?>', re.I)


@lru_cache(maxsize=1)
def regions():
    with gzip.open(Path(__file__).with_name('aineva-regions.geojson.gz'), 'rt') as source:
        return json.load(source)['features']


def locate(lat, lon):
    for feature in regions():
        west, south, east, north = feature['bbox']
        if west <= lon <= east and south <= lat <= north and in_massif(lat, lon, feature):
            return feature['properties']
    return None


def load_day(day):
    try:
        raw = json.loads(download(f'{ARCHIVE}/{day}/{day}_AINEVA_fr_CAAMLv6.json', 2_000_000))
    except HTTPError as error:
        if error.code == 404:
            return {'bulletins': []}
        raise
    if not isinstance(raw['bulletins'], list):
        raise ValueError('Invalid AINEVA collection')
    return raw


def display_time(value):
    return datetime.fromisoformat(value).astimezone(ITALY).isoformat()


def text(value):
    return HTML_BREAK.sub('\n', value or '').strip()


def select(snapshot, feature, now):
    matching = []
    for item in snapshot['bulletins']:
        region = next((region for region in item['regions'] if region['regionID'] == feature['id']), None)
        if region is None:
            continue
        window = item['validTime']
        if (datetime.fromisoformat(window['startTime']) <= now
                < datetime.fromisoformat(window['endTime'])
                and datetime.fromisoformat(item['publicationTime']) <= now):
            matching.append((item, region))
    if not matching:
        return None
    item, region = max(matching, key=lambda match: datetime.fromisoformat(match[0]['publicationTime']))
    ratings = [{**rating, 'level': RISK[rating['mainValue']]} for rating in item.get('dangerRatings', [])
               if rating['mainValue'] in RISK]
    if not ratings:
        return None
    window = item['validTime']
    start = display_time(window['startTime'])
    day = start[:10]
    return {
        'massif': region['name'],
        'issued_at': display_time(item['publicationTime']),
        'valid_from': start,
        'valid_until': display_time(window['endTime']),
        'risk_max': max(rating['level'] for rating in ratings),
        'ratings': ratings,
        'problems': item.get('avalancheProblems', []),
        'summary': text(item.get('avalancheActivity', {}).get('highlights')),
        'avalanche_activity': text(item.get('avalancheActivity', {}).get('comment')),
        'snow_quality': text(item.get('snowpackStructure', {}).get('comment')),
        'pdf_url': f"{ARCHIVE}/{day}/{day}_{feature['agency']}_fr.pdf",
    }


def provider(feature):
    return 'AINEVA · ARPA Piemonte' if feature['agency'] == 'IT-21' else 'AINEVA'
