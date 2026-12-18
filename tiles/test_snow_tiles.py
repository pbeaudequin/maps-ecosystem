"""Rendered snow masks must follow amounts, time windows and archive coverage."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import rasterio
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

import snow_tiles as snow


class SnowTileChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.end = datetime(2026,11,12,10,tzinfo=timezone.utc)
        self.start = self.end-timedelta(hours=24)
        (self.root/'coverage.json').write_text(json.dumps({'start':self.start.isoformat(),'end':self.end.isoformat()}))
        self.transform = from_bounds(*transform_bounds('EPSG:4326','EPSG:3857',6.88,45.84,6.90,45.86),256,256)
        self.stripe = self.root/'stripe-08'
        self.stripe.mkdir()
        self.patch = patch.object(snow.archive,'FRANCE_ROOT',self.root)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def event(self, stamp, values):
        path = self.stripe/f'event_{stamp.strftime("%Y%m%dT%H%M%SZ")}.tif'
        with rasterio.open(path,'w',driver='GTiff',width=2,height=2,count=1,dtype='uint32',crs='EPSG:4326',transform=from_bounds(6.88,45.84,6.90,45.86,2,2),nodata=0) as ds:
            ds.write(np.array(values,dtype=np.uint32),1)

    def test_flakes_only_on_snow_cells_and_keep_transparent_rain(self):
        self.event(self.end,[[200,0],[200,0]])
        values = snow.snow_grid(self.start,self.end,'france',self.transform)
        rgba = snow.snowflake_rgba(values)
        self.assertAlmostEqual(float(values[100,50]),2)
        self.assertEqual(float(values[100,200]),0)
        self.assertGreater(np.count_nonzero(rgba[:,:120,3]),100)
        self.assertFalse(rgba[:,140:,3].any())
        self.assertTrue(((rgba[:,:,:3]>245).all(axis=2)&(rgba[:,:,3]>200)).any())
        self.assertTrue(((rgba[:,:,:3]<70).all(axis=2)&(rgba[:,:,3]>100)).any())

    def test_changing_period_removes_old_snow_and_prorates_partial_hours(self):
        self.event(self.end-timedelta(hours=12),[[200,200],[200,200]])
        values = snow.snow_grid(self.end-timedelta(hours=1),self.end,'france',self.transform)
        self.assertFalse(snow.snowflake_rgba(values)[:,:,3].any())
        self.event(self.end,[[200,200],[200,200]])
        partial = snow.snow_grid(self.end-timedelta(minutes=30),self.end,'france',self.transform)
        self.assertAlmostEqual(float(partial[100,100]),1)

    def test_unknown_coverage_and_outside_source_remain_transparent(self):
        self.event(self.end,[[200,200],[200,200]])
        for start,end,transform in [
            (self.start-timedelta(hours=2),self.start,self.transform),
            (self.end,self.end+timedelta(hours=1),self.transform),
            (self.start,self.end,from_bounds(-1000,-1000,0,0,256,256)),
        ]:
            self.assertFalse(snow.snow_grid(start,end,'france',transform).any())

    def test_archive_lag_retains_known_snow(self):
        self.event(self.end,[[200,200],[200,200]])
        values = snow.snow_grid(self.start,self.end+timedelta(minutes=55),'france',self.transform)
        self.assertAlmostEqual(float(values[100,100]),2)

    def test_daily_paca_archive_and_missing_day(self):
        with patch.object(snow.archive,'PACA_ROOT',self.root):
            self.end=self.end.replace(hour=0)
            start=self.end-timedelta(days=10)
            (self.root/'coverage.json').write_text(json.dumps({'start':start.isoformat(),'end':self.end.isoformat()}))
            self.event(self.end,[[200,200],[200,200]])
            self.stripe.joinpath(f'event_{self.end.strftime("%Y%m%dT%H%M%SZ")}.tif').rename(self.root/f'event_{self.end.strftime("%Y%m%dT%H%M%SZ")}.tif')
            self.assertGreater(snow.snow_grid(start,self.end,'paca',self.transform).max(),0)
            (self.root/'coverage.json').write_text(json.dumps({'start':start.isoformat(),'end':self.end.isoformat(),'missing_days':['2026-11-11']}))
            self.assertFalse(snow.snow_grid(start,self.end,'paca',self.transform).any())

    def test_neighbor_tiles_share_one_grid_even_on_concurrent_cache_misses(self):
        from concurrent.futures import ThreadPoolExecutor
        from io import BytesIO
        from PIL import Image
        snow.snow_png.cache_clear()
        snow._snow_grid.cache_clear()
        values=np.zeros((256,256),dtype=np.float32)
        values[:,:128]=2
        with patch.object(snow,'snow_grid',return_value=values) as read:
            def render(index):
                return snow.snow_png(self.start,self.end,'france',self.transform,'first',4,index%4,index//4)
            with ThreadPoolExecutor(max_workers=8) as pool:
                tiles=list(pool.map(render,range(16)))
            self.assertEqual(read.call_count,1)
            for index,tile in enumerate(tiles):
                alpha=np.asarray(Image.open(BytesIO(tile)))[:,:,3]
                self.assertEqual(bool(alpha.any()),index%4<2)
            snow.snow_png(self.start,self.end,'france',self.transform,'next',4,0,0)
            self.assertEqual(read.call_count,2,'archive advances must invalidate shared grids')

    def test_regional_window_replaces_only_its_region_and_skips_outside_tiles(self):
        from io import BytesIO
        from PIL import Image
        snow.snow_png.cache_clear()
        snow._snow_grid.cache_clear()
        regional_start=self.start+timedelta(minutes=35)
        regional_end=self.end+timedelta(minutes=35)
        geometry=json.dumps({'type':'Polygon','coordinates':[[[6.88,45.84],[6.89,45.84],[6.89,45.86],[6.88,45.86],[6.88,45.84]]]})
        def amounts(start,*args):
            return np.full((256,256),0 if start==regional_start else 2,dtype=np.float32)
        with patch.object(snow,'snow_grid',side_effect=amounts) as read:
            tile=snow.snow_png(self.start,self.end,'france',self.transform,'regional',1,0,0,
                               regional_start,regional_end,geometry)
            alpha=np.asarray(Image.open(BytesIO(tile)))[:,:,3]
            self.assertFalse(alpha[:,:120].any(),'new regional window is dry')
            self.assertTrue(alpha[:,140:].any(),'outside region retains national snow')
            self.assertEqual(read.call_count,2)
            self.assertEqual(read.call_args_list[1].args[2],'paca')
            far_geometry=json.dumps({'type':'Polygon','coordinates':[[[0,0],[1,0],[1,1],[0,1],[0,0]]]})
            snow.snow_png(self.start,self.end,'france',self.transform,'outside',1,0,0,
                          regional_start,regional_end,far_geometry)
            self.assertEqual(read.call_count,3,'outside PACA needs only the national grid')
            full_geometry=json.dumps({'type':'Polygon','coordinates':[[[6.87,45.83],[6.91,45.83],[6.91,45.87],[6.87,45.87],[6.87,45.83]]]})
            snow.snow_png(self.start,self.end,'france',self.transform,'inside',1,0,0,
                          regional_start,regional_end,full_geometry)
            self.assertEqual(read.call_count,4,'inside PACA needs only the regional grid')

    def test_native_sums_are_reused_across_different_map_tiles(self):
        from affine import Affine
        self.event(self.end,[[200,200],[200,200]])
        snow._native_snow.cache_clear()
        original=snow.rasterio.open
        with patch.object(snow.rasterio,'open',wraps=original) as read:
            first=snow.snow_grid(self.start,self.end,'france',self.transform)
            other=snow.snow_grid(self.start,self.end,'france',self.transform@Affine.translation(128,0))
            self.assertEqual(read.call_count,1)
            self.assertAlmostEqual(float(first.max()),2)
            self.assertAlmostEqual(float(other.max()),2)


if __name__ == '__main__':
    unittest.main()
