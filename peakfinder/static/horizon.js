(() => {
  const get = id => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  const lat = get('lat');
  const lon = get('lon');
  const height = get('height');
  const heightSlider = get('camera-height');
  const radius = get('radius');
  const canvas = get('panorama');
  const ctx = canvas.getContext('2d');
  const labels = get('summits');
  const timeline = createSolarTimeline(get('solar-control'));
  const panels = [['point-toggle', 'point'], ['height-toggle', 'height-panel'], ['solar-toggle', 'solar-panel'], ['poi-toggle', 'poi-panel']];
  const showSun = get('show-sun');
  const showShadows = get('show-shadows');
  const colors = ['#687d6d', '#879988', '#a5b3a2', '#b9c5b6', '#ccd5c8', '#dce3d6'];
  const directions = ['N', 'NE', 'E', 'SE', 'S', 'SO', 'O', 'NO'];
  const wrap = degrees => (degrees % 360 + 360) % 360;
  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
  const relative = (bearing, heading) => wrap(bearing - heading + 180) - 180;
  const meters = number => Math.round(number).toLocaleString('fr-FR') + ' m';
  const km = new Intl.NumberFormat('fr-FR', {maximumFractionDigits: 1});
  const icons = {summit: '🏔️', hut: '🛖', pass: '⛰️', lake: '💧', viewpoint: '🔭', city: '🏘️'};
  const poiPanel = get('poi-panel');
  const kindOf = point => point.kind || 'summit';
  const landmarks = scene => [...scene.named_peaks, ...(scene.points_of_interest || [])];
  const point = () => ({lat: Number(lat.value), lon: Number(lon.value)});
  const hasLocation = params.has('lat') && params.has('lon') &&
    Math.abs(Number(params.get('lat'))) <= 85 && Math.abs(Number(params.get('lon'))) <= 180;
  if (hasLocation) {
    lat.value = Number(params.get('lat')).toFixed(5);
    lon.value = Number(params.get('lon')).toFixed(5);
  }
  const fromKeys = ['from_lat', 'from_lon', 'from_elevation'];
  const [fromLat, fromLon, fromElevation] = fromKeys.map(key => Number(params.get(key)));
  let departure = fromKeys.every(key => params.has(key)) &&
    Math.abs(fromLat) <= 85 && Math.abs(fromLon) <= 180 && fromElevation >= -500 && fromElevation <= 20000
    ? {lat: fromLat, lon: fromLon, elevation: fromElevation} : null;
  const linkedHeight = Number(params.get('height_m'));
  if (departure && params.has('height_m') && linkedHeight >= 0 && linkedHeight <= 10000) {
    height.value = Math.round(linkedHeight);
  }
  let aimAtDeparture = Boolean(departure);
  let requestedLocationKey;
  let heading = wrap(params.has('heading') ? Number(params.get('heading')) || 0 : hasLocation ? 0 : 170);
  let pitch = 9;
  let field = 105;
  let terrain;
  let sunPath;
  let sunTimer;
  let terrainRequest;
  let sunRequest;
  let map;
  let marker;
  let frame;
  let drag;
  let selected;
  let detailsRequest;
  let heightTimer;
  let shadowTimer;
  let shadowRequest;
  let shadows;
  let pendingSummits;
  let supplementLoading = false;
  let solarTrack = [];

  function locationDirection(from, to) {
    const radians = Math.PI / 180;
    const a = from.lat * radians;
    const b = to.lat * radians;
    const delta = relative(to.lon, from.lon) * radians;
    const east = Math.sin(delta) * Math.cos(b);
    const north = Math.cos(a) * Math.sin(b) - Math.sin(a) * Math.cos(b) * Math.cos(delta);
    const h = Math.sin((b - a) / 2) ** 2 + Math.cos(a) * Math.cos(b) * Math.sin(delta / 2) ** 2;
    return {
      bearing: wrap(Math.atan2(east, north) / radians),
      distance: 12742017.6 * Math.asin(Math.sqrt(Math.min(1, h)))
    };
  }

  function departureDirection(scene) {
    const ray = locationDirection(scene.location, departure);
    const curvature = ray.distance ** 2 / 12742017.6;
    const angle = Math.atan2(departure.elevation - scene.viewpoint_elevation_m - curvature, ray.distance) * 180 / Math.PI;
    return {...ray, angle};
  }

  function syncHeight(value) {
    height.value = value;
    heightSlider.value = value;
    get('camera-offset').textContent = '+' + meters(value);
    heightSlider.setAttribute('aria-valuetext', meters(value) + ' au-dessus du sol');
  }

  function smoothProfile(profile) {
    return profile.map((angle, index) => {
      const previous = profile[(index + 719) % 720];
      const next = profile[(index + 1) % 720];
      return angle * 0.68 + (previous + next) * 0.16;
    });
  }

  function monotoneTangent(left, right) {
    return left * right > 0 ? 2 * left * right / (left + right) : 0;
  }

  function profileAngle(profile, bearing) {
    const ray = wrap(bearing) * 2;
    const index = Math.floor(ray);
    const t = ray - index;
    const a = profile[(index + 719) % 720];
    const b = profile[index];
    const c = profile[(index + 1) % 720];
    const d = profile[(index + 2) % 720];
    // Limit the interpolated slope to preserve peaks and avoid ringing.
    const m0 = monotoneTangent(b - a, c - b);
    const m1 = monotoneTangent(c - b, d - c);
    return b + t * (m0 + t * (3 * (c - b) - 2 * m0 - m1 + t * (2 * (b - c) + m0 + m1)));
  }

  function message(text) {
    get('status').textContent = text;
    get('status').hidden = !text;
  }

  function showPanel(id) {
    for (const [toggleId, panelId] of panels) {
      get(panelId).hidden = panelId !== id;
      get(toggleId).setAttribute('aria-expanded', String(panelId === id));
    }
    if (id !== 'solar-panel') timeline.stop();
    if (id === 'point') initMap();
    render();
  }

  for (const [toggleId, panelId] of panels) {
    get(toggleId).addEventListener('click', () => showPanel(get(panelId).hidden ? panelId : null));
  }

  function initMap() {
    if (!map) {
      const current = point();
      const zoom = clamp(Number(params.get('z')) || 10, 3, 16);
      map = L.map('map').setView([current.lat, current.lon], zoom);
      L.tileLayer('/map/tiles/topo/{z}/{x}/{y}.png', {
        minZoom: 3, maxZoom: 16, attribution: '© IGN · Maps b8n'
      }).addTo(map);
      marker = L.marker(map.getCenter(), {draggable: true}).addTo(map);
      const pick = ({lat, lng}) => {
        get('lat').value = clamp(lat, -85, 85).toFixed(5);
        get('lon').value = (wrap(lng + 180) - 180).toFixed(5);
        loadTerrain(point(), Number(radius.value));
      };
      map.on('click', event => pick(event.latlng));
      marker.on('dragend', () => pick(marker.getLatLng()));
    }
    map.invalidateSize();
  }

  function syncLocation(current) {
    const zoom = map?.getZoom() || Number(params.get('z')) || 10;
    const query = new URLSearchParams({lat: current.lat, lon: current.lon, z: zoom});
    get('maps-link').href = (window.mapsOrigin || 'http://localhost:18080').replace(/\/$/, '') + '/?' + query;
    if (marker) marker.setLatLng([current.lat, current.lon]);
    const url = new URL(location.href);
    for (const [key, value] of query) url.searchParams.set(key, value);
    if (departure) {
      url.searchParams.set('from_lat', departure.lat);
      url.searchParams.set('from_lon', departure.lon);
      url.searchParams.set('from_elevation', departure.elevation);
      url.searchParams.set('heading', heading.toFixed(2));
      url.searchParams.set('height_m', height.value);
    } else {
      for (const key of [...fromKeys, 'height_m']) url.searchParams.delete(key);
    }
    history.replaceState(null, '', url);
  }

  async function post(url, body, signal) {
    const response = await fetch(url, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body), signal
    });
    if (!response.ok) throw new Error('HTTP ' + response.status);
    return response.json();
  }

  async function loadTerrain(current = terrain?.location || point(), radiusKm = terrain?.radius_km || Number(radius.value), from = null, summitElevation = null) {
    const key = current.lat + ',' + current.lon;
    if (from) {
      departure = from;
      aimAtDeparture = true;
      heading = locationDirection(current, from).bearing;
    } else if (requestedLocationKey && requestedLocationKey !== key) {
      departure = null;
      aimAtDeparture = false;
    }
    requestedLocationKey = key;
    const height_m = Number(height.value);
    clearTimeout(heightTimer);
    heightTimer = null;
    syncHeight(height_m);
    const previousKey = terrain?.key;
    if (previousKey !== key) {
      terrain = null;
      sunPath = null;
      shadows = null;
      shadowRequest?.controller.abort();
      get('view-elevation').textContent = '';
      get('ground').textContent = '';
      closePeak();
    }
    syncLocation(current);
    terrainRequest?.abort();
    const request = new AbortController();
    terrainRequest = request;
    if (!terrain) message('Calcul du panorama…');
    render();
    try {
      const locationRequest = {...current, radius_km: radiusKm, height_m};
      let data = await post('/api/panorama', locationRequest, request.signal);
      if (request.signal.aborted) return;
      if (summitElevation !== null) {
        const summitHeight = clamp(Math.ceil(summitElevation + 2 - data.observer_elevation_m), 2, 10000);
        if (summitHeight !== data.height_m) {
          data = await post('/api/panorama', {...locationRequest, height_m: summitHeight}, request.signal);
          if (request.signal.aborted) return;
          syncHeight(summitHeight);
        }
      }
      const ridges = data.ridges.map(smoothProfile);
      const skyline = ridges[0].map((_, index) => Math.max(...ridges.map(ridge => ridge[index])));
      terrain = {...data, ridges, skyline, key, location: current};
      if (aimAtDeparture && departure) {
        const target = departureDirection(terrain);
        heading = target.bearing;
        pitch = clamp(target.angle, -85, 85);
        aimAtDeparture = false;
        syncLocation(current);
      }
      shadows = null;
      if (selected) {
        const updated = landmarks(data).find(peak => placeKey(peak) === placeKey(selected));
        if (updated) selectPeak(updated);
        else closePeak();
      }
      get('view-elevation').textContent = meters(data.viewpoint_elevation_m);
      get('ground').textContent = 'Sol : ' + meters(data.observer_elevation_m);
      const localGeoNames = data.peak_source === 'geonames';
      get('geonames-credit').hidden = !localGeoNames;
      get('osm-credit').hidden = localGeoNames;
      get('ocean-credit').hidden = !data.ocean?.some(bands => bands.length);
      supplementSummits(terrain);
      get('catalog').textContent = data.peak_catalog_available ? '' : 'Catalogue local indisponible';
      message('');
      timeline.showEvents({lat: current.lat, lng: current.lon});
      updateSun();
    } catch (error) {
      if (!request.signal.aborted) {
        message(terrain ? 'Altitude ou rayon non appliqué. Réessayez.' : 'Relief indisponible. Réessayez depuis Point de vue.');
      }
    }
    render();
  }

  function summitName(name) {
    return name.toLowerCase().normalize('NFD').replace(/\p{Diacritic}/gu, '')
      .replace(/^(le |la |les |l['’])/, '').replace(/[^\p{L}\p{N}]+/gu, '');
  }

  async function supplementSummits(view, retry = true) {
    pendingSummits = view;
    if (supplementLoading) return;
    supplementLoading = true;
    try {
      const result = await post('/api/summits', {...view.location, radius_km: view.radius_km, height_m: view.height_m});
      if (terrain !== view || !Array.isArray(result.named_peaks)) return;
      const combined = view.named_peaks.map(peak => ({peak, name: summitName(peak.name)}));
      let added = 0;
      for (const peak of result.named_peaks) {
        const name = summitName(peak.name);
        const duplicate = combined.some(existing => {
          if (Math.abs(existing.peak.lat - peak.lat) > 0.012) return false;
          const distance = locationDirection(existing.peak, peak).distance;
          return existing.name === name ? distance < 1100
            : distance < 95 && Math.abs(existing.peak.elevation_m - peak.elevation_m) < 120;
        });
        if (!duplicate) {
          combined.push({peak, name});
          added++;
        }
      }
      if (added) {
        view.named_peaks = combined.map(({peak}) => peak)
          .sort((a, b) => b.elevation_m - a.elevation_m);
        get('osm-credit').hidden = false;
        render();
      }
    } catch (error) {
      if (retry && terrain === view) {
        setTimeout(() => {
          if (terrain === view) supplementSummits(view, false);
        }, 11_000);
      }
    } finally {
      supplementLoading = false;
      if (pendingSummits !== view && pendingSummits === terrain) supplementSummits(pendingSummits);
    }
  }

  function scheduleShadows() {
    clearTimeout(shadowTimer);
    if (showShadows.checked) shadowTimer = setTimeout(updateShadows, 110);
  }

  async function updateShadows() {
    const view = terrain;
    const date = timeline.day.value;
    const minute = Number(timeline.time.value);
    if (!showShadows.checked || !view || !date || !timeline.day.validity.valid) return;
    const key = [view.key, view.radius_km, view.height_m, date, minute].join('/');
    if (shadows?.key === key || shadowRequest?.key === key) return;
    shadowRequest?.controller.abort();
    const controller = new AbortController();
    shadowRequest = {key, controller};
    try {
      const response = await post('/api/shadows', {
        ...view.location, radius_km: view.radius_km, height_m: view.height_m, date, minute
      }, controller.signal);
      if (!controller.signal.aborted && terrain === view &&
          timeline.day.value === date && Number(timeline.time.value) === minute) {
        shadows = {key, bands: response.shadows};
        render();
      }
    } catch (error) {
      if (!controller.signal.aborted && terrain === view) {
        shadows = null;
        render();
      }
    } finally {
      if (shadowRequest?.controller === controller) shadowRequest = null;
    }
  }

  async function updateSun() {
    clearTimeout(sunTimer);
    const day = timeline.day.value;
    const minute = Number(timeline.time.value);
    timeline.status.textContent = timeline.timestamp();
    scheduleShadows();
    if (!terrain || !day || !timeline.day.validity.valid) {
      sunPath = null;
      render();
      return;
    }
    if (!showSun.checked) {
      render();
      return;
    }
    const key = terrain.key + '/' + day;
    if (sunPath?.key === key) {
      render();
      return;
    }
    sunPath = null;
    render();
    if (sunRequest?.key === key) return;
    sunRequest?.controller.abort();
    const controller = new AbortController();
    sunRequest = {key, controller};
    try {
      const data = await post('/api/sunpath', {
        ...terrain.location, date: day, minute, horizon: terrain.horizon
      }, controller.signal);
      if (!controller.signal.aborted && key === terrain?.key + '/' + timeline.day.value) {
        sunPath = {key, points: data.solar_path};
        render();
      }
    } catch (error) {
      if (!controller.signal.aborted) timeline.status.textContent += ' · Soleil indisponible';
    } finally {
      if (sunRequest?.controller === controller) sunRequest = null;
    }
  }

  showSun.addEventListener('change', updateSun);
  showShadows.addEventListener('change', () => {
    if (showShadows.checked) {
      scheduleShadows();
    } else {
      clearTimeout(shadowTimer);
      shadowRequest?.controller.abort();
      shadows = null;
    }
    render();
  });

  timeline.bind(change => {
    if (change.startsWith('date')) {
      const current = terrain?.location || point();
      timeline.showEvents({lat: current.lat, lng: current.lon});
      clearTimeout(sunTimer);
      if (change === 'date-input') {
        sunRequest?.controller.abort();
        sunPath = null;
        shadows = null;
        clearTimeout(shadowTimer);
        render();
        sunTimer = setTimeout(updateSun, 120);
        return;
      }
    }
    updateSun();
  });

  const photo = get('summit-photo');
  const image = get('summit-image');
  const description = get('summit-description');
  const source = get('summit-source');
  const infoStatus = get('summit-info-status');
  const visit = get('summit-visit');
  const hasCoordinates = peak => Number.isFinite(peak.lat) && Number.isFinite(peak.lon);
  const placeKey = peak => [kindOf(peak), peak.name, peak.lat, peak.lon].join('/');

  function placeStatus(text) {
    infoStatus.textContent = text;
    infoStatus.hidden = !text;
  }

  async function loadPlaceDetails(peak) {
    detailsRequest?.abort();
    const request = new AbortController();
    detailsRequest = request;
    description.hidden = source.hidden = photo.hidden = true;
    image.removeAttribute('src');
    placeStatus(hasCoordinates(peak) ? 'Chargement de la fiche…' : 'Fiche indisponible.');
    if (!hasCoordinates(peak)) return;
    try {
      const query = new URLSearchParams({name: peak.name, kind: kindOf(peak), lat: peak.lat, lon: peak.lon});
      const response = await fetch('/api/place-details?' + query, {signal: request.signal});
      if (!response.ok) throw new Error('Détails indisponibles');
      const {details} = await response.json();
      if (request.signal.aborted) return;
      if (!details) {
        placeStatus('Aucun article Wikipédia identifié pour ce lieu.');
        return;
      }
      placeStatus('');
      description.textContent = details.description;
      description.lang = details.language;
      description.hidden = !details.description;
      source.href = details.article;
      source.hidden = false;
      if (details.photo) {
        const credit = get('summit-photo-credit');
        credit.href = details.photo.url;
        credit.textContent = details.photo.credit;
        image.alt = peak.name;
        photo.hidden = false;
        image.src = details.photo.src;
      }
    } catch (error) {
      if (!request.signal.aborted) placeStatus('Wikimedia est temporairement indisponible.');
    }
  }

  function selectPeak(peak) {
    const changed = !selected || placeKey(selected) !== placeKey(peak);
    selected = peak;
    get('summit-name').textContent = peak.name;
    get('summit-position').textContent = meters(peak.elevation_m) + ' · ' +
      km.format(peak.distance_km) + ' km à vol d’oiseau';
    visit.disabled = !hasCoordinates(peak) || Math.abs(peak.lat) > 85;
    get('summit-detail').hidden = false;
    if (changed) loadPlaceDetails(peak);
  }

  function closePeak() {
    detailsRequest?.abort();
    selected = null;
    get('summit-detail').hidden = true;
  }
  get('summit-close').addEventListener('click', closePeak);
  image.addEventListener('error', () => { photo.hidden = true; });
  visit.addEventListener('click', () => {
    if (!terrain || !selected || visit.disabled) return;
    const from = {...terrain.location, elevation: terrain.viewpoint_elevation_m};
    const destination = selected;
    lat.value = destination.lat.toFixed(5);
    lon.value = destination.lon.toFixed(5);
    height.value = 2;
    if (map) map.panTo([destination.lat, destination.lon]);
    showPanel(null);
    canvas.focus({preventScroll: true});
    const summitElevation = kindOf(destination) === 'summit' ? destination.elevation_m : null;
    loadTerrain(point(), terrain.radius_km, from, summitElevation);
  });

  function render() {
    if (frame) return;
    frame = requestAnimationFrame(draw);
  }

  function matchOceanBands(left, right) {
    const next = left.map(() => -1);
    const previous = right.map(() => -1);
    left.forEach(([bottom, top], index) => {
      let bestOverlap = 0;
      right.forEach(([otherBottom, otherTop], neighbor) => {
        if (previous[neighbor] >= 0) return;
        const overlap = Math.min(top, otherTop) - Math.max(bottom, otherBottom);
        if (overlap > bestOverlap) {
          bestOverlap = overlap;
          next[index] = neighbor;
        }
      });
      if (next[index] >= 0) previous[next[index]] = index;
    });
    return {next, previous};
  }

  function traceOcean(ocean, first, last, x, y) {
    const raw = index => ocean[(index % 720 + 720) % 720];
    const radius = 4;
    const base = first - radius - 1;
    const connections = [];
    for (let index = base; index <= last + radius; index++) {
      connections.push(matchOceanBands(raw(index), raw(index + 1)));
    }
    // Reduce distance-sampling terraces along a continuous water band.
    // Leaving gaps unmatched preserves land between separate water bands.
    const smoothed = [];
    for (let index = first - 1; index <= last + 1; index++) {
      smoothed.push(raw(index).map(([bottom, top], pos) => {
        let weight = radius + 1;
        let low = bottom * weight;
        let high = top * weight;
        for (const direction of [-1, 1]) {
          let neighbor = pos;
          for (let step = 1; step <= radius; step++) {
            const edgeIndex = index + (direction > 0 ? step - 1 : -step);
            const edge = connections[edgeIndex - base];
            neighbor = direction > 0 ? edge.next[neighbor] : edge.previous[neighbor];
            if (neighbor < 0) break;
            const band = raw(index + direction * step)[neighbor];
            const contribution = radius + 1 - step;
            low += band[0] * contribution;
            high += band[1] * contribution;
            weight += contribution;
          }
        }
        return [low / weight, high / weight];
      }));
    }
    const column = index => smoothed[index - first + 1];
    function edge(start, end, a, b, before, after) {
      const dx = (end - start) / 3;
      const tangentA = monotoneTangent(a - before, b - a);
      const tangentB = monotoneTangent(b - a, after - b);
      ctx.bezierCurveTo(start + dx, y(a + tangentA / 3), end - dx, y(b - tangentB / 3), end, y(b));
    }
    function strip(start, end, a, b, before = a, after = b) {
      ctx.moveTo(start, y(a[1]));
      edge(start, end, a[1], b[1], before[1], after[1]);
      ctx.lineTo(end, y(b[0]));
      edge(end, start, b[0], a[0], after[0], before[0]);
      ctx.closePath();
    }
    // Connect overlapping water between consecutive bearings. A band that
    // starts or ends at the coast narrows within its own half of the interval.
    for (let index = first; index < last; index++) {
      const left = column(index);
      const right = column(index + 1);
      const offset = index - base;
      const {next, previous} = connections[offset];
      const sx = x(index / 2);
      const ex = x((index + 1) / 2);
      const middle = (sx + ex) / 2;
      left.forEach((band, pos) => {
        const neighbor = next[pos];
        if (neighbor < 0) {
          strip(sx, middle, band, [band[1], band[1]]);
          return;
        }
        strip(sx, ex, band, right[neighbor],
          column(index - 1)[connections[offset - 1].previous[pos]],
          column(index + 2)[connections[offset + 1].next[neighbor]]);
      });
      right.forEach((band, pos) => {
        if (previous[pos] < 0) strip(middle, ex, [band[1], band[1]], band);
      });
    }
  }

  function draw() {
    frame = null;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    const scale = width / field;
    const verticalScale = Math.max(scale, height / (field * 0.9));
    const x = bearing => width / 2 + relative(bearing, heading) * scale;
    const y = angle => height * 0.54 + (pitch - angle) * verticalScale;
    const sky = ctx.createLinearGradient(0, 0, 0, height);
    sky.addColorStop(0, '#e5ece5');
    sky.addColorStop(0.65, '#f7f7ee');
    sky.addColorStop(1, '#e7e9db');
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, width, height);
    get('heading').textContent = directions[Math.round(heading / 45) % 8] + ' · ' + (Math.round(heading) % 360) + '°';
    if (!terrain) {
      get('departure-marker').hidden = true;
      labels.replaceChildren();
      solarTrack = [];
      return;
    }

    const first = Math.floor((heading - field / 2) * 8);
    const last = Math.ceil((heading + field / 2) * 8);
    function traceProfile(profile) {
      ctx.beginPath();
      ctx.moveTo(x(first / 8), y(profileAngle(profile, first / 8)));
      for (let index = first + 1; index <= last; index++) {
        const bearing = index / 8;
        ctx.lineTo(x(bearing), y(profileAngle(profile, bearing)));
      }
    }
    function closeProfile() {
      ctx.lineTo(x(last / 8), height);
      ctx.lineTo(x(first / 8), height);
      ctx.closePath();
    }

    ctx.save();
    ctx.fillStyle = '#354b40';
    ctx.setLineDash([2, 5]);
    ctx.font = '600 11px system-ui';
    ctx.textAlign = 'center';
    for (const [index, direction] of directions.entries()) {
      const bearing = index * 45;
      const sx = x(bearing);
      const skylineY = y(profileAngle(terrain.skyline, bearing));
      if (sx < 20 || sx > width - 20 || skylineY <= 77) continue;
      ctx.fillText(direction + ' ' + bearing + '°', sx, 65);
      ctx.beginPath();
      ctx.strokeStyle = bearing === 0 ? '#b9252e' : '#5c7166a6';
      ctx.moveTo(sx, 73);
      ctx.lineTo(sx, Math.min(height, skylineY));
      ctx.stroke();
    }
    ctx.restore();

    const points = showSun.checked ? sunPath?.points : null;
    solarTrack = (points || []).slice(0, -1).map(sun => ({
      x: x(sun.azimuth), y: y(sun.altitude), minute: sun.minute
    }));
    ctx.beginPath();
    let previous;
    for (const point of solarTrack) {
      if (previous && Math.abs(point.x - previous.x) < width / 2) ctx.lineTo(point.x, point.y);
      else ctx.moveTo(point.x, point.y);
      previous = point;
    }
    ctx.strokeStyle = '#b96b20';
    ctx.setLineDash([3, 5]);
    ctx.stroke();
    ctx.setLineDash([]);

    for (let layer = terrain.ridges.length - 1; layer >= 0; layer--) {
      traceProfile(terrain.ridges[layer]);
      ctx.strokeStyle = '#53695b';
      ctx.lineWidth = 0.9;
      ctx.stroke();
      closeProfile();
      ctx.fillStyle = colors[layer];
      ctx.fill();
    }

    function paintBands(bands, color, blur = 0) {
      if (!bands?.length) return;
      ctx.save();
      traceProfile(terrain.skyline);
      closeProfile();
      ctx.clip();
      ctx.beginPath();
      const columnWidth = scale / 2;
      for (let index = Math.floor(first / 4); index <= Math.ceil(last / 4); index++) {
        const sx = x(index / 2) - columnWidth / 2;
        for (const [bottom, top] of bands[(index + 720) % 720]) {
          ctx.rect(sx, y(top), columnWidth + 0.4, y(bottom) - y(top));
        }
      }
      if (blur) ctx.filter = 'blur(' + blur + 'px)';
      ctx.fillStyle = color;
      ctx.fill();
      ctx.restore();
    }

    if (terrain.ocean?.length) {
      ctx.save();
      traceProfile(terrain.skyline);
      closeProfile();
      ctx.clip();
      ctx.beginPath();
      traceOcean(terrain.ocean, Math.floor(first / 4) - 1, Math.ceil(last / 4) + 1, x, y);
      ctx.fillStyle = '#75a9c5';
      ctx.fill();
      ctx.restore();
    }
    if (showShadows.checked && shadows) {
      paintBands(shadows.bands, '#1f30474c', clamp(scale * 0.24, 1, 7) * ratio);
    }

    const sun = points?.[Number(timeline.time.value) / 5];
    if (sun) {
      const sx = x(sun.azimuth);
      const sy = y(sun.altitude);
      const visible = sun.altitude > profileAngle(terrain.skyline, sun.azimuth);
      ctx.beginPath();
      ctx.arc(sx, sy, drag?.type === 'sun' ? 10 : 8, 0, Math.PI * 2);
      ctx.fillStyle = visible ? '#eb9b43' : '#f6e5cb';
      ctx.fill();
      ctx.strokeStyle = '#995817';
      ctx.lineWidth = 1.5;
      if (!visible) ctx.setLineDash([3, 2]);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.font = '600 11px system-ui';
      ctx.textAlign = 'center';
      ctx.lineWidth = 3;
      ctx.strokeStyle = '#f6efe0';
      ctx.strokeText(timeline.timestamp(), sx, sy - 13);
      ctx.fillStyle = '#643b16';
      ctx.fillText(timeline.timestamp(), sx, sy - 13);
      ctx.textAlign = 'start';
    }

    const originMarker = get('departure-marker');
    originMarker.hidden = true;
    if (departure) {
      const target = departureDirection(terrain);
      const sx = x(target.bearing);
      const sy = y(target.angle);
      if (sx >= 0 && sx <= width && sy >= 0 && sy < height - 33) {
        originMarker.hidden = false;
        originMarker.style.left = sx + 'px';
        originMarker.style.top = sy + 'px';
        get('departure-distance').textContent = km.format(target.distance / 1000) + ' km';
      }
    }
    const reserved = originMarker.hidden ? null : originMarker.getBoundingClientRect();
    placeLabels(x, y, width, height, reserved);
  }

  function placeLabels(x, y, width, height, reserved) {
    const placed = [];
    const elements = [];
    const boxHeight = 32;
    const inset = 7;
    const availableTop = get('search-toggle').closest('header').getBoundingClientRect().bottom + inset;
    const availableBottom = get('height-toggle').closest('.bottom').getBoundingClientRect().top - inset;
    const controls = get('camera-height').closest('aside').getBoundingClientRect();
    const overlaps = (a, b) => a.left < b.right + inset && a.right > b.left - inset &&
      a.top < b.bottom + inset && a.bottom > b.top - inset;
    const enabled = new Set([...poiPanel.querySelectorAll('input:checked')].map(input => input.value));
    const maxPoi = width < 600 ? 2 : 4;
    const maxPerKind = enabled.size - Number(enabled.has('summit')) > 1 ? maxPoi / 2 : maxPoi;
    const counts = {};
    let poiCount = 0;
    const peaks = landmarks(terrain).filter(peak => enabled.has(kindOf(peak))).map(peak => {
      const skyline = profileAngle(terrain.skyline, peak.azimuth);
      const anchor = Math.min(peak.angle, skyline);
      return {peak, sx: x(peak.azimuth), sy: y(anchor), ridgeY: y(skyline), onRidge: skyline - anchor < 0.6};
    }).filter(({peak, sx, sy}) => {
      const anchorLimit = kindOf(peak) === 'city' ? height - 8 : availableBottom;
      return sx > 4 && sx < width - 4 && sy > 0 && sy < anchorLimit;
    });
    const priority = {summit: 2, city: 1};
    peaks.sort((a, b) => (priority[kindOf(b.peak)] || 0) - (priority[kindOf(a.peak)] || 0) ||
      Number(b.onRidge) - Number(a.onRidge));
    ctx.save();
    ctx.strokeStyle = '#354b40';
    ctx.fillStyle = '#354b40';
    ctx.lineWidth = 0.8;
    for (const {peak, sx, sy, ridgeY} of peaks) {
      const kind = kindOf(peak);
      const isSummit = kind === 'summit';
      const count = counts[kind] || 0;
      if (!isSummit && (poiCount >= maxPoi || count >= maxPerKind)) continue;
      const meta = meters(peak.elevation_m) + ' (à ' + km.format(peak.distance_km) + ' km)';
      ctx.font = '650 12px system-ui';
      const nameWidth = ctx.measureText(icons[kind] + ' ' + peak.name).width;
      ctx.font = '500 10px system-ui';
      const half = Math.min((width - 2 * inset) / 2, Math.max(nameWidth, ctx.measureText(meta).width) / 2 + 11);
      const middle = (73 + ridgeY) / 2 - boxHeight / 2;
      const preferred = clamp(isSummit ? middle : sy - boxHeight - 22,
        availableTop, Math.max(availableTop, availableBottom - boxHeight));
      const positions = [
        [0, 0], [0, -38], [0, 38], [-45, -19], [45, -19],
        [-45, 19], [45, 19], [0, -76], [0, 76], [-70, -57], [70, -57],
        [-70, 57], [70, 57]
      ];
      let rect;
      for (const [dx, dy] of positions) {
        const cx = clamp(sx + dx, half + inset, width - half - inset);
        const top = preferred + dy;
        const candidate = {left: cx - half, right: cx + half, top, bottom: top + boxHeight};
        if (top < availableTop || candidate.bottom > availableBottom ||
            (sx >= candidate.left - inset && sx <= candidate.right + inset && sy >= top - inset && sy <= candidate.bottom + inset) ||
            overlaps(candidate, controls) || (reserved && overlaps(candidate, reserved)) ||
            placed.some(other => overlaps(candidate, other))) continue;
        rect = candidate;
        break;
      }
      if (!rect) continue;
      placed.push(rect);
      if (!isSummit) {
        counts[kind] = count + 1;
        poiCount++;
      }
      const button = document.createElement('button');
      button.className = 'summit';
      button.dataset.kind = kind;
      const gray = 249 - Math.round(47 * Math.log1p(peak.distance_km) / Math.log1p(80));
      button.style.setProperty('--poi-gray', 'rgb(' + [gray, gray, gray].join(' ') + ')');
      const highlight = Math.min(255, gray + 12);
      button.style.setProperty('--poi-highlight', 'rgb(' + [highlight, highlight, highlight].join(' ') + ')');
      const title = document.createElement('span');
      title.className = 'landmark-name';
      const icon = document.createElement('span');
      icon.className = 'landmark-icon';
      icon.textContent = icons[kind];
      icon.setAttribute('aria-hidden', 'true');
      title.append(icon, peak.name);
      const elevation = document.createElement('span');
      elevation.className = 'summit-elevation';
      elevation.textContent = meta;
      button.append(title, elevation);
      const cx = (rect.left + rect.right) / 2;
      button.style.left = cx + 'px';
      button.style.top = rect.top + 'px';
      button.style.maxWidth = (2 * half) + 'px';
      button.addEventListener('click', () => selectPeak(peak));
      elements.push(button);
      ctx.beginPath();
      ctx.moveTo(sx, sy);
      ctx.lineTo(clamp(sx, rect.left + 7, rect.right - 7), rect.bottom < sy ? rect.bottom - 3 : rect.top + 3);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(sx, sy, 2, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
    labels.replaceChildren(...elements);
  }

  function move(delta, tilt = 0) {
    heading = wrap(heading + delta);
    pitch = clamp(pitch + tilt, -65, 75);
    render();
  }
  function zoom(multiplier) {
    field = clamp(field * multiplier, 18, 135);
    render();
  }
  function nearestSunTime(event, limit = Infinity) {
    const rect = canvas.getBoundingClientRect();
    const px = event.clientX - rect.left;
    const py = event.clientY - rect.top;
    let best = limit ** 2;
    let minute;
    for (let index = 1; index < solarTrack.length; index++) {
      const a = solarTrack[index - 1];
      const b = solarTrack[index];
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      if (Math.abs(dx) >= rect.width / 2) continue;
      const length = dx * dx + dy * dy;
      const fraction = length ? clamp(((px - a.x) * dx + (py - a.y) * dy) / length, 0, 1) : 0;
      const distance = (px - a.x - fraction * dx) ** 2 + (py - a.y - fraction * dy) ** 2;
      if (distance < best) {
        best = distance;
        minute = fraction < 0.5 ? a.minute : b.minute;
      }
    }
    return minute;
  }

  function moveSun(minute) {
    if (minute === undefined || Number(timeline.time.value) === minute) return;
    timeline.time.value = minute;
    timeline.time.dispatchEvent(new Event('input', {bubbles: true}));
  }

  canvas.addEventListener('pointerdown', event => {
    if (drag || event.button !== 0) return;
    const minute = nearestSunTime(event, 15);
    const type = minute === undefined ? 'pan' : 'sun';
    drag = {id: event.pointerId, type, x: event.clientX, y: event.clientY};
    canvas.setPointerCapture(event.pointerId);
    if (type === 'sun') {
      timeline.stop();
      canvas.classList.add('sun-dragging');
      moveSun(minute);
    }
  });
  canvas.addEventListener('pointermove', event => {
    if (!drag) {
      canvas.classList.toggle('sun-target', nearestSunTime(event, 15) !== undefined);
      return;
    }
    if (drag.id !== event.pointerId) return;
    if (drag.type === 'sun') {
      moveSun(nearestSunTime(event));
      return;
    }
    const unit = field / canvas.clientWidth;
    move((drag.x - event.clientX) * unit, (event.clientY - drag.y) * unit);
    drag.x = event.clientX;
    drag.y = event.clientY;
  });
  canvas.addEventListener('lostpointercapture', () => {
    drag = null;
    canvas.classList.remove('sun-dragging');
    render();
  });
  canvas.addEventListener('pointerleave', () => canvas.classList.remove('sun-target'));
  canvas.addEventListener('wheel', event => {
    event.preventDefault();
    zoom(event.deltaY > 0 ? 1.15 : 0.87);
  }, {passive: false});
  canvas.addEventListener('keydown', event => {
    const actions = {
      ArrowLeft: () => move(-10), ArrowRight: () => move(10),
      '+': () => zoom(0.8), '-': () => zoom(1.25)
    };
    if (!Object.hasOwn(actions, event.key)) return;
    event.preventDefault();
    actions[event.key]();
  });

  get('north').addEventListener('click', () => { heading = 0; render(); });
  get('zoom-in').addEventListener('click', () => zoom(0.8));
  get('zoom-out').addEventListener('click', () => zoom(1.25));
  get('coordinates').addEventListener('submit', event => {
    event.preventDefault();
    showPanel(null);
    loadTerrain(point(), Number(radius.value));
  });
  function scheduleHeight(value) {
    syncHeight(clamp(Math.round(value), 0, 10000));
    clearTimeout(heightTimer);
    heightTimer = setTimeout(() => loadTerrain(), 180);
  }
  heightSlider.addEventListener('input', () => scheduleHeight(Number(heightSlider.value)));
  heightSlider.addEventListener('change', () => {
    if (heightTimer) loadTerrain();
  });
  get('height-form').addEventListener('submit', event => {
    event.preventDefault();
    loadTerrain();
  });
  for (const [id, delta] of [['lower', -100], ['raise', 100]]) {
    get(id).addEventListener('click', () => {
      height.value = clamp(Math.round(Number(height.value)) + delta, 0, 10000);
      loadTerrain();
    });
  }
  get('reset-height').addEventListener('click', () => { height.value = 2; loadTerrain(); });
  initPlaceSearch(() => terrain?.location || point(), place => {
    lat.value = place.lat.toFixed(5);
    lon.value = place.lon.toFixed(5);
    if (map) map.panTo([place.lat, place.lon]);
    showPanel(null);
    canvas.focus();
    loadTerrain(point(), Number(radius.value));
  });
  poiPanel.addEventListener('change', event => {
    if (selected && event.target.value === kindOf(selected) && !event.target.checked) closePeak();
    render();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      closePeak();
      showPanel(null);
    }
    if (!['ArrowUp', 'ArrowDown'].includes(event.key) || event.altKey || event.ctrlKey || event.metaKey ||
        event.isComposing || event.target.isContentEditable || event.target.closest?.('input, textarea, select, dialog, #map')) return;
    event.preventDefault();
    scheduleHeight(Number(height.value) + (event.key === 'ArrowUp' ? 100 : -100));
  });
  new ResizeObserver(render).observe(canvas);
  render();
  loadTerrain();
})();
