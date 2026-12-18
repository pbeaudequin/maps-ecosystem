"""Météo-France avalanche bulletins from the public, dated archive."""
import json
import math
import os
import re
import tempfile
import unicodedata
from difflib import get_close_matches
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen
from xml.etree import ElementTree

ARCHIVE = 'https://files.data.gouv.fr/meteofrance/data/BULLETIN/BRA'
LIVE_API = 'https://public-api.meteofrance.fr/public/DPBRA/v1/massif/BRA'
MASSIFS = 'https://www.data.gouv.fr/api/1/datasets/r/7c7bc2d5-d317-483f-b792-a1742e70bdba'


def download(url, limit):
    with urlopen(Request(url, headers={'User-Agent': 'maps.example.invalid BRA cache'}), timeout=12) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('BRA source too large')
    return raw


def cached_file(root, url, signature, limit, max_age=None):
    if url == MASSIFS:
        path = root / 'metadata_massifs.geojson'
    else:
        if not url.startswith(ARCHIVE + '/'):
            raise ValueError('Invalid BRA source')
        relative = url[len(ARCHIVE) + 1:]
        path = root / relative / 'index.html' if relative.endswith('/') else root / relative
    if path.is_file() and (max_age is None or __import__('time').time() - path.stat().st_mtime < max_age):
        return path.read_bytes()
    raw = download(url, limit)
    if not raw.lstrip().startswith(signature):
        raise ValueError('Unexpected BRA source format')
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        output.write(raw)
        temporary = output.name
    os.replace(temporary, path)
    return raw


def massifs(root):
    data = json.loads(cached_file(root, MASSIFS, b'{', 200_000, 365 * 86400))
    features = data['features']
    if not isinstance(features, list) or len(features) != 36:
        raise ValueError('Invalid massif geometry')
    return features


def in_ring(lon, lat, ring):
    inside = False
    previous = ring[-1]
    for current in ring:
        x1, y1 = previous[:2]
        x2, y2 = current[:2]
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
        previous = current
    return inside


def in_massif(lat, lon, feature):
    for polygon in feature['geometry']['coordinates']:
        if polygon and in_ring(lon, lat, polygon[0]) and not any(in_ring(lon, lat, hole) for hole in polygon[1:]):
            return True
    return False


def locate(points, features):
    counts = {}
    # Interpolate so a long GPX leg does not skip a narrow massif.
    samples = []
    for index, point in enumerate(points):
        if index:
            previous = points[index - 1]
            steps = min(20, max(1, math.ceil(math.hypot((point[0]-previous[0])*111, (point[1]-previous[1])*78) / 3)))
            samples.extend([[previous[0] + (point[0]-previous[0])*step/steps,
                             previous[1] + (point[1]-previous[1])*step/steps] for step in range(1, steps)])
        samples.append(point)
    for lat, lon in samples:
        for feature in features:
            if in_massif(lat, lon, feature):
                code = feature['properties']['code']
                counts[code] = counts.get(code, 0) + 1
                break
    return sorted((feature for feature in features if feature['properties']['code'] in counts),
                  key=lambda feature: -counts[feature['properties']['code']])


class Directory(HTMLParser):
    def __init__(self):
        super().__init__()
        self.names = []
        self.days = []

    def handle_starttag(self, tag, attrs):
        if tag != 'a':
            return
        href = dict(attrs).get('href', '')
        name = href.rstrip('/').rsplit('/', 1)[-1]
        if href.endswith('/') and re.fullmatch(r'(0[1-9]|[12][0-9]|3[01])', name):
            self.days.append(int(name))
        if re.fullmatch(r'[A-Za-z0-9%._-]+\.(xml|pdf)', name, re.I):
            from urllib.parse import unquote
            self.names.append(unquote(name))


def archive_files(root, issue_date, format):
    directory = f'{issue_date:%Y/%m/%d}/{format}'
    url = f'{ARCHIVE}/{directory}/'
    # Recent indexes can gain corrections. Historical indexes are immutable.
    age = 1800 if date.today() - issue_date <= timedelta(days=3) else None
    page = cached_file(root, url, b'<!DOCTYPE html>', 200_000, age)
    parser = Directory()
    parser.feed(page.decode('utf-8'))
    return [f'{url}{quote(name)}' for name in parser.names]


def archive_dates(root, before, month_limit=18):
    month = before.replace(day=1)
    for index in range(month_limit):
        url = f'{ARCHIVE}/{month:%Y/%m}/'
        try:
            age = 1800 if index == 0 else None
            page = cached_file(root, url, b'<', 200_000, age)
        except (OSError, ValueError):
            page = b''
        parser = Directory()
        parser.feed(page.decode('utf-8', 'replace'))
        for day_number in sorted(set(parser.days), reverse=True):
            issue_date = month.replace(day=day_number)
            if issue_date <= before:
                yield issue_date
        month = (month - timedelta(days=1)).replace(day=1)


def nonnegative_int(value):
    try:
        number = int(value)
        return number if number >= 0 else None
    except (TypeError, ValueError):
        return None


def snowpack_history(root):
    entries = {}
    historical = root.find('./BSH/ENNEIGEMENTS')
    for entry in historical.findall('./ENNEIGEMENT') if historical is not None else ():
        entries[entry.get('DATE', '')[:10]] = entry
    current = root.find('./ENNEIGEMENT')
    if current is not None:
        entries[current.get('DATE', '')[:10]] = current
    result = []
    for day, entry in sorted(entries.items()):
        try:
            date.fromisoformat(day)
        except ValueError:
            continue
        levels = []
        for level in entry.findall('./NIVEAU'):
            altitude = nonnegative_int(level.get('ALTI'))
            if altitude is None:
                continue
            levels.append({'altitude_m': altitude,
                           'north_cm': nonnegative_int(level.get('N')),
                           'south_cm': nonnegative_int(level.get('S'))})
        result.append({'date': day,
                       'north_limit_m': nonnegative_int(entry.get('LimiteNord')),
                       'south_limit_m': nonnegative_int(entry.get('LimiteSud')),
                       'levels': sorted(levels, key=lambda level: -level['altitude_m'])})
    return result


def bsh_history(root, trip_date, trip_risk):
    bsh = root.find('./BSH')
    try:
        issued = date.fromisoformat(root.get('DATEBULLETIN', '')[:10])
    except ValueError:
        return None
    days = [{
        'date': (issued - timedelta(days=offset)).isoformat(),
        'risk_max': None, 'wind_low_max_kmh': None, 'wind_high_max_kmh': None,
        'wind_high_direction': None, 'snow_min_cm': None, 'snow_max_cm': None,
        'rain_snow_min_m': None, 'rain_snow_max_m': None, 'period': 'history',
    } for offset in range(6, -1, -1)]
    by_date = {day['date']: day for day in days}
    weather_steps = []
    for entry in bsh.findall('./RISQUES/RISQUE') if bsh is not None else ():
        day = by_date.get(entry.get('DATE', '')[:10])
        value = nonnegative_int(entry.get('RISQUEMAXI'))
        if day and value in range(1, 6):
            day['risk_max'] = value
    for entry in bsh.findall('./NEIGEFRAICHE/NEIGE24H') if bsh is not None else ():
        day = by_date.get(entry.get('DATE', '')[:10])
        low, high = nonnegative_int(entry.get('SS24Min')), nonnegative_int(entry.get('SS24Max'))
        if day and low is not None and high is not None and low <= high:
            day['snow_min_cm'], day['snow_max_cm'] = low, high
    for entry in bsh.findall('./METEO/ECHEANCE') if bsh is not None else ():
        timestamp = entry.get('DATE', '')
        try:
            wind_day = date.fromisoformat(timestamp[:10])
        except ValueError:
            continue
        weather_steps.append({
            'time': timestamp, 'period': 'history',
            'wind_low_kmh': nonnegative_int(entry.get('FF1')),
            'wind_high_kmh': nonnegative_int(entry.get('FF2')),
            'wind_low_direction': entry.get('DD1') or None,
            'wind_high_direction': entry.get('DD2') or None,
            'iso0_m': nonnegative_int(entry.get('ISO0')),
            'rain_snow_m': nonnegative_int(entry.get('PLUIENEIGE')),
            'weather_code': nonnegative_int(entry.get('TEMPSSENSIBLE')),
            'cloud_layer_m': nonnegative_int(entry.get('MERNUAGES')),
        })
        # The 00 UTC slot closes the preceding 06–00 UTC meteorological day.
        if timestamp[11:16] == '00:00':
            wind_day -= timedelta(days=1)
        day = by_date.get(wind_day.isoformat())
        if not day:
            continue
        for speed_key, field in (('FF1', 'wind_low_max_kmh'), ('FF2', 'wind_high_max_kmh')):
            speed = nonnegative_int(entry.get(speed_key))
            if speed is not None and (day[field] is None or speed > day[field]):
                day[field] = speed
                if speed_key == 'FF2':
                    day['wind_high_direction'] = entry.get('DD2') or None
        rain_snow = nonnegative_int(entry.get('PLUIENEIGE'))
        if day and rain_snow is not None:
            low = day['rain_snow_min_m']
            high = day['rain_snow_max_m']
            day['rain_snow_min_m'] = rain_snow if low is None else min(low, rain_snow)
            day['rain_snow_max_m'] = rain_snow if high is None else max(high, rain_snow)

    forecast_by_date = {}
    def forecast_day(day_date):
        if day_date < trip_date:
            return None
        key = day_date.isoformat()
        if key not in forecast_by_date:
            forecast_by_date[key] = {
                'date': key, 'risk_max': None, 'wind_low_max_kmh': None,
                'wind_high_max_kmh': None, 'wind_high_direction': None,
                'snow_min_cm': None, 'snow_max_cm': None,
                'rain_snow_min_m': None, 'rain_snow_max_m': None,
                'weather': [],
                'period': 'forecast',
            }
        return forecast_by_date[key]

    current_risk = nonnegative_int(trip_risk.get('RISQUEMAXI')) if trip_risk is not None else None
    if current_risk in range(1, 6):
        forecast_day(trip_date)['risk_max'] = current_risk
    meteo = root.find('./METEO')
    for entry in meteo.findall('./ECHEANCE') if meteo is not None else ():
        timestamp = entry.get('DATE', '')
        try:
            forecast_date = date.fromisoformat(timestamp[:10])
        except ValueError:
            continue
        if timestamp[11:16] == '00:00':
            forecast_date -= timedelta(days=1)
        day = forecast_day(forecast_date)
        if day is None:
            continue
        weather_steps.append({
            'time': timestamp, 'period': 'forecast',
            'wind_low_kmh': nonnegative_int(entry.get('FF1')),
            'wind_high_kmh': nonnegative_int(entry.get('FF2')),
            'wind_low_direction': entry.get('DD1') or None,
            'wind_high_direction': entry.get('DD2') or None,
            'iso0_m': nonnegative_int(entry.get('ISO0')),
            'rain_snow_m': nonnegative_int(entry.get('PLUIENEIGE')),
            'weather_code': nonnegative_int(entry.get('TEMPSSENSIBLE')),
            'cloud_layer_m': nonnegative_int(entry.get('MERNUAGES')),
        })
        if timestamp[11:16] in ('06:00', '12:00'):
            day.setdefault('weather', []).append({
                'time': timestamp[11:16],
                'code': nonnegative_int(entry.get('TEMPSSENSIBLE')),
                'cloud_base_m': nonnegative_int(entry.get('MERNUAGES')),
            })
        for speed_key, field in (('FF1', 'wind_low_max_kmh'), ('FF2', 'wind_high_max_kmh')):
            speed = nonnegative_int(entry.get(speed_key))
            if speed is not None and (day[field] is None or speed > day[field]):
                day[field] = speed
                if speed_key == 'FF2':
                    day['wind_high_direction'] = entry.get('DD2') or None
        rain_snow = nonnegative_int(entry.get('PLUIENEIGE'))
        if rain_snow is not None:
            low, high = day['rain_snow_min_m'], day['rain_snow_max_m']
            day['rain_snow_min_m'] = rain_snow if low is None else min(low, rain_snow)
            day['rain_snow_max_m'] = rain_snow if high is None else max(high, rain_snow)

    forecast_snow = root.find('./NEIGEFRAICHE')
    for entry in forecast_snow.findall('./NEIGE24H') if forecast_snow is not None else ():
        try:
            snow_date = date.fromisoformat(entry.get('DATE', '')[:10])
        except ValueError:
            continue
        day = forecast_day(snow_date)
        low, high = nonnegative_int(entry.get('SS24Min')), nonnegative_int(entry.get('SS24Max'))
        if day and low is not None and high is not None and low <= high:
            day['snow_min_cm'], day['snow_max_cm'] = low, high

    if trip_risk is not None:
        try:
            risk_j2_date = date.fromisoformat(trip_risk.get('DATE_RISQUE_J2', '')[:10])
        except ValueError:
            risk_j2_date = None
        risk_j2 = nonnegative_int(trip_risk.get('RISQUEMAXIJ2'))
        if risk_j2_date and risk_j2_date >= trip_date and risk_j2 in range(1, 6):
            forecast_day(risk_j2_date)['risk_max'] = risk_j2

    meteo = root.find('./METEO')
    snow = bsh.find('./NEIGEFRAICHE') if bsh is not None else None
    if snow is None:
        snow = forecast_snow
    chart_days = (*days, *forecast_by_date.values())
    risk_by_date = {day['date']: day['risk_max'] for day in chart_days}
    step_dates = {step['time'][:10] for step in weather_steps}
    for chart_day in chart_days:
        chart_date = chart_day['date']
        if chart_date not in step_dates and (chart_day['risk_max'] is not None or chart_day['snow_max_cm'] is not None):
            weather_steps.append({
                'time': f'{chart_date}T12:00:00', 'period': chart_day['period'],
                'wind_low_kmh': None, 'wind_high_kmh': None,
                'wind_low_direction': None, 'wind_high_direction': None,
                'iso0_m': None, 'rain_snow_m': None,
                'weather_code': None, 'cloud_layer_m': None,
            })
    for step in weather_steps:
        step['risk_max'] = risk_by_date.get(step['time'][:10])
    result = {
        'wind_altitudes_m': [nonnegative_int(meteo.get('ALTITUDEVENT1')) if meteo is not None else None,
                             nonnegative_int(meteo.get('ALTITUDEVENT2')) if meteo is not None else None],
        'snow_altitude_m': nonnegative_int(snow.get('ALTITUDESS')) if snow is not None else None,
        'days': days,
        'forecast': sorted(forecast_by_date.values(), key=lambda day: day['date']),
        'weather_steps': sorted(weather_steps, key=lambda step: step['time']),
        'snowpack': snowpack_history(root),
    }
    if not any(any(day[field] is not None for field in ('risk_max', 'wind_high_max_kmh', 'snow_max_cm'))
               for day in (*days, *result['forecast'])):
        return None
    return result


def bulletin_element(root, code):
    bulletins = [root] if root.tag == 'BULLETINS_NEIGE_AVALANCHE' else root.findall('./BULLETINS_NEIGE_AVALANCHE')
    return next((item for item in bulletins if item.get('ID') == str(code)), None)


def parse_bulletin(raw, code, trip_date):
    root = bulletin_element(ElementTree.fromstring(raw), code)
    if root is None:
        return None
    validity = root.get('DATEVALIDITE', '')
    if validity[:10] != trip_date.isoformat():
        return None
    risk = root.find('./CARTOUCHERISQUE/RISQUE')
    if risk is None:
        return None
    maximum = int(risk.get('RISQUEMAXI', '0'))
    if maximum not in range(1, 6):
        return None
    slope = root.find('./CARTOUCHERISQUE/PENTE')
    snow_cover = root.find('./ENNEIGEMENT')
    snow_levels = []
    if snow_cover is not None:
        for level in snow_cover.findall('./NIVEAU'):
            altitude = nonnegative_int(level.get('ALTI'))
            north = nonnegative_int(level.get('N'))
            south = nonnegative_int(level.get('S'))
            if altitude is not None and north is not None and south is not None:
                snow_levels.append({'altitude_m': altitude, 'north_cm': north, 'south_cm': south})
    return {
        'massif': root.get('MASSIF'), 'code': code,
        'issued_at': root.get('DATEBULLETIN'), 'published_at': root.get('DATEDIFFUSION') or root.get('DATEBULLETIN'), 'valid_until': validity,
        'risk_max': maximum, 'risk_low': risk.get('RISQUE1'),
        'risk_high': risk.get('RISQUE2') or None, 'altitude_m': risk.get('ALTITUDE') or None,
        'risk_comment': risk.get('COMMENTAIRE') or '',
        'aspects': [direction for direction in ('N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW')
                    if slope is not None and slope.get(direction) == 'true'],
        'natural': (root.findtext('./CARTOUCHERISQUE/NATUREL') or '').strip(),
        'triggered': (root.findtext('./CARTOUCHERISQUE/ACCIDENTEL') or '').strip(),
        'summary': (root.findtext('./CARTOUCHERISQUE/RESUME') or '').strip(),
        'snow_quality': (root.findtext('./QUALITE/TEXTE') or '').strip(),
        'snow_cover_date': snow_cover.get('DATE') if snow_cover is not None else None,
        'snow_levels': snow_levels,
        'continuous_snow_north_m': nonnegative_int(snow_cover.get('LimiteNord')) if snow_cover is not None else None,
        'continuous_snow_south_m': nonnegative_int(snow_cover.get('LimiteSud')) if snow_cover is not None else None,
        'history': bsh_history(root, trip_date, risk),
    }


def slug(name):
    normal = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode()
    return re.sub(r'[^A-Z0-9]', '', normal.upper())


def archive_massif_name(url):
    return slug(unquote(url.rsplit('/', 1)[-1].split('_')[0]))


def bulletin(root, feature, trip_date):
    code = feature['properties']['code']
    for xml_file in sorted((root / 'live' / str(code)).glob('*.xml'), reverse=True):
        try:
            result = parse_bulletin(xml_file.read_bytes(), code, trip_date)
        except (OSError, ValueError, ElementTree.ParseError):
            continue
        if result:
            result['xml_source'] = f'{LIVE_API}?id-massif={code}&format=xml'
            if xml_file.with_suffix('.pdf').is_file():
                result['pdf_path'] = str(xml_file.with_suffix('.pdf').relative_to(root))
            return result
    for issue_date in (trip_date - timedelta(days=1), trip_date):
        try:
            sources = archive_files(root, issue_date, 'xml')
        except (OSError, ValueError):
            continue
        name = slug(feature['properties']['title'])
        candidates = sorted((url for url in sources if archive_massif_name(url) == name), reverse=True)
        if not candidates:
            # The official GeoJSON and archive sometimes spell a massif differently.
            near = get_close_matches(name, [archive_massif_name(url) for url in sources], n=2, cutoff=.85)
            candidates = sorted((url for url in sources if archive_massif_name(url) in near), reverse=True)
        for xml_url in candidates:
            try:
                raw = cached_file(root, xml_url, b'<?xml', 200_000)
                result = parse_bulletin(raw, code, trip_date)
                if result is None:
                    continue
                source_name = archive_massif_name(xml_url)
                try:
                    pdfs = archive_files(root, issue_date, 'pdf')
                    matches = sorted((url for url in pdfs if archive_massif_name(url) == source_name), reverse=True)
                    if matches:
                        pdf_url = matches[0]
                        cached_file(root, pdf_url, b'%PDF-', 5_000_000)
                        result['pdf_path'] = pdf_url[len(ARCHIVE) + 1:]
                except (OSError, ValueError):
                    pass
                result['xml_source'] = xml_url
                return result
            except (OSError, ValueError, ElementTree.ParseError):
                continue
    return None


def download_live(code, format, limit):
    key_file = Path(os.environ.get('BRA_API_KEY_FILE', '/run/secrets/meteo-france-bra-token'))
    key = key_file.read_text().strip()
    if not key:
        raise ValueError('Missing BRA API key')
    url = f'{LIVE_API}?id-massif={int(code)}&format={format}'
    with urlopen(Request(url, headers={'apikey': key, 'Accept': '*/*',
                                     'User-Agent': 'maps.example.invalid BRA'}), timeout=12) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('BRA source too large')
    return raw


def store_live(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        output.write(raw)
        temporary = output.name
    os.replace(temporary, path)


def live_bulletin(root, feature):
    code = feature['properties']['code']
    raw = download_live(code, 'xml', 200_000)
    try:
        element = bulletin_element(ElementTree.fromstring(raw), code)
    except ElementTree.ParseError as error:
        raise ValueError('Invalid live BRA XML') from error
    if element is None:
        raise ValueError('Wrong BRA massif')
    valid_day = date.fromisoformat(element.get('DATEVALIDITE', '')[:10])
    result = parse_bulletin(raw, code, valid_day)
    if result is None:
        raise ValueError('Invalid live BRA')
    published = datetime.fromisoformat(result['published_at']).strftime('%Y%m%d%H%M%S')
    stem = root / 'live' / str(code) / published
    store_live(stem.with_suffix('.xml'), raw)
    result['xml_source'] = f'{LIVE_API}?id-massif={code}&format=xml'
    result['source_kind'] = 'live'
    pdf = stem.with_suffix('.pdf')
    try:
        if not pdf.is_file():
            raw_pdf = download_live(code, 'pdf', 5_000_000)
            if not raw_pdf.startswith(b'%PDF-'):
                raise ValueError('Invalid BRA PDF')
            store_live(pdf, raw_pdf)
        result['pdf_path'] = str(pdf.relative_to(root))
    except (OSError, ValueError):
        pass
    return result


def latest_bulletin(root, feature, reference_date):
    code = feature['properties']['code']
    name = slug(feature['properties']['title'])
    for issue_date in archive_dates(root, reference_date):
        try:
            sources = archive_files(root, issue_date, 'xml')
        except (OSError, ValueError):
            continue
        candidates = sorted((url for url in sources if archive_massif_name(url) == name), reverse=True)
        if not candidates:
            near = get_close_matches(name, [archive_massif_name(url) for url in sources], n=2, cutoff=.85)
            candidates = sorted((url for url in sources if archive_massif_name(url) in near), reverse=True)
        for xml_url in candidates:
            try:
                raw = cached_file(root, xml_url, b'<?xml', 200_000)
                xml_root = bulletin_element(ElementTree.fromstring(raw), code)
                if xml_root is None:
                    continue
                valid_date = date.fromisoformat(xml_root.get('DATEVALIDITE', '')[:10])
                result = parse_bulletin(raw, code, valid_date)
                if result is None:
                    continue
                result['xml_source'] = xml_url
                source_name = archive_massif_name(xml_url)
                try:
                    pdfs = archive_files(root, issue_date, 'pdf')
                    matches = sorted((url for url in pdfs if archive_massif_name(url) == source_name), reverse=True)
                    if matches:
                        pdf_url = matches[0]
                        cached_file(root, pdf_url, b'%PDF-', 5_000_000)
                        result['pdf_path'] = pdf_url[len(ARCHIVE) + 1:]
                except (OSError, ValueError):
                    pass
                return result
            except (OSError, ValueError, ElementTree.ParseError):
                continue
    return None
