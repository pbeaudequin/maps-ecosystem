"""Stream OpenSkiData into a weekly, atomically replaced spatial index."""
import gzip
import json
import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.request import Request, urlopen

DATABASE = Path('/data/pistes/runs.sqlite')
SOURCE = 'https://tiles.openskimap.org/geojson/runs.geojson'


def build(stream, target):
    temporary = target.with_suffix('.tmp')
    temporary.unlink(missing_ok=True)
    count = 0
    with closing(sqlite3.connect(temporary)) as db:
        db.execute('CREATE VIRTUAL TABLE bounds USING rtree(id, west, east, south, north)')
        db.execute('CREATE TABLE runs(id INTEGER PRIMARY KEY, payload TEXT)')
        # The export contains one feature per line, including full elevation profiles.
        if b'FeatureCollection' not in next(stream):
            raise ValueError('Unexpected OpenSkiData header')
        for line in stream:
            line = line.strip()
            if line == b']}':
                break
            if b'"downhill"' not in line:
                continue
            feature = json.loads(line.rstrip(b','))
            p = feature['properties']
            if p['status'] != 'operating' or 'downhill' not in p['uses']:
                continue
            geometry = feature['geometry']
            polygon = geometry['type'] == 'Polygon'
            if not polygon and geometry['type'] != 'LineString':
                continue
            rings = geometry['coordinates'] if polygon else [geometry['coordinates']]
            x, y = zip(*(point[:2] for point in rings[0]))
            if max(x) < -6 or min(x) > 17 or max(y) < 41 or min(y) > 49:
                continue
            paths = [[[round(a, 5), round(b, 5)] for a, b, *_ in ring] for ring in rings]
            geometry['coordinates'] = paths if polygon else paths[0]
            feature['properties'] = {key: p.get(key) for key in ('name', 'ref', 'difficulty')}
            count += 1
            db.execute('INSERT INTO bounds VALUES(?,?,?,?,?)', (count, min(x), max(x), min(y), max(y)))
            db.execute('INSERT INTO runs VALUES(?,?)', (count, json.dumps(feature, separators=(',', ':'))))
        else:
            raise ValueError('Incomplete GeoJSON')
        if count < 1000:
            raise ValueError('Insufficient downhill coverage')
        db.commit()
    temporary.replace(target)
    return count


def visible(west, south, east, north):
    if east - west > 1.5 or north - south > 1:
        return None
    with closing(sqlite3.connect(f'file:{DATABASE}?mode=ro&immutable=1', uri=True)) as db:
        rows = db.execute('''SELECT payload FROM bounds JOIN runs USING(id)
            WHERE east>=? AND west<=? AND north>=? AND south<=? LIMIT 3001''',
                          (west, east, south, north)).fetchall()
    return [row[0] for row in rows] if len(rows) <= 3000 else None


if __name__ == '__main__':
    while True:
        try:
            if not DATABASE.exists() or time.time() - DATABASE.stat().st_mtime >= 7 * 86400:
                headers = {'User-Agent': 'b8n-maps/1.0 (+http://localhost:18080)', 'Accept-Encoding': 'gzip'}
                with urlopen(Request(SOURCE, headers=headers), timeout=120) as response:
                    data = gzip.GzipFile(fileobj=response) if response.headers.get('Content-Encoding') == 'gzip' else response
                    print('Indexed downhill features:', build(data, DATABASE))
        except Exception:
            logging.exception('OpenSkiData refresh failed')
        time.sleep(3600)
