import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from watchdog import problems, push


class TestWatchdog(unittest.TestCase):
    def test_expiry_and_stuck_data(self):
        now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = problems(root, now)
            self.assertEqual(len(missing), 35)
            for problem in missing:
                key = problem.split()[0]
                end = now + timedelta(
                    hours=47 if key in ("forecast.ok", "grid.ok") else 0
                )
                (root / key).write_text(
                    now.isoformat() + " " + end.replace(tzinfo=None).isoformat()
                    + " " + now.isoformat()
                )
            self.assertEqual(problems(root, now), [])
            self.assertEqual(len(problems(root, now + timedelta(minutes=81))), 15)
            (root / "004248900-nivo.ok").write_text(
                now.isoformat() + " 2026-12-14T11:00"
            )
            self.assertEqual(problems(root, now), ["004248900-nivo.ok stale data"])
            (root / "004248900-nivo.ok").write_text(
                now.isoformat() + " " + now.replace(tzinfo=None).isoformat()
            )
            for name, hours in [("dep74-2025.ok", 48), ("alpnivo2026.ok", 72)]:
                marker = root / name
                marker.write_text(
                    now.isoformat() + " 202612 "
                    + (now - timedelta(hours=hours, minutes=1)).isoformat()
                )
                self.assertIn(name + " stale observations", problems(root, now))
                marker.write_text(now.isoformat() + " 202612 " + now.isoformat())
            (root / "dep74-2025.ok").write_text(now.isoformat() + " 202612")
            self.assertIn("dep74-2025.ok missing or invalid", problems(root, now))
            for name, limit in [
                ("alp062025.ok", 420),
                ("forecast.ok", 420),
                ("alpnivo2026.ok", 780),
            ]:
                (root / name).write_text(
                    (now - timedelta(minutes=limit + 1)).isoformat()
                )
                self.assertIn(name + " overdue", problems(root, now))

    @patch("watchdog.urlopen")
    def test_down_then_recovery(self, request):
        request.return_value.__enter__.return_value.read.return_value = b'{"ok":true}'
        push("fake", ["missing"])
        self.assertIn("status=down", request.call_args.args[0])
        push("fake", [])
        self.assertIn("status=up", request.call_args.args[0])
