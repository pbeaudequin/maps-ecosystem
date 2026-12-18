"""Consolidate the public French historical archive into monthly source CSVs.

Run on demand, serialized with the live collectors. Input is streamed; each
monthly gzip retains the upstream columns, blanks, UTC dates, quality codes and
station identifiers. Successful block markers make interrupted runs resumable.
"""
import argparse
import csv
import fcntl
import gzip
import io
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

import archive

HISTORY_CEILING = 2_800_000_000  # Leaves at least 2.2 GB for other feeds.
LIMIT_REPLY_BYTES = 256_000_000
MIN_MONTH = "199601"
NIVO_MIN_YEAR = 1996
DECADE_BLOCKS = ((2020, 2024), (2010, 2019), (2000, 2009), (1990, 1999))


def jobs(now):
    for year in range(now.year - 5, NIVO_MIN_YEAR - 1, -1):
        yield f"nivo-{year}", archive.MF + f"OBS/NIVOSE/nivo_{year}.csv.gz", "nivo"
    for begin, end in DECADE_BLOCKS:
        for dep in archive.DEPARTMENTS:
            period = f"previous-{begin}-{end}" if begin == 2020 else f"{begin}-{end}"
            yield (
                f"hourly-{dep}-{begin}-{end}",
                archive.MF + f"synchro_ftp/BASE/HOR/H_{dep}_{period}.csv.gz",
                "hourly" if dep == "06" else f"hourly-{dep}",
            )


def save_history(name, data, source_rows=None):
    # Keep a margin for forecast growth and recurring collectors. The check
    # and the atomic replacement share exactly the live writers' lock.
    with (archive.ROOT / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing = archive.ROOT / name
        if existing.exists():
            old = existing.read_bytes()
            if source_rows is not None and len(gzip.decompress(old).splitlines()) > source_rows + 1:
                raise ValueError(f"incomplete upstream month: {name}")
            if old == data:
                return
        used = sum(
            max(s.st_size, s.st_blocks * 512)
            for s in (p.stat() for p in archive.ROOT.iterdir() if p.name != ".lock")
        )
        staged = ((len(data) + 4095) // 4096 + 1) * 4096
        if used + staged > HISTORY_CEILING:
            raise OSError("historical storage ceiling reached; current collection reserve preserved")
        archive.write_locked(name, data)


class RangedSource:
    """Read an immutable HTTP object in bounded, retriable range requests."""
    def __init__(self, url, block_size=4 * 1024 * 1024):
        self.url = url
        self.block_size = block_size
        with urlopen(Request(url, method="HEAD"), timeout=45) as response:
            self.size = int(response.headers["Content-Length"])
            self.etag = response.headers.get("ETag")
        if self.size <= 0 or self.size > LIMIT_REPLY_BYTES or not self.etag:
            raise ValueError("invalid historical source size or missing ETag")
        self.pos = 0
        self.buffer = b""
        self.offset = 0

    def _fill(self):
        if self.pos >= self.size:
            return
        begin = self.pos
        end = min(self.size - 1, begin + self.block_size - 1)
        headers = {"Range": f"bytes={begin}-{end}", "If-Match": self.etag}
        for attempt in range(3):
            try:
                with urlopen(Request(self.url, headers=headers), timeout=60) as response:
                    expected_range = f"bytes {begin}-{end}/{self.size}"
                    if response.status != 206 or response.headers.get("Content-Range") != expected_range:
                        raise ValueError("invalid source range response")
                    if response.headers.get("ETag") != self.etag:
                        raise ValueError("source changed during download")
                    data = response.read(end - begin + 2)
                if len(data) != end - begin + 1:
                    raise ValueError("truncated source range")
                self.buffer = data
                self.offset = 0
                return
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(attempt + 1)

    def read(self, size=-1):
        if size < 0:
            size = self.size - self.pos
        out = bytearray()
        while len(out) < size and self.pos < self.size:
            if self.offset == len(self.buffer):
                self._fill()
            count = min(size - len(out), len(self.buffer) - self.offset)
            out.extend(self.buffer[self.offset:self.offset + count])
            self.offset += count
            self.pos += count
        return bytes(out)


def parse_and_store(stream, prefix):
    nivo = prefix == "nivo"
    buffers = {}
    wrappers = {}
    writers = {}
    rows_by_month = {}
    first_observation = ""
    latest_observation = ""
    source_rows = 0
    with gzip.GzipFile(fileobj=stream) as zipped:
        with io.TextIOWrapper(zipped, encoding="utf-8-sig", errors="strict", newline="") as text:
            head = text.readline()
            if not head:
                raise ValueError("empty input")
            delimiter = ";" if ";" in head else ","
            header = next(csv.reader([head], delimiter=delimiter))
            lon, lat, date = [header.index(key) for key in (
                ("lon", "lat", "validity_time") if nivo else ("LON", "LAT", "AAAAMMJJHH")
            )]
            for row in csv.reader(text, delimiter=delimiter):
                source_rows += 1
                if len(row) != len(header):
                    raise ValueError("invalid source row length")
                if not (4.8 <= float(row[lon]) <= 8.6 and 43.1 <= float(row[lat]) <= 46.7):
                    continue
                stamp = row[date].replace("-", "")
                month = stamp[:6]
                if not month.isdigit() or len(month) != 6:
                    raise ValueError("invalid source timestamp")
                if month < MIN_MONTH:
                    continue
                # Historical source blocks must never touch a future month.
                if month > datetime.now(timezone.utc).strftime("%Y%m"):
                    raise ValueError("future source timestamp")
                first_observation = min(first_observation, row[date]) if first_observation else row[date]
                latest_observation = max(latest_observation, row[date])
                if month not in buffers:
                    buffers[month] = io.BytesIO()
                    wrappers[month] = io.TextIOWrapper(
                        gzip.GzipFile(fileobj=buffers[month], mode="wb", compresslevel=2, mtime=0),
                        encoding="utf-8", newline="",
                    )
                    writers[month] = csv.writer(wrappers[month], delimiter=";")
                    writers[month].writerow(header)
                    rows_by_month[month] = 0
                writers[month].writerow(row)
                rows_by_month[month] += 1
    if not source_rows:
        raise ValueError("no source observations")
    if not buffers:
        return 0, 0, "-", "-"
    # Do not publish any month until gzip and full source parsing succeeded.
    for wrapper in wrappers.values():
        wrapper.close()
    for month, buffer in sorted(buffers.items()):
        body = buffer.getvalue()
        name = f"{prefix}-{month}.csv.gz"
        save_history(name, body, source_rows=rows_by_month[month])
    return len(rows_by_month), sum(rows_by_month.values()), first_observation, latest_observation


def ingest(key, url, prefix, refresh=False):
    marker = archive.ROOT / f"history-{key}.ok"
    if marker.exists() and not refresh:
        print(key, "already complete", flush=True)
        return
    count, rows, first, last = parse_and_store(RangedSource(url), prefix)
    when = datetime.now(timezone.utc).isoformat()
    save_history(marker.name, f"{when} {count} {rows} {first} {last}\n".encode())
    print(key, "months", count, "rows", rows, "range", first, last, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=archive.ROOT)
    parser.add_argument("--only", help="run exactly one block key")
    parser.add_argument("--refresh", action="store_true", help="recheck already completed source blocks")
    args = parser.parse_args()
    archive.ROOT = args.root
    if not archive.ROOT.is_dir():
        raise ValueError("archive root does not exist")
    now = datetime.now(timezone.utc)
    selected = [job for job in jobs(now) if args.only is None or job[0] == args.only]
    if not selected:
        raise ValueError("unknown historical block")
    failures = []
    for key, url, prefix in selected:
        try:
            ingest(key, url, prefix, args.refresh)
        except (OSError, ValueError) as exc:
            print("FAILED", key, type(exc).__name__, str(exc)[:200], flush=True)
            failures.append(key)
            if "storage ceiling" in str(exc) or "storage guard" in str(exc):
                break
    if failures:
        raise SystemExit(f"failed historical blocks: {', '.join(failures)}")
    print("historical consolidation complete", len(selected), "blocks", flush=True)


if __name__ == "__main__":
    main()
