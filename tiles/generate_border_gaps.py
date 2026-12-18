"""Derive narrow country-source fills between disagreeing French and neighbor borders."""
import hashlib
import json
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import box, mapping, shape
from shapely.ops import transform, unary_union


BOUNDARIES = Path(__file__).parent / 'boundaries'
WIDTH_M = 1000
NEIGHBORS = {
    'italy': ('italy-national-boundary.geojson', (6.3, 43.5, 8.0, 46.2)),
    'switzerland': ('switzerland-national-boundary.geojson', (5.7, 45.7, 7.8, 47.8)),
}


def geometries(path):
    data = json.loads(path.read_bytes())
    return [shape(feature['geometry']) for feature in data['features']]


def main():
    older = BOUNDARIES / 'france-metropolitan-regions.geojson'
    alpine = BOUNDARIES / 'france-alpine-regions-ign-latest.geojson'
    old_data = json.loads(older.read_bytes())
    legacy_alpine_names = {'Auvergne-Rhône-Alpes', 'Provence-Alpes-Côte d’Azur',
                           "Provence-Alpes-Côte d'Azur"}
    france = unary_union(
        [shape(feature['geometry']) for feature in old_data['features']
         if feature['properties']['name'] not in legacy_alpine_names]
        + geometries(alpine)
    )
    project = Transformer.from_crs(4326, 32632, always_xy=True).transform
    unproject = Transformer.from_crs(32632, 4326, always_xy=True).transform
    features = []
    sources = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
               for path in (older, alpine)}
    for country, (filename, bounds) in NEIGHBORS.items():
        source = BOUNDARIES / filename
        sources[filename] = hashlib.sha256(source.read_bytes()).hexdigest()
        clip = box(*bounds)
        french = transform(project, france.intersection(clip))
        neighbor = transform(project, unary_union(geometries(source)).intersection(clip))
        gap = french.buffer(WIDTH_M).intersection(neighbor.buffer(WIDTH_M))
        gap = gap.difference(french.union(neighbor))
        features.append({'type': 'Feature', 'properties': {'country': country},
                         'geometry': mapping(transform(unproject, gap))})
    output = BOUNDARIES / 'france-neighbor-border-gaps.geojson'
    output.write_text(json.dumps({'type': 'FeatureCollection', 'features': features},
                                 separators=(',', ':')) + '\n')
    provenance = BOUNDARIES / 'france-neighbor-border-gaps-provenance.json'
    provenance.write_text(json.dumps({
        'purpose': 'Fill disagreement gaps between French and Italian/Swiss national contours',
        'method': 'Intersect 1 km metric buffers of clipped national polygons, then subtract both polygons',
        'crs_for_buffers': 'EPSG:32632',
        'clip_bounds_lon_lat': {name: bounds for name, (_, bounds) in NEIGHBORS.items()},
        'source_sha256': sources,
        'output_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
    }, indent=2) + '\n')

    # The Swiss and Italian contours also disagree along their shared alpine
    # border. Give only the unclaimed strip to Italy; Swiss pixels retain
    # priority where the official contours overlap.
    swiss_source = BOUNDARIES / 'switzerland-national-boundary.geojson'
    italy_source = BOUNDARIES / 'italy-national-boundary.geojson'
    clip = box(6.6, 45.8, 10.6, 47.2)
    swiss = transform(project, unary_union(geometries(swiss_source)).intersection(clip))
    italy = transform(project, unary_union(geometries(italy_source)).intersection(clip))
    gap = swiss.buffer(500).intersection(italy.buffer(500))
    gap = gap.difference(swiss.union(italy))
    output = BOUNDARIES / 'switzerland-italy-border-gaps.geojson'
    output.write_text(json.dumps({'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'properties': {'country': 'italy'},
         'geometry': mapping(transform(unproject, gap))}
    ]}, separators=(',', ':')) + '\n')
    provenance = BOUNDARIES / 'switzerland-italy-border-gaps-provenance.json'
    provenance.write_text(json.dumps({
        'purpose': 'Assign narrow gaps between the Swiss and Italian national contours to the Italian source',
        'method': 'Intersect 500 m metric buffers of clipped national polygons, then subtract both polygons',
        'crs_for_buffers': 'EPSG:32632',
        'clip_bounds_lon_lat': [6.6, 45.8, 10.6, 47.2],
        'source_sha256': {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in (swiss_source, italy_source)},
        'output_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
    }, indent=2) + '\n')


if __name__ == '__main__':
    main()
