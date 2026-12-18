# Maps Ecosystem

A self-hosted mapping toolkit for planning alpine outings: topographic maps, terrain and slope visualization, route editing, GPX, weather and avalanche information, solar exposure and panoramas.

## Components

| Directory | Purpose |
| --- | --- |
| `maps` | Web map, trace editing and API gateway |
| `tiles` | Raster composition, elevation and weather tiles |
| `solar` | Rust terrain shadows, annual sunshine and panoramas |
| `peakfinder` | Horizon panorama companion |
| `snowpack` | French and Italian weather observation and forecast collectors |
| `brouter` | Routing engine and dataset installer |
| `common` | Shared frontend controls |
| `aqx` | AlpineQuest and Cartograph onboarding and access administration |

## Local development

```sh
docker compose up --build -d
```

Open <http://localhost:18080> for Maps, <http://localhost:18081> for Horizon and <http://localhost:18082> for Tiles. The preparation container creates a random local-only token, synthetic raster samples and an empty personal library in local Docker volumes. Only loopback ports are published; an internet-facing deployment requires an authentication proxy and appropriate production configuration. The demo datasets are synthetic and unsuitable for navigation. Open [the demonstration area](http://localhost:18080/?lat=44.3002644&lon=7.3937988&z=14) to see the local raster fixture.

Upstream tile fetching is off by default. After checking provider terms, configure authorized data in the `tiles-data` Docker volume and set `TILES_FETCH_ENABLED=1` if needed. No personal GPX, Strava exports, production data or provider keys are required for the local API and unit tests. Live weather layers need their own permitted datasets or credentials; some layers will be unavailable in the minimal demo. AQX can be built with `docker compose --profile onboarding build aqx`; its authentication proxy is a deployment dependency. BRouter is opt-in via `--profile routing`; obtain routing data using `brouter/fetch-data.py` and place the edition in `.dev/routing` before starting it.

### Tests

```sh
(cd maps && PYTHONPATH=.:../tiles uv run --locked pytest -q tests --ignore=tests/test_bra_live.py)
(cd maps && node --test tests/*.test.cjs)
docker compose build tiles
docker run --rm --entrypoint sh -u 0:0 -v "$PWD/tiles:/tests:ro" maps-ecosystem-tiles:dev \
  -c 'pip install -q pytest pyproj && cd /tests && RADAR_RENDER_LIBRARY=/app/libradar_render.so PYTHONDONTWRITEBYTECODE=1 pytest -q -p no:cacheprovider'
(cd solar && cargo test --locked)
(cd snowpack && uv run --python 3.13 --with pytest pytest -q)
(cd aqx && PYTHONPATH=../tiles uv run --python 3.13 --with-requirements requirements.txt --with pytest pytest -q)
```

The local demo does not represent every external data provider. See [data attribution and restrictions](DATA-SOURCES.md) before importing real datasets or using them for paid development.

## Production integration

The hosting repository owns deployment configuration, authentication and private datasets. The application images are built from the Dockerfiles maintained here. Maps supports `MAPS_PUBLIC_ORIGIN`, `HORIZON_PUBLIC_ORIGIN`, `TILES_PUBLIC_ORIGIN`, and `AQX_PUBLIC_URL` configuration; Horizon supports `MAPS_PUBLIC_ORIGIN`. Provider token files are mounted at runtime. Production migration must preserve the existing network and access policies and verify live behavior before removing the old sources.

The manually triggered `Publish container images` workflow publishes private GHCR packages with Git commit SHA tags. Production deployment consumes a verified revision explicitly; it is not coupled to pushes on `main`.

Optional deployment configuration (`MAPS_CLIENT_CONFIG` points to a JSON file mounted read-only) can supply public-facing URLs and local presets without committing personal locations. For example:

```json
{
  "annualPilot": {"name": "Chamonix", "lat": 45.9237, "lon": 6.8694, "tilePath": "/assets/annual-sun/pilot"},
  "weatherPlaces": {"demo": {"name": "Chamonix", "lat": 45.9237, "lon": 6.8694}},
  "snowProfiles": {"sites": ["A", "B", "C"], "label": "Snow profiles", "description": "Authorized dataset", "path": "/assets/nivo-"}
}
```

Only configure `annualPilot` when the associated static tiles are installed. This configuration is sent to browsers, so it must contain only values intended for users of the deployed map. The production reverse proxy and its trust boundary remain deployment requirements. Render Monitor additionally supports `MAPS_PUBLIC_ORIGIN`, `REPORT_PUBLIC_ORIGIN` and `KUMA_STATUS_URL`; AQX supports `AQX_PUBLIC_ORIGIN`, `TILES_PUBLIC_ORIGIN` and `GRAFANA_PUBLIC_ORIGIN`. Snowpack's watchdog uses `KUMA_ORIGIN` and a runtime push credential.
