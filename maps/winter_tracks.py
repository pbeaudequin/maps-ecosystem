"""Local catalogue of Fondation Petzl winter tracks published by IGN."""
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Lock, Thread
from time import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen


WFS = 'https://data.geopf.fr/wfs'
SOURCE = 'TRACES.RANDO.HIVERNALE:traces_rando_hivernale'
PAGE_SIZE = 1000


def import_tracks(target):
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(dir=target.parent, suffix='.sqlite')
    os.close(fd)
    temporary = Path(filename)
    try:
        with closing(sqlite3.connect(temporary)) as db:
            db.executescript("""
                CREATE TABLE tracks (id INTEGER PRIMARY KEY, source_id TEXT UNIQUE,
                    name TEXT, departure TEXT, arrival TEXT, delicate INTEGER, geometry TEXT);
                CREATE VIRTUAL TABLE extent USING rtree(id, west, east, south, north);
                CREATE INDEX track_name ON tracks(name, departure, arrival);
            """)
            offset, total = 0, None
            while total is None or offset < total:
                query = urlencode({
                    'service': 'WFS', 'version': '2.0.0', 'request': 'GetFeature',
                    'typeNames': SOURCE, 'srsName': 'CRS:84', 'outputFormat': 'application/json',
                    'count': PAGE_SIZE, 'startIndex': offset,
                })
                request = Request(f'{WFS}?{query}', headers={'User-Agent': 'Maps/1.0 (maps.example.invalid)'})
                with urlopen(request, timeout=30) as response:
                    page = json.load(response)
                if total is None:
                    total = int(page['numberMatched'])
                features = page['features']
                if int(page['numberMatched']) != total or not features or offset + len(features) > total:
                    raise ValueError('Incomplete IGN winter track catalogue')
                for feature in features:
                    properties, geometry = feature['properties'], feature['geometry']
                    # A physical segment can belong to several named routes.
                    # The WFS feature ID is unique within this edition.
                    source_id = feature['id']
                    if geometry['type'] not in ('LineString', 'MultiLineString'):
                        raise ValueError('Invalid IGN winter track geometry')
                    lines = as_lines(geometry)
                    points = [point for line in lines for point in line]
                    x, y = zip(*(point[:2] for point in points))
                    cursor = db.execute('INSERT INTO tracks VALUES (NULL,?,?,?,?,?,?)', (
                        source_id, properties['nom_de_la_trace'], properties['toponyme_de_depart'],
                        properties['toponyme_d_arrivee'], properties['passage_delicat'],
                        json.dumps(geometry, separators=(',', ':')),
                    ))
                    db.execute('INSERT INTO extent VALUES (?,?,?,?,?)',
                               (cursor.lastrowid, min(x), max(x), min(y), max(y)))
                offset += len(features)
            db.commit()
        temporary.replace(target)
        return offset
    finally:
        temporary.unlink(missing_ok=True)


def as_lines(geometry):
    coordinates = geometry['coordinates']
    return [coordinates] if geometry['type'] == 'LineString' else coordinates


def feature(row):
    return {'type': 'Feature', 'id': row['source_id'], 'geometry': json.loads(row['geometry']),
            'properties': {key: row[key] for key in ('name', 'departure', 'arrival', 'delicate')}}


class WinterTracks:
    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.last_attempt = 0.0

    def refresh_if_due(self):
        try:
            age = time() - self.path.stat().st_mtime
        except FileNotFoundError:
            age = float('inf')
        if age >= 7 * 86400 and time() - self.last_attempt >= 3600 and self.lock.acquire(False):
            self.last_attempt = time()
            Thread(target=self._refresh, daemon=True).start()

    def _refresh(self):
        try:
            count = import_tracks(self.path)
            logging.getLogger(__name__).info('Cached %d IGN winter track segments', count)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            logging.getLogger(__name__).exception('IGN winter tracks refresh failed')
        finally:
            self.lock.release()

    def connect(self):
        db = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
        return db

    def visible(self, bounds):
        west, south, east, north = bounds
        with closing(self.connect()) as db:
            rows = db.execute("""
                SELECT tracks.* FROM extent JOIN tracks ON extent.id = tracks.id
                WHERE extent.east >= ? AND extent.west <= ?
                    AND extent.north >= ? AND extent.south <= ? LIMIT 801
            """, (west, east, south, north)).fetchall()
        return {'type': 'FeatureCollection', 'features': [feature(row) for row in rows] if len(rows) <= 800 else [],
                'zoom_required': len(rows) > 800}

    def profile(self, source_id):
        with closing(self.connect()) as db:
            selected = db.execute('SELECT * FROM tracks WHERE source_id = ?', (source_id,)).fetchone()
            if selected is None:
                return None
            rows = db.execute("""
                SELECT * FROM tracks WHERE name IS ? AND departure IS ? AND arrival IS ?
                    AND source_id != ?
            """, (selected['name'], selected['departure'], selected['arrival'], source_id)).fetchall()
        lines = as_lines(json.loads(selected['geometry']))
        candidates = [line for row in rows for line in as_lines(json.loads(row['geometry']))]
        # Extend only at an unambiguous shared endpoint. Preserve disconnected geometry.
        for index, line in enumerate(lines):
            for from_start in (True, False):
                if from_start:
                    line = line[::-1]
                while True:
                    matches = [(i, other if other[0] == line[-1] else other[::-1])
                               for i, other in enumerate(candidates)
                               if line[-1] in (other[0], other[-1])]
                    if len(matches) != 1:
                        break
                    i, other = matches[0]
                    line.extend(other[1:])
                    candidates.pop(i)
                if from_start:
                    line.reverse()
            lines[index] = line
        return lines


if __name__ == '__main__':
    import sys

    print(import_tracks(Path(sys.argv[1])))
