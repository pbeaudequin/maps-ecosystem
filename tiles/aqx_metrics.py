"""Bounded, in-process personal usage metrics. Prometheus owns the history."""
from collections import OrderedDict
from bisect import bisect_left
from functools import lru_cache
import re
import json
import math
import threading
import time

from datetime import datetime, timezone

HTTP_BUCKETS = (.00025,.0005,.00075,.001,.0015,.002,.003,.005,.01,.025,.05,.1,.25,.5,1,2.5,5,10,30,60,120)
GEO_TTL = 86400
GEO_PER_KEY = 256
GEO_TOTAL = 2048
LAYERS = {'topo','topo-slopes','topo-slopes-full','slopes','slopes-full','athm',
          'radar','radar-range','snow-range','elevation','elevation_profile',
          'precipitation_point','radar_point_history','preview','radar_status'}


def labels(**values):
    return '{' + ','.join(f'{k}={json.dumps(str(v), ensure_ascii=False)}' for k,v in values.items()) + '}'


def coarse_cell(z, x, y):
    if not all(isinstance(v, int) for v in (z, x, y)) or not 0 <= z <= 22:
        return None
    if not (0 <= x < 2**z and 0 <= y < 2**z):
        return None
    return 'overview' if z < 10 else f'{x >> (z-10)}:{y >> (z-10)}'


CLIENT = re.compile(r'(AlpineQuest|Cartograph)(?:[ /v-]+(\d{1,3}(?:\.\d{1,3}){0,2}))?', re.IGNORECASE)


@lru_cache(maxsize=128)
def identify_client(user_agent, issued_application):
    match = CLIENT.search(user_agent)
    if match:
        return match[1].lower(), match[2] or 'unknown', 'user_agent'
    return issued_application if issued_application in ('alpinequest','cartograph') else 'unknown', 'unknown', 'issued_format'


class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.counts = {}
        self.clients = {}
        self.geo = OrderedDict()
        self.evictions = 0
        self.pending = {}
        self.flush_errors = 0
        self.cache_counts = {}
        self.upstream_counts = {}
        self.last_used_timestamp = 0
        self.http_bins = [0] * (len(HTTP_BUCKETS) + 1)
        self.http_sum = 0.0

    def prune(self, timestamp):
        while self.geo and next(iter(self.geo.values()))[2] < timestamp - GEO_TTL:
            self.geo.popitem(last=False)

    def record(self, key_id, layer, status, byte_count, cell=None, ip=None,
               application='unknown', client_version='unknown', client_source='issued_format', cache=None):
        layer = layer if layer in LAYERS else 'other'
        success = 200 <= status < 300 or status == 304
        outcome = 'not_modified' if status == 304 else 'success' if success else f'{status//100}xx'
        byte_count = 0 if status == 304 else byte_count
        with self.lock:
            counter = self.counts.setdefault((key_id,application,layer,outcome), [0,0])
            counter[0] += 1
            counter[1] += byte_count
            self.clients[(key_id,application)] = (client_version,client_source)
            if cache is not None:
                cached = self.cache_counts.setdefault((key_id,application,layer,cache),[0,0])
                cached[0] += 1
                cached[1] += byte_count
            if success and not isinstance(key_id, int):
                self.last_used_timestamp = time.time()
            if success and isinstance(key_id, int):
                timestamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
                first = self.pending.get(key_id, (timestamp,))[0]
                self.pending[key_id] = (first, timestamp, ip)
            if not success or cell is None:
                return
            timestamp = time.monotonic()
            self.prune(timestamp)
            key = (key_id, application, cell)
            if key not in self.geo:
                same = [k for k in self.geo if k[0] == key_id]
                if len(same) >= GEO_PER_KEY:
                    del self.geo[same[0]]
                    self.evictions += 1
                if len(self.geo) >= GEO_TOTAL:
                    self.geo.popitem(last=False)
                    self.evictions += 1
            counter = self.geo.setdefault(key,[0,0,timestamp])
            counter[0] += 1
            counter[1] += byte_count
            counter[2] = timestamp
            self.geo.move_to_end(key)

    def observe_http(self, duration):
        # One non-cumulative bin per request. Prefix sums are computed at scrape.
        index = bisect_left(HTTP_BUCKETS, duration)
        with self.lock:
            self.http_bins[index] += 1
            self.http_sum += duration

    def record_upstream(self, source, application, outcome):
        with self.lock:
            key = (source, application, outcome)
            self.upstream_counts[key] = self.upstream_counts.get(key, 0) + 1

    def flush_metadata(self):
        import aqx_access
        with self.lock:
            pending, self.pending = self.pending, {}
        if not pending:
            return
        try:
            aqx_access.record_uses(pending)
        except Exception:
            with self.lock:
                self.flush_errors += 1
                for key, previous in pending.items():
                    current = self.pending.get(key, previous)
                    self.pending[key] = (previous[0], current[1], current[2])
            raise

    def render(self, service='tiles'):
        # Copy bounded state under the lock; serialization and map conversion must
        # never hold up tile requests during a Prometheus scrape.
        with self.lock:
            self.prune(time.monotonic())
            counts = [(key, tuple(value)) for key, value in self.counts.items()]
            geo = [(key, tuple(value)) for key, value in self.geo.items()]
            clients = list(self.clients.items())
            caches = [(key,tuple(value)) for key,value in self.cache_counts.items()]
            upstream = list(self.upstream_counts.items())
            last_used = self.last_used_timestamp
            http_bins, http_sum = tuple(self.http_bins), self.http_sum
            evictions, errors, pending = self.evictions, self.flush_errors, len(self.pending)
        lines=[]
        lines.extend(['# HELP http_server_request_duration_seconds Server handling time before response transfer; health and metrics excluded.',
                      '# TYPE http_server_request_duration_seconds histogram'])
        cumulative = 0
        for bound, count in zip((*HTTP_BUCKETS, '+Inf'), http_bins):
            cumulative += count
            lines.append(f'http_server_request_duration_seconds_bucket{labels(service=service,le=bound)} {cumulative}')
        lines.extend([f'http_server_request_duration_seconds_sum{labels(service=service)} {http_sum}',
                      f'http_server_request_duration_seconds_count{labels(service=service)} {cumulative}'])
        for name in ('aqx_requests_total','aqx_response_bytes_total','aqx_geo_requests_total','aqx_geo_response_bytes_total','aqx_geo_evictions_total','aqx_cache_requests_total','aqx_cache_response_bytes_total','tiles_upstream_requests_total'):
            lines.extend([f'# HELP {name} Tile client usage; counters reset on Tiles restart or geographic eviction.',f'# TYPE {name} counter'])
        for (key_id,application,layer,outcome),(calls,size) in counts:
            tag=labels(key_id=key_id,application=application,layer=layer,outcome=outcome)
            lines.extend([f'aqx_requests_total{tag} {calls}',f'aqx_response_bytes_total{tag} {size}'])
        for (key_id,application,cell),(calls,size,_) in geo:
            tags={'key_id':key_id,'application':application,'cell':cell}
            if cell != 'overview':
                x,y=map(int,cell.split(':'))
                latitude = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + .5) / 1024))))
                tags.update(latitude=round(latitude,6), longitude=round((x+.5)/1024*360-180,6))
            tag=labels(**tags)
            lines.extend([f'aqx_geo_requests_total{tag} {calls}',f'aqx_geo_response_bytes_total{tag} {size}'])
        for (key_id,application,layer,cache),(calls,size) in caches:
            tag=labels(key_id=key_id,application=application,layer=layer,cache=cache)
            lines.extend([f'aqx_cache_requests_total{tag} {calls}',f'aqx_cache_response_bytes_total{tag} {size}'])
        for (source,application,outcome),calls in upstream:
            lines.append(f'tiles_upstream_requests_total{labels(source=source,application=application,outcome=outcome)} {calls}')
        if service == 'maps':
            lines.append(f'aqx_key_last_used_timestamp_seconds{labels(key_id="maps")} {last_used}')
        lines.extend(['# HELP aqx_client_info Last self-reported client version or issued-format fallback.', '# TYPE aqx_client_info gauge'])
        for (key_id,application),(version,source) in clients:
            lines.append(f'aqx_client_info{labels(key_id=key_id,application=application,client_version=version,source=source)} 1')
        lines.extend([f'aqx_geo_evictions_total{labels(service=service)} {evictions}', '# HELP aqx_geo_active_cells Number of in-memory geographic cells.', '# TYPE aqx_geo_active_cells gauge',f'aqx_geo_active_cells{labels(service=service)} {len(geo)}',
                      '# HELP aqx_metadata_flush_errors_total Failed asynchronous registry batches.', '# TYPE aqx_metadata_flush_errors_total counter', f'aqx_metadata_flush_errors_total{labels(service=service)} {errors}',
                      '# HELP aqx_metadata_pending_keys Keys waiting for their registry metadata update.', '# TYPE aqx_metadata_pending_keys gauge', f'aqx_metadata_pending_keys{labels(service=service)} {pending}'])
        return '\n'.join(lines)+'\n'


usage = Metrics()


def start_metadata_writer():
    """One daemon per Gunicorn worker; request handling performs no SQLite writes."""
    if getattr(usage, 'writer', None) is not None:
        return
    def run():
        while True:
            time.sleep(30)
            try:
                usage.flush_metadata()
            except Exception:
                # Error count is exposed; preserve queued metadata for the next attempt.
                pass
    usage.writer = threading.Thread(target=run, name='aqx-metadata', daemon=True)
    usage.writer.start()
