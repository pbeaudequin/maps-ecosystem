"""Subset Open-Meteo's CC-BY-4.0 AROME 0.025 degree hourly data."""

import io
import json
import tempfile
from datetime import datetime, timezone
from urllib.request import urlopen
import numpy as np
from omfiles import OmFileReader
from archive import fetch, save

BASE = "https://openmeteo.s3.amazonaws.com/data/meteofrance_arome_france0025/"
FIELDS = {
    "temperature_2m": 20,
    "relative_humidity_2m": 1,
    "cloud_cover": 1,
    "precipitation": 100,
    "snowfall_water_equivalent": 100,
    "wind_u_component_10m": 10,
    "wind_v_component_10m": 10,
    "wind_gusts_10m": 10,
    "pressure_msl": 10,
    "shortwave_radiation": 1,
}

# Pressure-level profiles retain multiple temperature crossings. Values below
# the model terrain need to be excluded when interpreting a profile.
for level in (1000, 925, 850, 700, 600, 500):
    FIELDS[f"temperature_{level}hPa"] = 20
    FIELDS[f"geopotential_height_{level}hPa"] = 2
for layer in ("low", "mid", "high"):
    FIELDS[f"cloud_cover_{layer}"] = 1


def subset(key, start=None, end=None):
    with tempfile.NamedTemporaryFile() as tmp:
        with urlopen(BASE + key + ".om", timeout=90) as response:
            while block := response.read(1024**2):
                tmp.write(block)
                if tmp.tell() > 100_000_000:
                    raise ValueError("unexpected grid size")
        tmp.flush()
        with OmFileReader.from_path(tmp.name) as reader:
            if tuple(reader.shape[:2]) != (717, 1121):
                raise ValueError("AROME grid changed")
            if start is None:
                return reader[228:389, 680:1025]
            return reader[228:389, 680:1025, start:end]


def grid(now):
    meta = json.loads(fetch(BASE + "static/meta.json"))
    end = meta["data_end_time"] // 3600
    start = int(now.timestamp()) // 3600
    if end - start < 36 or meta["temporal_resolution_seconds"] != 3600:
        raise ValueError("short forecast horizon")
    end = min(start + 48, end)
    chunk = meta["chunk_time_length"]
    # Model nodes, 0.05 degrees north and alternating 0.05/0.075 east.
    y, x = np.meshgrid(
        np.arange(0, 161, 2), np.rint(np.arange(0, 345, 2.5)).astype(int), indexing="ij"
    )
    lat = 43.2 + y * 0.025
    lon = 5 + x * 0.025
    keep = (
        ((lon <= 7.9) & (lat <= 46.65))
        | ((lon > 7.9) & (lat >= 45.35))
        | ((lon <= 8.6) & (lat >= 43.95))
    )
    y, x = y[keep], x[keep]
    out = dict(
        latitude=lat[keep],
        longitude=lon[keep],
        altitude=subset("static/HSURF")[y, x],
        utc_hours=np.arange(start, end),
        model_run=meta["last_run_initialisation_time"],
    )
    for field, scale in FIELDS.items():
        parts = []
        for idx in range(start // chunk, (end - 1) // chunk + 1):
            lo = max(0, start - idx * chunk)
            hi = min(chunk, end - idx * chunk)
            parts.append(subset(f"{field}/chunk_{idx}", lo, hi)[y, x, :])
        a = np.concatenate(parts, axis=1)
        if a.shape != (len(y), end - start) or np.isfinite(a).mean() < 0.95:
            raise ValueError("missing " + field)
        vals = np.rint(a * scale)
        if np.nanmax(np.abs(vals)) > 32767:
            raise ValueError("overflow " + field)
        out[field] = np.where(np.isfinite(vals), vals, -32768).astype("int16")
        out[field + "_scale"] = scale
    buf = io.BytesIO()
    np.savez_compressed(buf, **out)
    save("grid-" + now.strftime("%Y%m%dT%H") + ".npz", buf.getvalue())
    print("grid", len(y), end - start, len(buf.getvalue()))
    return datetime.fromtimestamp((end - 1) * 3600, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M"
    )
