"""Public Italian station observations. Keep native units, times and flags."""

import json
import gzip
import csv
import io
import time
from datetime import timedelta, datetime
from archive import ARPA, ROOT, fetch, packed, save, STATIONS, italian


def store(source, now, rows, minimum):
    if len(rows) < minimum:
        raise ValueError(f"{source} only {len(rows)} readings")
    name = f"it-{source}-{now:%Y%m}.json.gz"
    path = ROOT / name
    data = json.loads(gzip.decompress(path.read_bytes())) if path.exists() else {}
    data[now.strftime("%dT%H")] = rows
    save(name, packed(data))
    return str(len(rows))


def trentino(now):
    since = (now - timedelta(hours=4)).strftime("%Y-%m-%dT%H:00:00Z")
    url = (
        "https://mobility.api.opendatahub.com/v2/flat/MeteoStation/*/latest?limit=5000"
        "&select=scode,sname,scoordinate,tname,tunit,mvalidtime,mvalue,sorigin&where=mvalidtime.gt."
        + since
    )
    data = json.loads(fetch(url))["data"]
    rows = [
        [
            r[k]
            for k in (
                "sorigin",
                "scode",
                "sname",
                "scoordinate",
                "tname",
                "tunit",
                "mvalidtime",
                "mvalue",
            )
        ]
        for r in data
        if r["mvalue"] is not None and r["sorigin"] in ("SIAG", "meteotrentino")
    ]
    if len({r[0] for r in rows}) != 2:
        raise ValueError("missing Trentino or South Tyrol")
    return store("odh", now, rows, 100)


def lombardy(now):
    base = "https://dati.lombardia.it/resource/"
    metadata = json.loads(fetch(base + "nf78-nj6b.json?$limit=10000&storico=N"))
    sensors = {r["idsensore"]: r for r in metadata if float(r.get("quota") or 0) >= 800}
    latest = {}
    for r in json.loads(fetch(base + "647i-nhxk.json?$order=data%20DESC&$limit=10000")):
        key = r["idsensore"]
        if (
            key in sensors
            and key not in latest
            and "valore" in r
            and datetime.fromisoformat(r["data"])
            > now.replace(tzinfo=None) - timedelta(hours=4)
        ):
            s = sensors[key]
            latest[key] = [
                s.get(f)
                for f in (
                    "idstazione",
                    "nomestazione",
                    "lat",
                    "lng",
                    "quota",
                    "tipologia",
                    "unit_dimisura",
                )
            ] + [r["data"], r["valore"], r.get("stato")]
    return store("lombardy", now, latest, 30)


def metar(now):
    raw = gzip.decompress(
        fetch("https://aviationweather.gov/data/cache/metars.cache.csv.gz")
    )
    rows = [
        r["raw_text"]
        for r in csv.DictReader(io.StringIO(raw.decode()))
        if r["station_id"].startswith("LI")
        and float(r["latitude"] or 0) >= 44.3
        and 6.5 < float(r["longitude"] or 0) < 14.1
        and datetime.fromisoformat(r["observation_time"]) > now - timedelta(hours=3)
    ]
    return store("metar", now, rows, 4)


def piedmont(now):
    ok = total = 0
    for item in json.loads(fetch(ARPA + "sensors.geojson"))["features"]:
        s = item["properties"]
        station = s["sensor"]
        if station in STATIONS or "nivo" not in s["sensors"] or s["quote"] < 800:
            continue
        for field in ("nivo", "dirv", "velv"):
            if field not in s["sensors"]:
                continue
            total += 1
            try:
                last = italian(station, field, now)
                if datetime.fromisoformat(last) < now.replace(tzinfo=None) - timedelta(
                    hours=5
                ):
                    raise ValueError("stale")
                ok += 1
            except (ValueError, OSError, KeyError) as exc:
                print("PIEDMONT", station, field, type(exc).__name__)
            time.sleep(0.25)
    if total < 30 or ok < 0.8 * total:
        raise ValueError(f"Piedmont incomplete {ok}/{total}")
    return f"{ok}/{total}"


def aosta(now):
    from urllib.request import Request
    from urllib.parse import urlencode

    rows = []
    for field in (1, 7, 8, 10):
        query = urlencode(
            dict(action="home_sezione_dati_georeferenziati_data", prid=field, aggr="hh")
        )
        obj = json.loads(
            fetch(Request("https://cf.regione.vda.it/ajax.php", data=query.encode()))
        )
        if not obj["success"] or not obj["stations"]:
            raise ValueError(f"Aosta missing {field}")
        for station in obj["stations"]:
            if station.get("marker_value") is not None:
                rows.append(
                    [field]
                    + [
                        station.get("marker_" + key)
                        for key in (
                            "id",
                            "layer",
                            "name",
                            "lat",
                            "lon",
                            "unit",
                            "value",
                            "dir",
                        )
                    ]
                )
    return store("aosta", now, rows, 20)


def veneto(now):
    from xml.etree import ElementTree as ET
    import re

    base = "https://meteo.arpa.veneto.it/meteo/dati_meteo/xml/"
    stations = ET.fromstring(fetch(base + "stazioni_neve.xml")).findall("STAZIONE")
    rows = {}
    for station in stations:
        link = station.findtext("LINKSTAZ") or ""
        if not re.fullmatch(r"[0-9]+\.xml", link):
            continue
        time.sleep(0.25)
        try:
            obs = ET.fromstring(fetch(base + link))
            values = []
            for sensor in obs.findall(".//SENSORE"):
                samples = sensor.findall("DATI")
                if not samples:
                    continue
                last = samples[-1]
                stamp = last.attrib["ISTANTE"]
                if datetime.strptime(stamp, "%Y%m%d%H%M") < now.replace(
                    tzinfo=None
                ) - timedelta(hours=4):
                    continue
                values.append(
                    [
                        sensor.findtext("TYPE"),
                        sensor.findtext("UNITNM"),
                        stamp,
                        last.findtext("VM"),
                    ]
                )
            if values:
                rows[link] = [
                    station.findtext(key) for key in ("NOME", "X", "Y", "QUOTA")
                ] + [values]
        except (OSError, ValueError, ET.ParseError) as exc:
            print("VENETO", link, type(exc).__name__)
    return store("veneto", now, rows, max(10, len(stations) * 0.8))


def friuli(now):
    import re
    import html

    page = fetch("https://www.osmer.fvg.it/stazioni.php").decode(
        "utf-8", errors="replace"
    )
    table = page.split('id="tab_compl"', 1)[1].split("</table>", 1)[0]
    rows = []
    for line in table.split("</tr>"):
        cells = [
            html.unescape(re.sub("<[^>]+>", "", v)).strip()
            for v in re.findall(r"<td[^>]*>(.*?)</td>", line, re.S)
        ]
        if len(cells) == 13 and re.fullmatch(r"\d\d:\d\d", cells[1]):
            rows.append(cells)
    return store("friuli", now, rows, 5)
