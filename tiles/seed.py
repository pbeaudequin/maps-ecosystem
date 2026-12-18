"""Resumable tiles.example.invalid acquisition and cache warmup job."""
import argparse
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union

DATA = Path(os.getenv("TILES_DATA", "/data"))
JOB = Path(os.getenv("TILES_JOB", str(DATA / "manifests/06-it10km")))
BASE = os.getenv("TILES_BASE_URL", "http://127.0.0.1:8000")
ZOOMS = (3, 5, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16)


def tile_bounds(z, x, y):
    n = 2**z
    def lat(row):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * row / n))))
    return (x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y))


def tile_range(geom, z):
    minx, miny, maxx, maxy = geom.bounds
    n = 2**z
    x0 = max(0, int(math.floor((minx + 180) / 360 * n)))
    x1 = min(n - 1, int(math.floor(math.nextafter((maxx + 180) / 360 * n, -math.inf))))
    def row(lat):
        value = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
        return max(0, min(n - 1, int(math.floor(value))))
    y0, y1 = row(maxy), row(miny)
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            cell = box(*tile_bounds(z, x, y))
            if geom.intersects(cell):
                yield x, y, cell


def open_db(path):
    db = sqlite3.connect(path, timeout=60)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    return db


def source_contains(db, z, x, y):
    return db.execute(
        "SELECT 1 FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=? LIMIT 1",
        (z, x, 2**z - 1 - y),
    ).fetchone() is not None


def sorbetto_flag(italy, z, archive_covers_tile):
    """Sorbetto starts at z12; Italian overview tiles have no Sorbetto source."""
    return int(bool(italy and z >= 12 and archive_covers_tile))


def make_plan(db):
    department = shape(json.loads((DATA / "boundaries/department-06.geojson").read_text())["features"][0]["geometry"])
    band = shape(json.loads((DATA / "boundaries/italy-band-10km.geojson").read_text())["features"][0]["geometry"])
    region = unary_union([department, band])
    archives = []
    for path in sorted((DATA / "sources/sorbetto").glob("*.mbtiles")):
        source = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        meta = dict(source.execute("SELECT name,value FROM metadata"))
        archives.append((path, tuple(map(float, meta["bounds"].split(","))), source))
    if not archives:
        raise RuntimeError("No Sorbetto archives available")
    db.execute("""CREATE TABLE IF NOT EXISTS tiles(
      z INTEGER NOT NULL,x INTEGER NOT NULL,y INTEGER NOT NULL,
      france INTEGER NOT NULL,italy INTEGER NOT NULL,sorbetto INTEGER NOT NULL,
      source_state TEXT NOT NULL DEFAULT 'pending',warm_state TEXT NOT NULL DEFAULT 'pending',
      verify_state TEXT NOT NULL DEFAULT 'pending',attempts INTEGER NOT NULL DEFAULT 0,
      error TEXT,updated REAL,PRIMARY KEY(z,x,y))""")
    db.execute("CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS results(layer TEXT,z INTEGER,x INTEGER,y INTEGER,state TEXT,status INTEGER,updated REAL,error TEXT,PRIMARY KEY(layer,z,x,y))")
    if "cache_status" not in {row[1] for row in db.execute("PRAGMA table_info(results)")}:
        db.execute("ALTER TABLE results ADD COLUMN cache_status TEXT")
    plan_hash = hashlib.sha256((DATA / "boundaries/department-06.geojson").read_bytes() + (DATA / "boundaries/italy-band-10km.geojson").read_bytes()).hexdigest()
    existing = db.execute("SELECT value FROM metadata WHERE key='plan_hash'").fetchone()
    if existing and existing[0] != plan_hash:
        raise RuntimeError("Job directory belongs to another region plan; create a new job ID")
    db.execute("INSERT OR REPLACE INTO metadata VALUES('plan_hash',?)", (plan_hash,))
    counts = {}
    gaps = []
    for z in ZOOMS:
        for x, y, cell in tile_range(region, z):
            france = int(department.intersects(cell))
            italy = int(band.intersects(cell))
            archive_covers_tile = any(
                bounds[0] <= cell.bounds[2] and bounds[2] >= cell.bounds[0]
                and bounds[1] <= cell.bounds[3] and bounds[3] >= cell.bounds[1]
                and source_contains(source, z, x, y)
                for _, bounds, source in archives
            ) if italy and z >= 12 else False
            sb = sorbetto_flag(italy, z, archive_covers_tile)
            db.execute("""INSERT INTO tiles(z,x,y,france,italy,sorbetto)
              VALUES(?,?,?,?,?,?) ON CONFLICT(z,x,y) DO UPDATE SET
              france=excluded.france,italy=excluded.italy,sorbetto=excluded.sorbetto""",
                       (z, x, y, france, italy, sb))
            counts.setdefault(z, {"tiles": 0, "france": 0, "italy": 0, "italy_sorbetto": 0, "italy_gap": 0})
            c = counts[z]
            c["tiles"] += 1; c["france"] += france; c["italy"] += italy
            c["italy_sorbetto"] += int(bool(sb and italy)); c["italy_gap"] += int(bool(italy and not sb))
            if italy and not sb:
                gap = cell.intersection(band)
                if not gap.is_empty:
                    gaps.append({"type": "Feature", "properties": {"z": z, "x": x, "y": y, "status": "no Sorbetto tile"}, "geometry": mapping(gap)})
        db.commit()
    for _, _, source in archives:
        source.close()
    gap_path = JOB / "coverage-gaps.geojson"
    gap_path.write_text(json.dumps({"type": "FeatureCollection", "features": gaps}, separators=(",", ":")) + "\n")
    report = {"plan_sha256": plan_hash, "zooms": list(ZOOMS), "counts": counts,
              "uncovered_italy_tiles_by_zoom": {str(z): c["italy_gap"] for z, c in counts.items()},
        "estimated_requests": 2 * db.execute("SELECT COUNT(*) FROM tiles WHERE france=1 OR sorbetto=1").fetchone()[0],
              "gap_map": str(gap_path)}
    (JOB / "plan.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def request_tile(token, layer, z, x, y):
    req = Request(f"{BASE}/{layer}/{z}/{x}/{y}.png", headers={"Authorization": f"Bearer {token}"})
    try:
        with urlopen(req, timeout=120) as response:
            body = response.read(2 * 1024 * 1024 + 1)
            if response.status != 200 or len(body) > 2 * 1024 * 1024 or not body.startswith(b"\x89PNG\r\n\x1a\n"):
                return response.status, "invalid PNG response", response.headers.get("X-Tile-Cache"), None
            return response.status, None, response.headers.get("X-Tile-Cache"), None
    except HTTPError as error:
        detail = error.read(2048).decode("utf-8", "replace").strip()
        return error.code, f"HTTP {error.code} {detail}".strip(), None, error.headers.get("Retry-After")
    except (URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        return 0, f"{type(error).__name__}: {type(reason).__name__}", None, None


def resilient_request(token, layer, z, x, y):
    for attempt in range(3):
        status, error, cache_status, retry_after = request_tile(token, layer, z, x, y)
        if not error or status in (401, 403, 404, 507):
            return status, error, cache_status
        if status == 503 and error and "(403)" in error:
            return status, error, cache_status
        if attempt == 2:
            return status, error, cache_status
        if status == 503 and error and "(429)" in error:
            delay = min(max(int(retry_after or 60), 1), 120)
        else:
            delay = 2 ** (attempt + 1)
        print(json.dumps({"retry": attempt + 1, "z": z, "x": x, "y": y, "status": status, "delay_seconds": delay, "error": error}), flush=True)
        time.sleep(delay)
    raise AssertionError("unreachable")


def run_phase(db, token, phase):
    if phase == "sources":
        query = "SELECT z,x,y FROM tiles WHERE sorbetto=1 AND z>=12 AND source_state IN ('pending','error') ORDER BY z,x,y"
        update = "source_state"
    elif phase == "warm":
        # Low-zoom overview tiles are available only for the French territory;
        # Italian tiles are warmable only where a Sorbetto archive covers them.
        db.execute("""UPDATE tiles SET warm_state='skipped',error='No source covers this tile',updated=?
            WHERE warm_state IN ('pending','error') AND france=0 AND sorbetto=0""", (time.time(),))
        db.commit()
        query = "SELECT z,x,y FROM tiles WHERE warm_state IN ('pending','error') AND (france=1 OR sorbetto=1) ORDER BY z,x,y"
        update = "warm_state"
    else:
        raise ValueError(phase)
    rows = db.execute(query).fetchall()
    total = len(rows) * (1 if phase == "sources" else 2)
    done = 0
    for z, x, y in rows:
        layers = ["topo-slopes"] if phase == "sources" else ["topo", "topo-slopes"]
        success = True; errors = []
        for layer in layers:
            status, error, cache_status = resilient_request(token, layer, z, x, y)
            done += 1
            if error:
                success = False; errors.append(f"{layer}={error}")
            db.execute("INSERT OR REPLACE INTO results(layer,z,x,y,state,status,updated,error,cache_status) VALUES(?,?,?,?,?,?,?,?,?)",
                       (layer, z, x, y, "valid" if not error else "error", status, time.time(), error, cache_status))
        db.execute(f"UPDATE tiles SET {update}=?,attempts=attempts+1,error=?,updated=? WHERE z=? AND x=? AND y=?",
                   ("valid" if success else "error", "; ".join(errors) or None, time.time(), z, x, y))
        db.commit()
        if done and done % 100 == 0:
            print(json.dumps({"phase": phase, "done": done, "total": total, "percent": round(done * 100 / max(total,1), 2), "free_bytes": __import__("shutil").disk_usage(DATA).free}), flush=True)
        if any("HTTP 401" in e or "HTTP 403" in e for e in errors):
            raise RuntimeError(f"Authentication failed at z/x/y={z}/{x}/{y}; paused for credential review")
        if not success:
            raise RuntimeError(f"Request failed at z/x/y={z}/{x}/{y}; inspect manifest and resume this phase")
    return db.execute(f"SELECT COUNT(*) FROM tiles WHERE {update}='error'").fetchone()[0]


def status(db):
    for phase in ("source_state", "warm_state", "verify_state"):
        print(phase, dict(db.execute(f"SELECT {phase},COUNT(*) FROM tiles GROUP BY {phase}").fetchall()))
    print("requests", dict(db.execute("SELECT state,COUNT(*) FROM results GROUP BY state").fetchall()))
    print("free_bytes", __import__("shutil").disk_usage(DATA).free)


def audit_cache(db, token):
    rows = db.execute("SELECT z,x,y FROM tiles WHERE warm_state='valid' AND (france=1 OR sorbetto=1) ORDER BY z,x,y").fetchall()
    stats = {"expected": 2 * len(rows), "HIT": 0, "MISS": 0, "errors": 0}
    for index, (z, x, y) in enumerate(rows, 1):
        for layer in ("topo", "topo-slopes"):
            status, error, cache_status = resilient_request(token, layer, z, x, y)
            if error or status != 200:
                stats["errors"] += 1
            elif cache_status in stats:
                stats[cache_status] += 1
            else:
                stats["errors"] += 1
            db.execute("INSERT OR REPLACE INTO results(layer,z,x,y,state,status,updated,error,cache_status) VALUES(?,?,?,?,?,?,?,?,?)",
                       (layer, z, x, y, "valid" if not error else "error", status, time.time(), error, cache_status))
        db.commit()
        if index % 250 == 0:
            print(json.dumps({"phase": "cache-audit", "tiles": index, "total": len(rows), **stats}), flush=True)
    print(json.dumps({"phase": "cache-audit-complete", **stats}), flush=True)
    return stats


def verify_offline(db):
    os.environ["TILES_FETCH_ENABLED"] = "0"
    sys.path.insert(0, "/app")
    import app
    samples = []
    for z in ZOOMS:
        for label, condition in (("france", "france=1"), ("italy", "italy=1 AND sorbetto=1")):
            candidates = db.execute(f"SELECT x,y FROM tiles WHERE z=? AND {condition} ORDER BY x,y", (z,)).fetchall()
            if candidates:
                for item in sorted({0, len(candidates) // 2, len(candidates) - 1}):
                    x, y = candidates[item]
                    samples.append((label, z, x, y))
    failures = []
    for index, (label, z, x, y) in enumerate(samples, 1):
        try:
            for layer in ("topo", "topo-slopes"):
                image = app.render(layer, z, x, y)
                if image.size != (256, 256):
                    raise ValueError(f"unexpected dimensions {image.size}")
                import io
                with io.BytesIO() as buffer:
                    image.save(buffer, format="PNG")
                    if not buffer.getvalue().startswith(b"\x89PNG\r\n\x1a\n"):
                        raise ValueError("invalid PNG")
            db.execute("UPDATE tiles SET verify_state='valid' WHERE z=? AND x=? AND y=?", (z, x, y))
        except Exception as error:
            failures.append({"region": label, "z": z, "x": x, "y": y, "error": f"{type(error).__name__}: {error}"})
            db.execute("UPDATE tiles SET verify_state='error',error=? WHERE z=? AND x=? AND y=?",
                       (failures[-1]["error"], z, x, y))
        db.commit()
    result = {"offline_samples": len(samples), "rendered_layers": 2 * len(samples), "failures": failures}
    (JOB / "offline-verification.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return bool(failures)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("plan", "sources", "warm", "audit", "verify-offline", "status"))
    args = parser.parse_args()
    JOB.mkdir(parents=True, exist_ok=True)
    with open(JOB / "job.lock", "a+") as lock:
        if args.command != "status":
            try:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit("A warmup job is already running for this directory")
        with closing(open_db(JOB / "manifest.sqlite")) as db:
            if args.command == "plan":
                print(json.dumps(make_plan(db), indent=2))
            elif args.command == "status":
                status(db)
            elif args.command == "verify-offline":
                if verify_offline(db):
                    raise SystemExit("Offline source verification failed")
            else:
                token = (Path("/run/secrets/access-token")).read_text().strip()
                if args.command == "audit":
                    result = audit_cache(db, token)
                    if result["errors"] or result["MISS"]:
                        raise SystemExit("Cache audit did not return HIT for every expected layer")
                else:
                    errors = run_phase(db, token, args.command)
                    status(db)
                    if errors:
                        raise SystemExit(f"{errors} coordinates remain in error state; rerun this phase to resume")


if __name__ == "__main__":
    main()
