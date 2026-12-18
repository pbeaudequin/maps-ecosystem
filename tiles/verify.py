"""Offline API contract checks against the user-approved Lombarde mosaic."""
import io
import os
from pathlib import Path
import sys
import unittest
import tempfile
from concurrent.futures import ThreadPoolExecutor
from PIL import Image

import app

PROTOTYPE=Path(os.environ['TILES_REFERENCE'])
AUTH={'Authorization':'Bearer '+app.TOKEN}

def prohibit_network(event,args):
    if event=='socket.connect':
        raise RuntimeError('Upstream disabled during contract verification')
sys.addaudithook(prohibit_network)

class TileContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cache = tempfile.TemporaryDirectory(prefix='tiles-contract-')
        app.CACHE_ROOT = Path(cls.cache.name)
        app.CACHE = app.CACHE_ROOT / app.CACHE_VERSION
        app.CACHE.mkdir()
        app.cache_size = 0

    @classmethod
    def tearDownClass(cls):
        cls.cache.cleanup()

    def test_complete_approved_mosaics(self):
        for layer,filename in [('topo','lombarde-merged-map.png'),('topo-slopes','lombarde-merged-slopes-map.png')]:
            expected=Image.open(PROTOTYPE/'evidence'/filename).convert('RGBA')
            with app.app.test_client() as client:
                for row in range(5):
                    for col in range(5):
                        path=f'/{layer}/15/{17032+col}/{11888+row}.png'
                        response=client.get(path,headers=AUTH)
                        self.assertEqual(response.status_code,200,path)
                        self.assertEqual(response.content_type,'image/png')
                        with Image.open(io.BytesIO(response.data)) as actual:
                            self.assertEqual(actual.convert('RGBA').tobytes(),expected.crop((col*256,row*256,(col+1)*256,(row+1)*256)).tobytes(),path)
                        again=client.get(path,headers=AUTH)
                        self.assertEqual(again.headers['X-Tile-Cache'],'HIT')
                        self.assertEqual(again.data,response.data)

    def test_authentication_applies_even_to_cached_tiles(self):
        with app.app.test_client() as client:
            path='/topo/15/17034/11889.png'
            self.assertEqual(client.get(path,headers=AUTH).status_code,200)
            for headers in [{},{'Authorization':'Bearer wrong'}]:
                response=client.get(path,headers=headers)
                self.assertEqual(response.status_code,401)
                self.assertEqual(response.headers['Cache-Control'],'no-store')

    def test_invalid_or_uncovered_coordinates_do_not_look_like_tiles(self):
        with app.app.test_client() as client:
            for path in ['/topo/17/0/0.png','/topo/15/32768/0.png','/topo/15/0/0.png','/topo/15/17034/20878.png']:
                self.assertEqual(client.get(path,headers=AUTH).status_code,404,path)

    def test_simultaneous_requests_share_valid_output(self):
        def get_tile(_):
            with app.app.test_client() as client:
                response=client.get('/slopes/15/17034/11889.png',headers=AUTH)
                self.assertEqual(response.status_code,200)
                return response.data
        with ThreadPoolExecutor(max_workers=8) as pool:
            images=list(pool.map(get_tile,range(8)))
        self.assertEqual(len(set(images)),1)
        with Image.open(io.BytesIO(images[0])) as overlay:
            self.assertLessEqual(overlay.getchannel('A').getextrema()[1],round(255*.34))

if __name__=='__main__':
    unittest.main(verbosity=2)
