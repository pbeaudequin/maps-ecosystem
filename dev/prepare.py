"""Generate local-only data and credentials. Run inside the Tiles image."""
from pathlib import Path
import os
import secrets
import sqlite3
import io
import numpy as np
import rasterio
from rasterio.transform import from_origin
from PIL import Image

root = Path('/dev-data')
for directory in ('secrets', 'maps', 'solar', 'tiles/sources/sorbetto', 'tiles/sources/tinitaly-1.1', 'tiles/cache', 'tiles/aqx'):
    (root / directory).mkdir(parents=True, exist_ok=True)
for name in ('traces', 'bra', 'avalanches', 'vigilance', 'ski-outings', 'strava-ski'):
    (root / 'maps' / name).mkdir(exist_ok=True)
manifest = root / 'maps/strava-ski/manifest.json'
if not manifest.exists():
    manifest.write_text('[]')
(root / 'tiles/.tiles-volume').touch()
token = root / 'secrets/access-token'
if not token.exists():
    token.write_text(secrets.token_hex(32))
    token.chmod(0o600)
ign_url = root / 'secrets/ign-url'
if not ign_url.exists():
    ign_url.write_text('https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2&STYLE=normal&FORMAT=image/png&TILEMATRIXSET=PM&TILEMATRIX={$z}&TILECOL={$x}&TILEROW={$y}')
# A small synthetic map pyramid around a public Alpine test location.
# Identical sample archives cover the border compositor without licensed imagery.
from PIL import ImageDraw
for source, filename in [('sorbetto', 'demo.mbtiles'), ('ign', 'samples.mbtiles'), ('igm-it', 'samples.mbtiles')]:
    archive = root / 'tiles/sources' / source / filename
    archive.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(archive) as db:
        db.execute('CREATE TABLE IF NOT EXISTS metadata(name TEXT, value TEXT)')
        if not db.execute("SELECT 1 FROM metadata WHERE name='bounds'").fetchone():
            db.execute("INSERT INTO metadata VALUES ('bounds', '6,43,9,47')")
        db.execute('CREATE TABLE IF NOT EXISTS tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB, UNIQUE(zoom_level,tile_column,tile_row))')
        for z in (12, 13, 14):
            cx, cy = 8528 >> (14-z), 5938 >> (14-z)
            for x in range(cx-3, cx+4):
                for y in range(cy-3, cy+4):
                    row = 2**z-1-y
                    if db.execute('SELECT 1 FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?', (z,x,row)).fetchone():
                        continue
                    yy, xx = np.indices((256,256))
                    height = 30*np.sin((xx+x*256)/220)+25*np.cos((yy+y*256)/180)
                    pixels = np.empty((256,256,3), dtype=np.uint8)
                    pixels[:]=[220,227,201]
                    pixels[np.mod(height,8)<0.6]=[151,139,112]
                    image=Image.fromarray(pixels)
                    ImageDraw.Draw(image).text((12,12),'SYNTHETIC MAP',fill=(80,88,68))
                    encoded=io.BytesIO()
                    image.save(encoded, format='PNG' if source=='igm-it' else 'JPEG')
                    db.execute('INSERT INTO tiles VALUES (?,?,?,?)',(z,x,row,encoded.getvalue()))
    os.chown(archive.parent,1000,1000)
    os.chown(archive,1000,1000)
terrain = root / 'tiles/sources/tinitaly-1.1/demo.tif'
if not terrain.exists():
    with rasterio.open(terrain, 'w', driver='GTiff', width=100, height=100, count=1,
                       dtype='float32', crs='EPSG:32632',
                       transform=from_origin(340000,5001000,10,10)) as dem:
        dem.write(np.full((100,100),1200,dtype='float32'),1)
import sys
sys.path.insert(0, '/app')
import aqx_access
aqx_access.DB_PATH = root / 'tiles/aqx/access.sqlite'
aqx_access.initialize()

# The application images run unprivileged. Set ownership on the demo paths only.
for path in ('maps', 'maps/traces', 'maps/bra', 'maps/avalanches', 'maps/vigilance',
             'maps/ski-outings', 'maps/strava-ski', 'maps/strava-ski/manifest.json',
             'tiles', 'tiles/aqx', 'tiles/aqx/access.sqlite', 'tiles/.tiles-volume', 'tiles/cache', 'tiles/sources',
             'tiles/sources/sorbetto', 'tiles/sources/sorbetto/demo.mbtiles',
             'tiles/sources/tinitaly-1.1', 'tiles/sources/tinitaly-1.1/demo.tif',
             'solar', 'secrets', 'secrets/access-token', 'secrets/ign-url'):
    os.chown(root / path, 1000, 1000)
