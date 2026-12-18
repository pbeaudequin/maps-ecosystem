'use strict';
const $ = id => document.getElementById(id);
const franceBounds = [[41.2, -5.5], [51.3, 10.0]];
const viewParams = new URLSearchParams(location.search);
const viewKeys = ['lat', 'lon', 'z'];
let sharedView = null;
if (viewKeys.every(key => viewParams.getAll(key).length === 1 && viewParams.get(key).trim())) {
  const lat = Number(viewParams.get('lat'));
  const lon = Number(viewParams.get('lon'));
  const zoom = Number(viewParams.get('z'));
  if (Number.isFinite(lat) && Math.abs(lat) <= 90 && Number.isFinite(lon) && Math.abs(lon) <= 180 && Number.isInteger(zoom) && zoom >= 3 && zoom <= 18) sharedView = {lat, lon, zoom};
}
const map = L.map('map', {zoomControl:false, attributionControl:false, minZoom:3, maxZoom:18, keyboardPanDelta:240});
// Keep map geometry and altitude curves on the same per-trace visibility state.
const hiddenMapTraces = new Set();
window.isMapTraceVisible = id => !hiddenMapTraces.has(id);
function applyMapTraceVisibility(layer) {
  const id = layer.options?.mapTraceId;
  if (!id) return;
  const visible = window.isMapTraceVisible(id), element = layer.getElement?.();
  if (element) element.style.display = visible ? '' : 'none';
  if (!visible) {layer.closeTooltip?.();layer.closePopup?.();}
}
window.setMapTraceVisible = (id, visible) => {
  if (window.isMapTraceVisible(id) === visible) return;
  if (visible) hiddenMapTraces.delete(id); else hiddenMapTraces.add(id);
  map.eachLayer(layer => {if (layer.options?.mapTraceId === id) applyMapTraceVisibility(layer);});
  window.dispatchEvent(new CustomEvent('tracevisibilitychange', {detail:{id, visible}}));
};
map.on('layeradd', event => applyMapTraceVisibility(event.layer));
const arrowDirections = {ArrowLeft:[-1,0], ArrowRight:[1,0], ArrowUp:[0,-1], ArrowDown:[0,1]};
document.addEventListener('keydown', event => {
  if (event.isComposing || !arrowDirections[event.key] || event.ctrlKey) return;
  if (event.target.isContentEditable || event.target.closest?.('input, textarea, select')) return;
  const [x, y] = arrowDirections[event.key];
  if (event.shiftKey && (event.altKey || event.metaKey)) {
    event.preventDefault();
    const size = map.getSize();
    const fraction = event.metaKey ? 1/2 : 1/3;
    map.panBy([x * size.x * fraction, y * size.y * fraction]);
  } else if (event.shiftKey && map.getContainer().contains(event.target)) {
    event.preventDefault();
    event.stopImmediatePropagation();
    map.panBy([x * 480, y * 480]);
  }
});
if (sharedView) map.setView([sharedView.lat, sharedView.lon], sharedView.zoom);
else {
  map.fitBounds(franceBounds);
  if (map.getSize().x >= 1000) {
    map.setZoom(Math.min(map.getZoom() + 1, 7));
  }
}
function updateWeatherLink() {
  const center = map.wrapLatLng(map.getCenter());
  const params = new URLSearchParams({
    lat: center.lat.toFixed(5), lon: center.lng.toFixed(5), z: map.getZoom(),
  });
  $('weather-nav').href = '/meteo?' + params;
  $('horizon-nav').href = (window.horizonOrigin || 'http://localhost:18081').replace(/\/$/, '') + '/?' + params;
}
map.on('moveend zoomend', updateWeatherLink);
updateWeatherLink();
map.getContainer().tabIndex = 0;
map.whenReady(() => requestAnimationFrame(() => map.getContainer().focus({preventScroll:true})));
L.control.scale({imperial:false, position:'bottomleft'}).addTo(map);
const options = {minZoom:3,maxZoom:18,maxNativeZoom:16,updateWhenIdle:true,keepBuffer:1};
const initialSlopeOpacity = 0.4;
const initialTopoReadiness = window.topoReadiness;
const initialTopoReady = new Set(initialTopoReadiness?.ready || []);
const topoQueue = [];
let activeTopoRequests = 0;
let firstTopoDetailPainted = false;
let topoConcurrency = sharedView?.zoom >= 15 ? 4 : Infinity;
let initialReadinessActive = Boolean(initialTopoReadiness);
map.once('movestart', () => {
  initialReadinessActive = false;
  topoConcurrency = Infinity;
  drainTopoQueue();
});
function drainTopoQueue() {
  while (activeTopoRequests < topoConcurrency && topoQueue.length) {
    const task = topoQueue.shift();
    if (task.canvas._retired) continue;
    activeTopoRequests++;
    task.run().finally(() => { activeTopoRequests--; drainTopoQueue(); });
  }
}
const ProgressiveTiles = L.TileLayer.extend({
  createTile(coords, done) {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 256;
    const context = canvas.getContext('2d');
    const parentZoom = Math.min(coords.z, 11);
    const factor = 2 ** (coords.z - parentZoom);
    const parentX = Math.floor(coords.x / factor);
    const parentY = Math.floor(coords.y / factor);
    let complete = false;
    let quality = 0;
    let startFull = () => {};
    const ready = error => { if (!complete) { complete = true; done(error, canvas); } };
    const preview = new Image();
    preview.onload = () => {
      if (canvas._retired || quality > 0) return;
      const size = 256 / factor;
      context.drawImage(preview, (coords.x % factor) * size, (coords.y % factor) * size,
                        size, size, 0, 0, 256, 256);
      quality = 1;
      ready(null);
    };
    preview.onerror = () => {}; // Full detail still loads without a local parent.
    preview.src = `/preview/${parentZoom}/${parentX}/${parentY}.jpg`;
    let intermediate;
    if (coords.z >= 15) {
      intermediate = new Image();
      intermediate.onload = () => {
        if (canvas._retired || quality >= 2) return;
        context.drawImage(intermediate, (coords.x % 2) * 128, (coords.y % 2) * 128,
                          128, 128, 0, 0, 256, 256);
        quality = 2;
        ready(null);
        startFull();
      };
      intermediate.onerror = () => startFull();
    }
    const full = new Image();
    full.onload = () => {
      requestAnimationFrame(() => requestAnimationFrame(() => {
        if (!canvas._retired && !firstTopoDetailPainted) {
          firstTopoDetailPainted = true;
          performance.mark('maps:topo:first-detail');
        }
        // Prioritize central tiles only until the first detail can paint.
        topoConcurrency = Infinity;
        canvas._finishFull?.();
        drainTopoQueue();
      }));
      if (canvas._retired) return;
      quality = 3;
      // The detailed tile owns coverage. A coarse preview may extend beyond it.
      context.clearRect(0, 0, 256, 256);
      context.drawImage(full, 0, 0);
      const pixels = context.getImageData(0, 0, 256, 256).data;
      if (pixels.some((alpha, index) => (index & 3) === 3 && alpha < 255)) {

      }
      ready(null);
      this.fire('detailready', {coords});
    };
    full.onerror = () => {
      canvas._finishFull?.();
      if (canvas._retired) return;
      if (!complete) ready(new Error('Tuile indisponible'));
      else this.fire('detailerror', {coords});
    };
    let fullStarted = false;
    startFull = () => {
      if (fullStarted || canvas._retired) return;
      fullStarted = true;
      clearTimeout(canvas._fullTimer);
      topoQueue.push({canvas, run: () => new Promise(resolve => {
        canvas._finishFull = resolve;
        full.src = this.getTileUrl(coords) + '&fallback=osm';
      })});
      drainTopoQueue();
    };
    if (intermediate) {
      const startIntermediate = () => {
        intermediate.src = `/tiles/topo/${coords.z - 1}/${Math.floor(coords.x / 2)}/${Math.floor(coords.y / 2)}.png?v=${encodeURIComponent(window.tileEdition||'')}`;
        canvas._fullTimer = setTimeout(startFull, 700);
      };
      const bounds = initialTopoReadiness?.bounds;
      const known = initialReadinessActive && initialTopoReadiness?.z === coords.z && bounds &&
        coords.x >= bounds[0] && coords.y >= bounds[1] && coords.x <= bounds[2] && coords.y <= bounds[3];
      if (known) {
        if (initialTopoReady.has(`${coords.x}:${coords.y}`)) startFull();
        else startIntermediate();
      } else {
        // Keep the existing fallback for subsequent pans and unusually wide views.
        const controller = new AbortController();
        canvas._readyController = controller;
        fetch(`/ready/${coords.z}/${coords.x}/${coords.y}`, {cache:'no-store', signal:controller.signal})
          .then(response => response.ok ? response.json() : Promise.reject())
          .then(result => {
            if (canvas._retired) return;
            if (result.ready) startFull();
            else startIntermediate();
          })
          .catch(() => { if (!canvas._retired) startFull(); });
      }
    } else startFull();
    canvas._images = [preview, intermediate, full].filter(Boolean);
    return canvas;
  }
});
const base = new ProgressiveTiles('/tiles/topo/{z}/{x}/{y}.png?v='+encodeURIComponent(window.tileEdition||''), {...options,attribution:'© IGN · <a href="https://www.ign.es/" target="_blank" rel="noopener">CC BY 4.0 ign.es</a> · <a href="https://igmi.esercito.difesa.it/" target="_blank" rel="noopener" title="IGM basemap; national boundary: Istat">IGM / Istat · CC BY 4.0</a> · © swisstopo · <a href="https://basemap.at/" target="_blank" rel="noopener">Data source: basemap.at</a> · <a href="'+(window.tilesOrigin || 'http://localhost:18082')+'/notices/licence" target="_blank" rel="noopener">Sorbetto · OSM contributors</a> · alt. <a href="https://doi.org/10.13127/tinitaly/1.1" title="Tarquini et al. (2023), TINITALY/1.1, INGV, CC BY 4.0" target="_blank" rel="noopener">TINITALY/1.1 · INGV</a>'});
base.on('tileunload', event => {
  event.tile._retired = true;
  event.tile._finishFull?.();
  clearTimeout(event.tile._fullTimer);
  event.tile._readyController?.abort();
  for (const image of event.tile._images || []) image.src = '';
});
// Tile overlays stay below Leaflet's vector overlay pane (400).
map.createPane('topoProductPane');
map.getPane('topoProductPane').style.zIndex = 251;
// Keep slow overlays from occupying every connection ahead of the base map.
const slopeQueue = [];
let activeSlopeRequests = 0;
function drainSlopeQueue() {
  while (activeSlopeRequests < 4 && slopeQueue.length) {
    const task = slopeQueue.shift();
    if (task.image._retired) continue;
    activeSlopeRequests++;
    task.run().finally(() => { activeSlopeRequests--; drainSlopeQueue(); });
  }
}
const snowQueue = [];
let activeSnowRequests = 0;
function drainSnowQueue() {
  while(activeSnowRequests<2 && snowQueue.length) {
    const task=snowQueue.shift();
    if(task.image._retired)continue;
    activeSnowRequests++;
    task.run().finally(()=>{activeSnowRequests--;drainSnowQueue();});
  }
}
const RetryTileLayer = L.TileLayer.extend({
  createTile(coords, done) {
    const image = document.createElement('img');
    image.alt = '';
    image.setAttribute('role', 'presentation');
    const url = this.getTileUrl(coords);
    let attempt = 0;
    image.onload = () => {
      URL.revokeObjectURL(image._objectUrl);
      image._objectUrl = null;
      if (!image._retired) done(null, image);
    };
    image.onerror = () => {
      if (image._objectUrl) URL.revokeObjectURL(image._objectUrl);
      image._objectUrl = null;
      if (!image._retired) done(new Error('Tuile de pentes indisponible'), image);
    };
    const enqueue = () => {
      if (image._retired) return;
      const queue = this.options.snowRequests ? snowQueue : slopeQueue;
      queue.push({image, run: async () => {
        const controller = new AbortController();
        image._requestController = controller;
        try {
          const response = await fetch(url, {signal:controller.signal});
          if (!response.ok) {
            if (attempt === 0 && (response.status === 429 || response.status >= 500)) {
              attempt++;
              const retryAfter = response.headers.get('Retry-After');
              const seconds = Number(retryAfter);
              const delay = retryAfter && Number.isFinite(seconds)
                ? seconds * 1000 : Date.parse(retryAfter) - Date.now();
              image._retryTimer = setTimeout(enqueue, Math.max(3000, Number.isFinite(delay) ? delay : 3000));
              await response.body?.cancel();
              return;
            }
            throw new Error('HTTP '+response.status);
          }
          image._snowDepthDate = response.headers.get('X-Snow-Depth-Date');
          const blob = await response.blob();
          if (image._retired) return;
          image._objectUrl = URL.createObjectURL(blob);
          image.src = image._objectUrl;
        } catch (error) {
          if (!image._retired && error.name !== 'AbortError') done(error, image);
        }
      }});
      if(this.options.snowRequests)drainSnowQueue();else drainSlopeQueue();
    };
    enqueue();
    return image;
  }
});

const product = new RetryTileLayer('/tiles/topo-slopes-full/{z}/{x}/{y}.png?v='+encodeURIComponent(window.tileEdition||''), {...options,opacity:initialSlopeOpacity,pane:'topoProductPane'});
map.createPane('athmPane');
map.getPane('athmPane').style.zIndex = 300;
const athm = L.tileLayer('/tiles/athm/{z}/{x}/{y}.png', {
  minZoom:4,maxZoom:18,maxNativeZoom:15,updateWhenIdle:true,keepBuffer:1,
  bounds:[[43.487,4.972],[46.506,9.007]],pane:'athmPane',
  attribution:'<a href="https://wiki.skitourenguru.com/de/articles/a0029.html" target="_blank" rel="noopener">© Skitourenguru · ATHM</a>'
});
$('athm-toggle').addEventListener('change', event => {
  if (event.target.checked) athm.addTo(map);
  else map.removeLayer(athm);
  $('athm-opacity-control').hidden = !event.target.checked;
  $('athm-legend').hidden = !event.target.checked;
  window.dispatchEvent(new Event('athmvisibilitychange'));
});
$('athm-opacity').addEventListener('input', event => {
  const value = Number(event.target.value);
  athm.setOpacity(value / 100);
  $('athm-opacity-value').value = `${value} %`;
  event.target.setAttribute('aria-valuetext', `${value} %`);
});
map.createPane('referenceLayersPane');
map.getPane('referenceLayersPane').style.zIndex = 320;
map.createPane('radarPane');
map.getPane('radarPane').style.zIndex = 310;
map.createPane('snowPane');
map.getPane('snowPane').style.zIndex = 315;
map.getPane('snowPane').style.pointerEvents = 'none';
const radarToggle = $('radar-toggle');
const radarStatus = $('radar-status');
const radarOpacity = $('radar-opacity');
const radarCursorOverlay = $('radar-cursor-overlay');
const radarCursorHistogram = $('radar-cursor-histogram');
const radarCursorHistogramContext = radarCursorHistogram.getContext('2d');
const radarChartScaleMax = $('radar-chart-scale-max');
const radarChartScaleMid = $('radar-chart-scale-mid');
const radarChartCumulativeMax = $('radar-chart-cumulative-max');
const radarChartCumulativeMid = $('radar-chart-cumulative-mid');
const radarChartPeriod = $('radar-chart-period');
const radarChartTotal = $('radar-chart-total');
const radarChartLoading = $('radar-chart-loading');
const radarChartXAxis = $('radar-chart-x-axis');
const radarChartCoverage = $('radar-chart-coverage');
const radarCursorLocation = $('radar-cursor-location');
const radarPeriodControl = $('radar-period-control');
const radarPeriodCoverage = $('radar-period-coverage');
const radarPeriods = radarPeriodSlider((seconds, label) => {
  if (radarRangePeriodWindows[seconds]) applyRadarPeriod(seconds, label);
  else updateRadarPeriodControls();
});
const radarLegendBar = $('radar-legend-bar');
const radarLegendTicks = $('radar-legend-ticks');
const radarLegendUnit = $('radar-legend-unit');
let radarRangePeriodWindows = {};
let radarPeriodAppliedKey = '';
let radarPeriodSeconds = 86400;
let radarPeriodLabel = '1j';
let radarMode = 'range';
let radarStatusTimer = null;
let radarPointTimer = null;
let radarPointPending = false;
let radarPointHistoryReady = false;
let radarPointerLocation = null;
let radarPointerIsCenter = false;
let radarPointData = [];
let radarChartNow = Date.now();
let radarModelData = {frames:[], phases:{}};
let radarModelKey = "";
const radarModelCache = new Map();
let radarModelFlight = false;
let radarModelFlightKey = '';
let radarModelQueued = null;
let radarModelRetry = null;
let radarModelIdleTimer = null;
let radarPointerUpdatedAt = 0;
let radarModelFailureCount = 0;
const radarModelIdleMs = 600;
let radarPointCoverageHours = 0;
let radarPointPeriodHours = 24;
let radarPointPeriodStart = '';
let radarPointPeriodEnd = '';
const radarPointCache = new Map();
let radarTileUrl = '/tiles/radar/{z}/{x}/{y}.png?v=latest';
const radarInstantStops = [[0.01,'#b7e9ff'],[0.1,'#68beff'],[0.25,'#187df2'],[0.5,'#00bfb1'],[1,'#25c249'],[2,'#eede1f'],[5,'#ff941a'],[10,'#ee3627'],[20,'#bf1f91']];
const snowDepthToggle = $('snow-depth-toggle');
const snowDepthLegend = $('snow-depth-legend');
const snowDepthStatus = $('snow-depth-status');
const snowDepthColors = radarInstantStops.map(([, color]) => color);
$('snow-depth-colors').style.background = 'linear-gradient(90deg,' +
  snowDepthColors.map((color, i) => `${color} ${100*i/9}% ${100*(i+1)/9}%`).join(',') + ')';
map.createPane('snowDepthPane').style.zIndex = 330;
const snowDepthLayer = new RetryTileLayer('/tiles/snow-depth/{z}/{x}/{y}.png', {
  minZoom: 7, maxNativeZoom: 10, maxZoom: 20, pane: 'snowDepthPane', snowRequests: true,
  bounds: [[43.35, 4.55], [46.65, 8.00]],
  attribution: 'Neige estimée © Météo-France · relief Mapzen Terrain Tiles',
});
snowDepthLayer.on('loading', () => {
  snowDepthStatus.textContent = 'Chargement du calque…';
});
snowDepthLayer.on('tileerror', () => {
  snowDepthStatus.textContent = 'Certaines zones sont momentanément indisponibles.';
});
snowDepthLayer.on('tileload', ({tile}) => {
  const day = tile._snowDepthDate;
  if (day) snowDepthStatus.textContent = 'Simulation du ' +
    new Intl.DateTimeFormat('fr-FR', {timeZone:'UTC'}).format(new Date(day)) +
    ' · pas de couleur hors neige estimée ou couverture';
});
snowDepthToggle.addEventListener('change', () => {
  snowDepthLegend.hidden = !snowDepthToggle.checked;
  if (snowDepthToggle.checked) snowDepthLayer.addTo(map);
  else snowDepthLayer.remove();
});

const radarRangeStopSets = [
  [10800,[[0.05,'#b7e9ff'],[0.1,'#68beff'],[0.5,'#187df2'],[1,'#00bfb1'],[2,'#25c249'],[5,'#eede1f'],[10,'#ff941a'],[20,'#ee3627'],[40,'#bf1f91']]],
  [86400,[[0.1,'#b7e9ff'],[1,'#68beff'],[5,'#187df2'],[10,'#00bfb1'],[20,'#25c249'],[50,'#eede1f'],[100,'#ff941a'],[200,'#ee3627'],[400,'#bf1f91']]],
  [604800,[[0.1,'#b7e9ff'],[1,'#68beff'],[5,'#187df2'],[10,'#00bfb1'],[20,'#25c249'],[50,'#eede1f'],[100,'#ff941a'],[200,'#ee3627'],[400,'#bf1f91']]],
  [2592000,[[0.1,'#b7e9ff'],[5,'#68beff'],[20,'#187df2'],[50,'#00bfb1'],[100,'#25c249'],[200,'#eede1f'],[400,'#ff941a'],[800,'#ee3627'],[1600,'#bf1f91']]],
  [Infinity,[[1,'#b7e9ff'],[10,'#68beff'],[50,'#187df2'],[100,'#00bfb1'],[250,'#25c249'],[500,'#eede1f'],[1000,'#ff941a'],[2000,'#ee3627'],[4000,'#bf1f91']]],
];
const radar = L.tileLayer('/tiles/radar/{z}/{x}/{y}.png?v=latest', {
  minZoom:3,maxZoom:18,maxNativeZoom:12,updateWhenIdle:true,keepBuffer:1,
  opacity:0.75,pane:'radarPane',
  attribution:'<a href="https://meteofrance.com/" target="_blank" rel="noopener">© Météo-France · radar, pluie des 5 dernières minutes</a>',
});
let radarPacaRangeTileUrl = '';
const radarPacaRange = L.tileLayer('/tiles/radar-range/{z}/{x}/{y}.png?source=paca&from=2000-01-01T00%3A00%3A00Z&to=2000-01-01T00%3A00%3A00Z', {
  minZoom:3,maxZoom:18,maxNativeZoom:12,updateWhenIdle:true,keepBuffer:1,
  opacity:0.75,pane:'radarPane',
});
// Render symbols at the actual zoom through z16; z17–18 magnify the last native tiles.
const radarSnow = new RetryTileLayer('/tiles/snow-range/{z}/{x}/{y}.png', {
  snowRequests:true,
  minZoom:3,maxZoom:18,maxNativeZoom:16,updateWhenIdle:true,keepBuffer:1,
  opacity:0.75,pane:'snowPane',
});
let radarSnowTileUrl = '';
radarSnow.on('tileunload',event=>{
  event.tile._retired=true;
  clearTimeout(event.tile._retryTimer);
  event.tile._requestController?.abort();
  if(event.tile._objectUrl)URL.revokeObjectURL(event.tile._objectUrl);
});
function radarColorForAmount(amount) {
  if (amount <= 0) return 'transparent';
  const stops = radarInstantStops;
  const value = Math.log10(Math.max(amount, stops[0][0]));
  for (let index = 1; index < stops.length; index++) {
    if (amount <= stops[index][0]) {
      const left = stops[index - 1], right = stops[index];
      const part = (value - Math.log10(left[0])) / (Math.log10(right[0]) - Math.log10(left[0]));
      const rgb = left[1].slice(1).match(/.{2}/g).map(channel => parseInt(channel, 16));
      const next = right[1].slice(1).match(/.{2}/g).map(channel => parseInt(channel, 16));
      return `rgb(${rgb.map((channel, i) => Math.round(channel + (next[i] - channel) * part)).join(',')})`;
    }
  }
  return stops[stops.length - 1][1];
}
function formatRadarDuration(hours) {
  const unit = hours >= 48 ? 'j' : 'h';
  const value = unit === 'j' ? hours/24 : hours;
  return `${value.toLocaleString('fr-FR',{maximumFractionDigits:1})} ${unit}`;
}
function drawRadarMissing(context,left,right,height) {
  if(right<=left)return;
  context.save();context.beginPath();context.rect(left,0,right-left,height);context.clip();
  context.fillStyle='#ffffff08';context.fillRect(left,0,right-left,height);
  context.strokeStyle='#ffffff20';context.lineWidth=1;
  for(let x=left-height;x<right;x+=8){context.beginPath();context.moveTo(x,height);context.lineTo(x+height,0);context.stroke();}
  if(right-left>75){context.fillStyle='#c5c8c6';context.font='9px system-ui';context.textAlign='center';context.fillText('Sans données',(left+right)/2,height/2);}
  context.restore();
}
function radarChartCeiling(value) {
  const target = Math.max(0.1, value) * 1.1;
  const magnitude = 10 ** Math.floor(Math.log10(target));
  return [1, 2, 2.5, 5, 10].map(step => step * magnitude).find(step => step >= target) || 10 * magnitude;
}
function formatRadarChartTime(timestamp, includeDate) {
  const options = includeDate
    ? {day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',timeZone:'Europe/Paris'}
    : {hour:'2-digit',minute:'2-digit',timeZone:'Europe/Paris'};
  return new Intl.DateTimeFormat('fr-FR', options).format(new Date(timestamp));
}
// Align ticks to Paris civil hours, independently of the data's minute offset.
function radarTimeAxis(start, end, width) {
  const hourMs = 3600000;
  const sparseDates = (end-start)/86400000 > width/64;
  const desiredHours = (end-start) / hourMs * (sparseDates ? 80 : 50) / width;
  const step = [1,2,3,6,12,24].find(value => value >= desiredHours) || 24;
  const dayStep = Math.max(1, Math.ceil(desiredHours / 24));
  const clock = new Intl.DateTimeFormat('en-GB', {timeZone:'Europe/Paris',hour:'2-digit'});
  const date = new Intl.DateTimeFormat('fr-FR', {timeZone:'Europe/Paris',weekday:'short',day:'2-digit',month:'short'});
  const dateLabel = time => date.format(time).toUpperCase();
  const days = [{start, end, label:dateLabel(start)}];
  const ticks = [];
  let dayIndex = 0;
  for(let time = Math.ceil(start/hourMs)*hourMs; time <= end; time += hourMs) {
    const hour = Number(clock.format(time));
    if(hour === 0 && time > start && time < end) {
      days[days.length-1].end = time;
      days.push({start:time, end, label:dateLabel(time)});
      dayIndex++;
    }
    if(hour % step === 0 && (step < 24 || dayIndex % dayStep === 0))
      ticks.push({time, label:`${String(hour).padStart(2,'0')}h`, date:dateLabel(time)});
  }
  return {ticks, days};
}
function renderRadarTimeAxis(start, end, width, context, height) {
  const {ticks, days} = radarTimeAxis(start, end, width);
  const position = time => (time-start)/(end-start)*100;
  const hours = document.createElement('div');
  hours.className = 'radar-chart-hours';
  const dates = document.createElement('div');
  dates.className = 'radar-chart-dates';
  const label = (parent, text, left, className='') => {
    const item = document.createElement('span');
    item.textContent = text;
    item.className = className;
    item.style.left = `${left}%`;
    parent.append(item);
    return item;
  };
  ticks.forEach(tick => {
    const left = position(tick.time);
    // Keep labels inside the plot without moving their actual tick marks.
    const item = label(hours,tick.label,left);
    item.style.left = `clamp(14px, ${left}%, calc(100% - 14px))`;
    label(hours,'',left,'radar-chart-tick');
  });
  const sparseDates = (end-start)/86400000 > width/64;
  if(sparseDates) {
    let previousRight = -Infinity;
    ticks.forEach(tick => {
      const left = position(tick.time);
      const center = Math.max(36,Math.min(width-36,left/100*width));
      if(center-36 < previousRight+4)return;
      const item = label(dates,tick.date,left);
      item.style.left = `clamp(36px, ${left}%, calc(100% - 36px))`;
      previousRight = center+36;
    });
  } else {
    days.forEach(day => {
      const item = label(dates,day.label,position(day.start),'radar-chart-day');
      item.style.width = `${position(day.end)-position(day.start)}%`;
      item.title = day.label;
    });
  }
  const guides = sparseDates ? ticks.map(tick=>tick.time) : days.slice(1).map(day=>day.start);
  guides.filter(time=>time>start && time<end).forEach(time => {
    const left = position(time);
    label(radarChartXAxis,'',left,'radar-chart-midnight');
    // Canvas guide and date separator share exactly the same timestamp.
    context.strokeStyle = '#ffffff55'; context.lineWidth = 1;
    context.beginPath();context.moveTo(left/100*width,0);context.lineTo(left/100*width,height);context.stroke();
  });
  radarChartXAxis.append(hours,dates);
}
function radarForecastVisible() {
  return (radarPointPeriodHours || 24) <= 24;
}
function radarPrecipitationValues() {
  const observed = radarPointData.map(item => {
    const duration = Number(item.period_minutes || 60) * 60000;
    const nominalEnd = Date.parse(item.time) + (radarPointPeriodStart ? 0 : duration);
    const end = item.coverage_end ? Date.parse(item.coverage_end) : nominalEnd;
    const start = item.coverage_start ? Date.parse(item.coverage_start) : nominalEnd-duration;
    const phase = radarModelData.phases?.[new Date(end).toISOString().replace('.000Z','Z')];
    const radarMm = Number(item.mm) || 0;
    const snowMm = item.snow_available ? Number(item.snow_mm) || 0 :
      Number.isFinite(phase) ? radarMm * phase : 0;
    return {...item, radar_mm:radarMm, mm:item.snow_available ? Math.max(radarMm,snowMm) : radarMm,
      start, end, snow_mm:snowMm,
      phaseKnown:item.snow_available || Number.isFinite(phase) || radarMm === 0, kind:'observed'};
  });
  if (!radarForecastVisible()) return observed;
  return [...observed, ...(radarModelData.frames || []).map(item => ({...item,
    start:Date.parse(item.time)-Number(item.period_minutes)*60000, end:Date.parse(item.time), phaseKnown:true}))];
}
async function loadRadarModel(latlng, key) {
  if (!radarForecastVisible()) return;
  if(!radarToggle.checked || key !== radarPointRequestKey(radarPointerLocation || latlng))return;
  const remaining = radarModelIdleMs - (performance.now() - radarPointerUpdatedAt);
  if(remaining > 0) {
    if(radarModelIdleTimer !== null)clearTimeout(radarModelIdleTimer);
    radarModelIdleTimer = setTimeout(() => {
      radarModelIdleTimer = null;
      loadRadarModel(latlng,key);
    }, remaining);
    return;
  }
  if(!radarModelFlight && Date.now()-radarChartNow > 60000)radarChartNow=Date.now();
  const current = () => radarToggle.checked && key === radarModelKey &&
    key === radarPointRequestKey(radarPointerLocation || latlng);
  radarModelKey = key;
  const cached = radarModelCache.get(key);
  if(cached && Date.now()-cached.storedAt < 300000) {
    radarModelData = cached.data; drawRadarHistogram(); return;
  }
  if(radarModelFlight) {
    if(key === radarModelFlightKey)return;
    radarModelQueued = {latlng, key};
    radarModelData = {frames:[], phases:{}, status:'loading'};
    drawRadarHistogram(); return;
  }
  if(radarModelRetry !== null) clearTimeout(radarModelRetry);
  radarModelFlight = true;
  radarModelFlightKey = key;
  radarModelData = {frames:[], phases:{}, status:'loading'};
  drawRadarHistogram();
  const query = new URLSearchParams({lat:latlng.lat, lon:latlng.lng});
  const read = async parameters => {
    const response = await fetch(`/precipitation/point?${parameters}`, {cache:'no-store'});
    if(!response.ok) throw new Error(`model HTTP ${response.status}`);
    return response.json();
  };
  try {
    // Only fetch the forecast here. Historical snow is served from the local
    // sparse archive so each cursor move does not trigger dozens of WCS calls.
    let data = await read(query);
    if(data.status === 'unavailable' && !data.frames?.length)throw new Error('model unavailable');
    if(!current()) return;
    radarModelData = data;
    drawRadarHistogram();
    radarModelFailureCount = 0;
    radarModelCache.set(key,{data,storedAt:Date.now()});
    if(radarModelCache.size>16)radarModelCache.delete(radarModelCache.keys().next().value);
  } catch(error) {
    if(current()) {
      radarModelData={frames:[],phases:{},status:'unavailable'};
      drawRadarHistogram();
      const delay = Math.min(60000, 5000 * 2 ** Math.min(radarModelFailureCount, 4));
      radarModelFailureCount++;
      radarModelRetry=setTimeout(()=>{if(current())loadRadarModel(latlng,key);},delay);
    }
  } finally {
    radarModelFlight = false;
    const queued = radarModelQueued;
    radarModelQueued = null;
    if(queued && radarToggle.checked && queued.key === radarPointRequestKey(radarPointerLocation || queued.latlng))
      loadRadarModel(queued.latlng,queued.key);
  }
}
function drawRadarHistogram() {
  const canvas = radarCursorHistogram;
  const context = radarCursorHistogramContext;
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(rect.width * ratio);
  canvas.height = Math.round(rect.height * ratio);
  context.setTransform(1, 0, 0, 1, 0, 0);
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.scale(ratio, ratio);
  const values = radarPrecipitationValues();
  canvas.precipitationValues = values;
  const availableValues = values.filter(item => item.available !== false);
  const maximum = radarChartCeiling(Math.max(0, ...availableValues.map(item => item.mm)));
  const number = value => new Intl.NumberFormat('fr-FR', {maximumFractionDigits:1}).format(value);
  const total = availableValues.reduce((sum, item) => sum + Math.max(0, Number(item.mm) || 0), 0);
  const cumulativeMaximum = radarChartCeiling(total);
  const binMinutes = Number(values[0]?.period_minutes || 60);
  const unit = binMinutes >= 60
    ? `mm/${Math.round(binMinutes / 60)} h`
    : `mm/${binMinutes} min`;
  const periodHours = radarPointPeriodHours || 24;
  const showForecast = radarForecastVisible();
  radarChartPeriod.textContent = `${formatRadarDuration(periodHours)}${showForecast ? ' + 6 h prévues' : ''}`;
  radarChartScaleMax.textContent = `${number(maximum)} ${unit}`;
  radarChartScaleMid.textContent = number(maximum / 2);
  radarChartCumulativeMax.textContent = `${number(cumulativeMaximum)} mm`;
  radarChartCumulativeMid.textContent = number(cumulativeMaximum / 2);
  const observedTotal = radarPointData.filter(item=>item.available !== false).reduce((sum,item)=>sum+(Number(item.mm)||0),0);
  const forecastTotal = availableValues.filter(item=>item.kind==='forecast').reduce((sum,item)=>sum+item.mm,0);
  const observedAvailable = values.filter(item=>item.kind==='observed' && item.available!==false);
  const partialHistory = radarPointCoverageHours < periodHours-.01 || radarPointData.some(item=>item.available===false || item.partial_history);
  radarChartTotal.textContent = `· Observé ${observedAvailable.length ? number(observedTotal) : '—'} mm${partialHistory ? ' (partiel)' : ''}` + (showForecast ? ` · Prévu ${radarModelData.status === 'available' ? number(forecastTotal)+' mm' : radarModelData.status === 'loading' ? '…' : '—'}` : '');
  const modelNote = $('radar-model-note');
  const modelNoteText = modelNote.querySelector('.radar-model-note-text');
  modelNote.hidden = !showForecast || radarModelData.status === 'available';
  const loadingForecast = radarModelData.status !== 'outside_domain' && radarModelData.status !== 'unavailable';
  modelNote.classList.toggle('is-loading', loadingForecast);
  modelNote.setAttribute('aria-label', loadingForecast ? 'Chargement des prévisions' : '');
  modelNoteText.textContent = radarModelData.status === 'outside_domain' ? 'Hors couverture' :
    radarModelData.status === 'unavailable' ? 'Prévisions indisponibles\nNouvel essai…' :
    '';

  if (!values.length) {
    radarChartXAxis.replaceChildren();
    radarChartCoverage.textContent='';
    context.setTransform(1, 0, 0, 1, 0, 0);
    return;
  }

  const width = rect.width, height = rect.height;
  const axisStart = Date.parse(radarPointPeriodStart) || Math.min(...values.map(item=>item.start));
  const axisEnd = showForecast ? radarChartNow + 6*3600000 : Date.parse(radarPointPeriodEnd) || radarChartNow;
  canvas.precipitationBounds = {start:axisStart, end:axisEnd};
  const xAt = time => (time-axisStart)/(axisEnd-axisStart)*width;
  const nowX = xAt(radarChartNow);
  const historyEnd = Date.parse(radarPointPeriodEnd) || radarChartNow;
  const coveredStart = observedAvailable.length ? Math.min(...observedAvailable.map(item=>item.start)) : historyEnd;
  const dateOptions = {day:'numeric',month:'short',timeZone:'Europe/Paris'};
  if(new Date(axisStart).getFullYear() !== new Date(axisEnd).getFullYear())dateOptions.year='numeric';
  const date = time=>new Intl.DateTimeFormat('fr-FR',dateOptions).format(time);
  radarChartCoverage.textContent = `${date(axisStart)} → ${date(historyEnd)}` +
    (partialHistory ? observedAvailable.length ? ` · données depuis le ${date(coveredStart)}` : ' · aucune observation disponible' : ' · couverture complète');
  drawRadarMissing(context,0,Math.min(width,Math.max(0,xAt(coveredStart))),height);
  modelNote.style.left = `${canvas.offsetLeft+nowX+3}px`;
  modelNote.style.width = `${Math.max(0,width-nowX-6)}px`;
  if(nowX < width) {
    context.fillStyle='#ffffff0d'; context.fillRect(nowX,0,width-nowX,height);
  }
  radarChartXAxis.replaceChildren();

  context.strokeStyle = '#ffffff24';
  context.lineWidth = 1;
  for (const y of [1, height / 2, height - 1]) {
    context.beginPath();
    context.moveTo(0, y);
    context.lineTo(width, y);
    context.stroke();
  }
  values.forEach((item, index) => {
    const x = xAt(item.start);
    const slot = Math.max(1,xAt(item.end)-x);
    if (item.available === false) {
      if(item.end>coveredStart)drawRadarMissing(context,x,x+slot,height);
      return;
    }
    if (item.mm <= 0) return;
    const barHeight = Math.max(2, Math.min(height - 3, item.mm / maximum * (height - 3)));
    context.fillStyle = radarColorForAmount(item.mm);
    context.fillRect(x, height - barHeight, Math.max(1, slot - 1), barHeight);
    const snowHeight=barHeight*Math.min(1,Math.max(0,item.snow_mm||0)/item.mm);
    context.save();
    context.beginPath();context.rect(x,height-barHeight,Math.max(1,slot-1),snowHeight);context.clip();
    context.fillStyle='#fff';
    for(let px=x+.8;px<x+slot;px+=4)for(let py=height-barHeight+.8;py<height-barHeight+snowHeight;py+=4) {
      context.beginPath();context.arc(px,py,.8,0,Math.PI*2);context.fill();
    }
    context.restore();
    // Keep the quantitative snow layer proportional, and mark even subpixel amounts.
    if(item.snow_mm >= .01) {
      context.save();
      context.font='10px system-ui';context.textAlign='center';context.textBaseline='middle';
      context.strokeStyle='#183027';context.lineWidth=2;context.fillStyle='#fff';
      const iconX=x+slot/2,iconY=Math.max(7,height-barHeight-6);
      context.strokeText('❄',iconX,iconY);context.fillText('❄',iconX,iconY);
      context.restore();
    }
  });
  renderRadarTimeAxis(axisStart,axisEnd,width,context,height);
  let cumulative = 0;
  let previousAvailable = false;
  context.beginPath();
  context.strokeStyle = '#55d6e4';
  context.lineWidth = 2;
  context.lineJoin = 'round';
  values.forEach((item, index) => {
    if (item.available === false) {
      previousAvailable = false;
      return;
    }
    if(previousAvailable && item.start>previousAvailable.end+1)previousAvailable=false;
    const before = cumulative;
    cumulative += Math.max(0, Number(item.mm) || 0);
    const x = xAt(item.end);
    const y = height - 2 - cumulative / cumulativeMaximum * (height - 4);
    if(item.kind === "forecast") { context.stroke(); context.beginPath(); context.setLineDash([3,3]); if(previousAvailable)context.moveTo(previousAvailable.x,previousAvailable.y); }
    if(!previousAvailable)context.moveTo(xAt(item.start),height-2-before/cumulativeMaximum*(height-4));
    context.lineTo(x,y);
    previousAvailable = {x,y,end:item.end};
  });
  context.stroke();
  context.setLineDash([]);
  if(nowX>=0 && nowX<=width) {
    context.strokeStyle='#fff'; context.lineWidth=1; context.beginPath();context.moveTo(nowX,0);context.lineTo(nowX,height);context.stroke();
    context.fillStyle='#fff';context.font='8px system-ui';context.fillText('Maintenant',Math.max(0,Math.min(width-48,nowX-24)),9);
  }
  context.setTransform(1, 0, 0, 1, 0, 0);
  const latest = values[values.length - 1];
  const amount = latest.available === false ? 'indisponible' : `${number(latest.mm)} mm`;
  const interpolationNote = values.some(item => item.interpolated) ? ' · répartition lissée' : '';
  const label = `Dernier intervalle : ${amount} · ${radarPointData.length} barres observées${showForecast ? ` · ${radarModelData.frames?.length || 0} prévues` : ''}${interpolationNote}`;

  const totalLabel = availableValues.length ? `Total disponible : ${number(total)} mm` : 'Aucune heure disponible';
  canvas.setAttribute('aria-label', `Barres de pluie et courbe de pluie cumulée au curseur sur ${radarChartPeriod.textContent}. ${totalLabel}. ${label}. Les périodes sans données restent indisponibles. La phase passée est estimée par le modèle. La neige utilise 1 cm pour 1 mm d’équivalent eau.`);
}
radarCursorHistogram.addEventListener('pointermove', event => {
  const values=radarCursorHistogram.precipitationValues || [];
  if(!values.length)return;
  const rect=radarCursorHistogram.getBoundingClientRect();
  const {start,end}=radarCursorHistogram.precipitationBounds;
  const time=start+(event.clientX-rect.left)/rect.width*(end-start);
  const item=values.find(item=>time>=item.start && time<=item.end);
  if(!item){radarCursorHistogram.title='Période sans données';return;}
  const n=value=>Number(value).toLocaleString('fr-FR',{maximumFractionDigits:2});
  const phase=item.phaseKnown ? `Pluie ${n(Math.max(0,(item.radar_mm ?? item.mm)-item.snow_mm))} mm · neige ≈ ${n(item.snow_mm)} cm (${n(item.snow_mm)} mm d’eau)` : `Total ${n(item.mm)} mm · phase inconnue`;
  const source=item.kind==='forecast'?'Prévision AROME-PI':item.snow_available?'Radar + neige estimée AROME-PI archivée':'Cumul radar observé, phase estimée AROME-PI';
  radarCursorHistogram.title=`${formatRadarChartTime(item.start,true)} → ${formatRadarChartTime(item.end,true)} · ${source} · ${item.available===false?'Données indisponibles':phase}${item.snow_period_minutes>=1440&&item.period_minutes<1440?' · cumul neige journalier réparti uniformément':''}${item.partial?' · heure partielle répartie uniformément':''}${item.partial_day?' · journée en cours':''}${item.partial_history?' · couverture partielle de cet intervalle':''}`;
});
function radarPointRequestKey(latlng) {
  const point = `${latlng.lat.toFixed(3)},${latlng.lng.toFixed(3)}`;
  const window = radarMode === 'range' ? radarRangePeriodWindows[String(radarPeriodSeconds)] : null;
  return window ? `${point}:${window.source}:${window.from}/${window.to}:${window.paca?.from || ''}/${window.paca?.to || ''}:${radarPeriodSeconds}` : `${point}:24h`;
}
function updateRadarPoint(latlng) {
  radarPointerUpdatedAt = performance.now();
  if(radarModelIdleTimer !== null)clearTimeout(radarModelIdleTimer);
  radarModelIdleTimer = null;
  radarPointerLocation = latlng;
  const rangeWindow = radarMode === 'range' ? radarRangePeriodWindows[String(radarPeriodSeconds)] : null;
  const periodSeconds = rangeWindow ? radarPeriodSeconds : 86400;
  const periodHours = periodSeconds / 3600;
  const key = radarPointRequestKey(latlng);
  if(key !== radarModelKey) { radarChartNow=Date.now(); radarModelData={frames:[],phases:{}}; radarModelKey=key; }
  const locationLabel = hours => `${latlng.lat.toFixed(3)}°, ${latlng.lng.toFixed(3)}° · ${formatRadarDuration(Math.min(hours,periodHours))} / ${formatRadarDuration(periodHours)}`;
  radarChartPeriod.textContent = formatRadarDuration(periodHours);
  radarPointPeriodHours = periodHours;
  const observedHours = rangeWindow
    ? Math.max(0, (Date.parse(rangeWindow.to) - Date.parse(rangeWindow.from)) / 3600000)
    : radarPointCoverageHours;
  radarCursorLocation.textContent = locationLabel(observedHours);
  if (radarPointTimer !== null) clearTimeout(radarPointTimer);
  if (!radarPointHistoryReady) {

    radarChartLoading.hidden = false;
    return;
  }
  if (radarPointPending) return;
  radarPointTimer = setTimeout(async () => {
    radarPointTimer = null;
    if (!radarToggle.checked) return;
    const cached = radarPointCache.get(key);
    if (cached && Date.now() - cached.storedAt < 60000) {
      radarChartLoading.hidden = true;
      radarPointData = cached.frames;
      radarPointCoverageHours = cached.historyHoursAvailable;
      radarPointPeriodHours = cached.periodHours;
      radarPointPeriodStart = cached.periodStart;
      radarPointPeriodEnd = cached.periodEnd;
      radarCursorLocation.textContent = locationLabel(radarPointCoverageHours);

      drawRadarHistogram();
      loadRadarModel(latlng,key);
      return;
    }

    radarChartLoading.hidden = false;
    radarPointPending = true;
    try {
      const response = await requestRadarPointHistory(latlng, rangeWindow, periodSeconds);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!radarToggle.checked || key !== radarPointRequestKey(radarPointerLocation || latlng)) return;
      radarPointData = data.frames || [];
      radarPointCoverageHours = Number(data.history_hours_available || 0);
      radarPointPeriodHours = Number(data.period_hours || periodHours);
      radarPointPeriodStart = data.period_start || '';
      radarPointPeriodEnd = data.period_end || '';
      radarCursorLocation.textContent = locationLabel(radarPointCoverageHours);
      radarPointCache.set(key, {frames:radarPointData, historyHoursAvailable:radarPointCoverageHours,
        periodHours:radarPointPeriodHours, periodStart:radarPointPeriodStart, periodEnd:radarPointPeriodEnd, storedAt:Date.now()});
      if (radarPointCache.size > 32) radarPointCache.delete(radarPointCache.keys().next().value);
      drawRadarHistogram();
      loadRadarModel(latlng,key);
    } catch (error) {
      if (radarToggle.checked) radarHistogramStatus.textContent = 'Historique local indisponible à cet endroit.';
    } finally {
      radarChartLoading.hidden = true;
      radarPointPending = false;
      const latestKey = radarPointerLocation && radarPointRequestKey(radarPointerLocation);
      if (radarToggle.checked && radarPointerLocation && latestKey !== key) {
        updateRadarPoint(radarPointerLocation);
      }
    }
  }, 450);
}
function setRadarTileUrl(url) {
  if (url === radarTileUrl) return;
  radarTileUrl = url;
  radar.setUrl(url);
}
function setRadarLegend(mode, rangeSeconds = 0) {
  const stops = mode === 'range'
    ? radarRangeStopSets.find(([maximum]) => rangeSeconds <= maximum)[1]
    : radarInstantStops;
  const minimum = Math.log10(stops[0][0]);
  const maximum = Math.log10(stops[stops.length - 1][0]);
  const position = value => `${(Math.log10(value) - minimum) / (maximum - minimum) * 100}%`;
  radarLegendBar.style.background = `linear-gradient(90deg,${stops.map(([value,color]) => `${color} ${position(value)}`).join(',')})`;
  radarLegendTicks.replaceChildren();
  for (const index of [0,2,4,6,8]) {
    const [value] = stops[index];
    const tick = document.createElement('span');
    tick.style.left = position(value);
    tick.textContent = new Intl.NumberFormat('fr-FR',{maximumFractionDigits:2}).format(value);
    radarLegendTicks.append(tick);
  }
  radarLegendUnit.textContent = mode === 'range' ? 'mm cumulées sur la période' : 'mm / 5 min';
}
setRadarLegend('range', radarPeriodSeconds);
function updateRadarPeriodControls() {
  radarPeriods.set(radarPeriodSeconds, seconds => Boolean(radarRangePeriodWindows[seconds]));
  const window = radarRangePeriodWindows[String(radarPeriodSeconds)];
  const coverage = item=>formatRadarDuration(Math.min(radarPeriodSeconds/3600,
    Math.max(0,(Date.parse(item.to)-Date.parse(item.from))/3600000)));
  radarPeriodCoverage.textContent = window
    ? `Disponibles sur ${formatRadarDuration(radarPeriodSeconds/3600)} : ` + (window.source==='france'
      ? `France ${coverage(window)}${window.paca ? ` · PACA ${coverage(window.paca)}` : ''}`
      : `PACA ${coverage(window)} · France indisponible`)
    : 'Préparation des cumuls France et PACA…';
}
function applyRadarPeriod(seconds, label) {
  const window = radarRangePeriodWindows[String(seconds)];
  if (!window) return;
  const {from:fromTime, to:endTime, source} = window;
  const key = `${source}:${fromTime}/${endTime}`;
  radarPeriodSeconds = seconds;
  radarPeriodLabel = label;
  radarMode = 'range';
  setRadarLegend('range', seconds);
  radarPeriodAppliedKey = key;
  setRadarTileUrl(`/tiles/radar-range/{z}/{x}/{y}.png?source=${source}&from=${encodeURIComponent(fromTime)}&to=${encodeURIComponent(endTime)}&period_seconds=${seconds}${source === 'france' && window.paca ? '&exclude_paca=1' : ''}&v=sum-v3-${encodeURIComponent(key)}`);
  let snowUrl = `/tiles/snow-range/{z}/{x}/{y}.png?source=${source}&from=${encodeURIComponent(fromTime)}&to=${encodeURIComponent(endTime)}&v=snow-v2`;
  if(source === 'france' && window.paca)
    snowUrl += `&paca_from=${encodeURIComponent(window.paca.from)}&paca_to=${encodeURIComponent(window.paca.to)}`;
  if(snowUrl !== radarSnowTileUrl) {
    radarSnowTileUrl = snowUrl;
    radarSnow.setUrl(snowUrl);
  }
  if(radarToggle.checked && !map.hasLayer(radarSnow))radarSnow.addTo(map);
  if (source === 'france' && window.paca) {
    const pacaKey = `paca:${window.paca.from}/${window.paca.to}`;
    const pacaUrl = `/tiles/radar-range/{z}/{x}/{y}.png?source=paca&from=${encodeURIComponent(window.paca.from)}&to=${encodeURIComponent(window.paca.to)}&period_seconds=${seconds}&v=sum-v3-${encodeURIComponent(pacaKey)}`;
    if (pacaUrl !== radarPacaRangeTileUrl) {
      radarPacaRangeTileUrl = pacaUrl;
      radarPacaRange.setUrl(pacaUrl);
    }
    if (radarToggle.checked && map.hasLayer(radar) && !map.hasLayer(radarPacaRange)) radarPacaRange.addTo(map);
  } else if (map.hasLayer(radarPacaRange)) {
    map.removeLayer(radarPacaRange);
  }
  updateLocation();
  radarStatus.textContent = '';
  updateRadarPeriodControls();
  if (radarPointerLocation && radarToggle.checked) updateRadarPoint(radarPointerLocation);
}
async function updateRadarStatus() {
  try {
    const response = await fetch('/radar/status', {cache:'no-store'});
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    const wasPointHistoryReady = radarPointHistoryReady;
    radarPointHistoryReady = data.point_history_ready === true;
    if (!data.available) {
      radarChartLoading.hidden = true;
      radarStatus.textContent = 'Aucune image radar récente n’est disponible.';
      radarRangePeriodWindows = {};
      radarPointData = [];
      drawRadarHistogram();
      updateRadarPeriodControls();
      if (map.hasLayer(radar)) map.removeLayer(radar);
      if (map.hasLayer(radarPacaRange)) map.removeLayer(radarPacaRange);
      if (map.hasLayer(radarSnow)) map.removeLayer(radarSnow);
      clearInterval(radarStatusTimer);
      radarStatusTimer = setInterval(updateRadarStatus, 60000);
      return;
    }
    radarRangePeriodWindows = data.range_periods || {};
    updateRadarPeriodControls();
    if (radarRangePeriodWindows[String(radarPeriodSeconds)]) {
      applyRadarPeriod(radarPeriodSeconds, radarPeriodLabel);
    } else {
      radarStatus.textContent = 'Cumul indisponible pour cette période.';
      if (map.hasLayer(radarSnow)) map.removeLayer(radarSnow);
      if (map.hasLayer(radar)) map.removeLayer(radar);
      if (map.hasLayer(radarPacaRange)) map.removeLayer(radarPacaRange);
    }
    if (radarToggle.checked && radarRangePeriodWindows[String(radarPeriodSeconds)] && !map.hasLayer(radar)) radar.addTo(map);
    if (radarToggle.checked && radarMode === 'range' &&
        radarRangePeriodWindows[String(radarPeriodSeconds)]?.paca && !map.hasLayer(radarPacaRange)) {
      radarPacaRange.addTo(map);
    }
    clearInterval(radarStatusTimer);
    radarStatusTimer = setInterval(updateRadarStatus, radarPointHistoryReady ? 60000 : 1500);
    if (radarPointHistoryReady && !wasPointHistoryReady && radarPointerLocation && radarToggle.checked) {
      updateRadarPoint(radarPointerLocation);
    }
  } catch {
    radarChartLoading.hidden = true;
    radarStatus.textContent = 'Impossible de récupérer l’état du radar.';
    clearInterval(radarStatusTimer);
    radarStatusTimer = setInterval(updateRadarStatus, 3000);
  }
}
radarSnow.on('tileerror', () => {
  if (radarToggle.checked) radarStatus.textContent = 'Neige estimée momentanément indisponible.';
});
radar.on('tileerror', () => {
  if (radarToggle.checked) radarStatus.textContent = 'Certaines tuiles radar sont momentanément indisponibles.';
});
radarToggle.addEventListener('change', event => {
  $('radar-opacity-control').hidden = !event.target.checked;
  radarPeriodControl.hidden = !event.target.checked;
  $('radar-legend').hidden = !event.target.checked;
  if (event.target.checked) {
    if (radarPeriodAppliedKey !== 'shared') {
      radarPeriodSeconds = 86400;
      radarPeriodLabel = '1j';
    }
    radarPeriodAppliedKey = '';
    updateRadarPeriodControls();
    radarStatus.textContent = 'Chargement du cumul…';
    radarPointerIsCenter = true;
    const center = map.getSize().divideBy(2);
    radarCursorOverlay.hidden = false;
    updateRadarPoint(map.containerPointToLatLng(center));
    updateRadarStatus();
  } else {
    clearInterval(radarStatusTimer);
    radarStatusTimer = null;
    if (radarPointTimer !== null) clearTimeout(radarPointTimer);
    radarPointTimer = null;
    if(radarModelIdleTimer !== null)clearTimeout(radarModelIdleTimer);
    if(radarModelRetry !== null)clearTimeout(radarModelRetry);
    radarModelIdleTimer = null;
    radarModelRetry = null;
    radarModelQueued = null;
    radarPointerLocation = null;
    radarPointCoverageHours = 0;
    radarCursorLocation.textContent = '';
    radarPointerIsCenter = false;
    radarCursorOverlay.hidden = true;
    if (map.hasLayer(radarSnow)) map.removeLayer(radarSnow);
    radarPointData = [];
    drawRadarHistogram();
    if (map.hasLayer(radar)) map.removeLayer(radar);
    if (map.hasLayer(radarPacaRange)) map.removeLayer(radarPacaRange);
  }
});
map.on('mousemove', event => {
  if (radarToggle.checked) {
    radarPointerIsCenter = false;
    updateRadarPoint(event.latlng);
  }
});
map.on('moveend', () => {
  if (radarToggle.checked && radarPointerIsCenter) {
    const center = map.getSize().divideBy(2);
    updateRadarPoint(map.containerPointToLatLng(center));
  }
});
window.addEventListener('resize', () => {
  drawRadarHistogram();
});
radarOpacity.addEventListener('input', event => {
  const value = Number(event.target.value);
  radar.setOpacity(value / 100);
  radarPacaRange.setOpacity(value / 100);
  radarSnow.setOpacity(value / 100);
  $('radar-opacity-value').value = `${value} %`;
  event.target.setAttribute('aria-valuetext', `${value} %`);
});
const referenceLayers = {
  braMassifs: {
    toggle: $('bra-massifs-toggle'), legend: $('bra-massifs-legend'),
    url: '/assets/bra-massifs.geojson', label: 'massifs BRA',
    style: {color:'#2878b8',weight:2,fillOpacity:0},
    labels: L.layerGroup(),
  },
};
function displayLayerName(properties) {
  const name = properties.name || properties.title || properties.nom || 'Zone';
  return typeof name === 'string' ? name : (name.fr || Object.values(name)[0] || 'Zone');
}
function updateMassifLabelVisibility() {
  const visible = map.getZoom() >= 6;
  referenceLayers.braMassifs.labels.eachLayer(marker => {
    const tooltip = marker.getTooltip()?.getElement();
    if (tooltip) tooltip.style.display = visible ? '' : 'none';
  });
}
map.on('zoomend', updateMassifLabelVisibility);
for (const config of Object.values(referenceLayers)) {
  let layer = null;
  let loaded = false;
  config.toggle.addEventListener('change', async event => {
    config.legend.hidden = !event.target.checked;
    if (!event.target.checked) {
      if (layer && map.hasLayer(layer)) map.removeLayer(layer);
      if (config.labels && map.hasLayer(config.labels)) map.removeLayer(config.labels);
      return;
    }
    if (loaded) {
      layer.addTo(map);
      if (config.labels) { config.labels.addTo(map); updateMassifLabelVisibility(); }
      return;
    }
    config.toggle.disabled = true;
    notice(`Chargement des ${config.label}…`, 0);
    try {
      const response = await fetch(config.url);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!data || data.type !== 'FeatureCollection' || !Array.isArray(data.features)) throw new Error('GeoJSON invalide');
      layer = L.geoJSON(data, {
        pane:'referenceLayersPane', style:config.style,
        onEachFeature(feature, vector) {
          const properties = feature.properties || {};
          vector.bindTooltip(displayLayerName(properties));
          if (config.labels && Number.isFinite(Number(properties.lat_center)) && Number.isFinite(Number(properties.lon_center))) {
            L.marker([Number(properties.lat_center), Number(properties.lon_center)], {
              pane:'referenceLayersPane', interactive:false, keyboard:false,
              icon:L.divIcon({className:'bra-massif-anchor',html:''}),
            }).bindTooltip(displayLayerName(properties), {
              permanent:true, direction:'center', className:'bra-massif-label',
            }).addTo(config.labels);
          }
          vector.on('click', () => {
            const popup = document.createElement('div');
            const title = document.createElement('strong');
            title.textContent = displayLayerName(properties);
            popup.append(title);
            if (properties.description) {
              const description = document.createElement('p');
              description.textContent = properties.description;
              popup.append(description);
            }
            if (Array.isArray(properties.rules) && properties.rules.length) {
              const rules = document.createElement('ul');
              for (const item of properties.rules.slice(0, 12)) {
                const rule = document.createElement('li');
                rule.textContent = item.name || item.description || 'Règle publiée';
                rules.append(rule);
              }
              popup.append(rules);
            }
            vector.bindPopup(popup).openPopup();
          });
        },
      });
      loaded = true;
      if (config.toggle.checked) {
        layer.addTo(map);
        if (config.labels) { config.labels.addTo(map); updateMassifLabelVisibility(); }
      }
      notice(`${data.features.length} ${config.label} chargés.`);
    } catch (error) {
      config.toggle.checked = false;
      config.legend.hidden = true;
      notice(`Impossible de charger les ${config.label}. Réessayez plus tard.`);
    } finally {
      config.toggle.disabled = false;
    }
  });
}
product.on('tileunload', event => {
  event.tile._retired = true;
  clearTimeout(event.tile._retryTimer);
  event.tile._requestController?.abort();
  if (event.tile._objectUrl) URL.revokeObjectURL(event.tile._objectUrl);
  for (let i = slopeQueue.length - 1; i >= 0; i--) {
    if (slopeQueue[i].image === event.tile) slopeQueue.splice(i, 1);
  }
  event.tile.src = '';
});
let noticeTimer;
function notice(message, duration=6000){clearTimeout(noticeTimer);$('status').textContent=message;if(duration)noticeTimer=setTimeout(()=>$('status').textContent='',duration);}
for(const layer of [base,product]){
  let failures=0;
  layer.on('loading',()=>{failures=0;notice('Chargement de la carte…',0);});
  layer.on('tileerror',()=>{failures++;notice('Certaines tuiles sont indisponibles : couverture ou connexion.',0);});
  layer.on('detailerror',()=>{failures++;notice('Certaines tuiles détaillées sont indisponibles.',0);});
  layer.on('load',()=>{if(!failures)notice(layer===base?'Aperçu affiché · détails en cours…':'Carte à jour',1500);});
}
const addProduct = () => { if (!map.hasLayer(product)) product.addTo(map); };
base.once('detailready', () => requestAnimationFrame(() => requestAnimationFrame(addProduct)));
base.addTo(map);
const osmCredit = L.control({position:'bottomright'});
osmCredit.onAdd = () => {
  const credit = L.DomUtil.create('div', 'leaflet-control-attribution');
  credit.innerHTML = '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>';
  return credit;
};
osmCredit.addTo(map);
function tab(name){document.body.classList.remove('tools-collapsed');$('menu-toggle').setAttribute('aria-expanded','true');$('menu-toggle').setAttribute('aria-label','Fermer les outils');$('panel').hidden=false;document.querySelectorAll('[data-section]').forEach(e=>e.hidden=e.dataset.section!==name);document.querySelectorAll('[data-tab]').forEach(e=>e.classList.toggle('active',e.dataset.tab===name));}
document.querySelectorAll('[data-tab]').forEach(e=>e.onclick=()=>tab(e.dataset.tab));
function closeTools(){document.body.classList.add('tools-collapsed');$('panel').hidden=true;$('menu-toggle').setAttribute('aria-expanded','false');$('menu-toggle').setAttribute('aria-label','Ouvrir les outils');document.querySelectorAll('[data-tab]').forEach(e=>e.classList.remove('active'));}
$('close').onclick=()=>{closeTools();$('menu-toggle').focus();};
$('menu-toggle').onclick=()=>{if($('panel').hidden)tab('tracks');else closeTools();};
$('share-view').onclick=async()=>{
  if(!updateLocation()){notice('Trace trop longue pour un lien. Exportez-la en GPX.');return;}
  try{await navigator.clipboard.writeText(location.href);notice('Lien vers cette vue copié.');}
  catch{prompt('Copier le lien vers cette vue',location.href);}
};
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('panel').hidden)$('close').click();});
document.addEventListener('keydown',e=>{
  if(e.key.toLowerCase()!=='c'||e.ctrlKey||e.metaKey||e.altKey||e.isComposing) return;
  if(e.target.isContentEditable||e.target.closest?.('input, textarea, select')) return;
  e.preventDefault();
  tab('layers');
});
closeTools();
// Pause once at native detail before entering the 2× enlarged view.
let overzoomArmed = false;
let overzoomWheelPauseUntil = 0;
function pauseBeforeOverzoom() {
  if (map.getZoom() !== 16 || overzoomArmed) return false;
  overzoomArmed = true;
  return true;
}
map.on('zoomend', () => {
  if (map.getZoom() !== 16) overzoomArmed = false;
});
map.getContainer().addEventListener('wheel', event => {
  if (event.deltaY >= 0 || map.getZoom() !== 16) return;
  const now = performance.now();
  if (now < overzoomWheelPauseUntil || pauseBeforeOverzoom()) {
    overzoomWheelPauseUntil = now + map.options.wheelDebounceTime;
    event.preventDefault();
    event.stopImmediatePropagation();
  }
}, {capture:true, passive:false});
$('plus').onclick=()=>{if (!pauseBeforeOverzoom()) map.zoomIn();};
$('minus').onclick=()=>map.zoomOut();
$('north').onclick=()=>notice('Nord en haut · carte sans rotation');
$('fullscreen').onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen();}catch{notice('Le plein écran n’est pas disponible dans ce navigateur.');}};
let gps;
function locate(){notice('Recherche de votre position…',0);map.locate({setView:false,enableHighAccuracy:true,timeout:15000});}
$('locate').onclick=locate;$('nav-gps').onclick=locate;
map.on('locationfound',e=>{if(gps)map.removeLayer(gps);gps=L.featureGroup([L.circle(e.latlng,{radius:e.accuracy,color:'#267eaa',weight:1,fillOpacity:.1}),L.circleMarker(e.latlng,{radius:7,color:'white',weight:3,fillColor:'#267eaa',fillOpacity:1})]).addTo(map);map.setView(e.latlng,14);$('close').click();notice(`Position trouvée · précision ±${Math.round(e.accuracy)} m. La carte peut être hors couverture.`);});
map.on('locationerror',()=>notice('Position inaccessible. Vérifiez l’autorisation GPS du navigateur.'));
const validPlace=p=>p&&typeof p.name==='string'&&p.name.trim()&&Number.isFinite(p.lat)&&Math.abs(p.lat)<=90&&Number.isFinite(p.lng)&&Math.abs(p.lng)<=180;
const placeId=()=>crypto.randomUUID?.()||`p${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`;
const normalizePlaces=data=>Array.isArray(data)?data.slice(0,50).filter(validPlace).map(p=>({id:typeof p.id==='string'&&/^[\w-]{1,64}$/.test(p.id)?p.id:placeId(),name:p.name.trim().slice(0,100),lat:p.lat,lng:p.lng,traceId:typeof p.traceId==='string'&&/^[\w-]{1,64}$/.test(p.traceId)?p.traceId:'legacy',traceName:typeof p.traceName==='string'?p.traceName.trim().slice(0,100):''})):[];
let localPlaces=[];
try{const stored=JSON.parse(localStorage.getItem('b8n-waypoints')||'[]');localPlaces=normalizePlaces(stored);if(Array.isArray(stored)&&stored.some(p=>!p?.id))localStorage.setItem('b8n-waypoints',JSON.stringify(localPlaces));}catch{notice('Les repères locaux ne sont pas disponibles.');}
let ownerId;
try{ownerId=localStorage.getItem('b8n-waypoint-owner');if(!ownerId){ownerId=placeId();localStorage.setItem('b8n-waypoint-owner',ownerId);}}catch{ownerId=placeId();}
let sharedPlaces=(viewParams.has('wp')||viewParams.has('trk')||viewParams.has('trks'))&&viewParams.get('owner')!==ownerId;
const compactSharedTrace=sharedPlaces&&viewParams.get('trk')?.startsWith('~');
let saved=sharedPlaces?[]:localPlaces;
try{if(sharedPlaces&&viewParams.has('wp')){const parsed=JSON.parse(viewParams.get('wp'));if(Array.isArray(parsed)&&parsed.length<=50)saved=normalizePlaces(parsed);}}catch{notice('Le lien contient des repères illisibles.');}
let migratedOrigin=null;
try{
  const legacy=JSON.parse(localStorage.getItem('b8n-reference'));
  if(validPlace({...legacy,name:'Ancien point de mesure'})){
    let point=localPlaces.find(p=>p.id===legacy.id||Math.abs(p.lat-legacy.lat)<.00001&&Math.abs(p.lng-legacy.lng)<.00001);
    if(!point&&localPlaces.length<50){point={id:placeId(),name:'Ancien point de mesure',lat:legacy.lat,lng:legacy.lng,traceId:'legacy'};localPlaces.push(point);localStorage.setItem('b8n-waypoints',JSON.stringify(localPlaces));}
    if(point){migratedOrigin=point.id;localStorage.removeItem('b8n-reference');}
  }
}catch{ /* Keep the old point if local storage cannot be changed. */ }
let sectionA=viewParams.get('a')||(!sharedPlaces?migratedOrigin:null);
let sectionB=viewParams.get('b')||null;
function updateLocation() {
  const url=new URL(location.href),c=map.getCenter();
  url.searchParams.set('lat',c.lat.toFixed(5));url.searchParams.set('lon',c.lng.toFixed(5));url.searchParams.set('z',String(map.getZoom()));
  const enabledLayers=shareableLayerOptions.filter(([,id])=>$(id).checked).map(([name])=>name);
  if(enabledLayers.length)url.searchParams.set('layers',enabledLayers.join(','));else url.searchParams.delete('layers');
  if(radarToggle.checked&&radarMode==='range')url.searchParams.set('radar_period',String(radarPeriodSeconds));else url.searchParams.delete('radar_period');
  if(saved.length||sharedPlaces)url.searchParams.set('wp',JSON.stringify(saved.map(p=>({id:p.id,name:p.name,traceId:p.traceId,traceName:p.traceName||undefined,lat:Number(p.lat.toFixed(5)),lng:Number(p.lng.toFixed(5))}))));
  else url.searchParams.delete('wp');
  const trace=window.currentMapTrace?.(),library=window.serializeSavedMapTraces?.();
  let shareable=true;
  if(trace) {
    if(compactSharedTrace)url.searchParams.set('trk',viewParams.get('trk'));
    else if(trace.points.length&&trace.points.length<=200)url.searchParams.set('trk',JSON.stringify(window.serializeMapTrace()));
    else{url.searchParams.delete('trk');if(trace.points.length>200)shareable=false;}
  }
  if(library) {
    const count=library.reduce((sum,item)=>sum+TraceModel.geometry(item.trace).length,0)+(trace?.points.length||0);
    if(library.length&&count<=200)url.searchParams.set('trks',JSON.stringify(library));
    else{url.searchParams.delete('trks');if(library.length)shareable=false;}
  }
  for(const [key,value] of [['a',sectionA],['b',sectionB]]){if(value)url.searchParams.set(key,value);else url.searchParams.delete(key);}
  if(!shareable||url.href.length>8000&&(url.searchParams.has('trk')||url.searchParams.has('trks'))) {
    url.searchParams.delete('trk');url.searchParams.delete('trks');shareable=false;
  }
  if(!sharedPlaces){if(saved.length||url.searchParams.has('trk')||url.searchParams.has('trks'))url.searchParams.set('owner',ownerId);else url.searchParams.delete('owner');}
  history.replaceState(null,'',url);return shareable;
}
const shareableLayerOptions=[['radar','radar-toggle'],['snow-depth','snow-depth-toggle'],['athm','athm-toggle'],['bra-massifs','bra-massifs-toggle'],['ski-outings','ski-outings-toggle'],['ski-archive','ski-archive-toggle'],['ski-runs','ski-runs-toggle'],['winter-tracks','winter-tracks-toggle']];
for(const [,id] of shareableLayerOptions)$(id).addEventListener('change',()=>updateLocation());
function restoreSharedLayerOptions(){
  const selected=new Set((viewParams.get('layers')||'').split(',').filter(name=>shareableLayerOptions.some(([key])=>key===name)));
  const requestedPeriod=Number(viewParams.get('radar_period'));
  const periodLabel=radarPeriods.periods.get(requestedPeriod);
  if(periodLabel){selected.add('radar');radarPeriodSeconds=requestedPeriod;radarPeriodLabel=periodLabel;radarMode='range';radarPeriodAppliedKey='shared';}
  if(!viewParams.has('layers')&&!periodLabel)return;
  for(const [name,id] of shareableLayerOptions){
    const control=$(id);control.checked=selected.has(name);
    if(control.checked)control.dispatchEvent(new Event('change',{bubbles:true}));
  }
}
map.on('moveend zoomend',updateLocation);
let prefetchTimer;
let previousTileCenter;
function queueNearbyTiles() {
  clearTimeout(prefetchTimer);
  if (!$('map-3d').hidden) return;
  const z = map.getZoom();
  if (z < 13 || z > 16) return;
  const center = map.project(map.getCenter(), z).divideBy(256);
  const dx = previousTileCenter?.z === z ? Math.sign(center.x - previousTileCenter.x) : 0;
  const dy = previousTileCenter?.z === z ? Math.sign(center.y - previousTileCenter.y) : 0;
  previousTileCenter = {x:center.x,y:center.y,z};
  prefetchTimer = setTimeout(() => {
    if (document.visibilityState === 'hidden' || !$('map-3d').hidden) return;
    const bounds = map.getPixelBounds();
    const viewport = {z,x0:Math.floor(bounds.min.x/256),x1:Math.floor((bounds.max.x-1)/256),
                     y0:Math.floor(bounds.min.y/256),y1:Math.floor((bounds.max.y-1)/256),dx,dy};
    fetch('/prefetch', {method:'POST',headers:{'Accept':'application/json','Content-Type':'application/json'},
                        body:JSON.stringify(viewport),keepalive:true}).catch(() => {});
  }, 1500);
}
map.on('moveend zoomend',queueNearbyTiles);
queueNearbyTiles();
const markers=L.layerGroup().addTo(map);
const waypointLines=L.layerGroup().addTo(map);
const pathColors=['#a343ff','#00a5e8','#ff9500','#ff286e','#00b887','#3975ff'];
const assignedPathColors=new Map();
function pathColor(id){if(!assignedPathColors.has(id)){const i=assignedPathColors.size;assignedPathColors.set(id,pathColors[i]||`hsl(${(i*137.508)%360} 90% 55%)`);}return assignedPathColors.get(id);}
let activeWaypointTraceId=null;
function waypointTraces() {
  const groups=new Map();
  for (const point of saved) {
    if (!groups.has(point.traceId)) groups.set(point.traceId,{id:point.traceId,name:point.traceName||`Parcours ${groups.size+1}`,waypoints:[]});
    groups.get(point.traceId).waypoints.push(point);
  }
  return [...groups.values()];
}
function deleteWaypointTrace(id) {
  const ids=new Set(saved.filter(point=>point.traceId===id).map(point=>point.id));
  for(let i=saved.length-1;i>=0;i--)if(ids.has(saved[i].id))saved.splice(i,1);
  if(ids.has(sectionA))sectionA=null;
  if(ids.has(sectionB))sectionB=null;
  if(activeWaypointTraceId===id)activeWaypointTraceId=null;
  map.closePopup();persist();renderPlaces();
}
function pathMenu(name, onDelete, onContinue) {
  const menu=document.createElement('div');menu.className='waypoint-menu';
  const title=document.createElement('strong');title.textContent=name;menu.append(title);
  const actions=[];
  if(onContinue)actions.push(['Continuer la trace',onContinue]);
  actions.push(['Supprimer la trace',()=>{map.closePopup();onDelete();}],['Fermer',()=>map.closePopup()]);
  for(const [label,action] of actions){const button=document.createElement('button');button.type='button';button.textContent=label;button.onclick=action;menu.append(button);}
  return menu;
}
function bindPathMenu(layer, content) {
  layer.on('click',event=>L.DomEvent.stopPropagation(event.originalEvent));
  const openMenu=event=>{L.DomEvent.stop(event.originalEvent);L.popup().setLatLng(event.latlng).setContent(content()).openOn(map);};
  if(typeof layer.getBounds==='function') {
    layer.on('dblclick',event=>{
      L.DomEvent.stop(event.originalEvent);
      map.closePopup();
      map.fitBounds(layer.getBounds(),{padding:[48,48],maxZoom:map.getMaxZoom()});
    });
    layer.on('contextmenu',openMenu);
  } else layer.on('dblclick contextmenu',openMenu);
}

function continueWaypointTrace(id) {
  window.setMapTraceVisible(`waypoints-${id}`,true);
  setWaypointPlacement(true);activeWaypointTraceId=id;map.closePopup();
}
function renameWaypointTrace(id,name) {
  for(const point of saved)if(point.traceId===id)point.traceName=name;
  persist();renderPlaces();
}

function persist(){if(!sharedPlaces)try{localStorage.setItem('b8n-waypoints',JSON.stringify(saved));}catch{notice('Enregistrement local impossible. Les repères restent disponibles pour cette session.');}updateLocation();window.dispatchEvent(new Event('waypointschange'));}
function entry(name,detail,onGo,onDelete){const row=document.createElement('div');row.className='entry';const label=document.createElement('button');label.className='label';label.textContent=name;const small=document.createElement('small');small.textContent=detail;label.append(small);label.onclick=onGo;const remove=document.createElement('button');remove.textContent='×';remove.setAttribute('aria-label',`Supprimer ${name}`);remove.onclick=onDelete;row.append(label,remove);return row;}
function deletePlace(point) {
  saved.splice(saved.indexOf(point), 1);
  if (sectionA === point.id) sectionA = null;
  if (sectionB === point.id) sectionB = null;
  persist();
  renderPlaces();
}
function renameWaypoint(point) {
  const name=prompt('Renommer le point',point.name)?.trim().slice(0,100);
  if(name)renameMapWaypoint(point.id,name);
}
function renameMapWaypoint(id,name) {
  const point=saved.find(place=>place.id===id);
  if(!point||point.name===name)return;
  point.name=name;map.closePopup();persist();renderPlaces();
}
function waypointMenu(point) {
  const menu = document.createElement('div');
  menu.className = 'waypoint-menu';
  const title = document.createElement('strong');
  title.textContent = point.name;
  menu.append(title);
  for (const [label, action] of [
    ['Renommer', () => renameWaypoint(point)],
    ['Déplacer', () => startWaypointMove(point)],
    ['Supprimer', () => deletePlace(point)],
    ['Continuer la trace', () => continueWaypointTrace(point.traceId)],
    ['Supprimer la trace', () => deleteWaypointTrace(point.traceId)],
    ['Fermer', () => map.closePopup()],
  ]) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.onclick = action;
    menu.append(button);
  }
  return menu;
}
function renderPlaces(){waypointLines.clearLayers();for(const trace of waypointTraces()){L.polyline(trace.waypoints.map(point=>[point.lat,point.lng]),{mapTraceId:`waypoints-${trace.id}`,color:'#fff',weight:10,opacity:1,interactive:false}).addTo(waypointLines);const line=L.polyline(trace.waypoints.map(point=>[point.lat,point.lng]),{mapTraceId:`waypoints-${trace.id}`,color:pathColor(trace.id),weight:6,opacity:1,className:'map-trace-line',bubblingMouseEvents:false}).addTo(waypointLines);bindPathMenu(line,()=>pathMenu(trace.name,()=>deleteWaypointTrace(trace.id),()=>continueWaypointTrace(trace.id)));}markers.clearLayers();saved.forEach((p,index)=>{const marker=L.marker([p.lat,p.lng],{mapTraceId:`waypoints-${p.traceId}`,draggable:true,icon:L.divIcon({className:sectionA===p.id?'waypoint waypoint-origin':'waypoint',iconSize:[16,16],iconAnchor:[8,8]})}).bindTooltip(()=>{const label=document.createElement('span');label.textContent=`P${index+1} · ${p.name}`;return label;}).bindPopup(waypointMenu(p)).addTo(markers);marker.getElement().style.backgroundColor=pathColor(p.traceId);marker.on('dblclick',event=>{L.DomEvent.stop(event.originalEvent);renameWaypoint(p);});marker.on('contextmenu',event=>{L.DomEvent.stop(event.originalEvent);marker.openPopup();});marker.on('dragend',()=>{const c=marker.getLatLng();p.lat=c.lat;p.lng=c.lng;persist();renderPlaces();});});$('personal-trace').hidden=!sharedPlaces;}
function addPlace(point=map.getCenter()){if(saved.length>=50){notice('Limite de 50 points atteinte.');return;}let number=1;while(saved.some(place=>place.name===`Point ${number}`))number++;const traceId=activeWaypointTraceId||(activeWaypointTraceId=placeId());window.setMapTraceVisible(`waypoints-${traceId}`,true);saved.push({id:placeId(),name:`Point ${number}`,lat:point.lat,lng:point.lng,traceId,traceName:saved.find(place=>place.traceId===traceId)?.traceName||''});persist();renderPlaces();notice('Point ajouté au lien.');}
$('crosshair').onclick=()=>addPlace();renderPlaces();
function restoreLocal(){activeWaypointTraceId=null;saved=localPlaces;sharedPlaces=false;sectionA=null;sectionB=null;window.dispatchEvent(new Event('restorelocaltrace'));persist();renderPlaces();}
$('personal-trace').onclick=restoreLocal;
window.isSharedMapLink=()=>sharedPlaces;
window.getSectionPlaces=()=>({a:saved.find(p=>p.id===sectionA),b:saved.find(p=>p.id===sectionB)});
window.getMapWaypoints=()=>saved;
window.getWaypointTraces=waypointTraces;
window.renameMapWaypointTrace=renameWaypointTrace;
const importedProfiles=new Map();
const importedLayers=new Set();
const savedGpxViews=new Map();
const savedGpxFlights=new Map();
const loadedStravaIds=new Set();
let stravaOverview=null,stravaOverviewRequest=null;
window.getImportedProfiles=()=>[...importedProfiles.values()].flat();
$('clear-map-items').onclick=()=>{
  if(!confirm('Supprimer toutes les traces, les repères et les GPX affichés sur la carte ?'))return;
  const wasSharedMap=sharedPlaces;
  map.closePopup();
  setWaypointPlacement(false);
  sharedPlaces=wasSharedMap;saved=[];activeWaypointTraceId=null;sectionA=null;sectionB=null;
  if(wasSharedMap){updateLocation();window.dispatchEvent(new Event('waypointschange'));}
  else{localPlaces=[];try{localStorage.removeItem('b8n-reference');}catch{}persist();}
  renderPlaces();
  for(const layer of importedLayers)map.removeLayer(layer);
  importedLayers.clear();importedProfiles.clear();savedGpxViews.clear();$('track-list').replaceChildren();
  hideStravaOverview();
  loadedStravaIds.clear();renderStravaSki();
  window.clearMapTraceData({clearLocal:!wasSharedMap});
  window.dispatchEvent(new Event('importedprofileschange'));
  notice('Traces, repères et GPX supprimés de la carte.');
};
restoreSharedLayerOptions();
updateLocation();
async function importGpx(file,sourceId=null,activityDate=null,savedRecord=null){if(file.size>10*1024*1024){notice('Fichier trop volumineux (maximum 10 Mo).');return;}
try{
  const xml=new DOMParser().parseFromString(await file.text(),'application/xml');
  if(xml.querySelector('parsererror')||xml.documentElement.localName!=='gpx')throw Error('GPX invalide');
  const gpxDate=activityDate||xml.querySelector('trkpt time,rtept time')?.textContent?.slice(0,10);
  const traceDate=/^\d{4}-\d{2}-\d{2}$/.test(gpxDate||'')?gpxDate:null;
  const point=node=>{const a=node.getAttribute('lat'),b=node.getAttribute('lon');if(a===null||b===null)return null;const lat=Number(a),lng=Number(b);return Number.isFinite(lat)&&Math.abs(lat)<=90&&Number.isFinite(lng)&&Math.abs(lng)<=180?[lat,lng]:null;};
  const group=L.featureGroup(),importId=placeId(),profiles=[];let distance=0,count=0;
  const removeImport=()=>{if(savedImport&&savedGpxViews.get(savedImport.id)?.importId===importId)savedGpxViews.delete(savedImport.id);map.removeLayer(group);importedLayers.delete(group);row.remove();importedProfiles.delete(importId);if(sourceId){loadedStravaIds.delete(sourceId);renderStravaSki();}window.dispatchEvent(new Event('importedprofileschange'));};
  const clientKey=crypto.randomUUID().replaceAll('-','');
  let savedImport=savedRecord;
  const saveImport=async()=>{
    if(savedImport)return savedImport;
    const form=new FormData();form.append('file',file,file.name);form.append('client_key',clientKey);
    const response=await fetch('/api/imports',{method:'POST',body:form});
    const data=await response.json().catch(()=>({error:'store_unavailable'}));
    if(!response.ok)throw Error(data.error==='trace_store_full'?'Stockage des traces plein.':`Enregistrement impossible (${data.error||response.status}).`);
    savedImport=data;
    savedGpxViews.set(data.id,{fit,importId});
    for(const profile of profiles)profile.cloud=data;
    window.dispatchEvent(new Event('importedprofileschange'));
    window.dispatchEvent(new Event('managedtraceschange'));
    return data;
  };
  const serializer=new XMLSerializer();
  for(const segment of xml.querySelectorAll('trkseg,rte')) {
    let points=[],pointNodes=[],elevations=[];
    const flush=()=>{
      if(points.length>1) {
        const id=`${importId}-${profiles.length}`,color=pathColor(id),title=sourceId?file.name:`${file.name} · ${profiles.length+1}`;
        const segmentGroup=L.featureGroup().addTo(group);
        L.polyline(points,{mapTraceId:id,color:'#fff',weight:10,opacity:1,interactive:false}).addTo(segmentGroup);
        const line=L.polyline(points,{mapTraceId:id,color,weight:6,opacity:1,className:'map-trace-line',bubblingMouseEvents:false}).addTo(segmentGroup);
        const segmentDistance=points.slice(1).reduce((sum,p,i)=>sum+map.distance(points[i],p),0);
        const profile={id,title,color,points,elevations:elevations.every(Number.isFinite)?elevations:null,date:traceDate,pointXml:pointNodes.join(''),imported:true,save:saveImport,cloud:savedImport,rename:name=>{profile.title=name;window.dispatchEvent(new Event('importedprofileschange'));},remove:()=>{
          map.closePopup();group.removeLayer(segmentGroup);profiles.splice(profiles.indexOf(profile),1);
          distance-=segmentDistance;count-=profile.points.length;
          row.querySelector('small').textContent=`${(distance/1000).toFixed(1)} km · ${count} points`;
          if(!group.getLayers().length)removeImport();
          else window.dispatchEvent(new Event('importedprofileschange'));
        }};
        profiles.push(profile);
        bindPathMenu(line,()=>pathMenu(file.name,removeImport));
      }
      points=[];pointNodes=[];elevations=[];
    };
    for(const node of segment.querySelectorAll('trkpt,rtept')) {
      const p=point(node);if(!p){flush();continue;}
      if(points.length)distance+=map.distance(points.at(-1),p);
      points.push(p);count++;
      const elevationNode=node.querySelector('ele'),elevation=Number(elevationNode?.textContent);
      elevations.push(elevationNode&&Number.isFinite(elevation)?elevation:null);
      // Preserve the original point metadata while exporting routes as GPX tracks.
      const exported=xml.createElementNS('http://www.topografix.com/GPX/1/1','trkpt');
      exported.setAttribute('lat',node.getAttribute('lat'));exported.setAttribute('lon',node.getAttribute('lon'));
      for(const child of node.childNodes)exported.append(child.cloneNode(true));
      pointNodes.push(serializer.serializeToString(exported));
    }
    flush();
  }
  for(const node of xml.querySelectorAll('wpt')){const p=point(node);if(p){const title=document.createElement('span');title.textContent=node.querySelector('name')?.textContent||'Point GPX';L.circleMarker(p,{radius:5,color:'#234d38',fillColor:profiles[0]?.color||pathColor(importId),fillOpacity:1}).bindPopup(title).addTo(group);count++;}}
  if(!group.getBounds().isValid())throw Error('Aucune trace ou position exploitable');
  group.addTo(map);importedLayers.add(group);const fit=()=>map.fitBounds(group.getBounds(),{padding:[60,60],maxZoom:15});fit();
  const row=entry(file.name,`${(distance/1000).toFixed(1)} km · ${count} points`,()=>{fit();$('close').click();},removeImport);$('track-list').append(row);importedProfiles.set(importId,profiles);if(savedRecord)savedGpxViews.set(savedRecord.id,{fit,importId});if(sourceId){loadedStravaIds.add(sourceId);renderStravaSki();}window.dispatchEvent(new Event('importedprofileschange'));$('close').click();notice('GPX affiché sur la carte.');
}catch(error){notice(`Import impossible : ${error.message}.`);}}
$('gpx').onchange=e=>{const file=e.target.files[0];e.target.value='';if(file)importGpx(file);};
window.openSavedGpx=async record=>{
  const existing=savedGpxViews.get(record.id);
  if(existing){
    existing.fit();closeTools();
    window.dispatchEvent(new Event('importedprofileschange'));
    return;
  }
  if(savedGpxFlights.has(record.id))return savedGpxFlights.get(record.id);
  const flight=(async()=>{
    const response=await fetch(`/api/imports/${encodeURIComponent(record.id)}/gpx`);
    if(!response.ok)throw Error('GPX enregistré indisponible.');
    const file=new File([await response.blob()],`${record.name}.gpx`,{type:'application/gpx+xml'});
    await importGpx(file,null,null,record);
  })();
  savedGpxFlights.set(record.id,flight);
  try{await flight;}finally{savedGpxFlights.delete(record.id);}
};

let stravaTracks=[];
function stravaTitle(item){
  const [year,month,day]=item.date.slice(0,10).split('-');
  const months=['JAN','FEB','MAR','APR','MAY','JUN','JUL','AUG','SEP','OCT','NOV','DEC'];
  return `${day}${months[Number(month)-1]}${year.slice(-2)} · ${item.title} · D+ ${Math.round(item.elevation_gain_m).toLocaleString('fr-FR')} m`;
}
function hideStravaOverview(){
  stravaOverviewRequest?.abort();stravaOverviewRequest=null;
  if(stravaOverview){map.removeLayer(stravaOverview);stravaOverview=null;}
  $('strava-all').textContent='Afficher toutes les sorties';
  $('strava-all').disabled=!stravaTracks.length;
}
function renderStravaSki(){
  const query=$('strava-search').value.trim().toLocaleLowerCase('fr');
  const matches=stravaTracks.filter(item=>stravaTitle(item).toLocaleLowerCase('fr').includes(query)||item.date.includes(query));
  $('strava-list').replaceChildren();
  for(const item of matches){
    const displayTitle=stravaTitle(item);
    const button=document.createElement('button');button.type='button';button.className='strava-item';
    const title=document.createElement('strong');title.textContent=displayTitle;
    const detail=document.createElement('small');detail.textContent=`${item.points.toLocaleString('fr-FR')} points${loadedStravaIds.has(item.id)?' · affichée':''}`;
    button.append(title,detail);button.disabled=loadedStravaIds.has(item.id);
    button.onclick=async()=>{
      button.disabled=true;$('strava-status').textContent=`Chargement : ${displayTitle}`;
      try{
        const response=await fetch(`/strava-ski/${encodeURIComponent(item.id)}.gpx`);
        if(!response.ok)throw Error(`HTTP ${response.status}`);
        const blob=await response.blob();
        await importGpx({name:displayTitle,size:blob.size,text:()=>blob.text()},item.id,item.date.slice(0,10));
      }catch(error){notice(`Trace indisponible : ${error.message}.`);}
      finally{$('strava-status').textContent=`${stravaTracks.length} sorties disponibles`;renderStravaSki();}
    };
    $('strava-list').append(button);
  }
  if(!matches.length&&stravaTracks.length)$('strava-list').textContent='Aucune sortie trouvée.';
}
$('strava-search').oninput=renderStravaSki;
$('strava-all').onclick=async()=>{
  if(stravaOverview){hideStravaOverview();return;}
  const button=$('strava-all'),controller=new AbortController();
  stravaOverviewRequest=controller;button.disabled=true;$('strava-status').textContent='Chargement de toutes les sorties…';
  try{
    const response=await fetch('/strava-ski/overview.json',{signal:controller.signal});
    if(!response.ok)throw Error(`HTTP ${response.status}`);
    const tracks=await response.json();
    if(!Array.isArray(tracks)||tracks.length!==stravaTracks.length)throw Error('Aperçu incomplet');
    const titles=new Map(stravaTracks.map(item=>[item.id,stravaTitle(item)]));
    const group=L.featureGroup();
    for(const track of tracks){
      if(!titles.has(track.id)||!Array.isArray(track.segments))throw Error('Aperçu invalide');
      for(const points of track.segments){
        if(!Array.isArray(points)||points.length<2)continue;
        const label=document.createElement('span');label.textContent=titles.get(track.id);
        L.polyline(points,{color:pathColor(track.id),weight:3,opacity:.8}).bindTooltip(label).addTo(group);
      }
    }
    if(!group.getBounds().isValid())throw Error('Aucune trace exploitable');
    group.addTo(map);stravaOverview=group;
    button.textContent='Masquer toutes les sorties';$('close').click();
    notice(`${tracks.length} sorties affichées en aperçu.`);
  }catch(error){if(error.name!=='AbortError')notice(`Affichage impossible : ${error.message}.`);}
  finally{if(stravaOverviewRequest===controller)stravaOverviewRequest=null;button.disabled=false;$('strava-status').textContent=`${stravaTracks.length} sorties disponibles`;}
};
fetch('/strava-ski').then(response=>response.ok?response.json():Promise.reject(Error(`HTTP ${response.status}`)))
  .then(items=>{stravaTracks=items.sort((a,b)=>b.date.localeCompare(a.date));$('strava-status').textContent=`${items.length} sorties disponibles`;$('strava-all').disabled=!items.length;renderStravaSki();})
  .catch(()=>$('strava-status').textContent='Sorties temporairement indisponibles.');
