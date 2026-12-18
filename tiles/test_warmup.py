import sqlite3
import unittest
from unittest.mock import patch

import seed


class WarmupCoverageTest(unittest.TestCase):
    def test_sorbetto_does_not_claim_low_zoom_italian_overviews(self):
        self.assertEqual(seed.sorbetto_flag(italy=1, z=11, archive_covers_tile=True), 0)
        self.assertEqual(seed.sorbetto_flag(italy=1, z=12, archive_covers_tile=True), 1)
        self.assertEqual(seed.sorbetto_flag(italy=1, z=12, archive_covers_tile=False), 0)

    def test_uncovered_tile_is_skipped_and_covered_tile_is_warmed(self):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE tiles(z,x,y,france,italy,sorbetto,source_state,warm_state,verify_state,attempts,error,updated)")
        db.execute("CREATE TABLE results(layer,z,x,y,state,status,updated,error,cache_status)")
        db.executemany("INSERT INTO tiles(z,x,y,france,italy,sorbetto,warm_state) VALUES(?,?,?,?,?,?,?)", [
            (11, 1068, 745, 0, 1, 0, "error"),
            (11, 1068, 744, 1, 0, 0, "pending"),
        ])

        with patch.object(seed, "resilient_request", return_value=(200, None, "MISS")) as request:
            self.assertEqual(seed.run_phase(db, "token", "warm"), 0)

        self.assertEqual(request.call_count, 2)
        self.assertEqual(db.execute("SELECT warm_state FROM tiles WHERE y=745").fetchone()[0], "skipped")
        self.assertEqual(db.execute("SELECT warm_state FROM tiles WHERE y=744").fetchone()[0], "valid")
        self.assertIn("No source covers", db.execute("SELECT error FROM tiles WHERE y=745").fetchone()[0])
        db.close()


if __name__ == "__main__":
    unittest.main()
