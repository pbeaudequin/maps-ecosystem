# Maps browser render monitoring

Every ten minutes the sidecar checks that the full-detail topo and a loaded IGN
slope tile render on a fixed Alpine view (45.23509, 6.02135, zoom 14).
Rendering has a 20-second allowance. A failed reference check gets one retry
in a fresh Chromium. A render over five seconds remains visible as a timing
warning. Only the reference result determines the Kuma render status.

An independent, time-limited coverage diagnostic opens the Maps application at a reproducible random point
from the public avalanche observations inside the French ATHM coverage, and a
random supported zoom (11–16). This selects a real French mountain location so
the optional terrain and massif overlays can be exercised in the same view.

The check waits for a full detail base tile, then exercises IGN slopes, ATHM,
avalanche observations, Météo-France vigilance, BRA massif boundaries, radar
precipitation, estimated snowfall and the rainfall histogram over three observed days. It checks that the applicable tile or
vector is drawn, that source requests succeed, and that each first visible tile
or vector render is under 5 seconds. The probe blocks Maps' neighborhood
prefetch request. It has one browser, no concurrent runs, and never sends map
cookies or user data.

Every run updates `latest.json` on the host. The report and any new screenshot are archived
under `reports/history/<UTC-start-time>.{json,png}` for seven days. Expired
archives are pruned on publication; unrelated files are left alone. History is
host-only, not exposed by the public report routes.

Kuma allows 720 seconds between results, while probes start every 600 seconds.
The extra two minutes cover variable scenario duration; the per-layer 5-second
performance target remains five seconds. A worker that cannot exit within its
deadline, or a cycle that exceeds 90 seconds, causes the container to exit so Docker can remove its Chromium
processes and restart the monitor. The report health endpoint returns 503
when the last completed report is at least two cycles old.
The public HTTPS check monitors the `maps.example.invalid` Authelia-protected entry
point. The Kuma status page links to `http://localhost:18083/render-report`; the same page shows the tested
coordinates and zoom, per-layer render times, errors and screenshot. Kuma also
receives the concise result as the Push monitor heartbeat. The public report
contains only the synthetic view and tile endpoint paths, with no credentials.

The Push URL is age-encrypted for the NUC. `monitoring/deploy-maps-render-monitor.sh`
decrypts it into a mode-0400 runtime secret, builds and starts only this sidecar,
then provisions the Kuma Push and HTTPS monitors and status page link. It first
creates the monitors without notifications; after verifying a live run, run the
same script with `--activate` to apply the configured Telegram notification.

## Limits

Maps is behind Authelia, so the browser runs against the Maps container on the
private Docker network. This checks the app, its tile proxy and all rendered
layers, but does not automate the Authelia login flow. The separate external
HTTP monitor checks the public HTTPS redirect and TLS certificate.

The 5-second measure ends when the first full-detail tile or vector is drawn
for a layer, not when every tile in the viewport has completed. A transparent
radar tile is valid when the source reports no precipitation; the probe checks
its successful image response and draw event rather than requiring visible
rain. The chosen avalanche point guarantees a visible observation marker.

The rainfall period is fixed to 72 hours before activation. The probe fails if
any forecast request is issued. It keeps the center selected to avoid a second
point-history request. Kuma ping reports the slowest individual render, while
the report separately displays total scenario duration.

At low zoom, the viewport can extend beyond the topo archive countries. Edge
404s are listed as coverage gaps; the selected French center and a valid tile
for each applicable layer remain required. Transparent precipitation tiles and
absence of a BERA outside a massif are normal.

The histogram accepts a successful history response with explicitly unavailable
bins only when the chart has finished loading and displays “aucune observation
disponible”. Empty/malformed data, network failures and HTTP errors still fail.
Run the regression checks with `node --test report-support.test.mjs` and
`node --test browser.test.mjs` (the latter requires Playwright Chromium).

## Render timings and P2 verification

Topo ends at `maps:topo:first-detail`, recorded two animation frames after an
actual full-detail canvas draw. Avalanche timing is `maps:avalanches:render`,
from the explicit load through fetch, parse, marker creation and two animation
frames. These browser Performance entries exclude Playwright scrolling and
actionability waits; a failed load cannot reuse the previous success. The
existing 5-second budget and HTTP/error checks remain active.

`render-latency.mjs` measures the first detail, all visible details and all
avalanche markers on six fixed views, zooms 11–16. Each sample gets a fresh
browser context; prefetch is blocked. `APP_SCRIPT` enables alternating
before/after frontend comparisons, `ROUNDS` sets repetitions, and `OUTPUT`
saves all samples. `CHROME_CHANNEL=chrome` can use a local installed Chrome
through a loopback SSH tunnel (`MAPS_ORIGIN`), avoiding the sidecar's one-CPU
quota as a confounder. Cache response headers are retained in the raw JSON.

`progressive-check.mjs` uses synthetic PNGs to check initial cache hits, cold
parent previews, the 700ms fallback when a parent stalls, panning/unload and
failed full tiles without leaking queue slots. `render-pixels.mjs` compares
all full-detail tile canvases at z15/z16 before/after. These scripts use the
same `MAPS_ORIGIN`, `APP_SCRIPT` and optional `CHROME_CHANNEL` settings. Run
with the Playwright dependency from this directory; none of these checks
purges the production tile cache.
