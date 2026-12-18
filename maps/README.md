# Maps

Private, responsive AlpineQuest-inspired browser viewer of the existing tile
service. Local development: http://localhost:18080.

## Experience

- Full-screen IGN/Sorbetto map of metropolitan France and Corsica, opening to a closer metropolitan-France view on wide screens and the full national extent on narrow screens, pan/zoom (3–17), metric scale,
  centre crosshair, north-up 2D orientation and desktop fullscreen.
- The **3D / 2D** button beside zoom opens a read-only tilted terrain view and
  returns to the existing editor. The position, zoom and active map layers are
  retained. On desktop, Command + left mouse opens 3D directly from the 2D
  map; keep dragging horizontally to rotate or vertically to tilt. Movement
  during initial loading is retained, including if the mouse is released first.
  In 3D, select **Choisir le pivot** beside the compass, then pick the relief
  or a summit label. The camera centers on the selection. Command-drag or a
  two-finger twist orbits the point, and zoom stays centered on it. Escape
  cancels picking or releases the active pivot. A simple drag releases the
  pivot automatically and pans the map. The target can also be clicked to
  release the pivot.
  Plain dragging and map controls retain their 2D behavior; active trace or
  annotation editing stays in 2D. The north control restores north-up in 3D. Starting a trace or
  annotation returns to 2D; finish an active edit before entering 3D. MapLibre
  mirrors visible Leaflet rasters, vectors, markers and annotation images;
  backend data, calculations, GPX and course PDFs remain unchanged. Existing
  share links retain the position and zoom, not the 3D camera angle.
  The 3D mesh uses Mapterhorn Terrarium tiles via the authenticated Maps relay;
  the browser does not contact Mapterhorn directly. The provider still receives
  the requested terrain tile coordinates and the NUC address. Browser responses
  are cached privately for one day; the relay does not store terrain on disk.
  Terrain resolution varies by location, and it may differ from the elevation
  sources used for profiles, slope overlays and solar calculations. If 3D cannot
  initialize, the 2D map stays available. Source credits are shown on the map.
  At steep angles, the 3D view adds a sky and fades distant terrain toward the
  horizon. Overlay colors can therefore appear paler in the distance; the
  underlying data is unchanged. Raster map labels can still distort in perspective.
  At 60° tilt or more, Maps asks Horizon for summits visible from the 3D
  camera within 40 km and labels those in the current view with elevation and
  straight-line distance. Select a label to move the 3D camera above that summit
  facing the previous viewpoint. The card also shows any available
  Wikipedia summary or Wikimedia photo. Maps relays both requests on the private
  network to the Horizon container.
  At steep angles, the topographic map and slope shading use more detailed
  tiles near the center and coarser tiles toward the horizon. Printed labels
  may change scale across those transitions. Other raster overlays keep a
  uniform tile scale to limit loading.
  Command dragging skips terrain picking until the gesture ends.
  The 3D canvas caps its pixel ratio at 1.5. While 3D is active, hidden Leaflet
  grid tiles are released and tile loading/prefetch is paused; layer state and
  view-dependent data remain synchronized. Returning to 2D reloads visible tiles,
  respecting each layer's zoom range. The pause uses the pinned Leaflet 1.9.4
  GridLayer update hook and must be rechecked when upgrading Leaflet.
  With opaque topo and slope opacity exactly 40%, 3D uses the existing server
  `/topo-slopes` composite as one raster source. Other opacities keep separate
  sources, and disabling slopes returns to plain topo.
  `render-monitor/terrain-performance-check.mjs` measures tile requests and canvas
  size and checks opacity changes, layer toggles, 2D resume and editing.
  `terrain-composite-check.mjs` compares real combined/separate rendering at 40%.
  In the 1000×700, DPR 2 Mercantour test, the canvas drops from 2,800,000 to
  1,575,000 pixels and visible raster tiles from 264 to 132 after navigation.
  The three-move Chromium scenario dropped from 430 to 179 requests and from
  64 to zero hidden Leaflet tile starts. These are workload measurements, not
  an FPS or total-memory guarantee; high-pitch views can still be expensive.
- Keyboard panning: arrow pans 240 px; Shift + arrow pans 480 px. Alt/Option +
  Shift pans by one third of the visible map width or height, and Command +
  Shift by one half.
- Tools start collapsed behind a compact menu icon on desktop and mobile. The
  same box shows altitude and any measurement from waypoint A. The icon
  opens panels and navigation; it, close or Escape hides them again. The map
  pointer is a 62 px fine crosshair with a precise centre dot. Scale and credits
  stay visible. The large brand banner is hidden.
- IGN slopes in France and swisstopo slope classes in Switzerland use Product
  rendering at 40% intensity through `/topo-slopes-full`. Their separate official
  legends are linked in À propos. Slope colours describe terrain, not today's
  avalanche danger.
  The Calques panel also offers a separately switchable Skitourenguru ATHM
  terrain overlay for the French and southwest Italian Alps. It starts off,
  with an opacity slider shown when enabled,
  stays below GPX lines, and uses the official MBTiles through the private
  Tiles service. Its colours describe terrain only, not today's avalanche danger.
  The Calques panel also offers the official Météo-France BRA massif
  boundaries. They load on demand, remain cached for 365 days, and are not ski-area boundaries.
  The Calques panel also offers the official Météo-France departmental weather
  vigilance map. The map uses each department’s official maximum level for the
  current day (J). A separate warning card follows the department under the map
  centre and lists each currently active phenomenon, its level and time window,
  with the official department bulletin link. Synchronized Météo-France bulletin
  text is shown only when its product timestamp matches the map. The feed
  loads only when its layer is activated. The persistent local snapshot stays
  fresh for one hour. From age 50 minutes, a consultation returns the local
  snapshot immediately and starts one background refresh, ten minutes ahead of
  expiry. At one hour the same fallback is explicitly marked stale with its age.
  A successful refresh starts a new one-hour lifetime; no consultation means no
  refresh. A first consultation
  without a snapshot waits for the source; a failed refresh preserves the old
  data, with a one-minute retry delay to avoid hammering an unavailable source.
  No startup fetch or periodic refresh runs. Contours use Etalab’s 2025 1 km
  generalized boundaries, downloaded on demand and reused locally for 365 days.
  `/srv/data/maps/vigilance` must exist, owned by uid 1000, before deploying.
  It holds `snapshot.json` and `departements-2025-1000m.json`; both survive
  container recreation. Cache coordination assumes the configured single
  Gunicorn worker with 32 threads.
  The Calques panel also offers Météo-France rainfall estimates over France at
  500 m native resolution. France keeps about seven days of cumulative history;
  PACA can retain longer history from collection startup. Every selected period
  keeps the available national data outside PACA and regional data inside it,
  with one color scale and no double overlay. The histogram retains the full
  requested dates, hatches missing history, labels partial totals and reports
  the real coverage in hours/days. Missing history is never counted as dry.
  Archives fill within a shared 2 GB budget.
  A rainfall histogram follows the map cursor and selected cumulative period.
  The six-hour forecast is shown only for periods up to 24 hours; longer
  periods show observations only, ending at the selected history window.
  Every period uses about twenty bars; hourly totals outside PACA are spread
  evenly when display bins are finer than their source and marked as smoothed.
  Enabling the layer defaults to the latest 1j cumulative period; animation
  controls have been removed. The map receives keyboard focus on load,
  so arrows and zoom keys work without an initial mouse click. The layer
  displays radar observations with white, dark-outlined snowflakes for archived
  AROME-PI snowfall estimates on the selected period. Flakes stay screen-sized
  at each zoom and follow the radar opacity control. They indicate estimated
  snowfall, not snow already on the ground or future snowfall. Snow map tiles
  select the same regional time window as the point histogram (PACA where
  available, national elsewhere). Small flakes above histogram bars mark even
  subpixel snowfall amounts while preserving the proportional solid fraction. Transparent areas
  mean no reported precipitation or missing coverage.
  The Cartes and Points panels have been removed; the map retains its existing
  default rendering. The menu opens Traces directly, alongside Calques, Position
  and À propos. Sharing the current view is available in Traces.
- Trace tools have a compact GPX import row and a one-line shortcut reminder.
  “Ouvrir” closes the tools and opens a saved trace on the map with its profile;
  reopening an imported GPX reuses its existing session layer. The separate
  preview action has been removed. Weather and profile panels share a scrollable
  column, including when dragged, to prevent overlap on desktop and mobile.
- GPX tracks/routes and waypoints are parsed locally (maximum 10 MiB). Track
  segments are kept separate; distances do not bridge segment gaps. Manual
  imports remain in the current page session. The private Strava ski archive
  lists 52 original GPX files from the server and loads each on demand.
  Displayed names include the D+ from Strava's `activities.csv`, rounded to
  metres, and a `DDMONYY` activity date; the map's terrain-sampled altitude
  profile may differ. "Afficher toutes les sorties" adds a simplified overview
  of all 52 tracks (at most 500 points per track) to keep the map responsive.
  Opening one activity loads its full, original GPX.
- The Traces panel has a 🧹 Nettoyer la carte action that confirms before removing
  the current draft, saved traces, waypoints and imported GPX items from the map.
  It clears their browser-local data and link parameters while keeping the map view.
- Named centre waypoints persist in browser localStorage. GPX names are rendered
  as text, never HTML. GPS is requested only after clicking Position.
- W and the Traces menu use the same editor with Chemins / Ligne droite modes.
  W starts a new draft when editing is stopped, preserving the previous draft,
  and waits for the next map click before placing its first point. During editing,
  W or a map click confirms the next point. Escape / Terminer ends editing. The menu
  can continue the current draft or start another one. The shortcut ignores
  text fields, held keys, composition and Command/Ctrl/Alt combinations.
  Conserved drafts can be resumed from their map context menu. Older waypoint
  paths and A/B measurement points remain supported.
- Double-click or right-click a waypoint to move/delete that point, resume its
  path, or delete its whole path. Double-click a drawn, saved, waypoint, or
  imported trace to fit its full extent in the map; right-click a trace for its
  actions menu.
  Move relocates it on the next map click; Escape cancels without changing it.
  Direct dragging remains available.
- Waypoint A is the measurement origin; B adds the elevation transect. There
  is no separately stored reference marker. An older saved reference is
  migrated once to a normal waypoint, which can then be moved or deleted.
  The readout follows the pointer on desktop and the centre crosshair on touch
  devices. It shows ground elevation, straight-line horizontal distance and
  signed height difference (inspected point minus A). IGN serves France and
  TINITALY/1.1 serves its installed Italian coverage; gaps appear as unavailable,
  not as zero metres.
  Pointer elevation requests wait 600 ms after movement stops. When the service
  fails, the loading indicator remains visible and the same point is retried
  after 30 seconds; moving the pointer starts a new debounced request.
- A manually drawn trace supports point placement, undo, moving or deleting
  vertices, browser-local persistence and GPX track export. Exported points
  have coordinates but no fabricated GPS timestamps or elevations. Imported
  GPX files displayed on the map still last only for the current page session;
  the server archive remains available after reloading or changing browser.
  Each ready altitude profile can generate and download an A4 PDF directly.
  It uses the edited trace geometry, labels editable points on the map and
  altitude graph, frames the full route on the IGN
  map with the slope overlay emphasized and ATHM omitted,
  and includes its altitude profile and duration estimate. The BRA section
  appears only when a bulletin exists for the route date. A QR code links
  to the saved GPX of that trace.
- An altitude graph overlays the map for a drawn trace with at least two points.
  It follows the trace in order, labels cumulative distance on the X axis, marks
  editable anchors with spaced guides (P1, P2, … for unnamed points; waypoint
  names alone when present), and links
  graph inspection to a map marker. Cumulative D+/D− are estimated from adjacent
  elevation samples; coverage gaps are skipped and totals marked partial. Trace marker tooltips use the same P labels.
  Closely spaced guides and labels are omitted to avoid overlap. Raw imported GPX samples never create guides. Waypoint paths, current/conserved drafts and imported GPX segments appear together
  on shared distance/altitude axes, with separate colors and D+/D− in the legend.
  Select a legend entry to inspect its guides and map cursor. Each row offers
  hide/show (map lines, their points and altitude curve in both 2D and 3D),
  GPX export and source deletion. Hiding preserves the data and remains effective
  after renaming or redrawing, for the current page session. Resuming a drawn
  trace restores it; hiding it ends active drawing. Each imported or ski-outing
  segment keeps independent visibility. The regression scenario is
  `render-monitor/trace-visibility-check.mjs` (Chromium and WebKit). Length and ascent/descent
  columns align across traces for comparison. All-hidden curves can
  be restored from the legend; axes fit the visible curves. Imported segments
  export their original coordinates and point metadata. Deleting a segment from
  the overlay preserves its siblings; deleting an import from the sidebar/map
  removes all its segments. GPX segment gaps are never joined. A switch
  opens the A→B profile when available. The graph uses
  IGN and TINITALY elevation samples and simplifies paths above 200 vertices for the request;
  the saved trace and GPX export retain every original vertex. On desktop the
  overlay starts at the lower right, clear of the map controls, and can be moved
  by dragging its heading on desktop or touch screens. Failed altitude
  requests offer a retry in the overlay without hiding other profiles.
  Legacy waypoint lists load as one path; path membership survives reload and sharing.
  The graph can also mark the ATHM blue (“typical”) and red (“very typical”)
  terrain classes as translucent distance bands. It samples the private ATHM
  tiles along the selected profile at up to 25 m intervals (capped at 2,000
  samples), reports class counts and distance, and shows the class at the graph
  cursor. This static terrain context is not a current avalanche forecast.
  Each profile row also shows an estimated duration when elevation is available:
  distance / 4 km/h + ascent / 350 m/h + descent / 1,400 m/h, excluding breaks.
  An asterisk marks estimates whose cumulative gain/loss is partial.
  The separate Pente option shows the route's longitudinal grade; it is not the
  surrounding IGN slope layer and is not combined with ATHM into a risk score.
  The blue/red labels follow the [ATHM legend and limitations](https://wiki.skitourenguru.com/de/articles/a0029.html).
  Deployed on 2026-10-26 as `b8n-maps:2026.10.26-athm-profile-2`; this release
  also gives the Pente and ATHM checkboxes a consistent custom style.
  Duration estimates with value-only labels were deployed as
  `b8n-maps:2026.10.26-profile-duration-2`; the Maps container is healthy and
  serves the updated profile assets.
- The labeled copy action in the Traces panel copies the live URL with the map
  view, waypoints, drawn trace and A/B selection. Missing or invalid view values
  open the usual France view. Recipients need the usual b8n access.
- Source notices and legends remain available through tiles.example.invalid.
- The tools menu links to the separate private [Horizon](http://localhost:18081/) Peak Finder, carrying the current map centre and zoom. Horizon links back to Maps with the selected observation point.
- À propos provides a download link for the private AlpineQuest AQX, served
  read-only from the config volume and protected by Maps Basic Auth. The AQX
  embeds the tile bearer token and is never stored in Git. Its base map uses
  `/topo-slopes`, which the tile service now returns with the Product blend
  baked at 40%. Maps uses `/topo-slopes-full` overlaid at 40%; ATHM remains a
  separate layer at 70%.

No offline area downloads, background GPS recording,
2D map rotation or cross-device sync for drafts and waypoints. French IGN tiles across metropolitan France and Corsica load on demand; the national archive is not pre-seeded. Sorbetto remains limited to its installed Western Alps coverage. Blank/failed tiles may indicate missing
coverage or unavailable upstream data. The browser still needs network access.

## Roadmap

- Potential winter layers:
  - [x] **Avalanche bulletins (BRA)**: the profile of the selected trace shows
    Météo-France bulletins for the French massifs crossed by that trace. The
    trip date defaults to the Strava/GPX date or the local day and can be edited.
    The source XML's `DATEVALIDITE` must match the trip day; the usual archive
    issue date is the previous day, but same-day amendments are checked too.
    Archive filenames are URL-decoded before matching, and the XML massif ID
    is verified (the official boundary and archive names can differ). Both
    current XML and older XML wrapped in a `Bulletins` element are supported,
    so border-crossing traces can still use their French massif bulletin.
    A compact button beside the altitude profile shows the massif, date and
    maximum risk. Its dialog separates altitude bands, flagged aspects,
    skier-triggered and spontaneous avalanches, with issue/validity times and
    a prominent link to the cached full PDF. It also charts the previous seven
    days of massif risk, wind, fresh snow and the rain/snow limit. The charts
    include the forecast fields published in the selected bulletin; avalanche
    risk can extend to J+2. Dashed blue marks forecasts. The day's dangerous
    The wind graph uses curves for its two altitude bands and a directional
    arrow with each day's prevailing direction. The rain/snow limit is shown as
    a curve with vertical ranges for uncertain altitudes. An empty archive
    or a trace outside the covered French massifs is explicit. This is a
    massif-level estimate, not a slope-level forecast.
  - [x] **Current Italian avalanche bulletins**: when avalanche context is
    enabled, pause the pointer over an Italian zone or centre the map on
    mobile. The card uses the French-language AINEVA bulletin for the matching
    EAWS microregion, including ARPA Piemonte. The dialog shows the source,
    local validity, danger by altitude, avalanche problems, snowpack and
    the official PDF. This lookup uses the Italian validity window and shows
    an explicit empty state if no current bulletin covers the area. The French
    trace/profile archive remains specific to Météo-France. Italian CAAML does
    not supply the inputs used by the French Funscore.
    Zone geometry is from [EAWS microregions](https://regions.avalanches.org/)
    (eight AINEVA feed areas, active on 2026-12-11, precision rounded to six
    decimals). Bulletin source and attribution are documented in
    [AINEVA Open Data](https://bollettini-en.aineva.it/more/open-data). No API
    key is required. Maps reuses the dated snapshot under `/data/bra/aineva/`.
    A map overlay in the upper right identifies the massif under the map
    centre and teases its latest archived bulletin. “Plus de détails” opens
    the full bulletin with its risk history, weather graphs, compass rose and
    cached PDF. Centre lookups are debounced, cached by massif for 30 minutes
    and use the same official boundaries and NVMe archive as trace lookups.
    The map teaser and profile bulletin appear only while ATHM is enabled;
    disabling it closes any open bulletin and cancels pending lookups.
  - [ ] **Documented avalanche paths**: add the Piemonte SIVA/CLPV inventory
    as a static reference overlay, clearly distinguished from current danger.
  - [ ] **Slope aspect**: derive aspect from the available elevation data and
    display it as optional terrain context.
  - [x] **Dynamic clear-sky solar shadows**: Maps requests only the visible
    z12–16 shadow tiles for the selected Paris-local date and time. Tiles samples
    Mapzen Terrarium z12 terrain along the sun bearing up to 8.2 km, caches
    source and rendered tiles in the existing tile cache, and shades each tile
    on demand. The layer is hidden below zoom 12 and remains an estimate without
    buildings, trees or clouds.
  - [ ] **Snow and weather stations**: show station locations and the latest
    available snow depth, new snow, wind and observation time where the source
    provides them.
  - [ ] **Ski touring routes and critical points**: consider Skitourenguru
    routes/critical-point rings after confirming permission to republish the
    data.
- ✅ Waypoints have stable IDs, can be renamed or dragged, and are serialized
  with map centre, zoom, and A/B selection into the live URL. A shared link
  opens its own waypoint set without replacing the browser's local waypoints.
  An anonymous local owner ID appears when the link carries waypoints or a
  trace; it keeps a page reload in local mode.
- ✅ Current and conserved drafts are serialized in `trk` / `trks`, up to 200
  geometry points combined and an 8 KB URL. Larger sets remain local and must
  be exported as GPX; the copy action refuses incomplete links. Shared links
  do not overwrite local drafts. The current draft uses `b8n-trace`; up to 50
  conserved drafts use `b8n-trace-library`. Starting another draft stops if the
  previous one cannot be saved, instead of discarding it.
- ✅ Selecting A and B shows a straight-line elevation profile. The graph cursor
  identifies the corresponding point on the map. The tiles service fetches the
  profile from local TINITALY rasters when fully covered in Italy, or combines
  an IGN `elevationLine` response with TINITALY samples across the border.
  Profiles persist in SQLite; sampling is capped at 201 points.
- ✅ Traces use a saturated violet/cyan/orange/pink/green/blue palette, matching
  their profile curves. Map traces have a 6 px opaque line over a 10 px opaque white casing.
  The slope map colours still come from their cartographic sources.
- ✅ Assisted walking routing uses BRouter with a preview before each
  confirmed segment, while direct segments and GPX export remain available.
- ✅ Place search uses Photon autocomplete and centres the selected result.
- ✅ Italian ground elevations use TINITALY/1.1 in Tiles and appear in the
  altitude graph, including profiles that cross the French border.
- ✅ Desktop box zoom: hold Shift and drag on the map to draw a rectangle.
  On release, Leaflet zooms to the selected area; Escape cancels the selection.
  A browser check confirmed that neither action changes the trace or waypoint A.

## Architecture and security

[Architecture drawing and resolution/dependency reference](ARCHITECTURE.md)
(PNG, editable SVG and Mermaid).

Traefik protects the Maps interface and APIs with Authelia. The only anonymous
route is `GET /api/traces/<22-character-id>/gpx`, used by the QR codes in course
PDFs. Trace IDs are random bearer links: anyone holding a link can download that
trace's current GPX revision. Listing, editing, deletion, and all other routes
remain protected. The container publishes no host port. A bounded proxy accepts
only topo/slopes/ATHM/radar XYZ paths and radar status; it calls `http://b8n-tiles:8000` on the existing
b8n-proxy network using the read-only access-token file. The tile token is never
embedded in browser assets, URLs or Git. Product rendering is handled by the
existing tile service endpoint.
The `/elevation`, `/elevation-profile` and `/elevation-path-profile` proxies
validate bounded coordinates and sample counts, then call the bearer-protected tile service. The tile service
owns the persistent elevation cache and its upstream request pacing. Maps serves
the read-only Strava ski archive but stores no browser draft or waypoint data.

Leaflet 1.9.4 JS/CSS and its licence are vendored, avoiding browser CDN calls.
Geolocation relies on browser HTTPS permission. Manual GPX imports and waypoints stay local.
Tile responses use private 24-hour browser caching and editioned URLs; other
responses remain private/no-store. Rendered PNGs are served from a read-only
cache mount without entering the tiles service. Archived z11 IGN JPEGs are
mounted read-only for immediate preview on a cold high-zoom visit; the viewer
adds a sharper z15 parent when a z16 PNG is not yet rendered, then replaces
each preview with its full rendered PNG when available. The service runs as UID 1000 with
a read-only root filesystem, dropped capabilities, 500 MiB memory and 1 CPU.
The threaded Gunicorn worker allows up to 32 tile proxy requests to wait on
the tile service concurrently. Additional requests queue at the maps service.
The tile service still controls concurrency for uncached upstream fetches.
After a view settles at z13–16, Maps asks Tiles to archive and render a bounded
ring around the viewport. The latest view replaces pending older work, while
completed originals and PNGs remain on the NVMe. See Tiles' private
`/prefetch/status` for queue progress; no view history is stored.
See [PERFORMANCE.md](PERFORMANCE.md) for the preview and full-detail p95 checks.

## Data and provider configuration

The optional Strava archive is read from the configured `STRAVA_SKI_DIR`. Keep personal data outside Git.

The current BRA comes from Météo-France's authenticated real-time `DPBRA/v1`
API (`/massif/BRA?id-massif=<code>&format=xml`, also `format=pdf`). The public
archive can lag by two days and is used for historical dates and as an explicitly
dated fallback if the real-time source is unavailable. The map teaser and an
undated trace use the same per-massif `bra/latest-live/<code>` snapshot. A GPX
activity date or an explicit calendar selection keeps the dated lookup. Current
XML/PDF products are retained under `bra/live/<code>/<publication timestamp>`;
this also makes previously downloaded products available to dated lookups.

The last successful bulletin remains current across midnight and the expected
next publication time while its official validity still holds. A 24-hour issuance
age triggers a refresh, not expiry. Active consultations refresh real-time data
at most every five minutes; an open ATHM viewer also rechecks the teaser and its
undated trace every five minutes. A missing/older replacement cannot regress a
successful snapshot. No startup fetch or server cron is added. The compact
teaser shows the massif, indices and details button; issue/validity timestamps
and the risk commentary remain in the detail dialog. The trace card dates the
latest bulletin by its issue day.

The server reads `BRA_API_KEY_FILE` (default `/run/secrets/meteo-france-bra-token`),
mounted read-only from `/srv/maps/config/tiles/secrets/meteo-france-bra-token`.
Subscribe the Météo-France application to **DonneesPubliquesBRA** and mount an authorized credential.

Reference: <https://portail-api.meteofrance.fr/web/fr/DonneesPubliquesBRA/documentation>.
Checks: `tests/test_bra_live.py` covers the live source, local historical reuse,
wrong massif, yesterday's bulletin past 16:00, publication replacement and
non-regression; `checks/bra_current.py` covers the compact teaser, current trace,
full detail and explicit historical date.

The public Météo-France BRA archive XML, PDF and massif GeoJSON are cached at
`/srv/data/maps/bra` on the local NVMe and mounted at `/data/bra` in Maps.
Create the host directory as UID 1000 before deploying a fresh installation:
`mkdir -p /srv/data/maps/bra`. Historical source files stay cached; recent
directory indexes are refreshed every 30 minutes and massif boundaries every
7 days. No Météo-France API credential is required for the public archive.

The pre-existing token is mounted from
`/srv/maps/config/tiles/secrets/access-token`. Supply a local service credential.
A token rotation requires restarting this container. Runtime health is checked
at `/healthz` internally. Public anonymous requests must return HTTP 401.

For rollback of this new service, run `docker compose down` in this directory.
This removes only the viewer and its route; tiles and source archives remain.
no commit/push is performed automatically.

## Validation — 2026-10-19

- JavaScript and Python syntax checks and Compose validation passed.
- HTTPS with certificate verification returns 401 for anonymous root and tile paths.
- Container healthy; proxy PNG bytes exactly match the authenticated upstream.
- Invalid layers, zoom 17 and out-of-range XYZ coordinates return 404.
- Desktop inspected in Arc via an SSH loopback tunnel: real IGN/Sorbetto rendered,
  layer switch and Traces navigation responded, loading state completed.
- Standard and Multiply modes visually compared on the same live IGN tile. `/slopes-full` and `/slopes` return PNGs with maximum alpha 255 and 87 respectively. The fused `/topo-slopes` product endpoint is served by tiles.example.invalid; its render edition invalidates the previous derived cache.
- Mobile rendering, actual GPS permission/location, GPX file-picker flow and
  waypoint persistence across reload remain to be exercised in a real browser;
  browser automation lost access to the Arc window during inspection.

## Local UI validation — 2026-10-20

- JavaScript syntax and diff whitespace checks passed.
- Arc desktop preview: tools initially hidden, Menu opens layers, Traces opens,
  Escape collapses tools, slope switch enabled, Product selected, intensity 40%.
- Initial preview ran locally while SSH was unavailable and served static assets only;
  live tile rendering and mobile browser verification remain unverified.


## Metropolitan France coverage — 2026-10-20

The viewer is configured to open to metropolitan France and Corsica. Its France button returns to that extent. The tile service uses French IGN sources on demand across the national boundary; this adds geographic coverage without prefetching a national offline archive. Deployment to the NUC remains pending because SSH timed out during this change.

## Multiple-trace checks

Run `python stacks/maps/checks/multiple_traces.py` in a Python environment with
Playwright and its Chromium browser installed. The checks use local assets and
deterministic altitude fixtures; they do not contact production. They cover W
paths, persistence/sharing, legacy data, targeted deletion, GPX gaps, partial
service failure/retry, shared axes and mobile overlay bounds.

## Live walking-route preview — 2026-10-21

In Traces → Dessiner une trace, **Chemins** follows OSM foot paths using the private
BRouter service in `../brouter`. After the first point, moving the pointer (desktop)
or panning the centre crosshair (touch) calculates a dashed preview after 300 ms of
inactivity. Click, press W or tap the touch crosshair to confirm. A click while loading waits for
that exact target. Only one preview request runs at a time; stale results and cancelled
confirmations cannot alter the draft. Ligne droite applies to the next leg only.
No route, missing coverage, excessive snapping or server errors require an explicit
retry, a moved point, or a switch to Ligne droite; no automatic straight-line fallback.

The version-2 browser draft separates editable anchors from per-leg geometry. Legacy
brouillons and shared links load as direct legs. Moving an anchor recalculates its
adjacent legs atomically; failure retains the previous draft. The `+` next to a point
in the list inserts an anchor halfway along its outgoing leg for subsequent dragging.
Deleting an intermediate point joins its neighbours using the outgoing leg's mode.
Undo restores the previous geometry (up to 20 actions this session); during a pending
edit it cancels the edit. Escape/Terminer discards pending work and keeps confirmed legs.

Distance, line rendering and GPX use the full geometry. GPX still invents no elevations
or timestamps. The altitude service samples a simplified path of at most 200 vertices;
the profile remains an approximation and never changes the stored/exported route.
P1/P2 labels refer only to editable anchors, positioned by distance along the route.
Links preserve anchor/mode/geometry when the full route fits 200 vertices and 8 KB;
otherwise the copy action explicitly asks for GPX. No recalculation occurs on opening
a saved draft or link. Older deployed editors cannot interpret routed draft metadata;
export a routed draft to GPX before intentionally rolling back the viewer.

`POST /route` accepts two `[latitude, longitude]` points, with a 100 km straight-line
maximum per leg. Maps fixes the hiking profile, bounds results to 20,000 vertices /
2 MB / 200 km and rejects snapping over 500 m. A join to a confirmed routed leg must
match within 2 m. The editor caps complete geometry at 50,000 vertices. Confirmed
Unsaved drafts remain browser-local; saved traces are described below. Route
endpoints are sent only to the NUC. The hiking profile and OSM access/difficulty
tags do not describe real-time trail conditions.

### Server-saved traces — 2026-10-27

The trace manager can save the active Maps draft to `/srv/data/maps/traces`
on the NUC NVMe. A stable trace ID is reused when the draft is edited, and each
save advances its revision; stale concurrent edits receive HTTP 409. The server
keeps the complete editable model, GPX, and a simplified preview. The map loads
only the preview for a QR link; **Modifier** fetches the editable model and GPX
downloads only when explicitly requested. PDF QR links use the stable ID and
always open the latest revision.

Storage retains traces for 180 days, up to five revisions per trace, 10 MiB per
GPX and 1 GiB total. Writes stop below 10 GiB free disk space. This is personal
storage protected by the existing Traefik Basic Auth; the recipient of a PDF QR
needs the same access to download the trace.

Released on 2026-10-28 as `b8n-maps:2026.10.28-course-sheet-1`. The BRA 3/5
score multiplier is 0.85 (15% reduction).

Checks:

```sh
node --test stacks/maps/tests/*.test.cjs
.venv/bin/python -m pytest stacks/maps/tests -q
git diff --check
```

The JavaScript tests cover migration, exact routed geometry, mixed-leg continuity,
late responses, cancellation, touch-centre preview and GPX geometry. Python tests use
a real local HTTP fixture for the BRouter adapter and verify input/snapping bounds.

Deployed as `b8n-maps:2026.10.21-routing-3`, preserving the already deployed
multi-trace and color changes from `2026.10.21-21`. Maps and BRouter were healthy;
the served HTML and editor assets matched the local SHA-256 values. A live request
returned 126 vertices / 2,561 m, and anonymous HTTPS root and routing requests were
rejected with 401. Ten JavaScript checks and eleven Python checks passed. The
BRouter dataset was exercised in Chamonix, Planpraz (453 vertices / 6,428 m), Paris,
Calvi and Susa. Arc rendered the actual IGN background. Safari showed the dashed
preview with one confirmed point, then a solid route and altitude profile after
confirmation, but its local preview background remained blank despite valid tile
responses. Touch-centre behavior was verified in the editor harness; a physical
mobile browser has not been visually checked.

At the 2026-10-21 delivery, source was temporarily isolated in the
historical only: all current NUC IaC work uses the sole
The previous viewer image `b8n-maps:2026.10.21-21` and source directory

### GPX profile readability — 2026-10-21

`2026.10.21-routing-4` removes invented waypoint guides from imported GPX
profiles. Only editable anchors and named waypoint paths produce guides, spaced
at least 48 SVG units apart. Full imported geometry and the shared real-distance
axis are preserved. Ten browser checks pass, including three 1,000-point GPX
segments of 22.5/39/41.3 km, selection changes, dense editable waypoints and A→B
guides. Desktop/mobile screenshots use deterministic elevation fixtures;
they do not exercise live IGN tiles. The 21 routing/editor/API checks also pass.

Run the browser checks in an environment with Playwright, Chromium and Pillow installed:
`python stacks/maps/checks/multiple_traces.py`.

### Unified trace creation and overlay actions — 2026-10-21

Release `2026.10.21-routing-5` combines the W/menu editor, preserved routed
drafts, per-row overlay actions and stronger map colors. Fifteen browser checks
and 21 routing/editor/API checks pass. Browser checks include W preview before
confirmation, mixed direct/routed creation, multiple drafts after reload/share,
resuming without overwriting, all-hidden restoration, isolated deletion and
full GPX point/altitude export. Visual desktop/mobile checks use a captured IGN
tile repeated as a contrast fixture, with deterministic altitude/routing data.

### Trace contrast and tile stacking — 2026-10-21

`2026.10.21-routing-6` fixes slope tiles covering trace vectors. Custom slope
panes now use z-index 250/251, above base tiles (200) and below Leaflet vectors
(400), instead of 401/402. The previous palette change could not prevent slope
tiles from washing out or completely hiding the lines. All trace sources use
6 px opaque colors and 10 px opaque white casing; previews use 5/9 px dashes.
A pixel regression check renders all four trace sources against fully opaque
tile fixtures in both slope modes and verifies the exact displayed RGB colors.
It failed before the fix with the tile color replacing the trace. Sixteen
browser checks and ten editor/routing JavaScript checks pass. Desktop/mobile
contrast was also inspected on the captured IGN tile fixture.

### Simplified menus — 2026-10-21

`2026.10.21-routing-7` removes the Cartes/Points panels and their navigation
entries, plus the Point au centre button from the trace toolbar. The menu opens
Traces directly. Click/W placement still works; touch users confirm by tapping
the centre crosshair. Existing waypoint data remains on the map. Removed panel
controls no longer register event handlers. Sixteen browser and ten JavaScript
checks pass, including placement and opaque trace rendering, with desktop/mobile
menu and toolbar screenshots checked separately.

The routing-7 health and public-auth checks were confirmed on the next connection:
container healthy and anonymous HTTPS 401. The temporary menu-check container was removed.

### Place autocomplete — deployed, 2026-10-21

The search icon opens a place combobox. After three characters and a 350 ms pause,
it suggests up to six places near the map centre. For matching names and descriptions
within 250 m, only the first Photon result is kept. Arrow keys/Enter, click or touch
select a result and centre the map at zoom 14, preserving the existing traces.
Escape/closing/changing the query invalidate pending results. Unavailable and empty
results are explicit, with retry after failure. Names are rendered as text.

`GET /search` validates query and optional map-centre coordinates, then calls the
fixed Photon `/api` endpoint (`lang=fr`, `limit=12`). It forwards the query and centre
rounded to three decimals. Maps tries Overpass.ch first with a two-second timeout.
If the request fails or returns an invalid response, Maps tries the public Photon
instance with a six-second timeout. A valid empty result is cached as a success.
Each provider response is bounded to 200 KB. Two concurrent searches share a
256-entry in-memory cache keyed in 10-minute time windows.
Before deploying, provision the Overpass.ch key at
`/srv/maps/config/maps/secrets/overpass-ch-api-key` with mode `0600` and
ownership matching the Maps container user (UID 1000). Compose mounts it read-only.
The key must allow the referer `http://localhost:18080/` sent to Overpass.ch.
`SEARCH_UPSTREAM` can override the fallback URL, which defaults to
`https://photon.komoot.io`.
See [official API](https://github.com/komoot/photon/blob/master/docs/api-v1.md) and
[public-service policy](https://github.com/komoot/photon/blob/master/README.md).

Twenty Python API checks, ten JavaScript editor checks and twenty browser checks
pass. Search checks cover coordinate order/bias, caching, invalid queries, provider
failure/retry, stale responses, Escape, trace preservation and mobile touch selection.
Mobile rendering is visually checked with deterministic responses and no real tiles;
live Photon queries were subsequently verified from both candidate and production.

Initially deployed as `b8n-maps:2026.10.21-routing-8`. Asset SHA-256 hashes match the local
files; the container is healthy; anonymous HTTPS `/` and `/search` return 401.
Real searches found Chamonix-Mont-Blanc and Refuge du Goûter in 0.13–0.17 seconds
from the production container. BRouter still returned a valid seven-vertex route.
A browser check through a private SSH tunnel to the identical candidate image
rendered real Photon suggestions and selected Refuge du Goûter, centring the map
with no JavaScript errors. This check used a fixed tile image: live tile downloads
occupied the HTTP/1.1 tunnel connections on the first attempt. Previous sources are retained on the NUC as
`stacks/maps-before-search-20261021`, alongside the routing-7 image.

### Search refinements — deployed, 2026-10-21

Photon can return both Versailles commune and arrondissement with the same name.
Suggestions now label these distinct administrative areas while preserving each
result's own coordinates. Press `/` outside text fields to open search and focus
its input; typing `/` within a field remains ordinary text. The shortcut is
ignored during IME composition, key repeats and modified key combinations.

Deployed as `b8n-maps:2026.10.21-routing-9`. The live container is healthy and
returned the two Versailles areas with distinct labels and coordinates.

## Tile performance — 2026-10-24

See [PERFORMANCE.md](PERFORMANCE.md) for the diagnosis, deployed cache/render
changes, p95 evidence, repeatable benchmark and rollback. The target is p95 below
200 ms per tile at 16 concurrent requests when sources are already local.

## Spanish coverage — 2026-10-27

Spanish IGN MTN topography now appears automatically through the Tiles
compositor, including mainland Spain, the Balearic Islands and Canaries.
The existing `/elevation`, `/elevation-profile` and `/elevation-path-profile`
proxies relay IGN España MDT05 results; cross-border profiles retain each
national provider. Map attribution includes the linked `CC BY 4.0 ign.es`.
Spain currently has topography and elevation, with no Spanish slope overlay.
Images: `b8n-maps:2026.10.27-spain-1`, `b8n-tiles:2026.10.27-spain-2`.

## Imported GPX profiles and PDF preparation — 2026-10-30

For imported GPX segments with complete elevation data, the graph uses 201
distance-spaced samples from the GPX itself. Segments without complete elevation
data still use the elevation service. The original GPX points and metadata stay
available for export. The course PDF preparation window lets users edit its title
and free-form notes before they explicitly download the PDF.
Imported GPX segments can also open this PDF preparation window. Their course
sheet omits the public GPX QR card because imports are not saved as public traces.

## Save imported GPX — 2026-10-30

The profile of an imported GPX has an **Enregistrer** action. It uploads the
original GPX to the server library without removing waypoints, segment breaks,
elevations, timestamps, or other GPX metadata. Saved imports appear under
**Traces enregistrées** after reload; **Ouvrir** reloads the full GPX into the
map and profile. Their download uses the private `/api/imports/<id>/gpx` route;
the public QR download route for edited Maps traces does not serve imports.
Imported GPX files remain until manually deleted; the existing 1 GiB total
storage limit still applies.

### Local test environment

From `stacks/maps`, run `uv sync --locked`, then
`uv run --locked playwright install chromium` once. Run API tests with
`uv run --locked python -m pytest tests` and browser checks with
`uv run --locked python checks/multiple_traces.py` and
`uv run --locked python checks/radar_layers.py`. The Python version,
dependencies and lockfile are versioned here; Docker continues to use the
equivalent pinned runtime `requirements.txt`.

### Combined precipitation histogram

The existing radar cursor histogram now appends AROME-PI hourly forecasts through
`/precipitation/point`, proxied by Maps to private Tiles. Existing intensity colors
are retained for total precipitation. White dots mark the solid fraction in each
stacked bar; the tooltip identifies an unknown past phase. A vertical
“Maintenant” line and shaded future area distinguish observed radar totals from
forecasts; the cumulative curve becomes dashed in the forecast section. Observed
and forecast totals remain separate. Hovering a bar gives amounts and provenance.

Past rain/snow proportions are **model estimates applied to radar totals**, not
observed snowfall heights. The model catalogue retains approximately five days;
phase lookups here are limited to the past 25 hours. Older radar history remains
available with unknown phase. Snow height assumes 100 kg/m³ (1 mm water ≈ 1 cm
fresh snow). An ongoing forecast hour is prorated and identified in its tooltip.
Forecasts load before historical phase estimates. Model requests are serialized per browser; busy/failed requests retry automatically while the selected point remains active. Missing forecasts display a dash, never a false zero. The time axis reserves the next six hours before model data arrives. A loading message appears inside that region, then hides on success. Rain/snow legend and snow totals are omitted from the compact chart; details remain in bar tooltips. The time axis uses full Paris civil hours (adaptive 1/2/3/6/12-hour steps),
with weekday/date labels on a separate shaded row and midnight guides. Long
periods use sparse midnight/date ticks to avoid crowding. Partial endpoint hours
remain in the plot without forced endpoint labels. Paris daylight saving
transitions retain their actual elapsed duration.

Precipitation model requests wait until the inspected cursor/centre has been idle
for 600 ms, matching elevation inspection. Movement restarts that delay, including
within one rounded cache cell. Queued requests and retries use the same idle gate;
disabling the layer clears pending idle/retry timers.

Slope overlays use at most four concurrent browser fetches. Unloaded tiles
abort active fetches and leave the pending queue. Transient HTTP failures retry
once after at least three seconds, respecting Retry-After; this reserves
capacity for the base map and prevents immediate retry bursts.


### Radar history recovery — deployed 2026-11-12

The selected cumulative period is used as the actual subtraction baseline on
both the map and cursor chart. France remains the source outside PACA for every
period, while PACA uses its regional archive only inside its boundary; their
pixels never stack and share the requested period's colour scale. Partial
archive coverage stays visible as such: unavailable hours are not dry, the
chart retains the complete requested dates, and its reported coverage matches
the archive. Cumulative prefixes above 655.34 mm remain valid uint32 values.

Snow requests are paced to two active browser fetches. Panning, zooming or
hiding the layer retires queued and active tile requests. The Tiles renderer
sums each native stripe/window once, caches and shares that read-only grid, then
projects it into neighboring map tiles. Maps independently caps slow snow
proxies at four, preserving its workers for the map and health route.

Validation against local copies of the actual snow archive: 140 tile requests
across zooms 7, 8, 10 and 14 all returned 200 (p50 22 ms, p95 749 ms, maximum
1,812 ms); 218 concurrent `/` and `/healthz` probes stayed below 18 ms. A burst
of 35 competing requests returned 8×200 and 27×503 while `/healthz` stayed
below 1,000 ms. This verifies overload protection; it does not promise that all
snow tiles render immediately during such a burst.

Checks: Tiles history/snow/range suites (21 passed, 13 subtests); Maps API
(35 passed); browser layer suite (18 passed, 58.8 s); precipitation chart
JavaScript (3 passed). The browser test confirms the full 14-day date axis,
partial coverage, region-specific point selection, layer period/zoom behavior
and cancellation on hide.

Released as `b8n-maps:2026.11.12-radar-history-2` and
`b8n-tiles:2026.11.12-radar-history-2`.

### Recent ski outings

**Sorties ski de rando récentes** in Layers shows the most recent outings in
the visible area. The default window is seven calendar days in Europe/Paris.
The 24-hour option uses the current calendar day when sources only supply
dates. The one-month option includes the last 30 calendar days.
The source filter is independent of the period selector. Narrowing a grade
or skiability range hides missing values. Blachère grades are included when
their entire interval supplied by MetaSkiRando fits inside the selected
range. The skiability filter uses Skitour's published category and
Camptocamp's reported snow quality. With that filter active, Maps checks
up to 16 reports closest to the centre of the current view at zoom 11+. Zoom to level 9 for
rating markers and 11 for the first ten available tracks in the viewport.
The popup links to the original outing and provides attributed geometry.
Where an outing has one explicitly linked topo, its available line can be
opened as a dashed preview. A link copied from the altitude profile opens the
same outing while it is in the recent catalogue. Ratings for skiability and
snow quality are shown with their source when reported.

Maps reads the native Camptocamp outings API and batches Skitour, Gulliver,
Gipfelbuch, Bivouak, Skitourenportal and On-Ice in one paginated
[MetaSkiRando](https://github.com/c2corg/v6_api/blob/master/docs/partner-outings.md)
feed. Native Camptocamp, Skitour and Gulliver provide tracks where available.
Maps stores two hourly metadata snapshots and loads geometries on demand. Prepare the writable bind before deploying:

```bash
install -d -m 0755 /srv/data/maps/ski-outings
```

The bind should be writable by UID 1000. Verify the catalogue at
`/api/ski-outings` and the map control with both source filters. Run
`uv run python checks/ski_outings_layer.py` for the Chromium regression check.

**Fréquentation des traces ski** draws every archived GPX in the selected
Aravis or Mercantour area. Each area has an independent Camptocamp snapshot,
stored as atomic JSON in `/srv/data/maps/ski-outings/archive/` and refreshed
on demand at most once a day. The 12-month view filters the same two-year
snapshot. Map movement and filters do not call Camptocamp. Routes use separate
GPX segments and are coloured by ski-grade family. Clicking a line opens its
outing details, where
**Afficher le profil** opens the elevation graph over the map with a link to the
original C2C outing.
The API limits each yearly window to 100 tracks and reports truncation, which
the layer displays. The zone, period, grade range and selected outing are
shareable in the Maps URL.

### Observed avalanches — Data-Avalanche

The optional **Avalanches observées** layer loads `/api/avalanches` only when
explicitly enabled or when **Recharger** is clicked. The dataset covers five
calendar years starting at midnight in Europe/Paris five years before the
refresh day (29 February clamps to 28 February). Future events are excluded.
Only records explicitly marked `isPrivate: false` are retained; confidential
or unknown-visibility records, photos and source session cookies are never
written to cache or returned to the browser. Popups display plain text and
link to the original report. Local filters offer 7, 30, 365 days or all five years.

The source follows the normal anonymous browser flow of
<https://www.data-avalanche.org/explore>: fetch that page with an ephemeral
cookie session, then request its `/explore/avalanches?t=…` index using the
parameter supplied by the page. This is the public explorer's internal
interface, not a documented stable API; a schema/HTTP failure preserves the
previous successful cache. The full source index is processed in memory;
only public, geolocated events inside the five-year window are persisted.
The source is capped at 16 MiB and fetched with bounded timeouts.
A malformed in-window public record rejects the refresh rather than silently
replacing the old snapshot with partial history. Source observations remain
non-exhaustive; no point on the map does not imply no avalanche danger.

The cache is `/srv/data/maps/avalanches/history.json` on the NUC's local
NVMe, mounted writable at `/data/avalanches`. This new historical snapshot
leaves the older `observations.json` recent-feed cache untouched. Create the
host directory with UID/GID 1000 before deployment. No startup job, cron or
refresh timer is installed. The first explicit request after expiry starts
one refresh session (page + index); other requests use disk cache for 24 hours,
including after restart. A non-blocking file lock prevents concurrent refreshes.
The last attempt is persisted before contacting the source, so failures also
respect the 24-hour limit. Failed refreshes retain the successful snapshot,
its original `fetched_at`, and return `stale: true`. Without a valid historical
cache a failed first download returns 503. Retrying a failed source refresh is possible
after 24 hours, on demand only. When a successful snapshot exists, the request
returns it immediately and one background thread refreshes it under the existing
cross-process file lock. Even failed attempts remain limited to one per 24 hours;
no refresh-ahead bypasses that limit. First-time loading without a snapshot is
synchronous. An empty, valid index is shown as empty.

Run `uv run --locked python -m pytest tests/test_avalanches.py -q` for source,
time-window, privacy and persistent-cache checks, and
`uv run --locked python checks/avalanche_layer.py` for desktop/mobile scenarios.
Both run from `stacks/maps`.

### Command palette and keyboard help — 2026-11-15

Use Command+K on Mac or Ctrl+K elsewhere to open the centred command palette.
The tools panel also has **Commandes** and **Raccourcis clavier** buttons. Search
matches titles, descriptions and keywords without accents. Arrow keys select a
command and Enter executes it; unavailable actions explain why. The registry also
supplies the `?` shortcut reference, including Command+Shift+arrows to pan by
half the visible map width or height (outside editable fields). Both modal dialogs
keep focus and intercept map shortcuts; Escape closes only the active dialog,
leaving an ongoing trace intact.

Commands reuse existing controls for place search, GPS, north, sharing, trace
creation/finish/undo/import/export and layer visibility. The BERA PDF command
looks up `/bra/latest` at the map centre on opening, independently of ATHM
visibility, and opens only the returned local `/bra/source/...pdf` route in a new
tab. It shows the massif and validity date, or explains missing coverage/PDF or
source failure. Closing cancels the lookup; moving the map refreshes it.

Run `python checks/command_palette.py` from `stacks/maps` with the existing
Playwright environment. Set `MAPS_EVIDENCE` to save desktop/mobile screenshots.
The six browser scenarios cover keyboard/focus/input guards, trace preservation,
layer state, search/file-picker/download handoffs, BERA PDF route and unavailable
or failed responses, and mobile sizing. They use deterministic data and do not
validate the contents of a live PDF or a physical mobile keyboard.

### Browser render monitoring — 2026-11-15

The `maps-render-monitor` sidecar runs one Chromium session every ten minutes.
It chooses a reproducible random French avalanche observation inside ATHM
coverage and a random Maps zoom from 4 to 16. It exercises the full-detail base
map, IGN slopes, ATHM, observed avalanches, departmental vigilance, BRA massif
boundaries, radar rainfall and AROME-PI snowfall. It reports the first drawn
detail tile/vector time per layer and flags a result at or above 1.5 seconds.
Neighborhood prefetch is blocked during the probe to avoid adding artificial
tiles to the NVMe cache.

The separate public HTTPS monitor accepts the Authelia redirect and checks the
TLS/public entry point. The Push heartbeat appears in the Kuma page at
<https://uptime.example.invalid/status/b8n>. That page links to the current JSON report
and screenshot at <https://uptime.example.invalid/render-report>. The report contains
only the synthetic location, zoom and tile-layer diagnostics. Since Maps uses
Authelia, Playwright accesses the private Maps container through the Coolify
network; this validates the application and data layers but not an Authelia
login. The public HTTPS monitor covers the external redirect and certificate,
not authenticated page rendering.

### Initial topo render — P2, 2026-11-15

Deep links at z15–16 embed a bounded 9×9 readiness window from the active
rendered-cache edition in the HTML. Visible cache hits start directly without
24–35 individual `/ready` round trips. Missing detail keeps the existing z−1
preview and 700ms fallback. The readiness snapshot is discarded on map movement;
pans and views outside the window retain the HTTP readiness check.

The first four central detail requests run first on high-zoom deep links.
After the first detail can paint, normal browser concurrency resumes, so the
full viewport is not throttled to four downloads throughout. Slope rendering
starts after this first paint. Pixel output and tile editions are unchanged.
Browser marks expose the actual first full-detail topo paint and avalanche
load-to-paint duration to the render monitor.

## Usage and cache telemetry

The viewer contributes to the shared [usage dashboard](https://grafana.example.invalid/d/aqx-usage)
as the synthetic access `maps` / `maps.example.invalid`, application `maps`. Measurement is
at the Maps response boundary, so direct filesystem hits and 304s are visible,
without counting the corresponding internal Tiles request twice. Only tile/preview
and tile-related elevation/weather API traffic is included, not HTML or assets.
The in-memory collector performs no SQLite writes and keeps the same geographic
limits as personal clients. Browser-cache hits remain invisible to the server.

`/_internal/metrics` requires the existing service bearer. Proxy tile requests
carry `X-B8N-Application: maps`; Tiles trusts it only with that bearer. Cache
categories separate direct Maps hits, Tiles render hits, local originals and
actual remote fetches. See [telemetry operations](../telemetry/README.md).
The Docker build context is now `stacks/`, with `maps/Dockerfile`, so the collector
is shared from Tiles rather than duplicated. Use the versioned Compose build.

## Extra magnification — 2026-11-16

Zoom 17 displays the last native tiles at twice their size; zoom 18 magnifies
them four times. Shared links support both zoom levels. At zoom 16, the
first + click or wheel-in gesture pauses; the next magnifies. Both controls
share this pause, which resets after leaving zoom 16. Zooming out is immediate.
Zoom buttons remain visible with the tools collapsed; shared links accept z17.
All raster overlays remain available at z17 without requesting unsupported
z17 tiles (ATHM keeps native z15; radar keeps native z12).

Browser regression: `node stacks/maps/render-monitor/overzoom-check.mjs` after
installing the pinned render-monitor dependencies. `MAPS_ORIGIN` can target a
running viewer; tile/elevation responses remain deterministic fixtures. It checks
both inputs, a 512px rendered native tile, overlay availability, limits and links.

## Georeferenced trace annotations

Each saved trace or imported GPX can open **Annoter**, in its profile row or
server library. Opening a local trace first saves its GPX. Excalidraw 0.18.1 is
loaded on demand; drawing, text, arrows, shapes, styles, groups and undo/redo use
the real editor. Images, embedded content and external element links are not
supported in this first version. **Naviguer** passes gestures back to Leaflet;
**Annoter** captures drawing gestures. Annotations are displayed automatically for every saved trace/import currently
on the map, including after reload. Read-only SVG layers follow Leaflet and do
not intercept navigation. **Annoter** opens one editor; **Naviguer** or closing
the editor keeps its drawing visible. Removing a trace from the map removes its
annotation layer. A retained local trace keeps its cloud ID and can reopen its
annotations after starting another trace. Pending edits/conflicts remain backed
up locally. Closing or switching saves first. The public read-only share keeps
its independent **Afficher** control.

Scene coordinates are Leaflet Web Mercator pixels at reference zoom 15, relative
to the document's fixed geographic origin. Camera changes adjust only Excalidraw
scroll/zoom, outside undo history. Geometry stays fixed on the terrain when a
trace changes. Text/stroke sizes scale with the map. In course PDFs, geometry follows the fitted
print map while strokes retain their chosen 2/4/8 CSS-pixel presets; reducing the
map zoom no longer thins the strokes. Export padding accounts for thick strokes.
The three stroke presets are 2/4/8
reference pixels (twice the upstream defaults); changing the preset also updates
selected shapes and remains undoable. Existing saved strokes retain their widths.
The editor's **Repères** palette places large directional arrows or one of six
mountain markers (summit, danger, viewpoint, bivouac, water, parking) at the
next map click. Markers are ordinary editable text elements in the scene, so
they move with the terrain and appear in course PDFs.
No claim of survey accuracy.

Course PDFs include the selected trace's annotations, projected into the print
map camera. An open editor supplies the latest scene, including pending edits;
otherwise the scene is read from the saved trace/import. Closing the editor or
hiding its overlay does not remove annotations from the PDF. Missing annotation
data fails the export explicitly. The PDF window loads a same-origin HTML Blob
to avoid stalled parser-blocking scripts written into an about:blank window.
`checks/annotation_print.py` exercises the real editor, saved widths, selection
and undo, distinct profile icons, print-map alignment and downloaded PDF pixels.
`checks/annotation_binding.py` additionally checks automatic visibility,
reload, multiple scenes, retained-trace editing, removal during editing and
2/4/8 raster widths at zooms 12/14/15. `annotation_print.py` measures the widths
again in a downloaded PDF rasterized with Poppler.
Its `BASELINE=1` negative control uses pre-change scripts (with only the Blob
loader substituted so the missing annotations can be observed).

The private API `/api/traces/<id>/annotations` supports GET and revision-checked
PUT (409 on a stale revision). Local browser backups preserve unsaved edits;
**Exporter le brouillon** downloads the geographic JSON, including on a conflict.
It is a Maps document, not a standalone `.excalidraw` file. The server stores the
latest scene and one public snapshot per trace under `/data/traces/.annotations`.
The hidden directory is excluded from trace orphan cleanup; deletion of a trace
also removes its annotations and revokes its share. Limits: 2 MiB/2,000 elements
per document, 1,000 annotated traces and 100 MiB for their JSON/snapshots. Existing
trace expiry still applies. There is no independent annotation revision archive.

**Partager** publishes an immutable snapshot containing the annotations and exact
saved GPX. Publishing again replaces the prior link. `/s/<32-character-token>` is
public read-only, with a GPX download and an OpenStreetMap base layer (rather
than the private IGN/Sorbetto layers). The browser contacts OSM for those tiles;
annotation data and editor assets/fonts stay on the NUC. No login or owner browser
state is needed to view a snapshot. **Révoquer le lien**, deletion or expiry of the
source trace makes it unavailable. Previously downloaded copies cannot be revoked.
Only GET/HEAD to share pages/data/GPX and an allowlisted static subtree bypass
Authelia; the private mutation API retains its existing protection. Public pages
send `no-store`, `no-referrer` and `noindex` headers. No live collaboration or E2EE.

Build reproducibly with `cd stacks/maps/annotations && npm ci && npm run build`.
The Docker multi-stage build does the same; generated assets are not committed.
The pinned transitive overrides address upstream nanoid/lodash-es/KaTeX advisories.
Run the API checks with `PYTHONPATH=stacks/maps:stacks/tiles python -m pytest
stacks/maps/tests/test_annotations.py -q`. With an isolated local Maps server and
the built bundle, run `python stacks/maps/checks/annotations.py
http://127.0.0.1:8793 /tmp/maps-annotations-evidence`. This draws through the real
UI and compares rendered canvas pixels against Leaflet's projection, then checks
reload, a separate mobile recipient context and revocation.

run `docker compose -f stacks/maps/compose.yaml config --quiet`, then
`docker compose -f stacks/maps/compose.yaml up -d --build --no-deps maps`.
Preserve the existing mounts and secrets; check container health and anonymous
Authelia protection on `/` and the private API, plus a disposable shared snapshot.
Rollback uses the previously deployed image and Compose revision; annotation files
are additive and may be retained for a subsequent upgrade.

## Estimated snow depth

The layers panel offers **Hauteur de neige estimée** for the French Alps.
The daily Météo-France simulation is projected by massif, 300 m elevation
band, 45° aspect class and terrain slope class. Zero and missing data are
transparent. The radar palette is reused with snow thresholds of 1, 5, 10,
20, 30, 50, 80, 120 and 180 cm. Leaflet overzooms the z10 layer for close views.
The legend shows the source date returned with the tiles.

Source: [Météo-France snow simulation](https://www.data.gouv.fr/datasets/donnees-de-modele-de-simulation-nivologique).
The [CNRM Snowtools massif boundaries](https://github.com/UMR-CNRM/snowtools/tree/9ba51d8463e32505f3d847fdb8afe6dbea7932ca/snowtools/DATA)
are distributed under CeCILL-C. The local GeoJSON selects massifs 1–27 and
reprojects from Lambert-93 to Web Mercator. Terrain comes from
[Mapzen Terrain Tiles](https://registry.opendata.aws/terrain-tiles/).

### Annual and seasonal sunshine

In **Calques → Relief et lumière**, select **Ensoleillement**. The raster
shows the fraction of daylight during which the ground receives direct sun
under clear skies. Choose the whole year or a meteorological season. The colours
use the same nonlinear 0–100% scale for all periods, with greater contrast above 80%.

The [direct view](http://localhost:18080/?annual-sun=1) opens the 5 km pilot around
Chamonix. If the optional static tiles are generated and installed, they display from zoom 10. From
zoom 14, Maps also requests visible native-terrain tiles on demand and shows
them as they become available. One spatial tile produces all five periods.
Maps stops polling tiles that leave the view. [Solar's runbook](../solar/README.md)
describes the NVMe cache and deployment.

### Dynamic solar terrain shadows

Open `/?solar=1` or select **Ombres du relief** in Calques. At zooms 12–16,
the browser requests standard XYZ shadow tiles for the current map viewport;
pan and zoom update coverage automatically. Each requested tile uses the
selected date and time in Europe/Paris, and the sun position is calculated at
that tile's geographic centre. Tiles samples Mapzen Terrarium z12 elevation
pixels along the sun bearing up to 8.2 km, then caches both source DEM tiles
and rendered shadow tiles below `/data/cache`. The shared Tiles cache budget
and free-space guard apply. Two shadow calculations may run at once. The
overlay is transparent in direct sun and semi-transparent in terrain shadow.
The model represents clear-sky terrain only; it omits buildings, trees and
clouds. The solar control links the Mapzen Terrain Tiles attribution.

## Solar shadows

Maps requests clear-sky terrain-shadow tiles for the visible map area at zooms 12–16 and forwards them to the private `b8n-solar` service. The service runs separately from Tiles on the internal Docker network, uses the shared service token, and stores its bounded 1 GiB cache under `/srv/data/maps/solar-cache`. Shadows use terrain elevation within an 8.2 km radius; buildings, trees, clouds and atmospheric conditions are not modelled. See [the solar service runbook](../solar/README.md) for deployment and resource limits.

### Traces hivernales IGN / Petzl

The **Sources de traces** section in Calques includes the full [IGN / Fondation
Petzl winter tracks dataset](https://cartes.gouv.fr/rechercher-une-donnee/dataset/PETZL_TRACES-RANDO-HIVERNALE).
The versioned Maps image imports the WFS catalogue into
`/srv/data/maps/ski-outings/ign-winter/tracks.sqlite`. To prefill the cache
before starting the new viewer, run this from the NUC checkout after building Maps:

```bash
docker compose -f stacks/maps/compose.yaml run --rm --no-deps maps \
  python winter_tracks.py /data/ski-outings/ign-winter/tracks.sqlite
```

The importer verifies pagination before replacing the SQLite file. The Maps
worker refreshes an archive older than seven days on consultation and keeps
serving the previous snapshot during the import. The browser requests local
vectors for the visible area from zoom 11. The source attributes identify
delicate sections and shared endpoints are used to connect profile geometry.

## Pistes de ski

Enable Pistes de ski at z12+ or share with `layers=ski-runs`. The overlay shows
downhill lines and areas, not live opening conditions. OpenSkiData / OpenSkiMap.org,
© OpenStreetMap contributors (ODbL), Skimap.org, Who’s On First, © Mapterhorn.
See https://openskidata.org/ for source and licensing.

Create ~/config/maps/pistes owned by UID 1000 before starting Compose. The
pistes-sync service streams the worldwide GeoJSON weekly, indexing the Alps
and Pyrenees region (6° W–17° E, 41–49° N). Failed imports retry hourly and
leave the last complete SQLite index available. Maps reads it read-only.
