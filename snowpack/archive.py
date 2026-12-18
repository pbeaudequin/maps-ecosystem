"""Alpine weather archive. Serialized writes, no credentials or inbound ports."""

import csv
import gzip
import fcntl
import io
import json
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen

ROOT = Path("/data")
LIMIT = 5_000_000_000
FRENCH_START = "199601"
RESERVE = 10 * 1024**3
MF = "https://meteofrance.s3.sbg.io.cloud.ovh.net/data/"
ARPA = "https://www.arpa.piemonte.it/rischi_naturali/data/tr/"
FIELDS = (
    "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,"
    "wind_gusts_10m,precipitation,snowfall,shortwave_radiation,"
    "diffuse_radiation,direct_normal_irradiance,cloud_cover,surface_pressure"
)
FORECAST = (
    "https://api.open-meteo.com/v1/forecast?models=meteofrance_arome_france"
    "&latitude=44.1722,44.2081,44.225&longitude=7.1753,7.16306,7.165"
    "&wind_speed_unit=ms&forecast_hours=48&timezone=UTC&hourly=" + FIELDS
)
STATIONS = {
    "004248900": "nivo dirv velv velr vels terma igro pluv",
    "004084900": "nivo pluv terma radd",
    "004248902": "terma pluv",
}


DEPARTMENTS = ("01", "04", "05", "06", "26", "38", "73", "74", "83", "84")


def save(name, payload):
    with (ROOT / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        write_locked(name, payload)


def write_locked(name, payload):
    path = ROOT / name
    if path.exists() and path.read_bytes() == payload:
        return
    used = sum(
        max(s.st_size, s.st_blocks * 512)
        for s in (p.stat() for p in ROOT.iterdir() if p.name != ".lock")
    )
    size = ((len(payload) + 4095) // 4096 + 1) * 4096
    if used + size > LIMIT or shutil.disk_usage(ROOT).free < RESERVE + size:
        raise OSError("storage guard")
    tmp = ROOT / ".pending"
    try:
        tmp.write_bytes(payload)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def fetch(url):
    with urlopen(url, timeout=60) as response:
        raw = response.read(64_000_001)
    if len(raw) > 64_000_000:
        raise ValueError("oversize")
    return raw


def packed(obj):
    return gzip.compress(
        json.dumps(obj, separators=(",", ":"), allow_nan=False).encode(), mtime=0
    )


def french(url, prefix, now):
    nivo = prefix == "nivo"
    months = {}
    buffers = {}
    writers = {}
    latest_observation = ""
    with gzip.GzipFile(fileobj=io.BytesIO(fetch(url))) as stream:
        reader = io.TextIOWrapper(stream, encoding="utf-8-sig", errors="replace")
        first = reader.readline()
        delimiter = ";" if ";" in first else ","
        header = first.strip().split(delimiter)
        rows = csv.reader(reader, delimiter=delimiter)
        x, y, date = [
            header.index(col)
            for col in (
                ("lon", "lat", "validity_time")
                if nivo
                else ("LON", "LAT", "AAAAMMJJHH")
            )
        ]
        for row in rows:
            if not (4.8 <= float(row[x]) <= 8.6 and 43.1 <= float(row[y]) <= 46.7):
                continue
            month = row[date].replace("-", "")[:6]
            if month < FRENCH_START:
                continue
            latest_observation = max(latest_observation, row[date])
            if month not in months:
                buffers[month] = io.BytesIO()
                months[month] = io.TextIOWrapper(
                    gzip.GzipFile(
                        fileobj=buffers[month], mode="wb", compresslevel=2, mtime=0
                    ),
                    encoding="utf-8",
                )
                writers[month] = csv.writer(months[month], delimiter=";")
                csv.writer(months[month], delimiter=";").writerow(header)
            writers[month].writerow(row)
    if not months and prefix == "nivo" and str(now.year - 5) in url:
        return "outside retention"
    if not months:
        raise ValueError("no stations")
    if nivo:
        observed_at = datetime.fromisoformat(latest_observation.replace("Z", "+00:00"))
    else:
        observed_at = datetime.strptime(latest_observation, "%Y%m%d%H").replace(
            tzinfo=timezone.utc
        )
    if observed_at.tzinfo is None or observed_at > now + timedelta(hours=1):
        raise ValueError("invalid observation time")
    for month, buf in months.items():
        name = f"{prefix}-{month}.csv.gz"
        buf.close()
        body = buffers[month].getvalue()
        old = ROOT / name
        if old.exists() and len(gzip.decompress(body).splitlines()) < len(
            gzip.decompress(old.read_bytes()).splitlines()
        ):
            raise ValueError("incomplete upstream month")
        save(name, body)
    return f"{max(months)} {observed_at.isoformat()}"


def italian(station, var, now):
    obj = json.loads(fetch(f"{ARPA}{var}/{station}.geojson"))
    prop = obj["properties"]
    series = prop.pop(var)
    if prop["sensor"] != station or not series:
        raise ValueError("invalid station")
    last = max(series)
    if (now.date() - datetime.fromisoformat(last).date()).days > 2:
        raise ValueError("stale series")
    for month in {key[:7] for key in series}:
        name = f"arpa-{station}-{var}-{month.replace('-', '')}.json.gz"
        path = ROOT / name
        values = (
            json.loads(gzip.decompress(path.read_bytes()))["properties"][var]
            if path.exists()
            else {}
        )
        values.update({k: v for k, v in series.items() if k.startswith(month)})
        prop[var] = values
        save(name, packed(obj))
    return last


def forecast(now):
    data = json.loads(fetch(FORECAST))
    if len(data) != 3:
        raise ValueError("missing forecast")
    for site in data:
        hourly = site["hourly"]
        if len(hourly["time"]) != 48 or any(
            len(hourly[k]) != 48 or all(x is None for x in hourly[k])
            for k in FIELDS.split(",")
        ):
            raise ValueError("incomplete forecast")
    save("arome-" + now.strftime("%Y%m%dT%H") + ".json.gz", packed(data))
    return data[0]["hourly"]["time"][-1]


def prune(now):
    for path in ROOT.glob("grid-*.npz"):
        if path.name[5:16] < (now - timedelta(days=90)).strftime("%Y%m%dT%H"):
            path.unlink()
    for path in ROOT.glob("*.gz"):
        if path.name.startswith("arome-"):
            if path.name[6:17] < (now - timedelta(days=90)).strftime("%Y%m%dT%H"):
                path.unlink()
        elif path.name.startswith(("nivo-", "hourly-")):
            if path.name.split(".")[0][-6:] < FRENCH_START:
                path.unlink()
        elif path.name.startswith(("arpa-", "it-")):
            if path.name.split(".")[0][-6:] < (now - timedelta(days=1826)).strftime(
                "%Y%m"
            ):
                path.unlink()


def cycle(now, group="pilot"):
    failed = []

    def task(key, period, func, *args):
        marker = ROOT / (key + ".ok")
        if (
            marker.exists()
            and now.timestamp()
            - datetime.fromisoformat(marker.read_text().split()[0]).timestamp()
            < period * 3600
        ):
            return
        try:
            last = func(*args, now)
            save(marker.name, f"{now.isoformat()} {last}\n".encode())
            print(key, last)
        except Exception as exc:
            failed.append(key)
            print("FAILED", key, type(exc).__name__, str(exc)[:120])

    if group == "italy":
        import italy

        for key, fn in [
            ("odh", italy.trentino),
            ("aosta", italy.aosta),
            ("friuli", italy.friuli),
            ("veneto", italy.veneto),
            ("lombardy", italy.lombardy),
            ("metar", italy.metar),
            ("piedmont", italy.piedmont),
        ]:
            task(key, 0.9, fn)
    elif group == "grid":
        from grid import grid

        task("grid", 5.9, grid)
    elif group == "france":
        start = now.year // 5 * 5
        for first, label in [(start, "latest"), (start - 5, "previous")]:
            for dep in DEPARTMENTS:
                if dep == "06":
                    continue
                end = min(first + 4, now.year)
                task(
                    f"dep{dep}-{first}",
                    5.9 if label == "latest" else 720,
                    french,
                    MF + f"synchro_ftp/BASE/HOR/H_{dep}_{label}-{first}-{end}.csv.gz",
                    f"hourly-{dep}",
                )
    else:
        with (ROOT / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            prune(now)
        task("forecast", 5.9, forecast)
        for station, variables in STATIONS.items():
            for var in variables.split():
                task(station + "-" + var, 0.9, italian, station, var)
        for year in range(now.year, now.year - 6, -1):
            task(
                "alpnivo" + str(year),
                11.9 if year == now.year else 720,
                french,
                MF + f"OBS/NIVOSE/nivo_{year}.csv.gz",
                "nivo",
            )
        start = now.year // 5 * 5
        for first, label in [(start, "latest"), (start - 5, "previous")]:
            end = min(first + 4, now.year)
            task(
                "alp06" + str(first),
                5.9 if label == "latest" else 720,
                french,
                MF + f"synchro_ftp/BASE/HOR/H_06_{label}-{first}-{end}.csv.gz",
                "hourly",
            )
    if not failed:
        save(
            "healthy" if group == "pilot" else group + ".health",
            now.isoformat().encode(),
        )
    print("cycle complete", failed)


def run_worker(group):
    while True:
        started = time.monotonic()
        cycle(datetime.now(timezone.utc), group)
        time.sleep(max(60, 600 - (time.monotonic() - started)))


if __name__ == "__main__":
    if "check" in sys.argv:
        sys.exit(
            int(
                not (ROOT / "healthy").exists()
                or time.time() - (ROOT / "healthy").stat().st_mtime > 10800
            )
        )
    run_worker(sys.argv[1] if len(sys.argv) > 1 else "pilot")
