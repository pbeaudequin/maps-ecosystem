# Horizon

`horizon.example.invalid` is a private Peak Finder companion for `maps.example.invalid`.
Traefik protects it with the existing Authelia middleware. Maps links to
Horizon with its current latitude, longitude and zoom; Horizon links back to
Maps with the selected observation point.

The browser talks only to Horizon. The Horizon service fetches its basemap from
Maps and forwards calculations to `b8n-solar` over the private Docker network.
No external terrain, geocoding or astronomy API is called by the browser.
Solar downloads missing Mapzen Terrarium z12 elevation tiles from AWS Open Data
on the NUC (dataset details: https://registry.opendata.aws/terrain-tiles/; format
and attribution: https://github.com/tilezen/joerd/blob/master/docs/attribution.md) and keeps them in `/srv/data/maps/solar-cache`. Both the terrain
horizon and the sun's azimuth/altitude path are calculated on the NUC.

The browser draws a layered 360° panorama from the elevation profiles. Heading,
pitch and zoom are client-side controls. The eight principal bearings are marked
in the sky. The right-hand slider and the altitude panel control the camera's
height above the terrain (0–10,000 m, default 2 m). Up and Down adjust the
height in 100 m steps.

Maps and Horizon share the year and day controls in `stacks/common/solar-timeline`.
Dragging the sun along its trajectory in Horizon updates the same Paris-local
time slider. The Soleil panel has separate controls for the sun and shadows.
The Solar service projects terrain shadows onto the visible slopes
by tracing toward the sun for up to 8.2 km, within the sampled terrain grid.

Summit markers are checked against the foreground terrain along their individual
lines of sight. Labels are connected to those markers, show the altitude and
horizontal distance, and darken with distance. The POI panel controls
summits and nearby visible huts, mountain passes, lakes, viewpoints and towns.
Towns are hidden by default.
The names are returned with the panorama from a local
[GeoNames index](../solar/data/README.md). When the source elevation is missing,
Solar estimates it from the elevation model. The OpenStreetMap endpoint
loads additional OpenStreetMap summits in the background. Solar maintains a
bounded disk cache of these areas. Visible sea is drawn in blue using the
Natural Earth ocean mask. Press `/` to find and open a viewpoint using
the same place search as Maps.

The terrain model uses bilinear DEM interpolation, bearings spaced at 0.5°,
and distance intervals of 100 m at 20 km, 200 m at 40 km and 300 m at 80 km.
Fine ridges, trees, buildings and atmospheric refraction are outside the model.

Selecting a landmark can show a nearby matching Wikipedia article and its free
Wikimedia Commons photograph. The visit button places the camera at the
landmark, aims at the previous viewpoint, and marks that point in the panorama.

## Deploy

`main`:

```sh
docker compose -f stacks/solar/compose.yaml up -d --build --no-deps solar
docker compose -f stacks/maps/compose.yaml up -d --build --no-deps maps
docker compose -f stacks/peakfinder/compose.yaml up -d --build --no-deps peakfinder
```

The `b8n-proxy` network connects Horizon to the existing Maps and Solar stacks;
the service-token mount is shared with Solar. Do not expose Solar's private port. Health check:

```sh
docker compose -f stacks/peakfinder/compose.yaml ps
curl -sS -m 12 -o /dev/null -w '%{http_code}\n' http://localhost:18081/
```

The public route should return the Authelia sign-in flow when unauthenticated.
