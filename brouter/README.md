# Routing for maps.example.invalid

BRouter runs privately on its dedicated Docker network; it has no published host port or
Traefik router. Maps exposes only its bounded `/route` adapter behind the existing
authentication. It uses `hiking-mountain` (walking), not the cycling `trekking`
profile. OSM routing coverage is independent of the IGN/Sorbetto background map.

## Image and dataset compatibility

The published `latest` image was BRouter **1.7.8**, with lookup version 10, when
checked on 2026-10-21. The documented `v1.7.10` tag returned `manifest unknown`.
Compose pins the working image digest and overrides the old entrypoint, which
ignored `JAVA_OPTS` and `MAXTHREADS`. Current `.rd5` data requires lookup version
11; the matching lookup file is pinned to an upstream Git commit in `fetch-data.py`.
An actual route was verified with this combination.

The JVM heap is bounded to 512 MiB, container RAM to 768 MiB, concurrency to two
and route computation to eight seconds. Maps additionally limits endpoint distance,
response size and snapping distance. The Docker health check checks TCP availability;
validate a real route after dataset changes to detect incompatible/missing data.
BRouter logs internal routing URLs, including coordinates; logs stay on the NUC and
rotate at 2 × 5 MiB.

## Install or refresh data

Run on the NUC. Choose a **new** edition directory each time:

```sh
python3 fetch-data.py /srv/maps/config/brouter/editions/YYYY-MM-DD
```

This downloads the ten grid files covering metropolitan France, Corsica and the
Western Alps, plus the matching lookup table. The initial edition is about 1.1 GiB.
The script leaves `INCOMPLETE` on failure and never changes the active edition.
`manifest.json` records SHA-256 checksums. Review the lookup version when upgrading;
a future data format may require updating the pinned lookup and/or the engine.

Before activation, validate routes against the new edition in a temporary private
container using the same Compose command and a different container name. Then switch
the `current` symlink atomically and recreate the service (Docker resolves bind-mount
symlinks when creating the container):

```sh
test ! -e /srv/maps/config/brouter/editions/YYYY-MM-DD/INCOMPLETE
ln -s /srv/maps/config/brouter/editions/YYYY-MM-DD /srv/maps/config/brouter/current.next
mv -Tf /srv/maps/config/brouter/current.next /srv/maps/config/brouter/current
docker compose config --quiet
docker compose up -d --force-recreate
```

Keep the previous edition; rollback switches the symlink back and recreates the
container. No automatic refresh is scheduled. Maps keeps confirmed geometry locally,
so updating OSM does not change an existing draft until the user edits its points.

## Sources

- BRouter: https://github.com/abrensch/brouter (GPL-3.0)
- Routing data: https://brouter.de/brouter/segments4/ (OpenStreetMap contributors, ODbL)
- Hiking profile: `misc/profiles2/hiking-mountain.brf` in the pinned image.
