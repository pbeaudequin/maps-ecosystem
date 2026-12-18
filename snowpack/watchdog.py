"""Check successful fetch timestamps independently of the archive process."""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from archive import ROOT, STATIONS, DEPARTMENTS


def problems(root, now):
    # Allow for the previous successful period during the year rollover.
    cut = now - timedelta(minutes=80)
    limits = {
        "healthy": 80,
        "forecast.ok": 420,
        f"alp06{cut.year // 5 * 5}.ok": 420,
        f"alpnivo{cut.year}.ok": 780,
    }
    limits.update(
        {
            "grid.ok": 420,
            "piedmont.ok": 100,
            "metar.ok": 100,
            "odh.ok": 100,
            "aosta.ok": 100,
            "friuli.ok": 100,
            "veneto.ok": 100,
            "lombardy.ok": 100,
        }
    )
    for dep in DEPARTMENTS:
        if dep != "06":
            limits[f"dep{dep}-{cut.year // 5 * 5}.ok"] = 450
    for station, variables in STATIONS.items():
        for var in variables.split():
            limits[f"{station}-{var}.ok"] = 80
    bad = []
    for name, minutes in limits.items():
        try:
            parts = (root / name).read_text().split()
            age = now - datetime.fromisoformat(parts[0])
            if not timedelta(0) <= age <= timedelta(minutes=minutes):
                bad.append(name + " overdue")
            elif name.startswith(("dep", "alp06", "alpnivo")):
                observed_at = datetime.fromisoformat(parts[2])
                age = now - observed_at
                limit = timedelta(hours=72 if name.startswith("alpnivo") else 48)
                if not -timedelta(hours=1) <= age <= limit:
                    bad.append(name + " stale observations")
            elif name.startswith("004"):
                # ARPA supplies local timestamps without offsets. Allow for DST.
                diff = now.replace(tzinfo=None) - datetime.fromisoformat(parts[1])
                if not -timedelta(hours=3) <= diff <= timedelta(hours=4):
                    bad.append(name + " stale data")
            elif name in ("forecast.ok", "grid.ok"):
                if datetime.fromisoformat(parts[1]).replace(
                    tzinfo=timezone.utc
                ) < now + timedelta(hours=28 if name == "grid.ok" else 36):
                    bad.append("AROME stale forecast")
        except (OSError, ValueError, TypeError, IndexError):
            bad.append(name + " missing or invalid")
    return bad


def push(token, bad):
    message = ", ".join(bad) if bad else "Alps: all scheduled fetches current"
    params = urlencode({"status": "down" if bad else "up", "msg": message[:220]})
    with urlopen(
        f"{os.getenv('KUMA_ORIGIN', 'https://uptime.example.invalid').rstrip('/')}/api/push/{token}?{params}", timeout=15
    ) as response:
        if json.load(response).get("ok") is not True:
            raise RuntimeError("push rejected")
    print(datetime.now(timezone.utc).isoformat(), message)


if __name__ == "__main__":
    while True:
        try:
            push(
                Path("/run/secrets/push").read_text().strip(),
                problems(ROOT, datetime.now(timezone.utc)),
            )
        except Exception as exc:
            print("Kuma check failed", type(exc).__name__)
        time.sleep(180)
