# Private France, Switzerland, Austria and Western Alps tiles

IGN pixels throughout metropolitan France, including Corsica, plus a 3 km band
seaward around every metropolitan coastline; Sorbetto pixels
elsewhere in its installed Western Alps coverage. Within Switzerland, the
official swisstopo color topographic WMTS basemap is selected automatically and
clipped to the Swiss national boundary. Within Austria, the basemap.at Standard
WMTS is selected automatically and clipped to the Austrian national boundary.
`/topo-slopes` returns the base with an in-server **Produit blend** of IGN
slopes in France and swisstopo slope classes in Switzerland at 40%, for the
opaque AlpineQuest map source. `/topo` is the unmodified base;
`/topo-slopes-full` returns the full Product composite used by Maps, which overlays
it at 40%. `/slopes` supplies the country-masked French and Swiss overlays. All tile endpoints require
`Authorization: Bearer <private token>`; the AlpineQuest AQX sends this header.
The [private AQX download stack](../aqx/README.md) serves the current file at
http://localhost:18082/ behind Authelia, as a direct attachment.
`generate_aqx.py --token-file <secret> --output <private.AQX>` creates the
AlpineQuest configuration with the existing topographic map and a separate
ATHM layer at 70% initial opacity. The private output embeds the bearer token
and must remain outside Git; AlpineQuest can adjust the layer opacity.
ATHM uses native zooms 4–15 and allows four overzoom levels (`overscales="4"`)
so it stays visible when magnifying the base map. Older AQX files used only one
overzoom level; regenerate and reimport the private AQX to apply this fix.
The existing source IDs are retained so the import updates the same maps.
See [AlpineQuest support on per-source overzoom](https://alpinequest.net/forum/viewtopic.php?p=18788).
`/athm/{z}/{x}/{y}.png` serves the locally installed Skitourenguru ATHM
overlay directly from read-only MBTiles, in XYZ coordinates at zooms 4–15.
It requires the same token. Maps proxies it behind its Basic Auth and lets the
user switch it on; the source PNG transparency is retained. The layer describes
static avalanche terrain, not current avalanche danger.
`/ski-runs/{z}/{x}/{y}.png` serves downhill ski pistes as a transparent,
bearer-protected XYZ overlay at zooms 12–16. It reads the same weekly
OpenSkiData SQLite index as Maps, mounted read-only, with matching difficulty
colors for lines and area outlines. New downloads from http://localhost:18082/
include the overlay in AlpineQuest and Cartograph. The data covers the Alps and
Pyrenees region and describes mapped pistes, without live opening conditions.
Attribution: OpenSkiData / OpenSkiMap.org, © OpenStreetMap contributors (ODbL),
Skimap.org, Who’s On First, © Mapterhorn. See https://openskidata.org/.
`/radar/{z}/{x}/{y}.png` serves Météo-France five-minute rainfall estimates as
transparent XYZ tiles, clipped to the PACA boundary. `/radar/status` reports the
newest frame, the recent PACA 20-hour timeline, and the supported cumulative
windows. Every requested period keeps the available hourly France-wide history
outside PACA and the regional archive inside PACA. Long requests can therefore
have different, explicitly partial coverage in the two regions. Point histories automatically select the PACA source inside PACA and
the France-wide source elsewhere, including partial coverage of longer requests.
`/radar-range/{z}/{x}/{y}.png?source=<france|paca>&from=<validity_time>&to=<validity_time>`
returns the cumulative rainfall between two retained prefixes. National windows
are hourly; time before the retained subtraction baseline is unavailable. The
live API does not provide historical backfill. A separate
`/radar/point-history?lat=<latitude>&lon=<longitude>` endpoint returns the
rainfall histogram at one map coordinate. Passing `source`, `from`, `to`,
and `period_seconds` aligns its bins with a selected cumulative window; missing
history is marked unavailable with per-bin coverage bounds. Histograms use whole-hour bins,
with widths chosen to produce about twenty bars for longer periods. Short
periods show one bar per available hour; hourly totals are never split into
sub-hour bins.
Run the source selection and histogram layout regression checks with
`python3 -m unittest test_radar_ranges -v` from `stacks/tiles`.

The `radar-ingestor` container polls the official `DPRadar` API catalogue once
a minute using the API Key header. On each new five-minute observation it
downloads the 500 m `LAME_D_EAU` grid, clips a recent frame to PACA, and updates
the PACA cumulative GeoTIFF prefix. It also accumulates the national grid in an
hourly scratch raster and writes one France-wide cumulative prefix at each hour
boundary. Fine PACA grids and prefixes cover 20 hours; older PACA prefixes are
retained hourly for up to 365 days. France-wide prefixes are retained for seven
days, with a subtraction baseline. Longer requested windows retain this
partial national history while PACA can cover a longer portion, without keeping
national raw images.
The radar directory has a 2 GB budget and a 1.8 GB target; if data or tile
caches grow beyond the target, older PACA prefixes are removed first, followed
by the oldest France prefixes and then fine-grained PACA frames. France-wide
period buttons need a subtraction baseline plus a later prefix; missing
periods before that baseline remain unavailable.
The API exposes only its newest mosaic, so France-wide history starts filling
when collection is enabled and missed upstream frames cannot be backfilled.
The collector publishes an atomic manifest; Tiles renders EPSG:3857 tiles on
demand. The API key is mounted only into the collector at
`/run/secrets/meteo-france-radar-token`; the tile service receives only the
secrets it already needs. The raster is attributed to Météo-France and licensed
under Licence Ouverte 2.0. It contains observations, not a nowcast.
The `snow-ingestor` separately archives AROME-PI hourly snowfall from its
deployment date: sparse nonzero France rasters are retained for seven days and
PACA daily sums for 365 days. Dry hours and dry days advance small JSON coverage
markers but create no raster. Daily PACA sums are exposed only after 24
continuous hourly fields; incomplete days are reported unavailable. This is a
rolling archive with no backfill. Snow rasters share `/srv/data/maps/radar`
but are not included in the radar collector's 2 GB pruning budget. A current
AROME field compressed to 8.6 KiB for a 1° France stripe and 9.0 KiB for the
PACA box; extrapolating those sizes to every retained stripe/hour and every
PACA day gives about 28 MiB. A completely uncompressed full-grid upper bound is
about 3.4 GiB. Actual use depends on snowfall footprint and is normally much
lower because zero-only grids are omitted.
`/elevation?lat=…&lon=…` uses the same bearer token and returns ground elevation
from IGN RGE ALTI in France, GeoAdmin COMB where IGN has no value (including
Switzerland and Austria), and local TINITALY/1.1 GeoTIFFs on their installed
Italian coverage (`elevation_m`, or `null` outside all sources). It is a point
lookup, independent of map pixels. GeoAdmin point and profile requests use
LV95 / EPSG:2056. Profiles use form-encoded POST requests to preserve full
coordinate precision without exceeding upstream URL limits. Both services are
paced to at most four starts per second. Repeated
coordinates and provider names are stored in `/data/elevation/elevations.sqlite`;
previous null IGN entries are retried against GeoAdmin.
`POST /elevation-path-profile` accepts 2–200 ordered `[lat,lon]` vertices and
2–201 samples. Fully covered Italian paths are sampled locally, without an IGN
request. Other paths request one IGN polyline profile, fill missing samples
from the GeoAdmin profile service, then replace TINITALY samples with local
heights. Both endpoints return a `source` field and
store results in the same SQLite database under a source-edition cache key.
Both profile endpoints tolerate one extra, exactly duplicated final IGN sample
before checking the requested count. Other size mismatches remain errors.

Run the profile regression tests from this directory using the service image
(temporary data and a local IGN test server; no production mounts or network):

```sh
docker compose build tiles
docker run --rm --network none --entrypoint python \
  -v "$PWD/test_elevation_profiles.py:/app/test_elevation_profiles.py:ro" \
  b8n-tiles:2026.10.22-tinitaly-3 -m unittest -v test_elevation_profiles
```

## Scope and storage

Service bounds combine installed Sorbetto archives and metropolitan French
regional boundaries, including the Var (83) for Draguignan. The current
official 2512 set covers 6.592–8.701 E, 44.025–46.498 N. Auvergne-Rhône-Alpes
and Provence-Alpes-Côte d'Azur use current IGN Admin Express region boundaries.
Sorbetto is used outside those French boundaries wherever an
installed archive has the requested tile. Detailed zooms: 12–16. IGN provides
regional overview tiles at 3–11. Zooms 4 and 6 are not advertised by the supplied
AQX, matching the original owner's selection.

IGN coverage in France is on demand and does not mean those tiles have been
pre-seeded. Sorbetto remains restricted to its installed archive bounds.

- Runtime data: `/srv/data/tiles` (local NVMe, volume marker required).
- Disposable radar frames and derived PNG tiles: `/srv/data/maps/radar`. The
  collector recreates these after a restart; they are not part of the tiles
  archive backup.
- Original JPEG/PNG tiles: `sources/{ign,slopes}/{z}/{x}/{XYZ-y}.{ext}`.
- Swiss swisstopo WMTS originals are archived on demand in
  `sources/swisstopo/{z}/{x}/{XYZ-y}.jpg`; the Swiss slope-class PNGs are
  archived separately in `sources/swiss-slopes/{z}/{x}/{XYZ-y}.png`. The
  EPSG:3857 matrix uses the same
  XYZ tile coordinates. Its official national boundary is bundled in the image
  and included in the derived-cache key. Maps consumes the layer through the
  existing `/topo` and `/topo-slopes` URLs without a new selection control.
  The slope layer is `ch.swisstopo.hangneigung-ueber_30`, with classes
  30–35°, 35–40°, 40–45° and ≥45°. It is included at zooms 12–16, matching
  the existing French slope rendering; at lower zooms, slope overlays remain
  absent. Attribution is `© swisstopo`; use follows [FSDI terms](https://www.geo.admin.ch/en/general-terms-of-use-fsdi)
  and [WMTS documentation](https://docs.geo.admin.ch/visualize-data/wmts.html).
- Austrian basemap.at Standard WMTS originals are archived on demand in
  `sources/basemap-at/{z}/{x}/{XYZ-y}.png`; its EPSG:3857 matrix uses the same
  XYZ coordinates. The national boundary is bundled in the image and included
  in the derived-cache key. Maps uses the source automatically without a layer
  selector. Attribution is the required linked text [Data source: basemap.at](https://basemap.at/);
  the source is published under Austria's CC BY 4.0 Open Government Data terms.
  Archived originals are immutable snapshots, so replacement tiles under the
  same WMTS URL are not detected automatically.
- Existing sample MBTiles remain read-only; stored tile rows are TMS.
- All 16 Sorbetto 2512 regional MBTiles, licence and legend: `sources/sorbetto`,
  mounted read-only. Startup discovers every `*.mbtiles`; each tile lookup checks
  the archive bounds and reads the matching sector.
- Skitourenguru ATHM French Alps and southwest Italian Alps MBTiles:
  `sources/athm/*.mbtiles`, mounted read-only. Startup discovers completed
  archives only. Their stored tile rows are TMS and converted from requested XYZ.
- TINITALY/1.1 elevation GeoTIFFs: `sources/tinitaly-1.1/*.tif`, mounted read-only.
  The 21 installed sectors cover the Western Alps portion of Italy used by the
  viewer, not all of Italy. Startup requires at least one raster for a healthy
  service. TINITALY NoData pixels remain unavailable; the French boundary keeps
  IGN priority. Source: Tarquini et al. (2023), TINITALY/1.1, INGV,
  [DOI 10.13127/tinitaly/1.1](https://doi.org/10.13127/tinitaly/1.1), CC BY 4.0.
- Metropolitan region boundaries are versioned in the image at
  `boundaries/france-metropolitan-regions.geojson`. Auvergne-Rhône-Alpes and
  Provence-Alpes-Côte d'Azur use current IGN ADMIN EXPRESS WFS region shapes
  (`LIMITES_ADMINISTRATIVES_EXPRESS.LATEST:region`, edition 2026-09-23),
  simplified with topology preservation. The former southward translation of
  the Alpine area was removed because it marked Italian terrain as French.
  Geometry provenance is stored beside the data. Source:
  [IGN Geoplateforme WFS](https://data.geopf.fr/wfs/ows).
- French and neighboring official contours leave narrow unclaimed strips in
  some border tiles. `generate_border_gaps.py` derives versioned gap polygons
  from 1 km metric buffers of both contours and subtracts both countries.
  Pixels in these strips use the neighboring map, up to the French contour;
  this prevents empty pixels and the unwanted IGN maritime buffer near the
  Saboulé. Regenerate the GeoJSON and provenance file when a source boundary
  changes. The generated geometry and its bytes are part of the cache edition.
- The Swiss and Italian official borders also disagree, by over 300 m in one
  sector near Splügen. The same generator derives their unclaimed strips from
  500 m metric buffers. These pixels use the Italian map up to the swisstopo
  contour; Swiss pixels keep priority where the contours overlap. The fill is
  clipped to the Swiss–Italian border region and is part of the cache edition.
- GeoAdmin elevation fallback: [point height API](https://docs.geo.admin.ch/access-data/get-point-height.html)
  and [elevation profile API](https://docs.geo.admin.ch/access-data/get-elevation-profile.html).
- Original Marittime-Mercantour Sorbetto SHA-256:
  `a6b51e167990719ea91a75bf79a06af00f402f60e5d274d4427b42de5e60731c`.
- Derived PNG cache: `cache/<edition>/...`, bounded to 12 GiB, FIFO eviction.
- Terrain elevation samples: `elevation/elevations.sqlite`, backed up using an
  online SQLite snapshot. Points are stored at five decimal places. Missing
  IGN samples remain available after restart and while upstream fetching is
  disabled. The profile cache edition changes when installed TINITALY files change.
- Cache identity covers render version, source edition and boundary bytes. The
  v8 render edition changes `/topo-slopes` from a 34% normal overlay to a full
  source-alpha Produit blend and creates a fresh derived cache namespace.
- Raw source archives are never evicted. New upstream requests stop with 507 below
  a 5 GiB disk reserve; cached reads remain available.
- Secrets: `/srv/maps/config/tiles/secrets/{access-token,ign-url,meteo-france-radar-token}` (0600).
  The Météo-France API key is mounted only into `radar-ingestor`. Never put
  these or a generated AQX in Git.
- One Gunicorn worker with 32 threads is deliberate: shared in-process source,
  rate and cache coordination. Increase workers only after adding cross-process
  coordination.
- Upstream requests have a shared maximum of 16 in flight, with request starts
  paced at least 20 ms apart. A 429 pauses new starts for 60 seconds. Duplicate
  requests for the same original share a fetch. Failed responses are never archived.
- HTTP delivery submits local work to three render threads within a three-CPU
  quota. Missing IGN originals are fetched outside this pool, preserving render
  capacity for local sources. Geometry preparation happens before request threads
  start. The maps viewer reads cache hits directly from a read-only mount.
- Pixel-preserving performance changes keep the cache edition. Old Italian
  renders are reused only after full pixel comparison with the current source.
  See `../maps/PERFORMANCE.md` for p95 checks and rollback.
- Maps sends the visible z13–16 tile bounds to the private `/prefetch` endpoint
  after a view settles. Up to two workers archive and render nearby parents,
  topo and slope tiles when interactive tile requests are idle. Each new view
  replaces pending work from the previous view; completed cache entries remain.
  `/prefetch/status` reports queue and error counts to an authenticated caller.

## Uptime Kuma

`uptime-monitor.json` records the desired HTTP check for the public `/healthz`
endpoint. The live monitor is `tiles.example.invalid health` (ID 32), checked every 60
seconds with a 10-second timeout, one retry, normal TLS validation, certificate
expiry notification, and the existing `My Telegram Alert` channel. Uptime Kuma
stores the active monitor and notification binding in its SQLite database; the
NUC backup script takes an online SQLite backup. Keep the manifest aligned when
changing the live monitor in the UI.

## Live request view

Both services write one compact `request_observation` JSON event per application
response. Events contain only a route name, HTTP status, response-creation time,
and (for tiles) layer, zoom and `X-Tile-Cache`. They never contain coordinates,
paths, query strings, client IPs or credentials. Docker rotates each service log.
Traefik separately records public HTTPS duration, origin duration and status.
The private summary command compares the two for a chosen recent window:

```sh
```

Use `watch -n 30 'python3 /srv/maps/bin/maps-observe.py 300'` on the NUC
for a live five-minute view. `maps` cache hits are served by its read-only NVMe
mount; `tiles` cache hits are served by the compositor's NVMe cache. The summary
reports route volume, cache HIT/MISS and p95 to response creation by service.
Traefik logs supply external timing and include client cancellations (499). Application
logs reset their window on deployment, whereas the proxy log spans restarts.

`live.py` reads the existing Traefik access log and reports a rolling window of
request count, average/p95/maximum response time, exact HTTP status counts, and
the eight most recent requests. It does not show tile coordinates, client IPs,
or authorization headers. Install it as `/srv/maps/bin/tiles-live.py` on
the NUC, then open the live view from a terminal:

```sh
```

The screen refreshes every second from the live log stream and summarizes the
previous 60 seconds. Pass another window in seconds as the final argument if
needed.

Sorbetto is imported in full; IGN originals are permanently saved as requested.
The Alpes-Maritimes and Italian-band warmup is an independent server-side archive
and cache job; client-side offline downloads remain a separate operation. The
private web viewer runs at maps.example.invalid. The landing page serves attribution and
licence notices.

## Alpes-Maritimes warmup job (retired 2026-11-25)

The user-requested `b8n-tiles-warmup` runner and its Compose definition were
removed on 2026-11-25. The manifest, plan, cache and source archives remain on
the NVMe; the job's completion status was not verified before retirement. Do not
restart or recreate the runner unless explicitly requested. Historical design and
execution notes are retained in `WARMUP-PLAN.md`.

The daily tiles backup snapshots the SQLite manifest through SQLite’s online
backup API, then stores the snapshot, plan and coverage-gap map with source data.
Disposable map derivatives stay outside the backup.

## Deploy, verify, roll back

```sh
mountpoint -q /srv/data
install -d -o 1000 -g 1000 /srv/data/maps/radar
docker compose config --quiet
docker compose build
docker compose up -d
curl -fsS http://localhost:18082/healthz
```

Compose uses Docker labels on the external `b8n-proxy` network with the existing
`https` entrypoint and `letsencrypt` resolver. It publishes no host ports and
requires no file-provider route or proxy restart. Python base image and dependencies
are pinned. The image runs non-root, read-only, with a 512 MiB memory limit.

Rollback for this new service: `docker compose down`. This removes its router and
container while preserving all archives and secrets. For an update, retain the prior
image tag and restore that tag before `docker compose up -d --no-build`.

`verify.py` checks the API pixel-for-pixel against the approved 5×5 Lombarde base
and slope mosaics, authentication on cached tiles, rejected bad coordinates, and
parallel requests. It runs with network access disabled. Set `TILES_DATA`,
`TILES_SECRETS`, `TILES_FETCH_ENABLED=0` and `TILES_REFERENCE` to the prototype
paths before running `uv run --with-requirements requirements.txt python verify.py`.

The public HTTPS check must use the actual source URL and header from the generated
AQX and decode the result as a 256×256 PNG. Check MISS then HIT, restart with
`TILES_FETCH_ENABLED=0`, clear selected derivatives only, and verify archived tiles
still render. No desktop check proves the actual Android import; the user must
open the emailed AQX in AlpineQuest to confirm device behaviour.

## Backup and recovery

`backup.sh` adds immutable source data, boundary geometry, secrets and deployment
code to the existing encrypted Restic repository with tag `tiles`. It shares the
NUC backup lock and excludes disposable derivatives by choosing only source paths.
Its daily cron is separate from the existing backup script, preserving existing edits.
Recovery: restore those paths, confirm NVMe is mounted, verify the Sorbetto SHA-256,
then redeploy. Merged tiles regenerate from originals without upstream access.

For local development only, the reproducible preview files live at

## Deployment completed — 2026-10-19

Private HTTPS service is live at http://localhost:18082 behind existing Traefik. The current Tiles image is `b8n-tiles:2026.10.27-boundary-geoadmin-2`; Maps attribution is served by `b8n-maps:2026.10.27-basemap-at-attribution-1`.

- Source policy: French IGN within France and in a 3 km maritime band around metropolitan coasts; Sorbetto outside France within installed archive coverage; swisstopo and basemap.at within Switzerland and Austria. AURA/PACA use the current IGN Admin Express boundary. The French national contour takes priority where official country polygons overlap; Italian and Swiss land take priority over the maritime band, which otherwise extends inland where the Natural Earth subtraction is imprecise. IGN slopes follow the same French mask. Detailed maps 12–16; IGN regional overview at 3, 5, 7–11.
- Switzerland uses the official WMTS `ch.swisstopo.pixelkarte-farbe` automatically in `/topo` and `/topo-slopes`, clipped pixel-by-pixel to the national boundary. Swiss source JPEGs are archived on demand, and the Maps viewer’s active tile edition changes with the new boundary/cache version. Attribution: `© swisstopo`.
- Austria uses the basemap.at Standard WMTS automatically in `/topo` and `/topo-slopes`, clipped to the Austrian national boundary. PNG originals are archived on demand and the boundary is included in the cache edition. Attribution: linked `Data source: basemap.at`.
- `/topo` is the base map; `/topo-slopes` bakes the IGN slope Produit blend at 40% for AlpineQuest. Maps uses `/topo-slopes-full` and overlays it at 40%. `/slopes` remains the 34%-alpha overlay and `/slopes-full` preserves the source alpha.
- Original IGN/slopes tiles are permanently archived on demand; all 16 Sorbetto 2512 regional MBTiles are imported. The full department IGN archive is NOT yet seeded. Missing unarchived tiles still require IGN access.
- Data: `/srv/data/tiles`; immutable originals separated from a disposable 12 GiB merged cache; 5 GiB free-space reserve. Secrets are outside Git.
- Encrypted Restic/pCloud backup includes source archives, boundaries, configuration and secrets. Daily cron 03:15 server time. Initial snapshot `d6648f6f`; restored Sorbetto SHA-256 exactly matches `a6b51e167990719ea91a75bf79a06af00f402f60e5d274d4427b42de5e60731c`.
- Verification: both 25-tile HTTPS mosaics exactly match approved source pixels; all advertised zooms work; repeat requests hit cache; anonymous requests fail. After restart with upstream fetching disabled, both mosaics and zoom checks passed from archived sources. An unarchived control failed as expected; after fetching was re-enabled, it returned 200 MISS then HIT. Four cold-cache local contract checks passed.
- Earlier border mismatch was a wrong Sorbetto XYZ fixture, corrected before deployment; exact-coordinate regression checks now cover it.
- Swiss deployment verification: WMTS returned 256×256 JPEGs at z11, z14 and z16; the live `/topo/14/8580/5737.png` response returned 200 MISS then HIT and its Zurich center pixel matched the archived WMTS source. Maps proxied the same Swiss tile with the active edition `fd4b293376719948`.

## Roadmap status

- ✅ The private web viewer is available at maps.example.invalid. It requires network
  access and does not provide offline area downloads.
- ✅ Local TINITALY/1.1 elevation covers the installed Italian Western Alps
  rasters and connects to the Maps altitude graph.
- Complete department 06 seeding and reconcile the coverage manifest.
- Confirm the AlpineQuest AQX import on a test device.
- Add a licensed source adapter for Spain.


## Metropolitan France coverage — 2026-10-20

- The tile service code now covers all 13 metropolitan regions, including Corsica. French IGN and slope tiles load on demand; this does not seed a national offline archive. The map viewer is configured to open to the full metropolitan extent and its France button returns to that view. Overseas territories are not included.
- The country contour file is derived from [france-geojson](https://github.com/gregoiredavid/france-geojson), using IGN Admin Express COG 2018 region geometries under Licence Ouverte 2.0. Provenance is recorded beside the GeoJSON.
- Deployment to the NUC remains pending: SSH to `example.invalid` timed out during this change.

## Concurrent geometry crash — 2026-10-27

The boundary-geoadmin-2 image repeatedly crashed inside GEOS prepared
`intersects`/`covers` predicates, dropping tile requests and eventually producing
503s through the proxy. A separate container reproduced SIGSEGV with 16 threads
querying the shared country geometries around Corsica (14/8612/6065).

Shared geometry predicates now use one lock, including point masks, elevation
classification and prefetch coverage. Network fetches and image work remain
parallel; the cache edition and source data are unchanged. The corrected image
is `b8n-tiles:2026.10.27-geometry-lock-1`. Its isolated 512-probe concurrency check
matched sequential results without crashing. The six existing tile-delivery
checks and the new concurrent Corsica source-pixel check passed.

Regression check: `.venv/bin/python -m pytest stacks/tiles/test_tile_delivery.py -q`
from the repository root. Rollback image: `b8n-tiles:2026.10.27-boundary-geoadmin-2`
(retains the known crash; only for emergency comparison).

## Spain maps and elevation — 2026-10-27

- Spanish topography is selected automatically within the official IGN national
  polygon, including mainland Spain, the Balearics and Canaries. The bundled
  boundary and its provenance are in `boundaries/spain-national-boundary*`.
- Source: [IGN Mapa Ráster WMTS](https://www.ign.es/wmts/mapa-raster?SERVICE=WMTS&REQUEST=GetCapabilities),
  layer `MTN`, `GoogleMapsCompatible`, 256px JPEG. The service supports zooms
  0–20; Tiles/Maps retain their existing 3–16 range. Originals are archived on
  demand in `sources/ign-es/{z}/{x}/{y}.jpg`; no nationwide predownload occurs.
- Spain uses the same topo pixels for `topo` and `topo-slopes`. French slope
  shading is clipped to the French side of border tiles; Spain has no slope
  overlay in this integration. Detailed and overview border tiles are clipped
  per pixel. Coverage uses a geometry collection to avoid an expensive overlay
  union of detailed national boundaries; shared predicates retain their lock.
- Points and profiles use the official [IGN API Processes MDT05 point service](https://api-processes.idee.es/processes/getElevation?f=html).
  Profile samples are batched in one POST (up to the existing 201-sample limit),
  preserving the requested sample positions and exact count. Local UTM sampling
  uses a zone near the path, including Spanish islands. Mixed profiles replace
  Spanish samples with MDT05 even if the previous provider returns a value.
- Source label: `IGN España MDT05`. Existing Spanish point cache entries from
  other providers are refreshed. The profile edition and rendered tile edition
  change to avoid reusing old coverage; original archives remain intact.
  NoData stays unknown; malformed or failed responses are not cached as heights.
- Attribution shown in Maps and the Tiles landing page: `CC BY 4.0 ign.es`.
  [Official licence](https://www.ign.es/resources/licencia/Condiciones_licenciaUso_IGN.pdf).
- Checks: `test_tile_delivery.py`, `test_spain_elevation.py`, and
  `test_elevation_profiles.py` cover source pixels, live-shaped HTTP requests,
  offline cache reuse, Pyrenees boundaries, provider selection and failures.

The Tiles memory cap is 768 MiB: the full Spanish browser view reached the old
512 MiB cgroup limit (13 limit events, no OOM kill). The higher cap provides
headroom for the national masks and concurrent rendering.

## Italy maps and elevation — 2026-10-27

- Sorbetto 2512 retains priority across its installed Western Alps archives.
  Missing tiles and the rest of Italy fall back automatically to the official
  [IGM WMTS](https://igmi.esercito.difesa.it/porta-magna/wmts/1.0.0/getcapabilities.xml),
  clipped to the Istat national boundary. Original tiles are archived on demand.
  The IGM XYZ endpoint advertises JPEG in its HTTP headers while returning PNG
  image bytes; the archive decoder follows the actual image format.
- Local elevation uses TINITALY/1.1 across its 193 national 10 m raster tiles.
  These are installed under `sources/tinitaly-1.1/` and remain read-only to the
  service. French IGN and neighboring-country sources keep priority outside Italy.
- AQX keeps its existing `/topo-slopes` URL; the server now preblends that tile
  at 40%. Maps uses `/topo-slopes-full` and keeps its existing 40% layer control.
  ATHM remains a separate 70% layer.
- Attribution: IGM and Istat CC BY 4.0; TINITALY/1.1, INGV CC BY 4.0;
  Sorbetto retains its CC BY-NC-SA 4.0 IT terms.

Released on 2026-10-28 as `b8n-tiles:2026.10.28-italy-4`.

## AROME-PI point precipitation

`arome_pi.py` queries the official AROME-PI WCS catalogue with the separately
subscribed API key mounted read-only at `/run/secrets/meteo-france-arome-pi-token`.
The host file may be a symlink to the radar key if the same application subscribes
to both APIs. Keys never enter browser responses or logs.

`GET /precipitation/point?lat=...&lon=...&time=...` returns hourly liquid/solid
precipitation for the newest common run, with the lead times advertised in
DescribeCoverage (up to six hours). `_PT1H` fields already represent one-hour
amounts: do not difference them as cumulative-since-run values. GeoTIFF samples
are in kg/m², numerically equal to mm water equivalent. Points are rounded to
0.01 degrees. The ongoing hour is proportionally trimmed at request time and
marked partial, assuming uniform precipitation during that hour.

Optional `time` values (maximum 24, within the preceding 25 hours) request a
historical snow fraction from the archived model's one-hour forecast. This is an
**estimated phase of radar-observed precipitation**, not measured snowfall.
Missing/dry model samples leave the phase unknown. No historical snowfall station
measurements are introduced by this integration. Fresh snow height uses the agreed
fixed density 100 kg/m³: 1 mm water ≈ 1 cm fresh snow.

Requests are paced to less than 100/minute per worker; a semaphore permits one
point request at a time. Immutable point samples use a bounded cache; the catalogue
refreshes every five minutes. The first query for a wet point may take about a
minute. Failure leaves radar observations usable. Outside the model domain, no
forecast is returned.

Stage timings are emitted as structured `tile_stage` logs: render queue wait
and execution, source-lock wait and execution, upstream slot and pacing waits,
upstream fetch (including decode/archive write), and radar slot wait/execution.
Durations can overlap across stages; do not sum them. Coordinates identify
individual attempts; no credentials or upstream URLs are logged.

Upstream archive requests coalesce using exact source-tile locks, held in a
weak registry so unrelated coordinates cannot block one another through hash
collisions. Tiles has a 1536 MiB memory limit to reduce reclaim under navigation
bursts; upstream concurrency remains bounded at its existing setting.


## Snowfall map symbols

`/snow-range/{z}/{x}/{y}.png?source=<france|paca>&from=<UTC>&to=<UTC>`
accepts optional paired `paca_from` / `paca_to` bounds for a France window.
When supplied, only PACA pixels use that regional interval, matching automatic
point-history source selection; other pixels keep the national interval. It
returns transparent tiles with white, dark-outlined six-arm snowflakes over
archived AROME-PI snowfall on that interval. It uses the same sparse hourly
France / daily PACA archive as point histories, including partial-hour allocation.
Only covered portions are summed; missing PACA days are skipped. The amount
threshold is 0.1 mm water equivalent. Symbols are 10 px across at 32 px spacing;
Maps requests the actual zoom (3–16) so they remain screen-sized. These symbols
represent estimated past snowfall, not snow cover or forecasts. A separate pane
keeps them above radar colors and below routes. The PNG cache is an in-memory
LRU of at most 256 tiles, invalidated by archive coverage changes. Adjacent
high-zoom tiles share one z12 model grid, cached in a separate 64-entry LRU
(16 MiB maximum). At z14 this divides archive reads by sixteen for a 4×4 group.
Only symbols are rendered at the requested zoom; model sampling remains much
finer than the native weather grid. Concurrent misses for the same grid are
coalesced, and the two snowfall calculation slots are separate from radar
rendering so snowfall cannot queue radar hits. No new persistent cache or
provider requests are introduced by rendering.

Checks: `python -m pytest test_snow_tiles.py test_snow_archive.py test_snow_ingest.py test_radar_ranges.py test_tile_delivery.py -q`.


### Partial periods and regional consistency

Long requests keep the complete requested time axis even when the archive began
later. Point histories return `available`, `available_minutes`, `coverage_start`,
`coverage_end` and `partial_history` per bin. The cumulative curve includes known
amounts only and starts at the first covered interval, not at a fictitious dry
period. Points outside a source footprint are unavailable.

Radar tiles accept `period_seconds` (a supported preset) to use the same legend
for both sources even when their retained coverage differs. `exclude_paca=1` on
France tiles reserves PACA for its regional layer; regional tiles are clipped to
PACA. The selected prefix is the subtraction baseline, not the previous prefix.
If a requested boundary falls between prefixes, both map and chart interpolate
that cumulative boundary using a uniform allocation of the source interval.
Cumulative prefixes are uint32 for both archives, so totals above 655.34 mm must
not be mistaken for raw uint16 no-data. The existing bounded radar cache/pruning
roots are preserved; a new cache subkey distinguishes the corrected baseline,
requested period and regional mask.
