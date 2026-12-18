"""Public Data-Avalanche observations over five years; demand-driven NVMe cache."""
import calendar
import fcntl
import http.cookiejar
import json
import math
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from time import time
from threading import Thread
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener
from zoneinfo import ZoneInfo

EXPLORE_URL = 'https://www.data-avalanche.org/explore'
REFRESH_SECONDS = 86400
MAX_BYTES = 16 * 1024 * 1024
PARIS = ZoneInfo('Europe/Paris')


class SourceUnavailable(Exception):
    pass


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ('p', 'br', 'div', 'li'):
            self.parts.append(' ')

    def handle_endtag(self, tag):
        self.handle_starttag(tag, [])

    def handle_data(self, data):
        self.parts.append(data)


def iso_time(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace('+00:00', 'Z')


def history_start(now):
    today = datetime.fromtimestamp(now, PARIS)
    year = today.year - 5
    day = min(today.day, calendar.monthrange(year, today.month)[1])
    return today.replace(year=year, day=day, hour=0, minute=0, second=0, microsecond=0).timestamp()


def parse_history(raw, now):
    if len(raw) > MAX_BYTES:
        raise ValueError('Oversized history')
    entries = json.loads(raw)
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise ValueError('Expected a list of observations')
    features = {}
    start = history_start(now)
    for entry in entries:
        # The public index also lists confidential events: never cache or expose them.
        if entry.get('isPrivate') is not False:
            continue
        try:
            occurred = float(entry['date']) / 1000
            if not math.isfinite(occurred) or not start <= occurred <= now:
                continue
            lat, lon = float(entry['latitude']), float(entry['longitude'])
            if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError('Invalid location')
            identifier = str(entry['id'])
            if not re.fullmatch(r'\d+', identifier):
                raise ValueError('Invalid identifier')
            text = PlainText()
            text.feed(str(entry.get('description') or ''))
            location = ', '.join(str(entry[key]) for key in ('massif', 'sommet', 'itineraire') if entry.get(key))
            event_day = datetime.fromtimestamp(occurred, PARIS).strftime('%d/%m/%Y')
            altitude = entry.get('altitude_depart')
            features[identifier] = {
                'type': 'Feature', 'id': identifier,
                'geometry': {'type': 'Point', 'coordinates': [lon, lat]},
                'properties': {
                    'title': f'Avalanche le {event_day} : {location}'[:300],
                    'url': f'https://www.data-avalanche.org/avalanche/{identifier}',
                    'description': ' '.join(''.join(text.parts).split())[:3000],
                    'occurred_at': iso_time(occurred),
                    'altitude_m': int(float(altitude)) if altitude is not None else None,
                    'orientation': str(entry.get('orientation') or '')[:20],
                },
            }
        except (ValueError, TypeError, KeyError, OverflowError) as error:
            # A changed schema must not silently replace a complete snapshot with a subset.
            raise ValueError('Invalid public observation in the requested period') from error
    return sorted(features.values(), key=lambda feature: feature['properties']['occurred_at'], reverse=True)


def fetch_history(now):
    # Follow the same anonymous session flow as the public explorer, without login.
    opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    headers = {'User-Agent': 'maps.example.invalid private avalanche viewer'}
    with opener.open(Request(EXPLORE_URL, headers=headers), timeout=8) as response:
        page = response.read(512 * 1024 + 1)
    if len(page) > 512 * 1024:
        raise ValueError('Oversized explorer page')
    match = re.search(r'<body\b[^>]*\bdata-tk="([^"]+)"', page.decode('utf-8'))
    if not match:
        raise ValueError('Explorer request parameter missing')
    url = EXPLORE_URL + '/avalanches?' + urlencode({'t': match[1]})
    with opener.open(Request(url, headers={**headers, 'Accept': 'application/json'}), timeout=15) as response:
        return parse_history(response.read(MAX_BYTES + 1), now)


def read_state(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {'last_attempt': 0, 'fetched_at': None, 'features': [], 'failed': False}


def write_state(path, state):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, ensure_ascii=False, allow_nan=False))
    temporary.replace(path)


def result(state, now):
    if state['fetched_at'] is None:
        raise SourceUnavailable('No cached observations')
    return {
        'type': 'FeatureCollection', 'features': state['features'],
        'source': 'Data-Avalanche.org', 'source_url': EXPLORE_URL,
        'coverage': 'five_years', 'coverage_start': iso_time(history_start(state['fetched_at'])),
        'coverage_end': iso_time(state['fetched_at']),
        'fetched_at': iso_time(state['fetched_at']),
        'next_refresh_at': iso_time(state['last_attempt'] + REFRESH_SECONDS),
        'stale': state['failed'] or now - state['fetched_at'] >= REFRESH_SECONDS,
    }


def refresh_history(lock, path, state, now):
    try:
        try:
            features = fetch_history(now)
            state.update(features=features, fetched_at=now, failed=False)
        except (OSError, ValueError):
            pass  # Preserve the previous successful snapshot and its original timestamp.
        write_state(path, state)
        return result(state, now)
    finally:
        lock.close()


def observations(cache_dir):
    """At most one source attempt per 24h, asynchronous when a snapshot exists."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / 'history.json'
    now = time()
    state = read_state(path)
    if now - state['last_attempt'] < REFRESH_SECONDS:
        return result(state, now)
    lock = (cache_dir / 'refresh.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return result(state, now)
    state = read_state(path)
    now = time()
    if now - state['last_attempt'] < REFRESH_SECONDS:
        lock.close()
        return result(state, now)
    state['last_attempt'] = now
    state['failed'] = True
    write_state(path, state)
    if state['fetched_at'] is None:
        return refresh_history(lock, path, state, now)
    fallback = result(state, now)
    try:
        Thread(target=refresh_history, args=(lock, path, state, now), daemon=True).start()
    except RuntimeError:
        lock.close()
        raise
    return fallback
