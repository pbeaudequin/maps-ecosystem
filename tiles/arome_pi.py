"""Bounded, server-side client for the Météo-France AROME-PI WCS API.

Coverage identifiers must come from the live catalogue: they include the run
and, for precipitation products, may include an accumulation duration.
"""
import errno
import logging
import math
import socket
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from threading import Lock
from time import monotonic, sleep
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET


WCS = ('https://public-api.meteofrance.fr/public/aromepi/1.0/wcs/'
       'MF-NWP-HIGHRES-AROMEPI-001-FRANCE-WCS')
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
SNOW_DENSITY_KG_M3 = 100


class AromeError(Exception):
    """Safe error message: never include credentials or upstream response bodies."""


def snow_cm_to_water_mm(height_cm):
    """User-selected density: 1 cm fresh snow = 1 mm liquid equivalent."""
    value = float(height_cm)
    if not math.isfinite(value) or value < 0:
        raise ValueError('Invalid fresh snow height')
    return value * SNOW_DENSITY_KG_M3 / 100


def coverage_ids(xml):
    root = ET.fromstring(xml)
    return sorted({element.text.strip() for element in root.iter()
                   if element.tag.rsplit('}', 1)[-1] == 'CoverageId'
                   and element.text and element.text.strip()})


class AromePI:
    def __init__(self, token_file='/run/secrets/meteo-france-arome-pi-token', opener=urlopen):
        self.token_file = Path(token_file)
        self.opener = opener

    def _get(self, operation, parameters, accept='application/xml'):
        try:
            token = self.token_file.read_text().strip()
        except OSError:
            raise AromeError('AROME-PI credential unavailable') from None
        if not token:
            raise AromeError('AROME-PI credential unavailable')
        query = urlencode([('service', 'WCS'), ('version', '2.0.1'), *parameters])
        req = Request(f'{WCS}/{operation}?{query}',
                      headers={'apikey': token, 'Accept': accept})
        for attempt in range(2):
            try:
                with self.opener(req, timeout=15) as response:
                    body = response.read(MAX_RESPONSE_BYTES + 1)
                break
            except HTTPError as error:
                raise AromeError(f'AROME-PI HTTP {error.code}') from None
            except OSError as error:
                cause = error.reason if isinstance(error, URLError) else error
                kind = type(cause if isinstance(cause, OSError) else error).__name__
                transient = isinstance(cause, (TimeoutError, ConnectionError)) or (
                    isinstance(cause, OSError) and cause.errno in (
                        socket.EAI_AGAIN, errno.ENETUNREACH, errno.EHOSTUNREACH,
                    )
                )
                if attempt or not transient:
                    raise AromeError(f'AROME-PI service unavailable ({operation}, {kind})') from None
                logging.getLogger(__name__).warning('AROME-PI %s failed (%s), retrying once', operation, kind)
                sleep(.65)
        if len(body) > MAX_RESPONSE_BYTES:
            raise AromeError('AROME-PI response too large')
        return body

    def catalogue(self):
        try:
            return coverage_ids(self._get('GetCapabilities', []))
        except ET.ParseError:
            raise AromeError('Invalid AROME-PI catalogue') from None

    def describe(self, coverage_id):
        return self._get('DescribeCoverage', [('coverageid', coverage_id)])

    def field(self, coverage_id, subsets):
        """Retrieve one 2D field using axes discovered by DescribeCoverage.

        Time/vertical axes must be sliced; latitude/longitude may be trimmed.
        This deliberately leaves run and accumulation selection to the caller.
        """
        return self._get('GetCoverage', [('coverageid', coverage_id),
                         *[('subset', subset) for subset in subsets],
                         ('format', 'image/tiff')], 'application/octet-stream')

    def sample(self, coverage_id, subsets, lat, lon):
        """Read a numeric field at a geographic point, preserving missing data."""
        import numpy as np
        from rasterio.io import MemoryFile
        from rasterio.warp import transform

        if not (math.isfinite(lat) and math.isfinite(lon)
                and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError('Invalid coordinates')
        with MemoryFile(self.field(coverage_id, subsets)) as memory:
            with memory.open() as dataset:
                if dataset.crs is None:
                    raise AromeError('Missing AROME-PI coordinate reference system')
                xs, ys = transform('EPSG:4326', dataset.crs, [lon], [lat])
                sample = next(dataset.sample([(xs[0], ys[0])], indexes=1, masked=True))[0]
                if np.ma.is_masked(sample):
                    return None
                value = float(sample)
                return value if math.isfinite(value) else None


# A point query is bounded to six forecast hours. Cache model fields independently
# from radar observations so moving the cursor does not redownload a whole run.
_request_lock = Lock()
_last_request = 0.0
_client = AromePI()


def _limited(call, *args):
    global _last_request
    with _request_lock:
        sleep(max(0, .65 - (monotonic() - _last_request)))
        _last_request = monotonic()
        return call(*args)


@lru_cache(maxsize=2)
def _catalogue(bucket):
    return _limited(_client.catalogue)


@lru_cache(maxsize=2048)
def _point(coverage, seconds, lat, lon):
    return _limited(_client.sample, coverage,
                    [f'time({seconds})', f'lat({lat-.02:.3f},{lat+.02:.3f})',
                     f'long({lon-.02:.3f},{lon+.02:.3f})'], lat, lon)


def point_precipitation(lat, lon, observation_times=()):
    now = datetime.now(timezone.utc)
    lat, lon = round(lat, 2), round(lon, 2)
    if not (37.52 <= lat <= 55.38 and -11.98 <= lon <= 15.98):
        return {'frames': [], 'phases': {}, 'status': 'outside_domain'}
    ids = set(_catalogue(int(now.timestamp() // 300)))
    prefixes = ['TOTAL_WATER_PRECIPITATION__GROUND_OR_WATER_SURFACE___',
                'TOTAL_SNOW_PRECIPITATION__GROUND_OR_WATER_SURFACE___']
    pairs = {}
    for identifier in ids:
        if identifier.startswith(prefixes[0]) and identifier.endswith('_PT1H'):
            suffix = identifier[len(prefixes[0]):]
            snow = prefixes[1] + suffix
            if snow in ids:
                run = datetime.strptime(suffix[:-5], '%Y-%m-%dT%H.%M.%SZ').replace(tzinfo=timezone.utc)
                pairs[run] = (identifier, snow)
    if not pairs:
        raise AromeError('AROME-PI hourly rain/snow products unavailable')
    run = max(pairs)
    try:
        description = ET.fromstring(_limited(_client.describe, pairs[run][0]))
    except ET.ParseError:
        raise AromeError('Invalid AROME-PI description') from None
    ns = {'r': 'http://www.opengis.net/gml/3.3/rgrid'}
    leads = []
    for axis in description.findall('.//r:GeneralGridAxis', ns):
        if axis.findtext('r:gridAxesSpanned', namespaces=ns) == 'time':
            leads = [int(float(value)) for value in axis.findtext('r:coefficients', '', ns).split()]
    frames = []
    def amounts(selected_run, lead):
        rain, snow = [_point(i, lead, lat, lon) for i in pairs[selected_run]]
        if rain is None or snow is None or rain < 0 or snow < 0:
            return None
        return rain, snow
    for lead in leads:
        end = run + timedelta(seconds=lead)
        if lead % 3600 or not 0 < lead <= 21600 or end <= now:
            continue
        try:
            values = amounts(run, lead)
        except AromeError:
            # One slow or unavailable hour should not discard the other
            # forecast hours that were retrieved successfully.
            continue
        if values is not None:
            rain, snow = values
            # The ongoing hour straddles now; only its remaining fraction belongs
            # on the forecast side. Uniform allocation is explicitly marked.
            fraction = min(1., max(0., (end-now).total_seconds()/3600))
            rain, snow = rain*fraction, snow*fraction
            frames.append({'time': end.isoformat().replace('+00:00', 'Z'),
                           'period_minutes': fraction*60, 'partial': fraction < 1, 'rain_mm': rain, 'snow_mm': snow,
                           'snow_cm': snow, 'mm': rain+snow, 'kind': 'forecast'})
    phases = {}
    for stamp in observation_times:
        target = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
        if not now - timedelta(hours=25) <= target <= now:
            continue
        end = target.replace(minute=0, second=0, microsecond=0)
        if target.minute >= 30:
            end += timedelta(hours=1)
        selected_run = end - timedelta(hours=1)
        if selected_run not in pairs:
            continue
        try:
            values = amounts(selected_run, 3600)
        except AromeError:
            # Historical phase is enrichment; preserve forecast results when
            # an archived model field is temporarily unavailable.
            continue
        if values is not None and sum(values) > .001:
            phases[stamp] = values[1] / sum(values)
    return {'frames': frames, 'phases': phases, 'run': run.isoformat(),
            'snow_density_kg_m3': 100,
            'status': 'available' if frames else 'unavailable'}
