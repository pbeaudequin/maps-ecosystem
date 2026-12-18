"""ATHM raster delivery from local MBTiles."""
from contextlib import closing
import io
import sqlite3

from PIL import Image

import test_elevation_profiles as fixtures


def test_private_athm_tile_matches_the_offline_archive_and_rejects_missing_tiles():
    fixture = fixtures.ElevationProfilesTest()
    fixture.setUp()
    try:
        service = fixture.service
        archive = service.DATA / 'sources/athm/test.mbtiles'
        archive.parent.mkdir()
        picture = io.BytesIO()
        Image.new('RGBA', (256, 256), (30, 80, 190, 120)).save(picture, 'PNG')
        with closing(sqlite3.connect(archive)) as db:
            db.execute('CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)')
            db.execute('INSERT INTO tiles VALUES (14, 8528, ?, ?)', (2**14 - 1 - 5938, picture.getvalue()))
            db.commit()
        service.ATHM_ARCHIVES = [archive]

        url = '/athm/14/8528/5938.png'
        response = fixture.client.get(url, headers=fixture.headers)
        assert response.status_code == 200
        assert response.data == picture.getvalue()
        assert response.content_type == 'image/png'
        assert response.headers['Cache-Control'].startswith('private')
        assert fixture.client.get(url).status_code == 401
        assert fixture.client.get('/athm/14/8528/5939.png', headers=fixture.headers).status_code == 404
        assert fixture.client.get('/athm/16/8528/5938.png', headers=fixture.headers).status_code == 404
    finally:
        fixture.doCleanups()
