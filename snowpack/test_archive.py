import gzip
import tempfile
import unittest
from pathlib import Path
from unittest.mock import DEFAULT, patch
from datetime import datetime, timedelta, timezone
import archive as a
import italy
from backfill_source_times import backfill


class TestArchive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for key, value in [("ROOT", self.root), ("RESERVE", 0)]:
            p = patch.object(a, key, value)
            p.start()
            self.addCleanup(p.stop)

    def test_worker_rechecks_due_feeds_every_ten_minutes(self):
        with (
            patch.object(a, "cycle"),
            patch.object(a.time, "monotonic", side_effect=[1000.0, 1000.0]),
            patch.object(a.time, "sleep", side_effect=RuntimeError("stop")) as sleep,
            self.assertRaisesRegex(RuntimeError, "stop"),
        ):
            a.run_worker("italy")
        sleep.assert_called_once_with(600)

    def test_restart_rechecks_feeds_that_were_nearly_due(self):
        now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
        keys = ("odh", "aosta", "friuli", "veneto", "lombardy", "metar", "piedmont")
        previous = now - timedelta(minutes=48)
        for key in keys:
            a.save(key + ".ok", f"{previous.isoformat()} old\n".encode())
        with patch.multiple(
            italy, trentino=DEFAULT, aosta=DEFAULT, friuli=DEFAULT,
            veneto=DEFAULT, lombardy=DEFAULT, metar=DEFAULT, piedmont=DEFAULT,
        ) as feeds:
            for feed in feeds.values():
                feed.return_value = "current"
            a.cycle(now, "italy")
            self.assertTrue(all(feed.call_count == 0 for feed in feeds.values()))
            a.cycle(now + timedelta(minutes=10), "italy")
            self.assertTrue(all(feed.call_count == 1 for feed in feeds.values()))

    def test_quota_includes_replacement(self):
        a.save("sample", b"old")
        with patch.object(a, "LIMIT", 9000), self.assertRaises(OSError):
            a.save("sample", b"new")
        self.assertEqual((self.root / "sample").read_bytes(), b"old")
        with patch.object(a, "RESERVE", 10**18), self.assertRaises(OSError):
            a.save("other", b"no")
        self.assertEqual(len(list(self.root.glob("[!.]*"))), 1)

    def test_retention(self):
        for name in [
            "hourly-202601.csv.gz",
            "arpa-1-x-201912.json.gz",
            "arome-20260501T12.json.gz",
        ]:
            a.save(name, b"a")
        a.prune(datetime(2026, 12, 15, tzinfo=timezone.utc))
        self.assertEqual(
            [x.name for x in self.root.glob("*.gz")], ["hourly-202601.csv.gz"]
        )


    def test_french_history_is_preserved_but_italian_history_expires(self):
        for name in (
            "hourly-73-199512.csv.gz", "hourly-73-199601.csv.gz",
            "nivo-199601.csv.gz", "it-odh-201901.json.gz",
        ):
            a.save(name, b"x")
        a.prune(datetime(2026, 12, 15, tzinfo=timezone.utc))
        self.assertEqual(
            sorted(p.name for p in self.root.glob("*.gz")),
            ["hourly-73-199601.csv.gz", "nivo-199601.csv.gz"],
        )

    def test_french_source_keeps_historical_months_and_source_fields(self):
        data = (b"LON;LAT;AAAAMMJJHH;T;QT\n"
                b"6.8;45.9;1995123123;1;1\n"
                b"6.8;45.9;1996010100;;2\n")
        with patch.object(a, "fetch", return_value=gzip.compress(data)):
            a.french("url", "hourly-74", datetime(2026, 12, 15, tzinfo=timezone.utc))
        self.assertFalse((self.root / "hourly-74-199512.csv.gz").exists())
        stored = gzip.decompress((self.root / "hourly-74-199601.csv.gz").read_bytes())
        self.assertIn(b"1996010100;;2", stored)

    def test_legacy_markers_keep_fetch_time(self):
        now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
        markers = {"alp062025.ok": "hourly", "alpnivo2026.ok": "nivo"}
        markers.update(
            {f"dep{dep}-2025.ok": f"hourly-{dep}" for dep in a.DEPARTMENTS if dep != "06"}
        )
        for marker, prefix in markers.items():
            (self.root / marker).write_text("2026-12-15T10:00:00+00:00 202612\n")
            text = ("validity_time\n2026-12-14T07:00:00Z\n" if prefix == "nivo"
                    else "AAAAMMJJHH\n2026121407\n")
            (self.root / f"{prefix}-202612.csv.gz").write_bytes(gzip.compress(text.encode()))
        backfill(self.root, now)
        for marker in markers:
            self.assertEqual(
                (self.root / marker).read_text().strip(),
                "2026-12-15T10:00:00+00:00 202612 2026-12-14T07:00:00+00:00",
            )
        backfill(self.root, now)

    def test_partial_month(self):
        now = datetime(2026, 12, 15, tzinfo=timezone.utc)
        data = b"LON;LAT;AAAAMMJJHH\n7;44;2026120101\n"
        with patch.object(
            a, "fetch", return_value=gzip.compress(data + b"7;44;2026120102\n")
        ):
            result = a.french("url", "hourly", now)
        self.assertEqual(result, "202612 2026-12-01T02:00:00+00:00")
        with (
            patch.object(a, "fetch", return_value=gzip.compress(data)),
            self.assertRaises(ValueError),
        ):
            a.french("url", "hourly", now)

    def test_expanded_scope_and_retention(self):
        now = datetime(2026, 12, 15, tzinfo=timezone.utc)
        data = b"LON;LAT;AAAAMMJJHH\n6.8;45.9;2026120101\n2;48;2026120102\n"
        with patch.object(a, "fetch", return_value=gzip.compress(data)):
            a.french("url", "hourly-74", now)
        self.assertEqual(
            len(
                gzip.decompress(
                    (self.root / "hourly-74-202612.csv.gz").read_bytes()
                ).splitlines()
            ),
            2,
        )
        for key in [
            "grid-20260101T00.npz",
            "it-odh-201901.json.gz",
            "grid-20261215T00.npz",
        ]:
            a.save(key, b"data")
        a.prune(now)
        self.assertEqual(
            sorted(p.name for p in self.root.glob("*") if not p.name.startswith(".")),
            ["grid-20261215T00.npz", "hourly-74-202612.csv.gz"],
        )
