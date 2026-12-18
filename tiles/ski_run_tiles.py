"""Render downhill pistes from the Maps spatial index as transparent XYZ tiles."""
import io
import json
import math
import sqlite3
from contextlib import closing

from PIL import Image, ImageDraw

COLORS = {
    'novice': '#008743',
    'easy': '#005ce6',
    'intermediate': '#dc1826',
    'advanced': '#151515',
    'expert': '#151515',
    'extreme': '#151515',
    'freeride': '#ed7400',
}


def render_ski_runs(database, z, x, y, bounds):
    west, south, east, north = bounds
    with closing(sqlite3.connect(f'file:{database}?mode=ro&immutable=1', uri=True)) as db:
        rows = db.execute('''SELECT payload FROM bounds JOIN runs USING(id)
            WHERE east>=? AND west<=? AND north>=? AND south<=? ORDER BY id''',
                          (west, east, south, north)).fetchall()

    size = 512
    padding = 16
    image = Image.new('RGBA', (size + 2 * padding, size + 2 * padding))
    draw = ImageDraw.Draw(image)
    world = 2**z

    def pixel(lon, lat):
        column = (lon + 180) / 360 * world
        row = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * world
        return (round((column - x) * size) + padding, round((row - y) * size) + padding)

    paths = []
    for (payload,) in rows:
        feature = json.loads(payload)
        geometry = feature['geometry']
        area = geometry['type'] == 'Polygon'
        rings = geometry['coordinates'] if area else [geometry['coordinates']]
        color = COLORS.get(feature['properties']['difficulty'], '#737880')
        paths.extend(([pixel(lon, lat) for lon, lat in ring], color, 3 if area else 7)
                     for ring in rings)
    for points, _, width in paths:
        draw.line(points, fill='white', width=width + 4, joint='curve')
    for points, color, width in paths:
        draw.line(points, fill=color, width=width, joint='curve')

    tile = image.crop((padding, padding, size + padding, size + padding))
    output = io.BytesIO()
    tile.resize((256, 256), Image.Resampling.LANCZOS).save(output, format='PNG')
    return output.getvalue()
