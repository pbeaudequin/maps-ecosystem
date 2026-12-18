"""Bounded tile latency check. The manifest contains paths, never credentials.

Run on a client outside the containers to avoid consuming their CPU quotas.
Use --authorization-file for a pre-existing Basic/Bearer header when necessary.
Cold runs require an isolated empty derived cache; never purge production caches.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import math
from pathlib import Path
import ssl
import statistics
import threading
import time
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('base_url')
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--concurrency', type=int, default=16)
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--p95-ms', type=float, default=200)
    parser.add_argument('--authorization-file', type=Path)
    args = parser.parse_args()
    url = urlsplit(args.base_url)
    paths = json.loads(args.manifest.read_text())
    assert len(paths) >= 100 and len(set(paths)) == len(paths)
    headers = {}
    if args.authorization_file:
        headers['Authorization'] = args.authorization_file.read_text().strip()
    context = ssl.create_default_context()
    local = threading.local()

    def get(path):
        started = time.perf_counter()
        try:
            if not hasattr(local, 'connection'):
                cls = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
                kwargs = {'context': context} if url.scheme == 'https' else {}
                local.connection = cls(url.hostname, url.port, timeout=30, **kwargs)
            conn = local.connection
            conn.request('GET', url.path.rstrip('/') + path, headers=headers)
            response = conn.getresponse()
            body = response.read()
            ok = response.status == 200 and body.startswith(b'\x89PNG\r\n\x1a\n')
            return {'ms': (time.perf_counter() - started) * 1000,
                    'ok': ok, 'status': response.status,
                    'cache': response.getheader('X-Tile-Cache'), 'bytes': len(body)}
        except Exception as error:
            return {'ms': (time.perf_counter() - started) * 1000,
                    'ok': False, 'error': type(error).__name__, 'cache': None}

    success = True
    for run in range(args.rounds):
        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            rows = list(pool.map(get, paths))
        times = sorted(r['ms'] for r in rows)
        p95 = times[math.ceil(len(times) * .95) - 1]
        result = {'run': run + 1, 'requests': len(rows), 'concurrency': args.concurrency,
                  'p50_ms': round(statistics.median(times), 2), 'p95_ms': round(p95, 2),
                  'max_ms': round(max(times), 2), 'errors': sum(not r['ok'] for r in rows),
                  'cache': dict(Counter(r['cache'] for r in rows))}
        result['pass'] = result['errors'] == 0 and p95 < args.p95_ms
        success &= result['pass']
        print(json.dumps(result), flush=True)
    raise SystemExit(0 if success else 1)


if __name__ == '__main__':
    main()
