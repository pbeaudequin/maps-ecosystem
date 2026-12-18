import csv
import gzip
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import archive
import history


class TestHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, value in (("ROOT", self.root), ("RESERVE", 0)):
            p = patch.object(archive, name, value)
            p.start()
            self.addCleanup(p.stop)

    def read(self, name):
        with gzip.open(self.root / name, "rt", newline="") as f:
            return list(csv.reader(f, delimiter=";"))

    def test_hourly_preserves_source_values_and_geographic_boundary(self):
        source = (b'LON;LAT;AAAAMMJJHH;TSNEIGE;QTSNEIGE;INFRAR;QINFRAR\n'
                  b'7;44;1995123123;-1;1;;\n'
                  b'7;44;1996010100;;2;5;9\n'
                  b'6;46;1996010101;-5;1;;\n'
                  b'2;48;1996010101;-3;1;30;1\n')
        result = history.parse_and_store(io.BytesIO(gzip.compress(source)), "hourly-73")
        self.assertEqual(result[:2], (1, 2))
        rows = self.read("hourly-73-199601.csv.gz")
        self.assertEqual(rows[1], ["7", "44", "1996010100", "", "2", "5", "9"])
        self.assertEqual(rows[2][3:], ["-5", "1", "", ""])
        self.assertFalse((self.root / "hourly-73-199512.csv.gz").exists())

    def test_valid_source_without_matching_station_is_recorded_empty(self):
        source = b'LON;LAT;AAAAMMJJHH\n2;48;1999010100\n'
        self.assertEqual(history.parse_and_store(io.BytesIO(gzip.compress(source)), "hourly-73"), (0, 0, "-", "-"))
        self.assertFalse(list(self.root.glob("*.gz")))

    def test_nivo_preserves_utc_source_time(self):
        source = (b'lon,lat,validity_time,temperature\n'
                  b'7,44,1996-02-01T06:00:00Z,-2\n')
        history.parse_and_store(io.BytesIO(gzip.compress(source)), "nivo")
        self.assertEqual(self.read("nivo-199602.csv.gz")[1][2], "1996-02-01T06:00:00Z")

    def test_truncated_or_malformed_source_does_not_publish(self):
        source = b'LON;LAT;AAAAMMJJHH;T\n7;44;2001010100;1\n'
        for body in (gzip.compress(source)[:-5], gzip.compress(source + b'7;44;2001010101\n')):
            with self.assertRaises((EOFError, ValueError)):
                history.parse_and_store(io.BytesIO(body), "hourly-73")
            self.assertFalse((self.root / "hourly-73-200101.csv.gz").exists())

    def test_range_reader_checks_identity_and_never_exceeds_length(self):
        source = b"0123456789"
        class Response:
            def __init__(self, data, headers, status=206):
                self.data = data
                self.headers = headers
                self.status = status
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, count):
                return self.data[:count]
        def fake_open(req, timeout):
            if req.get_method() == "HEAD":
                return Response(b"", {"Content-Length": "10", "ETag": "rev"}, 200)
            start, end = map(int, req.headers["Range"].split("=")[1].split("-"))
            self.assertEqual(req.headers["If-match"], "rev")
            return Response(source[start:end + 1], {"ETag": "rev", "Content-Range": f"bytes {start}-{end}/10"})
        with patch.object(history, "urlopen", side_effect=fake_open):
            r = history.RangedSource("https://example.com/file", block_size=4)
            self.assertEqual(r.read(3), b"012")
            self.assertEqual(r.read(6), b"345678")
            self.assertEqual(r.read(10), b"9")

    def test_changed_source_etag_is_rejected(self):
        class Response:
            def __init__(self, headers, status):
                self.headers = headers
                self.status = status
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, count):
                return b"abc"
        responses = [Response({"Content-Length": "3", "ETag": "old"}, 200),
                     Response({"Content-Range": "bytes 0-2/3", "ETag": "new"}, 206)]
        with patch.object(history, "urlopen", side_effect=responses):
            source = history.RangedSource("https://example.com/file")
            with self.assertRaisesRegex(ValueError, "source changed"):
                source.read(3)

    def test_never_replace_more_complete_month(self):
        file = self.root / "hourly-73-200101.csv.gz"
        old = gzip.compress(b'LON;LAT;AAAAMMJJHH\n7;44;2001010100\n7;44;2001010101\n')
        file.write_bytes(old)
        body = gzip.compress(b'LON;LAT;AAAAMMJJHH\n7;44;2001010100\n')
        with self.assertRaisesRegex(ValueError, "incomplete upstream"):
            history.parse_and_store(io.BytesIO(body), "hourly-73")
        self.assertEqual(file.read_bytes(), old)

    def test_historical_ceiling_does_not_replace_existing_file(self):
        file = self.root / "sample"; file.write_bytes(b"old")
        with patch.object(history, "HISTORY_CEILING", 5000):
            with self.assertRaisesRegex(OSError, "ceiling"):
                history.save_history("sample", b"new")
        self.assertEqual(file.read_bytes(), b"old")

    def test_history_leaves_room_for_regular_collectors(self):
        self.assertGreaterEqual(archive.LIMIT - history.HISTORY_CEILING, 2_200_000_000)

    def test_job_schedule_and_fixed_1996_boundary(self):
        from datetime import datetime, timezone
        jobs = list(history.jobs(datetime(2026, 12, 15, tzinfo=timezone.utc)))
        self.assertEqual(len(jobs), 66)
        self.assertTrue(any(key == 'nivo-1996' for key, _, _ in jobs))
        self.assertTrue(any(key == 'nivo-2021' for key, _, _ in jobs))
        self.assertTrue(any(key == 'hourly-06-2010-2019' and prefix == 'hourly' for key, _, prefix in jobs))
        self.assertTrue(any(key == 'hourly-73-2020-2024' and 'previous-2020-2024' in url for key, url, _ in jobs))

if __name__ == '__main__':
    unittest.main()
