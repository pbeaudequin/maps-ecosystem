'use strict';

// Terrain inspection uses waypoint A as its measurement origin.
const finePointer = matchMedia('(hover: hover) and (pointer: fine)').matches;
const elevationCache = new Map();
let inspected = map.getCenter();
let inspectedElevation = {state:'loading'};
let originElevation = {state:'loading'};
let pointerPixel = null;
let elevationTimer;
let elevationRequest;
let originRequest;
let originTimer;
let inspectionVersion = 0;
let originVersion = 0;
let origin = null;
const originLine = L.polyline([], {color:'#7140b6', weight:2, dashArray:'5 7', interactive:false}).addTo(map);

function positionText(point) {
  return `${Math.abs(point.lat).toFixed(5)}° ${point.lat >= 0 ? 'N' : 'S'} · ${Math.abs(point.lng).toFixed(5)}° ${point.lng >= 0 ? 'E' : 'O'}`;
}
function distanceText(metres) {
  return metres < 1000 ? `${Math.round(metres)} m` : `${(metres / 1000).toFixed(metres < 10000 ? 2 : 1)} km`;
}
function altitudeText(result) {
  if (result.state !== 'ready') return '';
  if (result.value === null) return 'hors couverture';
  return `${Math.round(result.value)} m`;
}
function renderInspection() {
  $('elevation').classList.toggle('altitude-loading', inspectedElevation.state !== 'ready');
  $('elevation').textContent = `Alt. ${altitudeText(inspectedElevation)}`;
  if (inspectedElevation.state !== 'ready') $('elevation').setAttribute('aria-label', 'Altitude en cours de chargement');
  else $('elevation').removeAttribute('aria-label');
  $('origin-readout').hidden = !origin;
  if (!origin) return;
  const horizontal = distanceText(map.distance(inspected, origin));
  const vertical = inspectedElevation.state === 'ready' && originElevation.state === 'ready' && inspectedElevation.value !== null && originElevation.value !== null
    ? `${inspectedElevation.value - originElevation.value >= 0 ? '+' : ''}${Math.round(inspectedElevation.value - originElevation.value)} m`
    : '—';
  $('origin-readout').textContent = `Depuis ${origin.name} ↔ ${horizontal} · Δh ${vertical}`;
  originLine.setLatLngs([origin, inspected]);
}
async function fetchElevation(point, signal) {
  const key = `${point.lat.toFixed(5)},${point.lng.toFixed(5)}`;
  if (elevationCache.has(key)) return elevationCache.get(key);
  const response = await fetch(`/elevation?lat=${encodeURIComponent(point.lat.toFixed(5))}&lon=${encodeURIComponent(point.lng.toFixed(5))}`, {signal, headers:{'Accept':'application/json'}});
  if (response.status === 401) location.reload();
  if (!response.ok) throw Error('Elevation unavailable');
  const data = await response.json();
  const value = Number.isFinite(data.elevation_m) ? data.elevation_m : null;
  elevationCache.set(key, value);
  return value;
}
function loadInspectedElevation(point, version, delay) {
  elevationTimer = setTimeout(async () => {
    elevationRequest = new AbortController();
    try {
      const value = await fetchElevation(point, elevationRequest.signal);
      if (version === inspectionVersion) inspectedElevation = {state:'ready', value};
    } catch (error) {
      if (version === inspectionVersion && error.name !== 'AbortError') loadInspectedElevation(point, version, 30000);
    }
    if (version === inspectionVersion) renderInspection();
  }, delay);
}
function inspect(point) {
  inspected = point;
  inspectionVersion++;
  const version = inspectionVersion;
  clearTimeout(elevationTimer);
  elevationRequest?.abort();
  inspectedElevation = {state:'loading'};
  renderInspection();
  loadInspectedElevation(point, version, 600);
}
function loadOriginElevation(point, version) {
  originRequest = new AbortController();
  fetchElevation(point, originRequest.signal).then(value => {
    if (version === originVersion) originElevation = {state:'ready', value};
  }).catch(error => {
    if (version === originVersion && error.name !== 'AbortError') originTimer = setTimeout(() => loadOriginElevation(point, version), 30000);
  }).finally(() => { if (version === originVersion) renderInspection(); });
}
function syncMeasurementOrigin() {
  const point = window.getSectionPlaces().a;
  if (point && origin && point.id === origin.id && point.lat === origin.lat && point.lng === origin.lng) {
    origin.name = point.name;
    renderInspection();
    return;
  }
  clearTimeout(originTimer);
  originRequest?.abort();
  originVersion++;
  origin = point ? {...point} : null;
  if (!origin) {
    originLine.setLatLngs([]);
    renderInspection();
    return;
  }
  const version = originVersion;
  originElevation = {state:'loading'};
  renderInspection();
  loadOriginElevation(origin, version);
}
window.addEventListener('waypointschange', syncMeasurementOrigin);
syncMeasurementOrigin();
if (finePointer) {
  map.on('mousemove', event => {
    pointerPixel = event.containerPoint;
    inspect(event.latlng);
  });
  map.getContainer().addEventListener('mouseleave', () => {
    pointerPixel = null;
    inspect(map.getCenter());
  });
}
map.on('move', () => inspect(pointerPixel ? map.containerPointToLatLng(pointerPixel) : map.getCenter()));
inspect(inspected);

let placingWaypoints = false;
let movingWaypoint = null;
function setWaypointPlacement(active) {
  if (!active) activeWaypointTraceId = null;
  placingWaypoints = active;
  movingWaypoint = null;
  $('waypoint-done').hidden = !active;
  $('waypoint-done').textContent = 'Placement · Échap ×';
  if (active) {
    if (editingTrace) setTraceEditing(false);
    closeTools();
    map.doubleClickZoom.disable();
  } else {
    map.doubleClickZoom.enable();
  }
}
function startWaypointMove(point) {
  setWaypointPlacement(false);
  if (editingTrace) setTraceEditing(false);
  movingWaypoint = point;
  $('waypoint-done').hidden = false;
  $('waypoint-done').textContent = 'Déplacement · Échap ×';
  closeTools();
  map.closePopup();
  map.doubleClickZoom.disable();
  notice('Cliquez sur la nouvelle position du point. Échap pour annuler.');
}
$('waypoint-done').onclick = () => setWaypointPlacement(false);
document.addEventListener('keydown', event => {
  if (event.isComposing) return;
  if (event.key === 'Escape' && (placingWaypoints || movingWaypoint)) {
    event.preventDefault();
    setWaypointPlacement(false);
    return;
  }
});
