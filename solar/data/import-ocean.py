#!/usr/bin/env python3
"""Build a scanline ocean mask from the public-domain Natural Earth polygons."""
import argparse
import io
import math
import os
import struct
import tempfile
import urllib.request
import zipfile
from pathlib import Path

SOURCE = "https://naturalearth.s3.amazonaws.com/10m_physical/ne_10m_ocean.zip"
ROWS_PER_DEGREE = 250
ROWS = 180 * ROWS_PER_DEGREE


def build(archive: zipfile.ZipFile, destination: Path) -> None:
    crossings: list[list[float]] = [[] for _ in range(ROWS)]
    with archive.open("ne_10m_ocean.shp") as shape:
        shape.read(100)
        while header := shape.read(8):
            _, words = struct.unpack(">II", header)
            record = shape.read(words * 2)
            kind, parts, points = struct.unpack_from("<i32xii", record)
            if kind != 5:
                raise ValueError(f"Expected ocean polygons, got shape {kind}")
            start = 44 + 4 * parts
            offsets = list(struct.unpack_from(f"<{parts}i", record, 44)) + [points]
            positions = list(struct.iter_unpack("<dd", record[start:]))
            for lower, upper in zip(offsets, offsets[1:]):
                ring = positions[lower:upper]
                for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
                    if ay == by:
                        continue
                    first = max(0, math.ceil((min(ay, by) + 90) * ROWS_PER_DEGREE - 0.5))
                    last = min(ROWS, math.ceil((max(ay, by) + 90) * ROWS_PER_DEGREE - 0.5))
                    for index in range(first, last):
                        latitude = (index + 0.5) / ROWS_PER_DEGREE - 90
                        crossings[index].append(ax + (bx - ax) * (latitude - ay) / (by - ay))

    if not any(crossings) or any(len(row) % 2 for row in crossings):
        raise ValueError("Invalid ocean polygon crossings")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(b"NEO1")
            for row in crossings:
                output.write(struct.pack("<I", len(row)))
                output.write(struct.pack(f"<{len(row)}f", *sorted(row)))
            output.flush()
            os.fsync(output.fileno())
            temporary.chmod(0o644)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    print(f"Natural Earth ocean mask: {ROWS:,} scanlines written to {destination}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--archive", type=Path, help="Reuse an official ne_10m_ocean.zip download")
    args = parser.parse_args()
    if args.archive:
        with zipfile.ZipFile(args.archive) as source:
            build(source, args.destination)
        return
    with urllib.request.urlopen(SOURCE, timeout=30) as response:
        payload = response.read(10_000_001)
    if len(payload) > 10_000_000:
        raise ValueError("Ocean archive too large")
    with zipfile.ZipFile(io.BytesIO(payload)) as source:
        build(source, args.destination)


if __name__ == "__main__":
    main()
