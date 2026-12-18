#!/usr/bin/env python3
"""Build Horizon's local terrain landmark file from the GeoNames allCountries export."""

import argparse
import io
import os
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

SOURCE = "https://download.geonames.org/export/dump/allCountries.zip"
FEATURES = {
    ("T", "PK"): "summit", ("T", "MT"): "summit", ("T", "VLC"): "summit",
    ("T", "PASS"): "pass", ("T", "SDL"): "pass",
    ("H", "LK"): "lake",
    ("S", "HUT"): "hut", ("S", "RHSE"): "hut",
    ("S", "OBPT"): "viewpoint",
}
ADMINISTRATIVE_PLACES = {"PPLC", "PPLCD", "PPLA", "PPLA2", "PPLA3", "PPLA4", "PPLA5"}



def build(archive: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    with zipfile.ZipFile(archive) as source:
        member = source.getinfo("allCountries.txt")
        date = "%04d-%02d-%02d" % member.date_time[:3]
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=destination.parent, delete=False
        ) as output:
            temporary = Path(output.name)
            try:
                output.write(f"# GeoNames allCountries {date} | CC BY 4.0\n")
                with io.TextIOWrapper(source.open(member), encoding="utf-8") as rows:
                    for row in rows:
                        fields = row.rstrip("\n").split("\t")
                        feature_class, code = fields[6:8]
                        kind = FEATURES.get((feature_class, code))
                        if feature_class == "P" and (
                            code in ADMINISTRATIVE_PLACES or (code == "PPL" and int(fields[14] or "0") > 0)
                        ):
                            kind = "city"
                        if kind is None:
                            continue
                        name = fields[1].strip()
                        latitude, longitude = float(fields[4]), float(fields[5])
                        if not name or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                            continue
                        height = fields[15]
                        if not height or not -500 <= int(height) <= 9000:
                            height = ""
                        output.write(f"{latitude}\t{longitude}\t{height}\t{name}\t{kind}\n")
                        counts[kind] = counts.get(kind, 0) + 1
                if counts.get("summit", 0) < 100_000 or set(counts) != set(FEATURES.values()) | {"city"}:
                    raise ValueError(f"Incomplete GeoNames world export: {counts}")
                output.flush()
                os.fsync(output.fileno())
                temporary.chmod(0o644)
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)
    print(f"GeoNames {date}: {counts} written to {destination}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--archive", type=Path, help="Reuse an existing allCountries.zip")
    args = parser.parse_args()
    if args.archive:
        build(args.archive, args.destination)
        return
    with tempfile.TemporaryDirectory(prefix="geonames-") as directory:
        archive = Path(directory) / "allCountries.zip"
        request = urllib.request.Request(SOURCE, headers={"User-Agent": "Horizon b8n summit import"})
        with urllib.request.urlopen(request, timeout=60) as response, archive.open("wb") as target:
            shutil.copyfileobj(response, target, 1024 * 1024)
        build(archive, args.destination)


if __name__ == "__main__":
    main()
