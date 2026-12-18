const solarOverlay = (() => {
  const toggle = document.getElementById('solar-toggle');
  const control = document.getElementById('solar-control');
  const {day, time, status, timestamp, stop, bind, showEvents, setSelection} = createSolarTimeline(control);
  const pane = map.createPane('solarPane');
  pane.style.zIndex = 350;
  pane.style.pointerEvents = 'none';
  const directionMarker = document.createElement('div');
  directionMarker.className = 'solar-edge-marker';
  directionMarker.hidden = true;
  directionMarker.setAttribute('aria-hidden', 'true');
  directionMarker.innerHTML = '<span class=solar-edge-halo></span><span class=solar-edge-sun>☀️</span>';
  map.getContainer().append(directionMarker);
  const orbit = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  orbit.classList.add('solar-orbit');
  orbit.hidden = true;
  orbit.setAttribute('aria-hidden', 'true');
  orbit.innerHTML = '<path class="solar-orbit-guide"/><path class="solar-orbit-hit"/><circle class="solar-orbit-start" r="3"/><circle class="solar-orbit-end" r="3"/>';
  map.getContainer().prepend(orbit);
  const orbitCanvas = document.createElement('canvas');
  orbitCanvas.className = 'solar-orbit-trace';
  orbitCanvas.hidden = true;
  orbitCanvas.setAttribute('aria-hidden', 'true');
  map.getContainer().append(orbitCanvas);
  const orbitContext = orbitCanvas.getContext('2d');
  const orbitGuide = orbit.querySelector('.solar-orbit-guide');
  const orbitHit = orbit.querySelector('.solar-orbit-hit');
  const orbitStart = orbit.querySelector('.solar-orbit-start');
  const orbitEnd = orbit.querySelector('.solar-orbit-end');
  let sunAzimuth = 0;
  let sunArc = null;
  let orbitGuideKey = '';

  function circleGeometry() {
    const size = map.getSize();
    const mapRect = map.getContainer().getBoundingClientRect();
    const readout = document.querySelector('.readout');
    const aside = document.querySelector('aside');
    const leftBound = aside && !aside.hidden
      ? Math.min(size.x / 2 - 20, aside.getBoundingClientRect().right - mapRect.left + 18) : 52;
    const rightBound = size.x - 78;
    const topBound = Math.min(size.y / 2 - 16,
      Math.max(92, readout ? readout.getBoundingClientRect().bottom - mapRect.top + 18 : 92));
    const panelTop = control.hidden ? size.y - 36 : control.getBoundingClientRect().top - mapRect.top - 18;
    const bottomBound = Math.max(size.y / 2 + 16, Math.min(size.y - 36, panelTop));
    const centerX = size.x / 2, centerY = size.y / 2;
    const radius = Math.max(0, Math.min(
      centerX - leftBound, rightBound - centerX,
      centerY - topBound, bottomBound - centerY,
    ) - 30);
    orbit.setAttribute('viewBox', `0 0 ${size.x} ${size.y}`);
    orbit.setAttribute('width', size.x);
    orbit.setAttribute('height', size.y);
    return {centerX, centerY, radius};
  }
  function pointOnCircle(geometry, angle) {
    const radians = angle * Math.PI / 180;
    return [geometry.centerX + geometry.radius * Math.sin(radians), geometry.centerY - geometry.radius * Math.cos(radians)];
  }
  function arcPath(geometry, start, delta) {
    const steps = Math.max(1, Math.ceil(Math.abs(delta) / 3));
    return Array.from({length:steps + 1}, (_, index) => {
      const [x, y] = pointOnCircle(geometry, start + delta * index / steps);
      return `${index ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
  }
  function updateSunOrbit(geometry = circleGeometry()) {
    orbit.hidden = !toggle.checked || !sunArc;
    orbitCanvas.hidden = orbit.hidden;
    if (orbit.hidden) return;
    const {start, delta, progress} = sunArc;
    const guideKey = `${geometry.centerX}:${geometry.centerY}:${geometry.radius}:${start}:${delta}`;
    if (guideKey !== orbitGuideKey) {
      orbitGuideKey = guideKey;
      const fullArc = arcPath(geometry, start, delta);
      orbitGuide.setAttribute('d', fullArc);
      orbitHit.setAttribute('d', fullArc);
      const [sx, sy] = pointOnCircle(geometry, start);
      const [ex, ey] = pointOnCircle(geometry, start + delta);
      orbitStart.setAttribute('cx', sx); orbitStart.setAttribute('cy', sy);
      orbitEnd.setAttribute('cx', ex); orbitEnd.setAttribute('cy', ey);
    }
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    const pixelWidth = Math.round(geometry.centerX * 2 * ratio);
    const pixelHeight = Math.round(geometry.centerY * 2 * ratio);
    if (orbitCanvas.width !== pixelWidth || orbitCanvas.height !== pixelHeight) {
      orbitCanvas.width = pixelWidth;
      orbitCanvas.height = pixelHeight;
      orbitCanvas.style.width = `${geometry.centerX * 2}px`;
      orbitCanvas.style.height = `${geometry.centerY * 2}px`;
    }
    orbitContext.setTransform(ratio, 0, 0, ratio, 0, 0);
    orbitContext.clearRect(0, 0, geometry.centerX * 2, geometry.centerY * 2);
    const fraction = delta ? Math.max(0, Math.min(1, progress / delta)) : 0;
    const segments = Math.min(48, Math.ceil(Math.abs(progress) / 3));
    const points = Array.from({length:segments + 1}, (_, index) =>
      pointOnCircle(geometry, start + progress * index / Math.max(1, segments)));
    if (segments) {
      orbitContext.beginPath();
      orbitContext.moveTo(...points[0]);
      points.slice(1).forEach(([x, y]) => orbitContext.lineTo(x, y));
      orbitContext.strokeStyle = 'rgba(255,195,30,.2)';
      orbitContext.lineWidth = 12;
      orbitContext.lineCap = 'round';
      orbitContext.shadowColor = '#ffd02d';
      orbitContext.shadowBlur = 12;
      orbitContext.stroke();
      orbitContext.shadowBlur = 0;
    }
    for (let index = 0; index < segments; index++) {
      const [x1, y1] = points[index], [x2, y2] = points[index + 1];
      const light = Math.sin(Math.PI * fraction * (index + 0.5) / segments);
      const orange = [255, 139, 0], yellow = [255, 237, 86];
      const color = `rgb(${orange.map((value, channel) => Math.round(value + (yellow[channel] - value) * light)).join(',')})`;
      const width = 2 + 4.5 * light;
      orbitContext.beginPath();
      orbitContext.moveTo(x1, y1); orbitContext.lineTo(x2, y2);
      orbitContext.strokeStyle = color;
      orbitContext.lineWidth = width;
      orbitContext.globalAlpha = 0.72 + light * 0.28;
      orbitContext.stroke();
    }
    orbitContext.globalAlpha = 1;
  }
  const parisDateTime = new Intl.DateTimeFormat('en-CA', {
    timeZone:'Europe/Paris', year:'numeric', month:'2-digit', day:'2-digit',
    hour:'2-digit', minute:'2-digit', hourCycle:'h23'
  });
  function positionSunDirection() {
    const geometry = circleGeometry();
    if (!directionMarker.hidden) {
      const [x, y] = pointOnCircle(geometry, sunAzimuth);
      directionMarker.style.left = `${x}px`;
      directionMarker.style.top = `${y}px`;
    }
    updateSunOrbit(geometry);
  }
  function solarAzimuthAt(minute) {
    const [year, month, date] = day.value.split('-').map(Number);
    const localAsUtc = Date.UTC(year, month - 1, date, Math.floor(minute / 60), minute % 60);
    const paris = Object.fromEntries(parisDateTime.formatToParts(new Date(localAsUtc)).map(part => [part.type, part.value]));
    const offset = (Date.UTC(Number(paris.year), Number(paris.month) - 1, Number(paris.day), Number(paris.hour), Number(paris.minute)) - localAsUtc) / 60000;
    const days = (localAsUtc - offset * 60000) / 86400000 - 10957.5;
    const anomaly = (357.528 + 0.9856003 * days) % 360 * Math.PI / 180;
    const longitude = ((280.460 + 0.9856474 * days + 1.915 * Math.sin(anomaly) + 0.020 * Math.sin(2 * anomaly)) % 360) * Math.PI / 180;
    const tilt = (23.439 - 0.0000004 * days) * Math.PI / 180;
    const rightAscension = Math.atan2(Math.cos(tilt) * Math.sin(longitude), Math.cos(longitude));
    const declination = Math.asin(Math.sin(tilt) * Math.sin(longitude));
    const center = map.getCenter();
    const hourAngle = (((280.46061837 + 360.98564736629 * days + center.lng) % 360) * Math.PI / 180) - rightAscension;
    const latitude = center.lat * Math.PI / 180;
    const east = -Math.cos(declination) * Math.sin(hourAngle);
    const north = Math.sin(declination) * Math.cos(latitude) - Math.cos(declination) * Math.cos(hourAngle) * Math.sin(latitude);
    const up = Math.sin(declination) * Math.sin(latitude) + Math.cos(declination) * Math.cos(hourAngle) * Math.cos(latitude);
    return {azimuth:(Math.atan2(east, north) * 180 / Math.PI + 360) % 360, altitude:Math.asin(Math.max(-1, Math.min(1, up))) * 180 / Math.PI};
  }
  function updateSunDirection() {
    if (!toggle.checked || !day.value) {
      directionMarker.hidden = true;
      updateSunOrbit();
      return;
    }
    const {azimuth, altitude} = solarAzimuthAt(Number(time.value));
    sunAzimuth = azimuth;
    if (sunArc) {
      let progress = sunArc.delta >= 0
        ? (sunAzimuth - sunArc.start + 360) % 360
        : -((sunArc.start - sunAzimuth + 360) % 360);
      const selectedMinute = Number(time.value);
      if (selectedMinute < sunArc.rise) progress = 0;
      if (selectedMinute > sunArc.set) progress = sunArc.delta;
      sunArc.progress = sunArc.delta >= 0
        ? Math.max(0, Math.min(sunArc.delta, progress))
        : Math.min(0, Math.max(sunArc.delta, progress));
    }
    if (altitude <= 0) {
      directionMarker.hidden = true;
      updateSunOrbit();
      return;
    }
    directionMarker.style.setProperty('--sun-angle', `${sunAzimuth}deg`);
    directionMarker.hidden = false;
    positionSunDirection();
  }
  function updateSunEvents() {
    const events = showEvents(map.getCenter());
    if (!Number.isFinite(events.rise)) {
      sunArc = null;
      updateSunOrbit();
      return;
    }
    const riseAzimuth = solarAzimuthAt(events.rise).azimuth;
    const setAzimuth = solarAzimuthAt(events.set).azimuth;
    const delta = map.getCenter().lat >= 0
      ? (setAzimuth - riseAzimuth + 360) % 360
      : -((riseAzimuth - setAzimuth + 360) % 360);
    const samples = [];
    const sampleCount = Math.max(2, Math.ceil((events.set - events.rise) / 20));
    for (let index = 0; index <= sampleCount; index++) {
      const minute = events.rise + (events.set - events.rise) * index / sampleCount;
      const azimuth = index === 0 ? riseAzimuth : index === sampleCount ? setAzimuth : solarAzimuthAt(minute).azimuth;
      const progress = delta >= 0
        ? (azimuth - riseAzimuth + 360) % 360
        : -((riseAzimuth - azimuth + 360) % 360);
      samples.push({minute, progress:index === 0 ? 0 : index === sampleCount ? delta : progress});
    }
    sunArc = {start:riseAzimuth, delta, progress:0, rise:events.rise, set:events.set, samples};
    updateSunDirection();
  }
  function setTimeFromOrbitPointer(event) {
    if (!sunArc) return;
    const rect = orbit.getBoundingClientRect();
    const x = event.clientX - rect.left - rect.width / 2;
    const y = event.clientY - rect.top - rect.height / 2;
    const angle = (Math.atan2(x, -y) * 180 / Math.PI + 360) % 360;
    let target = sunArc.delta >= 0
      ? (angle - sunArc.start + 360) % 360
      : -((sunArc.start - angle + 360) % 360);
    target = sunArc.delta >= 0
      ? Math.max(0, Math.min(sunArc.delta, target))
      : Math.min(0, Math.max(sunArc.delta, target));
    const samples = sunArc.samples;
    let low = 0, high = samples.length - 1;
    while (high - low > 1) {
      const middle = Math.floor((low + high) / 2);
      if ((sunArc.delta >= 0 && samples[middle].progress < target)
        || (sunArc.delta < 0 && samples[middle].progress > target)) low = middle;
      else high = middle;
    }
    const before = samples[low], after = samples[high];
    const span = after.progress - before.progress;
    const fraction = span ? (target - before.progress) / span : 0;
    const minute = before.minute + (after.minute - before.minute) * fraction;
    time.value = String(Math.max(0, Math.min(1435, Math.round(minute / 5) * 5)));
    time.dispatchEvent(new Event('input', {bubbles:true}));
  }
  orbitHit.addEventListener('pointerdown', event => {
    if (!toggle.checked || !sunArc || event.button > 0) return;
    event.preventDefault();
    event.stopPropagation();
    orbitHit.setPointerCapture(event.pointerId);
    setTimeFromOrbitPointer(event);
  });
  orbitHit.addEventListener('pointermove', event => {
    if (orbitHit.hasPointerCapture(event.pointerId)) {
      event.stopPropagation();
      setTimeFromOrbitPointer(event);
    }
  });
  orbitHit.addEventListener('pointerup', event => {
    if (orbitHit.hasPointerCapture(event.pointerId)) {
      event.stopPropagation();
      orbitHit.releasePointerCapture(event.pointerId);
    }
  });
  orbitHit.addEventListener('pointercancel', event => {
    if (orbitHit.hasPointerCapture(event.pointerId)) orbitHit.releasePointerCapture(event.pointerId);
  });
  updateSunEvents();

  let visibleFrame;
  let pendingFrame;
  let refreshTimer;

  function discardPendingFrame() {
    const frame = pendingFrame;
    pendingFrame = null;
    frame?.layer.remove();
  }

  function loadFrame(url) {
    const layer = L.tileLayer(url, {
      pane:'solarPane', opacity:0, minZoom:12, maxNativeZoom:16,
      updateWhenZooming:false, keepBuffer:0
    });
    const frame = {url, layer};
    let failed = false;
    layer.on('loading', () => {
      failed = false;
      if (!pendingFrame || pendingFrame === frame) {
        status.textContent = timestamp() + ' · calcul des tuiles…';
      }
    });
    layer.on('tileerror', () => { failed = true; });
    layer.on('load', () => queueMicrotask(() => {
      if (pendingFrame === frame) {
        pendingFrame = null;
        if (failed && visibleFrame) layer.remove();
        else {
          // Swap the complete image in one paint, including transparent tiles.
          layer.setOpacity(0.58);
          visibleFrame?.layer.remove();
          visibleFrame = frame;
        }
      } else if (pendingFrame || frame !== visibleFrame) return;
      if (refreshTimer) return;
      status.textContent = timestamp() + (failed
        ? ' · certaines tuiles sont indisponibles'
        : ' · heure de Paris');
    }));
    pendingFrame = frame;
    layer.addTo(map);
  }

  function render() {
    if (!toggle.checked) return;
    if (!day.value || !day.validity.valid) {
      discardPendingFrame();
      stop();
      status.textContent = 'Choisir une date entre 2000 et 2099.';
      return;
    }
    if (map.getZoom() < 12) {
      discardPendingFrame();
      visibleFrame?.layer.remove();
      visibleFrame = null;
      status.textContent = 'Zoome au niveau 12 pour calculer les ombres.';
      return;
    }
    const url = `/solar/{z}/{x}/{y}/${day.value}/${Number(time.value)}.png?v=3`;
    if (url === pendingFrame?.url) return;
    discardPendingFrame();
    if (url === visibleFrame?.url) status.textContent = timestamp() + ' · heure de Paris';
    else loadFrame(url);
  }
  function cancelScheduledRender() {
    clearTimeout(refreshTimer);
    refreshTimer = null;
  }

  function scheduleRender() {
    refreshTimer = setTimeout(() => {
      refreshTimer = null;
      render();
    }, 160);
  }

  function followProfile(date, minute) {
    if (!toggle.checked || date < day.min || date > day.max) return;
    stop();
    const frameMinute = Math.floor(minute / 5) * 5;
    const dateChanged = day.value !== date;
    if (!dateChanged && Number(time.value) === frameMinute) return;
    setSelection(date, frameMinute);
    if (dateChanged) updateSunEvents();
    else updateSunDirection();
    status.textContent = timestamp() + ' · actualisation…';
    if (!refreshTimer) scheduleRender();
  }

  toggle.addEventListener('change', () => {
    cancelScheduledRender();
    control.hidden = !toggle.checked;
    document.body.classList.toggle('solar-active', toggle.checked);
    stop();
    updateSunDirection();
    if (toggle.checked) render();
    else {
      discardPendingFrame();
      visibleFrame?.layer.remove();
      visibleFrame = null;
    }
  });
  bind(change => {
    if (change.startsWith('date')) updateSunEvents();
    else updateSunDirection();
    if (change.endsWith('input')) {
      status.textContent = timestamp() + ' · actualisation…';
      cancelScheduledRender();
      scheduleRender();
    } else {
      cancelScheduledRender();
      render();
    }
  }, () => !pendingFrame && map.getZoom() >= 12);
  map.on('moveend', () => { updateSunEvents(); updateSunDirection(); });
  map.on('resize', positionSunDirection);
  map.on('zoomend', render);
  if (viewParams.get('solar') === '1') toggle.click();
  return {followProfile};
})();
