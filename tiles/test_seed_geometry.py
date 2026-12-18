import unittest
from pyproj import Transformer
from shapely.geometry import box, Point
from shapely.ops import transform
from prepare_seed import italian_band
from seed import tile_bounds, tile_range


class SeedGeometryTest(unittest.TestCase):
    def test_band_stays_in_italy_and_stops_at_ten_kilometres(self):
        # given: WGS84 fixtures sharing a vertical national border in UTM 32N
        department = box(9, 44, 9.2, 44.2)
        italy = box(9.2, 43.8, 9.6, 44.4)
        # when
        band = italian_band(department, italy)
        # then: interiors are retained; France and the far Italian side are excluded
        to_metric = Transformer.from_crs(4326, 32632, always_xy=True).transform
        department_m = transform(to_metric, department)
        border_x = department_m.bounds[2]
        # Projection curves the longitude edge slightly; leave a 1 km margin
        # around the requested 10 km threshold for this synthetic fixture.
        interior = Point(border_x + 9000, (department_m.bounds[1] + department_m.bounds[3]) / 2)
        exterior = Point(border_x + 11000, (department_m.bounds[1] + department_m.bounds[3]) / 2)
        self.assertTrue(band.covers(interior))
        self.assertFalse(band.covers(exterior))
        self.assertEqual(band.intersection(department_m).area, 0)
        italy_m = transform(to_metric, italy)
        self.assertEqual(band.difference(italy_m).area, 0)

    def test_tile_enumerator_is_unique_and_intersects_the_region(self):
        # given: a compact geographic polygon
        region = box(7.1, 43.6, 7.3, 43.8)
        # when
        selected = list(tile_range(region, 12))
        # then
        coordinates = [(x, y) for x, y, _ in selected]
        self.assertEqual(len(coordinates), len(set(coordinates)))
        self.assertTrue(selected)
        self.assertTrue(all(region.intersects(box(*tile_bounds(12, x, y))) for x, y in coordinates))

if __name__ == '__main__':
    unittest.main()
