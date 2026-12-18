"""Build a reproducible WGS84 polygon for Alpes-Maritimes and Italy's border band."""
import argparse
import hashlib
import json
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import mapping, shape
from shapely.ops import transform, unary_union

TO_METRIC = Transformer.from_crs("EPSG:4326", "EPSG:32632", always_xy=True).transform
TO_WGS84 = Transformer.from_crs("EPSG:32632", "EPSG:4326", always_xy=True).transform


def load_geometry(path):
    data = json.loads(Path(path).read_text())
    geometries = [shape(item["geometry"]) for item in data.get("features", [])]
    if not geometries:
        raise ValueError(f"No GeoJSON features in {path}")
    result = unary_union(geometries)
    if result.is_empty or not result.is_valid:
        raise ValueError(f"Invalid geometry in {path}")
    return result


def italian_band(department, italy, width_m=10_000):
    department_m = transform(TO_METRIC, department)
    italy_m = transform(TO_METRIC, italy)
    # The 06 geometry is more detailed and authoritative for the French side.
    return italy_m.intersection(department_m.buffer(width_m)).difference(department_m)


def write_geojson(path, geometry, properties):
    feature = {"type": "Feature", "properties": properties, "geometry": mapping(geometry)}
    Path(path).write_text(json.dumps({"type": "FeatureCollection", "features": [feature]}, separators=(",", ":")) + "\n")


def build(inputs, output):
    inputs, output = Path(inputs), Path(output)
    department_path = inputs / "department-communes.geojson"
    italy_path = inputs / "italy.geojson"
    metadata_path = inputs / "italy-metadata.json"
    department = load_geometry(department_path)
    italy = load_geometry(italy_path)
    if not department.intersects(italy):
        raise ValueError("The two official boundary sources do not meet; review before buffering")
    meta = json.loads(metadata_path.read_text())
    if meta.get("boundaryID") != "ITA-ADM0-42024856":
        raise ValueError("Unexpected Italy boundary metadata; review provenance")
    band_m = italian_band(department, italy)
    band = transform(TO_WGS84, band_m)
    region = unary_union([department, band])
    output.mkdir(parents=True, exist_ok=True)
    sources = {
        "department": (department_path, department, {"name": "Alpes-Maritimes 06"}),
        "italy-band-10km": (italy_path, band, {"name": "Italy within 10 km of department 06", "width_m": 10000}),
        "region": (department_path, region, {"name": "Alpes-Maritimes plus Italian border band", "width_m": 10000}),
    }
    for name, (source, geometry, properties) in sources.items():
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        write_geojson(output / f"{name}.geojson", geometry, {**properties, "source_sha256": digest})
    write_geojson(output / "department-06.geojson", department, {"name": "Alpes-Maritimes 06", "source_sha256": hashlib.sha256(department_path.read_bytes()).hexdigest()})
    report = {
        "department_source": "geo.api.gouv.fr department 06 commune contours",
        "italy_source": meta["boundarySource"],
        "italy_boundary_id": meta["boundaryID"],
        "italy_boundary_license": meta["boundaryLicense"],
        "italy_source_sha256": hashlib.sha256(italy_path.read_bytes()).hexdigest(),
        "department_source_sha256": hashlib.sha256(department_path.read_bytes()).hexdigest(),
        "projection": "EPSG:32632",
        "band_width_m": 10000,
        "department_area_km2": round(transform(TO_METRIC, department).area / 1e6, 2),
        "italy_band_area_km2": round(band_m.area / 1e6, 2),
        "region_bounds_wgs84": list(region.bounds),
    }
    (output / "provenance.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.inputs, args.output), indent=2))
