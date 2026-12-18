(() => {
  const toggle = document.getElementById('annual-sun-toggle');
  const legend = document.getElementById('annual-sun-legend');
  const period = document.getElementById('annual-sun-period');
  const status = document.getElementById('annual-sun-status');
  const retry = document.getElementById('annual-sun-retry');
  const params = new URLSearchParams(location.search);
  const requestedPeriod = params.get('sun-period');
  if (Array.from(period.options).some(option => option.value === requestedPeriod)) {
    period.value = requestedPeriod;
  }

  const configuration = window.mapsConfig?.annualPilot;
  const center = L.latLng(configuration?.lat ?? 45.9237, configuration?.lon ?? 6.8694);
  const pilotEnabled = Boolean(configuration?.tilePath);
  const centerButton = document.getElementById('annual-sun-center');
  if (configuration?.name) centerButton.textContent = `Voir ${configuration.name}`;
  const bounds = center.toBounds(10000);
  const nativeZoom = 14;
  const pane = map.createPane('annualSunPane');
  pane.style.zIndex = '290';
  pane.style.opacity = '0.67';
  pane.style.pointerEvents = 'none';
  const tileUrl = () => `${configuration?.tilePath || "/assets/annual-sun/pilot"}/${period.value}/{z}/{x}/{y}.png`;
  const pilot = L.tileLayer(tileUrl(), {
    pane: 'annualSunPane',
    zIndex: 2,
    bounds,
    noWrap: true,
    minZoom: 10,
    minNativeZoom: 12,
    maxNativeZoom: 12
  });

  function insidePilot({x, y, z}) {
    const corners = [[0, 0], [1, 0], [0, 1], [1, 1]];
    const tileSize = 256;
    // Leave one native DEM cell of margin at the edge of the static mask.
    return corners.every(([dx, dy]) => {
      const point = map.unproject([(x + dx) * tileSize, (y + dy) * tileSize], z);
      return center.distanceTo(point) <= 4970;
    });
  }

  const LazySunshine = L.GridLayer.extend({
    createTile(coords, done) {
      if (pilotEnabled && insidePilot(coords)) {
        const blank = document.createElement('div');
        queueMicrotask(() => done(null, blank));
        return blank;
      }

      const image = document.createElement('img');
      image.alt = '';
      image.setAttribute('role', 'presentation');
      const controller = new AbortController();
      const deadline = Date.now() + 180_000;
      let timer;
      let objectUrl;
      image._retireSunshine = () => {
        controller.abort();
        clearTimeout(timer);
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        image.removeAttribute('src');
      };
      image.onload = () => {
        URL.revokeObjectURL(objectUrl);
        objectUrl = null;
        if (!controller.signal.aborted) done(null, image);
      };
      image.onerror = () => {
        URL.revokeObjectURL(objectUrl);
        objectUrl = null;
        if (!controller.signal.aborted) done(new Error('Tuile illisible'), image);
      };

      const url = `/sunshine/v1/${coords.z}/${coords.x}/${coords.y}/${period.value}.png`;
      const request = async () => {
        try {
          const response = await fetch(url, {signal: controller.signal});
          if (response.status === 202 || response.status === 503) {
            const delay = Math.max(2, Number(response.headers.get('Retry-After')) || 5);
            await response.body?.cancel();
            if (controller.signal.aborted) return;
            if (Date.now() + delay * 1000 < deadline) {
              timer = setTimeout(request, delay * 1000);
              return;
            }
          }
          if (response.status !== 200) throw new Error('Tuile indisponible');
          const blob = await response.blob();
          if (controller.signal.aborted) return;
          objectUrl = URL.createObjectURL(blob);
          image.src = objectUrl;
        } catch (error) {
          if (!controller.signal.aborted) done(error, image);
        }
      };
      timer = setTimeout(request, 180);
      return image;
    }
  });

  const lazy = new LazySunshine({
    pane: 'annualSunPane',
    zIndex: 1,
    minZoom: nativeZoom,
    maxNativeZoom: nativeZoom,
    noWrap: true,
    bounds: [[-70, -180], [70, 180]],
    keepBuffer: 0,
    updateWhenIdle: true,
    updateWhenZooming: false
  });

  let failures = 0;
  function showStatus() {
    const tooFar = map.getZoom() < nativeZoom;
    retry.hidden = tooFar || lazy.isLoading() || failures === 0;
    if (tooFar) status.textContent = 'Zoomez au niveau 14 pour calculer l’ensoleillement.';
    else if (lazy.isLoading()) status.textContent = 'Chargement des tuiles. Le premier passage peut nécessiter un calcul.';
    else if (failures) status.textContent = 'Certaines tuiles sont indisponibles.';
    else status.textContent = '';
  }
  lazy.on('loading', () => { failures = 0; showStatus(); });
  lazy.on('tileerror', () => { failures++; });
  lazy.on('load', showStatus);
  lazy.on('tileunload', ({tile}) => tile._retireSunshine?.());
  map.on('zoomend', showStatus);
  retry.addEventListener('click', () => lazy.redraw());

  function showPilot() {
    map.fitBounds(bounds, {padding: [24, 24], maxZoom: 14, animate: false});
  }

  toggle.addEventListener('change', () => {
    legend.hidden = !toggle.checked;
    if (toggle.checked) {
      lazy.addTo(map);
      if (pilotEnabled) pilot.addTo(map);
      showStatus();
    } else {
      lazy.remove();
      pilot.remove();
    }
  });
  document.getElementById('annual-sun-center').addEventListener('click', showPilot);
  period.addEventListener('change', () => {
    pilot.setUrl(tileUrl());
    lazy.redraw();
  });
  if (params.get('annual-sun') === '1') toggle.click();
})();
