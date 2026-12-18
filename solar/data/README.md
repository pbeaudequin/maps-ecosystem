# GeoNames terrain landmarks

The local catalog contains summits, huts, mountain passes, lakes, viewpoints and towns from the
[GeoNames worldwide export](https://www.geonames.org/export), licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The import keeps names,
coordinates and the explicitly recorded elevation in meters. If it is absent,
Solar estimates the altitude with its terrain model when the point is visible.

Run this after the change is on `main` and before deploying Solar for the first
time:

```sh
python3 stacks/solar/data/import-geonames.py /srv/maps/config/solar/geonames/landmarks-v2.tsv
```

The importer validates and atomically replaces the data file. Use
`--archive /path/to/allCountries.zip` to reuse an official download. After a
refresh, restart the Solar container to reload the index.

# Chamonix fallback catalog

OpenStreetMap contributors, under the [ODbL](https://www.openstreetmap.org/copyright).
The extract covers the Mont Blanc massif and nearby summits. It contains named
peak nodes and their tagged elevation when available. The renderer falls back to
the elevation model for nodes without an elevation tag.

The Overpass query used to obtain this extract is:

```overpass
[out:json][timeout:25];
node["natural"="peak"]["name"](45.48,6.32,46.36,7.27);
out;
```

The JSON stores the coordinates, the French name when available (otherwise the
default name), and the elevation tag parsed as metres.

# Ocean mask

Solar uses the [Natural Earth 1:10m ocean polygons](https://www.naturalearthdata.com/downloads/10m-physical-vectors/10m-ocean/)
to distinguish the sea from land and inland water. Generate the scanline file
after pushing the code and before deploying the image:

```sh
python3 stacks/solar/data/import-ocean.py /srv/maps/config/solar/geonames/ocean.bin
```
