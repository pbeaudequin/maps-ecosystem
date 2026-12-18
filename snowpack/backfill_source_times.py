"""Upgrade legacy French markers using already archived observation times."""

import csv
import gzip
import sys
from datetime import datetime, timezone
from pathlib import Path

import archive


def backfill(root, now):
    archive.ROOT = root
    year_block = now.year // 5 * 5
    sources = {
        f"alp06{year_block}.ok": "hourly",
        f"alpnivo{now.year}.ok": "nivo",
    }
    sources.update(
        {f"dep{dep}-{year_block}.ok": f"hourly-{dep}" for dep in archive.DEPARTMENTS if dep != "06"}
    )
    for marker_name, prefix in sources.items():
        marker = root / marker_name
        parts = marker.read_text().split()
        if len(parts) == 3:
            continue
        if len(parts) != 2:
            raise ValueError(f"invalid marker {marker_name}")
        path = root / f"{prefix}-{parts[1]}.csv.gz"
        column = "validity_time" if prefix == "nivo" else "AAAAMMJJHH"
        with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
            latest = max(row[column] for row in csv.DictReader(stream, delimiter=";"))
        if prefix == "nivo":
            observed_at = datetime.fromisoformat(latest.replace("Z", "+00:00"))
        else:
            observed_at = datetime.strptime(latest, "%Y%m%d%H").replace(tzinfo=timezone.utc)
        if observed_at.tzinfo is None or observed_at > now:
            raise ValueError(f"invalid observation time {marker_name}")
        archive.save(marker_name, f"{parts[0]} {parts[1]} {observed_at.isoformat()}\n".encode())
        print(marker_name, observed_at.isoformat())


if __name__ == "__main__":
    backfill(Path(sys.argv[1]), datetime.now(timezone.utc))
