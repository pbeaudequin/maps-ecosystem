# Solar shadow tiles

The private `b8n-solar` service generates clear-sky terrain-shadow PNG tiles on
request. Maps validates visible tile coordinates and Paris-local date/time, then
forwards requests over the private `b8n-proxy` Docker network with the existing
service token. Solar has no Traefik router and publishes no host port.

Horizon uses the Rust service to calculate panoramas, solar trajectories,
visible summits and projected terrain shadows.
It samples a 360° skyline from cached Mapzen Terrarium elevation
data, downloads missing z12 tiles from AWS Open Data, and calculates the sun
path locally. The browser does not call remote terrain, geocoding, or astronomy
APIs. Solar loads the [local GeoNames summit index](data/README.md) at startup.
Panorama shadows are projected onto the visible elevation profiles.

The renderer supports map zooms 12–16 and an 8.2 km terrain search radius. It
models terrain only; buildings, trees, clouds, and atmospheric conditions are
not included. The renderer interpolates shadow opacity between DEM samples
and uses neighboring samples at tile edges. A steeper opacity curve narrows the
transition between direct sun and shadow. Results and source DEM images use
`/srv/data/maps/solar-cache`,
with a 1 GiB cap and oldest-file eviction. The service runs three blocking
calculation workers under a 3 CPU quota, with a 768 MiB memory limit. Up to 80
requests can be in flight; excess work receives HTTP 429 with `Retry-After`.
The current NUC has four physical CPU cores shared with other workloads, so
monitor CPU, memory, swap, and HTTP 429 responses before increasing the worker
or CPU limits.

and pushing the change to `main`:

```sh
mkdir -p /srv/data/maps/solar-cache
chown 1000:1000 /srv/data/maps/solar-cache
docker compose -f stacks/solar/compose.yaml up -d --build --no-deps solar
```

## Annual and seasonal sunshine tiles

The offline generator reuses the terrain-shadow model for a 5 km pilot around
Chamonix. It uses 2026 as the reference year and samples the midpoint of each
10-minute UTC interval. Only intervals when the sun is above the astronomical
horizon contribute to the denominator. The generator groups daylight samples
by half-degree azimuth, computes the terrain horizon once per sector and
cell, and counts the intervals with the sun above the terrain horizon for
each meteorological season (December–February, March–May, June–August,
September–November). The annual ratio weights each season by its number of
daylight intervals. Each period uses the same colour scale. Both
the solar positions and the ground spacing for terrain rays use the pilot
centre. Each raster cell is masked by its distance to the centre.

The batch checks a spatial sample against a 1-minute, 0.125-degree reference
and exits with an error if any period’s 95th-percentile deviation reaches 2
percentage points. It accepts a new output directory and a separate DEM cache
directory. Run it outside the live Solar container:

```sh
cargo build --manifest-path stacks/solar/Cargo.toml --release --locked
stacks/solar/target/release/b8n-solar annual-chamonix /tmp/chamonix-v3 /tmp/chamonix-dem
```

After validation, bundle the generated directory under
`stacks/maps/static/annual-sun/` and set the matching version in Maps'
`static/annual-sun.js`. Maps serves the tiles from its image.

### On-demand sunshine

The private `/sunshine/v1/14/{x}/{y}/{period}.png` route serves 64 × 64
native DEM samples per spatial tile. Each tile computes the year and all four
seasons together. The calculation uses the solar position at the centre of
the parent DEM tile, with the original pilot coordinates for its six parent
tiles so the bundled and live layers align.

A cache hit returns a PNG. A miss starts a single background job and returns
HTTP 202 with `Retry-After`. Subsequent requests retry until the job finishes.
The worker is separate from the dynamic-shadow request semaphores. Both use
the existing Solar container CPU and memory limits.

The five PNGs are published atomically in one versioned cache bundle. Compose
mounts `/srv/data/maps/sunshine-cache` on the NVMe. The cache is capped at
512 MiB, evicts the oldest bundles first and reserves at least 5 GiB of free
space before admitting work. Before deploying the new mount, run on the NUC:

```sh
mountpoint -q /srv/data && install -d -m 0755 /srv/data/maps/sunshine-cache
```

Bump the URL and cache version together if the model or shared palette changes.
