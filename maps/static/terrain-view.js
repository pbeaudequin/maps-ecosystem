'use strict';

// The established Leaflet map remains the source of layer state and editing.
// MapLibre mirrors its visible layers for a read-only, terrain-aware view.
(() => {
  const button = document.getElementById('map-mode');
  const container = document.getElementById('map-3d');
  const pivotButton = document.createElement('button');
  pivotButton.id = 'terrain-pivot';
  pivotButton.type = 'button';
  pivotButton.hidden = true;
  pivotButton.textContent = '⊙';
  pivotButton.title = 'Choisir le pivot';
  pivotButton.setAttribute('aria-label', 'Choisir le pivot');
  pivotButton.setAttribute('aria-pressed', 'false');
  document.getElementById('north').after(pivotButton);
  const pivotTarget = document.createElement('button');
  pivotTarget.id = 'terrain-pivot-target';
  pivotTarget.type = 'button';
  pivotTarget.hidden = true;
  pivotTarget.title = 'Libérer le pivot';
  pivotTarget.setAttribute('aria-label', 'Libérer le pivot');
  container.append(pivotTarget);
  let choosingPivot = false, pivot = null;
  const tileDefinitions = new Map();
  const rasterLayers = new Map();
  const markerLayers = new Map();
  const imageLayers = new Map();
  const watched = new WeakSet();
  const blankTile = Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='), c => c.charCodeAt(0));
  let lib, view, active = false, syncing = false, commandDragging = false, timer, generation = 0, bridgeInstalled = false;
  let handlers, beginCommandDrag, layerObjects = new Map(), rasterOrder = '', vectorSignature = '';

  // Leaflet 1.9.4 has no GridLayer pause API. Keep layer membership and view
  // state for the controls, but stop hidden tile loading (including new layers).
  const updateGrid = L.GridLayer.prototype._update;
  L.GridLayer.prototype._update = function (...args) {
    if (active && this._map === map) return;
    return updateGrid.apply(this, args);
  };
  function clear2DTiles() {
    map.eachLayer(layer => {if (layer instanceof L.GridLayer) layer.redraw();});
  }
  function resume2DTiles() {
    // _resetView also respects minZoom/maxZoom after a 3D zoom or layer toggle.
    map.eachLayer(layer => {if (layer instanceof L.GridLayer) layer._resetView();});
    queueNearbyTiles();
  }

  const delay = (ms, signal) => new Promise((resolve, reject) => {
    if (signal.aborted) {reject(new DOMException('Aborted', 'AbortError')); return;}
    const aborted = () => {clearTimeout(timerId); reject(new DOMException('Aborted', 'AbortError'));};
    const timerId = setTimeout(() => {signal.removeEventListener('abort', aborted); resolve();}, ms);
    signal.addEventListener('abort', aborted, {once:true});
  });
  async function fetchTile(params, controller) {
    const url = new URL(params.url);
    const definition = tileDefinitions.get(url.hostname);
    if (!definition) throw Error('Calque indisponible');
    const [z, x, y] = url.pathname.slice(1).split('/').map(Number);
    if (definition.sunshine && window.mapsConfig?.annualPilot?.tilePath) {
      const center = L.latLng(window.mapsConfig.annualPilot.lat, window.mapsConfig.annualPilot.lon);
      const inside = [[0,0],[1,0],[0,1],[1,1]].every(([dx,dy]) =>
        center.distanceTo(map.unproject([(x+dx)*256,(y+dy)*256],z)) <= 4970);
      if (inside) return {data:blankTile.buffer.slice(0)};
    }
    const target = definition.url.replace('{z}', z).replace('{x}', x).replace('{y}', y);
    const deadline = Date.now() + 180000;
    for (;;) {
      const response = await fetch(target, {signal:controller.signal});
      if ([202, 429, 503].includes(response.status) && Date.now() < deadline) {
        const seconds = Math.max(2, Math.min(10, Number(response.headers.get('Retry-After')) || 5));
        await response.body?.cancel();
        await delay(seconds * 1000, controller.signal);
        continue;
      }
      if (!response.ok) throw Error(`Calque indisponible (${response.status})`);
      return {data:await response.arrayBuffer()};
    }
  }

  function paneOrder(layer) {
    const pane = map.getPane(layer.options?.pane || 'overlayPane');
    return Number.parseInt(pane && getComputedStyle(pane).zIndex, 10) || 0;
  }
  function layerOpacity(layer) {
    const pane = map.getPane(layer.options?.pane || 'overlayPane');
    const paneOpacity = pane ? Number(getComputedStyle(pane).opacity) : 1;
    return (layer.options.opacity ?? 1) * (Number.isFinite(paneOpacity) ? paneOpacity : 1);
  }
  function tileDescription(layer) {
    const options = layer.options || {};
    const sunshine = layer instanceof L.GridLayer && !(layer instanceof L.TileLayer) && options.pane === 'annualSunPane';
    if (!(layer instanceof L.TileLayer) && !sunshine) return null;
    const template = sunshine ? `/sunshine/v1/{z}/{x}/{y}/${document.getElementById('annual-sun-period').value}.png` : layer._url;
    if (!template || !template.startsWith('/')) return null;
    const bounds = options.bounds ? L.latLngBounds(options.bounds) : null;
    return {
      url:template, sunshine, minZoom:options.minZoom ?? 0,
      maxZoom:options.maxNativeZoom ?? options.maxZoom ?? 18,
      bounds:bounds?.isValid() ? [bounds.getWest(),bounds.getSouth(),bounds.getEast(),bounds.getNorth()] : undefined,
      opacity:layerOpacity(layer), order:paneOrder(layer) * 100 + (Number(options.zIndex) || 0),
      attribution:options.attribution || '',
    };
  }
  function schedule() {
    if (!active || !view) return;
    clearTimeout(timer);
    timer = setTimeout(syncLayers, 120);
  }
  function watch(layer) {
    if (watched.has(layer)) return;
    watched.add(layer);
    layer.on('load', schedule);
  }
  function removeRaster(id) {
    if (view.getLayer(id)) view.removeLayer(id);
    if (view.getSource(id)) view.removeSource(id);
    rasterLayers.delete(id);
    tileDefinitions.delete(id);
    rasterOrder = '';
  }
  function syncRaster(layers) {
    const present = new Set();
    const descriptions = [];
    const combineSlopes = layers.includes(base) && layers.includes(product) &&
      layerOpacity(base) === 1 && layerOpacity(product) === .4;
    for (const layer of layers) {
      if (combineSlopes && layer === product) continue;
      const description = tileDescription(layer);
      if (!description) continue;
      if (combineSlopes && layer === base)
        description.url = description.url.replace('/tiles/topo/', '/tiles/topo-slopes/');
      watch(layer);
      const id = 'r' + L.stamp(layer);
      present.add(id);
      descriptions.push({id,description,topographic:layer === base || layer === product});
    }
    for (const id of rasterLayers.keys()) if (!present.has(id)) removeRaster(id);
    descriptions.sort((a,b) => a.description.order - b.description.order);
    for (const {id,description,topographic} of descriptions) {
      const signature = JSON.stringify([description.url,description.sunshine,description.maxZoom,description.bounds]);
      if (rasterLayers.has(id) && rasterLayers.get(id) !== signature) removeRaster(id);
      if (!rasterLayers.has(id)) {
        tileDefinitions.set(id, description);
        const source = {type:'raster', tiles:[`mapsraster://${id}/{z}/{x}/{y}`], tileSize:256,
          maxzoom:description.maxZoom, attribution:description.attribution};
        if (description.bounds) source.bounds = description.bounds;
        view.addSource(id, source);
        // Retain cartographic detail near the center and use coarser tiles toward the horizon.
        if (topographic) view.setSourceTileLodParams(6, 3, id);
        else view.setSourceTileLodParams(1, 1, id);
        view.addLayer({id, type:'raster', source:id, minzoom:Math.max(0, description.minZoom - 1),
          paint:{'raster-opacity':description.opacity, 'raster-fade-duration':0}}, 'leaflet-fill');
        rasterLayers.set(id, signature);
        rasterOrder = '';
      } else {
        tileDefinitions.set(id, description);
        if (view.getPaintProperty(id, 'raster-opacity') !== description.opacity)
          view.setPaintProperty(id, 'raster-opacity', description.opacity);
      }
    }
    const order = descriptions.map(item => item.id).join(',');
    if (rasterOrder !== order) {
      for (const {id} of descriptions) view.moveLayer(id, 'leaflet-fill');
      rasterOrder = order;
    }
  }
  function featureFor(layer) {
    if (!(layer instanceof L.Path) || typeof layer.toGeoJSON !== 'function') return null;
    const result = layer.toGeoJSON();
    if (layer instanceof L.Circle && layer.getRadius() > 0) {
      const center = layer.getLatLng(), radius = layer.getRadius();
      const longitudeScale = Math.max(0.01, Math.cos(center.lat * Math.PI / 180));
      const ring = Array.from({length:65}, (_, i) => {
        const angle = i * 2 * Math.PI / 64;
        return [center.lng + radius * Math.cos(angle) / (111320 * longitudeScale),
          center.lat + radius * Math.sin(angle) / 111320];
      });
      result.geometry = {type:'Polygon', coordinates:[ring]};
    }
    if (!result?.geometry?.coordinates?.length) return null;
    const options = layer.options || {};
    return {type:'Feature', geometry:result.geometry, properties:{
      id:String(L.stamp(layer)), color:options.color || '#3388ff', weight:options.weight ?? 3,
      opacity:options.stroke === false ? 0 : options.opacity ?? 1,
      fill:options.fill === false ? 0 : options.fillOpacity ?? 0,
      fillColor:options.fillColor || options.color || '#3388ff',
      radius:layer.getRadius?.() ?? 5, dash:!!options.dashArray,
    }};
  }
  function showPopup(layer, lngLat) {
    const popup = layer?.getPopup?.() || layer?.getTooltip?.();
    if (!popup) return;
    let content = popup.getContent();
    if (typeof content === 'function') content = content(layer);
    if (!content) return;
    const node = document.createElement('div');
    if (content instanceof Node) node.append(content.isConnected ? content.cloneNode(true) : content);
    else node.textContent = String(content);
    new lib.Popup({maxWidth:'320px'}).setLngLat(lngLat).setDOMContent(node).addTo(view);
  }
  function syncVectors(layers) {
    const features = [];
    layerObjects = new Map();
    for (const layer of layers) {
      const feature = featureFor(layer);
      if (!feature) continue;
      feature.properties.order = paneOrder(layer) * 100000 + features.length;
      features.push(feature);
      layerObjects.set(feature.properties.id, layer);
    }
    const data = {type:'FeatureCollection',features};
    const signature = JSON.stringify(data);
    if (signature !== vectorSignature) {
      view.getSource('leaflet-vectors').setData(data);
      vectorSignature = signature;
    }
  }
  function syncMarkers(layers) {
    const present = new Set();
    for (const layer of layers) {
      if (!(layer instanceof L.Marker) || !layer.getLatLng() || !layer.getElement()) continue;
      const id = String(L.stamp(layer));
      present.add(id);
      const position = layer.getLatLng();
      const icon = layer.getElement().cloneNode(true);
      icon.classList.remove('leaflet-marker-icon','leaflet-zoom-animated','leaflet-interactive');
      icon.style.position = 'relative'; icon.style.transform = ''; icon.style.margin = '0';
      const tooltip = layer.getTooltip();
      const originalLabel = tooltip?.options.permanent && tooltip.getElement();
      const label = originalLabel && getComputedStyle(originalLabel).display !== 'none' ? originalLabel.cloneNode(true) : null;
      if (label) {
        label.classList.remove('leaflet-zoom-animated');
        label.style.position = 'relative'; label.style.transform = ''; label.style.left = '0'; label.style.top = '0';
      }
      const signature = icon.outerHTML + (label?.outerHTML || '');
      const existing = markerLayers.get(id);
      if (existing?.signature === signature) {
        existing.marker.setLngLat([position.lng,position.lat]);
        continue;
      }
      existing?.marker.remove();
      const wrapper = document.createElement('div');
      wrapper.append(icon);
      if (label) wrapper.append(label);
      wrapper.addEventListener('click', event => {event.stopPropagation(); showPopup(layer, [layer.getLatLng().lng,layer.getLatLng().lat]);});
      const marker = new lib.Marker({element:wrapper, anchor:'center'}).setLngLat([position.lng,position.lat]).addTo(view);
      markerLayers.set(id, {marker,signature});
    }
    for (const [id, entry] of markerLayers) if (!present.has(id)) {entry.marker.remove(); markerLayers.delete(id);}
  }
  function syncImages(layers) {
    const present = new Set();
    for (const layer of layers) {
      if (!(layer instanceof L.ImageOverlay) || !layer.getBounds().isValid()) continue;
      const id = 'i' + L.stamp(layer);
      const bounds = layer.getBounds();
      const url = layer.getElement()?.src;
      if (!url) continue;
      present.add(id);
      const coordinates = [[bounds.getWest(),bounds.getNorth()],[bounds.getEast(),bounds.getNorth()],
        [bounds.getEast(),bounds.getSouth()],[bounds.getWest(),bounds.getSouth()]];
      const signature = JSON.stringify([url,coordinates]);
      if (imageLayers.has(id) && imageLayers.get(id) !== signature) {
        view.removeLayer(id); view.removeSource(id); imageLayers.delete(id);
      }
      if (!imageLayers.has(id)) {
        view.addSource(id, {type:'image',url,coordinates});
        view.addLayer({id,type:'raster',source:id,paint:{'raster-opacity':layerOpacity(layer),'raster-fade-duration':0}});
        imageLayers.set(id, signature);
      } else view.setPaintProperty(id,'raster-opacity',layerOpacity(layer));
    }
    for (const id of imageLayers.keys()) if (!present.has(id)) {
      view.removeLayer(id); view.removeSource(id); imageLayers.delete(id);
    }
  }
  function syncLayers() {
    if (!active || !view?.getLayer('leaflet-fill')) return;
    try {
      const layers = Object.values(map._layers).filter(layer => window.isMapTraceVisible(layer.options?.mapTraceId));
      syncRaster(layers);
      syncVectors(layers);
      syncMarkers(layers);
      syncImages(layers);
    } catch (error) {
      console.error('Synchronisation 3D:', error);
      notice('Un calque ne peut pas être affiché en 3D. Revenez en 2D pour le consulter.');
    }
  }
  function addVectorStyle() {
    view.addSource('leaflet-vectors', {type:'geojson',data:{type:'FeatureCollection',features:[]}});
    view.addLayer({id:'leaflet-fill',type:'fill',source:'leaflet-vectors',
      filter:['==',['geometry-type'],'Polygon'], layout:{'fill-sort-key':['get','order']},
      paint:{'fill-color':['get','fillColor'],'fill-opacity':['get','fill']}});
    view.addLayer({id:'leaflet-line',type:'line',source:'leaflet-vectors',
      filter:['all',['!=',['geometry-type'],'Point'],['==',['get','dash'],false]], layout:{'line-sort-key':['get','order']},
      paint:{'line-color':['get','color'],'line-width':['get','weight'],'line-opacity':['get','opacity']}});
    view.addLayer({id:'leaflet-dash',type:'line',source:'leaflet-vectors',
      filter:['all',['!=',['geometry-type'],'Point'],['==',['get','dash'],true]], layout:{'line-sort-key':['get','order']},
      paint:{'line-color':['get','color'],'line-width':['get','weight'],'line-opacity':['get','opacity'],'line-dasharray':[2,2]}});
    view.addLayer({id:'leaflet-circle',type:'circle',source:'leaflet-vectors',
      filter:['==',['geometry-type'],'Point'], layout:{'circle-sort-key':['get','order']},
      paint:{'circle-radius':['get','radius'],'circle-color':['get','fillColor'],
        'circle-opacity':['get','fill'],'circle-stroke-color':['get','color'],
        'circle-stroke-width':['get','weight'],'circle-stroke-opacity':['get','opacity']}});
    view.on('click', event => {
      const found = view.queryRenderedFeatures(event.point, {layers:['leaflet-circle','leaflet-dash','leaflet-line','leaflet-fill']});
      const layer = found.length && layerObjects.get(found[0].properties.id);
      if (layer) showPopup(layer, event.lngLat);
    });
  }
  function sync2D(mapView) {
    if (!active || syncing || commandDragging || view !== mapView) return;
    syncing = true;
    const center = mapView.getCenter();
    map.setView([center.lat,center.lng], Math.round(mapView.getZoom()+1), {animate:false});
    syncing = false;
    schedule();
  }
  function choosePivot(choosing) {
    choosingPivot = choosing;
    pivotButton.setAttribute('aria-pressed', String(choosing));
    container.classList.toggle('choosing-pivot', choosing);
  }
  function updatePivot(point) {
    const changed = Boolean(point) !== Boolean(pivot);
    pivot = point;
    pivotTarget.hidden = !point;
    if (!changed) return;
    view.scrollZoom.disable();
    view.scrollZoom.enable(point ? {around:'center'} : undefined);
  }
  function selectPivot(point, zoom = view.getZoom()) {
    choosePivot(false);
    updatePivot(point);
    view.jumpTo({center:point,zoom});
    notice(finePointer ? 'Pivot fixé · ⌘ + glisser pour orbiter · Glissez pour déplacer la carte.' :
      'Pivot fixé · Deux doigts pour orbiter · Un doigt pour déplacer la carte.');
  }
  document.addEventListener('maps:place-selected', event => {
    if (!active) return;
    const {lat,lon,zoom} = event.detail;
    event.preventDefault();
    selectPivot(new lib.LngLat(lon,lat), zoom - 1);
  });
  pivotButton.addEventListener('click', () => {
    choosePivot(!choosingPivot);
    notice(choosingPivot ? 'Choisissez un point sur le relief ou un sommet.' : '', 0);
  });
  pivotTarget.addEventListener('click', () => {
    if (choosingPivot) selectPivot(pivot);
    else {updatePivot(null); notice('Pivot libéré.');}
  });
  document.addEventListener('keydown', event => {
    if (event.defaultPrevented || !active) return;
    if (event.key === '@' && !pivotButton.hidden && !event.repeat && !event.isComposing && !event.metaKey &&
        !event.target.isContentEditable && !event.target.closest?.('input,textarea,select,dialog[open]')) {
      event.preventDefault();
      pivotButton.click();
      return;
    }
    if (event.key !== 'Escape') return;
    if (choosingPivot) {choosePivot(false); notice('');}
    else if (pivot) {updatePivot(null); notice('Pivot libéré.');}
  });

  function enablePivotTouch(mapView) {
    const canvas = mapView.getCanvasContainer();
    let gesture;
    const options = {capture:true, passive:false};
    function measure(event) {
      const [first, second] = event.touches;
      const dx = second.clientX - first.clientX, dy = second.clientY - first.clientY;
      return {angle:Math.atan2(dy, dx), distance:Math.max(1, Math.hypot(dx, dy)),
        y:(first.clientY + second.clientY) / 2};
    }
    function start(event) {
      if (!pivot || event.touches.length !== 2) return;
      event.preventDefault();
      event.stopPropagation();
      gesture = {...measure(event), bearing:mapView.getBearing(), pitch:mapView.getPitch(), zoom:mapView.getZoom()};
    }
    function move(event) {
      if (!gesture || !pivot || event.touches.length !== 2) return;
      event.preventDefault();
      event.stopPropagation();
      const sample = measure(event);
      const angle = Math.atan2(Math.sin(sample.angle - gesture.angle), Math.cos(sample.angle - gesture.angle));
      mapView.jumpTo({center:pivot, bearing:gesture.bearing - angle * 180 / Math.PI,
        zoom:gesture.zoom + Math.log2(sample.distance / gesture.distance),
        pitch:Math.max(0, Math.min(75, gesture.pitch - (sample.y - gesture.y) * .35))});
    }
    function finish() {gesture = null;}
    canvas.addEventListener('touchstart', start, options);
    canvas.addEventListener('touchmove', move, options);
    canvas.addEventListener('touchend', finish, true);
    canvas.addEventListener('touchcancel', finish, true);
  }

  function commandCamera(bearing, pitch, dx, dy) {
    return {bearing:bearing + dx * .4, pitch:Math.max(0, Math.min(75, pitch - dy * .35))};
  }
  function enableCommandDrag(mapView, settle) {
    let drag = null, frame = null;
    const canvas = mapView.getCanvas();
    function apply() {
      frame = null;
      if (!drag) return;
      // Retarget one movement, as the keyboard does, instead of ending it on
      // every sample and waking all of the work attached to moveend.
      mapView.easeTo({bearing:drag.bearing, pitch:drag.pitch, center:pivot || undefined,
        easeId:'command-drag', duration:70, easing:t => 1 - (1 - t) ** 2});
    }
    function move(event) {
      if (!drag) return;
      // Avoid MapLibre terrain picking (GPU readback) on every raw pointer sample.
      event.stopPropagation();
      // Clamp each delta so reversing direction at the pitch limit is immediate.
      Object.assign(drag, commandCamera(drag.bearing, drag.pitch, event.clientX - drag.x, event.clientY - drag.y));
      drag.x = event.clientX; drag.y = event.clientY;
      if (frame === null) frame = requestAnimationFrame(apply);
    }
    function keyUp(event) {if (event.key === 'Meta') finish();}
    function finish() {
      if (!drag) return;
      if (frame !== null) {
        cancelAnimationFrame(frame);
        if (active) apply();
        frame = null;
      }
      drag = null; commandDragging = false;
      window.removeEventListener('mousemove', move, true);
      window.removeEventListener('mouseup', finish, true);
      window.removeEventListener('keyup', keyUp, true);
      window.removeEventListener('blur', finish);
      canvas.style.cursor = '';
      settle();
      if (!mapView.isMoving()) sync2D(mapView);
    }
    function start(original) {
      finish();
      drag = {x:original.clientX,y:original.clientY,
        bearing:mapView.getBearing(),pitch:mapView.getPitch()};
      commandDragging = true;
      canvas.style.cursor = 'grabbing';
      window.addEventListener('mousemove', move, true);
      window.addEventListener('mouseup', finish, true);
      window.addEventListener('keyup', keyUp, true);
      window.addEventListener('blur', finish, {once:true});
    }
    mapView.on('mousedown', event => {
      const original = event.originalEvent;
      if (!active || !original.metaKey || original.button !== 0) return;
      event.preventDefault();
      start(original);
    });
    mapView.on('remove', finish);
    return start;
  }
  function adaptiveResolution(mapView) {
    const stillRatio = mapView.getPixelRatio();
    const movingRatio = Math.min(stillRatio, 0.85);
    let restoreTimer, resizing = false;
    function resize(ratio) {
      // setPixelRatio also emits movement events during resize.
      if (mapView.getPixelRatio() === ratio) return;
      resizing = true;
      try { mapView.setPixelRatio(ratio); }
      finally { resizing = false; }
    }
    function restore() {
      if (commandDragging || mapView.isMoving()) return;
      resize(stillRatio);
    }
    mapView.on('movestart', () => {
      if (resizing || !active) return;
      clearTimeout(restoreTimer);
      resize(movingRatio);
    });
    function settle() {
      if (resizing) return;
      clearTimeout(restoreTimer);
      restoreTimer = setTimeout(restore, 450);
    }
    mapView.on('moveend', settle);
    mapView.on('remove', () => clearTimeout(restoreTimer));
    return settle;
  }

  function installSummits(mapView) {
    const labels = document.createElement('div');
    labels.className = 'terrain-summits';
    container.append(labels);
    const number = new Intl.NumberFormat('fr-FR', {maximumFractionDigits: 1});
    let observerRequest, popup, timer, lastViewpoint, lastPeaks;
    const minPitch = 60;

    function clear() {
      clearTimeout(timer);
      observerRequest?.abort();
      popup?.remove();
      labels.replaceChildren();
    }

    function camera() {
      // MapLibre 6.21 exposes camera projection metrics through its pinned renderer.
      const projection = mapView._camera.projectedCamera;
      const {worldSize, cameraToCenterDistance, pixelsPerMeter} = projection;
      const radians = Math.PI / 180;
      const pitch = mapView.getPitch() * radians, bearing = mapView.getBearing() * radians;
      const center = lib.MercatorCoordinate.fromLngLat(mapView.getCenter());
      const horizontal = cameraToCenterDistance * Math.sin(pitch) / worldSize;
      const point = new lib.MercatorCoordinate(
        center.x - horizontal * Math.sin(bearing),
        center.y + horizontal * Math.cos(bearing)
      ).toLngLat().wrap();
      const altitude = mapView.getCameraTargetElevation() + cameraToCenterDistance * Math.cos(pitch) / pixelsPerMeter;
      const ground = mapView.queryTerrainElevation(point);
      if (!Number.isFinite(ground) || !Number.isFinite(altitude) || altitude - ground > 10000) return null;
      return {lat: +point.lat.toFixed(5), lon: +point.lng.toFixed(5),
        height_m: Math.max(0, Math.round(altitude - ground)), radius_km: 40};
    }

    async function showDetails(peak, anchor) {
      popup?.remove();
      const request = new AbortController();
      const card = document.createElement('div');
      card.className = 'terrain-summit-card';
      const title = document.createElement('strong');
      title.textContent = peak.name;
      const location = document.createElement('p');
      location.textContent = anchor.lastElementChild.textContent + ' à vol d’oiseau';
      const summary = document.createElement('p');
      summary.textContent = 'Chargement de la fiche…';
      summary.setAttribute('role', 'status');
      const visit = document.createElement('button');
      visit.type = 'button';
      visit.textContent = 'Voir depuis ce sommet';
      visit.addEventListener('click', () => {
        const summit = lib.MercatorCoordinate.fromLngLat([peak.lon, peak.lat]);
        const origin = lib.MercatorCoordinate.fromLngLat([lastViewpoint.lon, lastViewpoint.lat]);
        const dx = origin.x - summit.x;
        const dy = origin.y - summit.y;
        const bearing = Math.atan2(dx - Math.round(dx), -dy);
        // Offset the target so the camera itself sits over the summit.
        const pitch = mapView.getMaxPitch();
        const {cameraToCenterDistance, worldSize} = mapView._camera.projectedCamera;
        const offset = cameraToCenterDistance * Math.sin(pitch * Math.PI / 180) / worldSize;
        const center = new lib.MercatorCoordinate(
          summit.x + offset * Math.sin(bearing),
          summit.y - offset * Math.cos(bearing)
        ).toLngLat().wrap();
        popup.remove();
        updatePivot(null);
        mapView.jumpTo({center, bearing:bearing * 180 / Math.PI, pitch});
      });
      card.append(title, location, summary, visit);
      popup = new lib.Popup({maxWidth: '18rem', closeOnMove: true})
        .setLngLat([peak.lon, peak.lat]).setDOMContent(card).addTo(mapView);
      popup.once('close', () => request.abort());
      try {
        const query = new URLSearchParams({name:peak.name, kind:'summit', lat:peak.lat, lon:peak.lon});
        const response = await fetch('/api/horizon/place-details?' + query, {signal:request.signal});
        if (!response.ok) throw Error('Fiche indisponible');
        const {details} = await response.json();
        if (request.signal.aborted) return;
        summary.textContent = details?.description || 'Aucun résumé Wikipédia disponible.';
        if (details?.photo?.src?.startsWith('https://') && details.photo.url?.startsWith('https://')) {
          const figure = document.createElement('figure');
          const picture = document.createElement('img');
          picture.src = details.photo.src;
          picture.alt = peak.name;
          picture.addEventListener('error', () => figure.remove(), {once:true});
          const caption = document.createElement('figcaption');
          const credit = document.createElement('a');
          credit.href = details.photo.url;
          credit.textContent = details.photo.credit || 'Wikimedia Commons';
          caption.append(credit);
          figure.append(picture, caption);
          summary.after(figure);
        }
        if (details?.article?.startsWith('https://')) {
          const article = document.createElement('a');
          article.textContent = 'Wikipédia';
          article.href = details.article;
          visit.before(article);
        }
      } catch {
        if (!request.signal.aborted) summary.textContent = 'Fiche temporairement indisponible.';
      }
    }

    function paint(peaks) {
      const area = labels.getBoundingClientRect();
      const occupied = [];
      const bearing = mapView.getBearing();
      for (const peak of peaks) {
        const direction = ((peak.azimuth - bearing + 540) % 360) - 180;
        if (Math.abs(direction) >= 90) continue;
        const {x, y} = mapView.project([peak.lon, peak.lat]);
        if (x < 0 || x > area.width || y < 0 || y > area.height) continue;
        const label = document.createElement('button');
        label.type = 'button';
        label.className = 'terrain-summit';
        label.style.left = x + 'px';
        label.style.top = y + 'px';
        const title = document.createElement('strong');
        title.textContent = peak.name;
        const distance = document.createElement('span');
        distance.textContent = number.format(peak.elevation_m) + ' m · ' + number.format(peak.distance_km) + ' km';
        label.append(title, distance);
        labels.append(label);
        const box = label.getBoundingClientRect();
        if (box.left < area.left || box.right > area.right || box.top < area.top ||
            occupied.some(a => a.left < box.right && box.left < a.right && a.top < box.bottom && box.top < a.bottom)) {
          label.remove();
          continue;
        }
        occupied.push(box);
        label.addEventListener('click', () => {
          if (choosingPivot) selectPivot(new lib.LngLat(peak.lon, peak.lat));
          else showDetails(peak, label);
        });
        if (occupied.length === 14) break;
      }
    }

    async function load() {
      const viewpoint = camera();
      if (!viewpoint) return;
      if (lastViewpoint && JSON.stringify(lastViewpoint) === JSON.stringify(viewpoint)) {
        paint(lastPeaks);
        return;
      }
      const request = new AbortController();
      observerRequest = request;
      try {
        const response = await fetch('/api/horizon/panorama', {method:'POST',
          headers:{'Content-Type':'application/json'}, body:JSON.stringify(viewpoint), signal:request.signal});
        if (!response.ok) return;
        const {named_peaks} = await response.json();
        if (request.signal.aborted || !Array.isArray(named_peaks)) return;
        lastViewpoint = viewpoint;
        lastPeaks = named_peaks;
        paint(named_peaks);
      } catch (error) {
        if (!request.signal.aborted) console.debug('Sommets indisponibles', error);
      }
    }

    function scheduleSummits() {
      clear();
      if (active && mapView.getPitch() >= minPitch) timer = setTimeout(load, 650);
    }

    mapView.on('movestart', clear);
    mapView.on('moveend', scheduleSummits);
    mapView.on('resize', scheduleSummits);
    mapView.on('remove', () => {clear(); labels.remove();});
  }

  async function createView() {
    lib = await import('/assets/vendor/maplibre-gl.mjs');
    lib.addProtocol('mapsraster', fetchTile);
    if (!document.getElementById('terrain-view-styles')) {
      const stylesheet = document.createElement('link'); stylesheet.rel = 'stylesheet';
      stylesheet.id = 'terrain-view-styles'; stylesheet.href = '/assets/vendor/maplibre-gl.css'; document.head.append(stylesheet);
    }
    const center = map.getCenter();
    view = new lib.Map({container,center:[center.lng,center.lat],zoom:map.getZoom()-1,pitch:45,bearing:0,
      maxZoom:17,maxPitch:75,attributionControl:false,pixelRatio:Math.min(devicePixelRatio, 1.5),
      transformCameraUpdate:() => pivot && !view?.dragPan.isActive() ? {center:pivot} : null,
      style:{version:8,sources:{terrain:{type:'raster-dem',encoding:'terrarium',tileSize:512,maxzoom:17,
        tiles:[location.origin+'/terrain/{z}/{x}/{y}.webp'],
        attribution:'Relief : <a href="https://mapterhorn.com/attribution" target="_blank" rel="noopener">Mapterhorn et sources</a>'}},
        layers:[],sky:{'sky-color':'#bed8e9','horizon-color':'#e8eff1','fog-color':'#e8eff1',
          'sky-horizon-blend':0.6,'horizon-fog-blend':0.5,'fog-ground-blend':0.4,'atmosphere-blend':1},
        terrain:{source:'terrain',exaggeration:1}}});
    // MapLibre 6.21 exposes no public rotation step. Rotate the map in the arrow direction.
    view.keyboard._bearingStep = -15;
    view.addControl(new lib.AttributionControl({compact:true}), 'bottom-right');
    await new Promise((resolve,reject) => {
      const deadline = setTimeout(() => reject(Error('Chargement 3D trop long')), 20000);
      view.once('load', () => {clearTimeout(deadline); resolve();});
      view.once('error', event => {
        if (!view.loaded()) {clearTimeout(deadline); reject(event.error || Error('Carte 3D indisponible'));}
      });
    });
    addVectorStyle();
    view.setSourceTileLodParams(4, 1, "terrain");
    const mapView = view;
    view.on('click', event => {
      if (choosingPivot && !event.originalEvent.metaKey) selectPivot(event.lngLat);
    });
    view.on('dragstart', () => {
      if (pivot) {updatePivot(null); notice('Pivot libéré.');}
    });
    view.on('moveend', event => {
      if (pivot && !mapView.dragPan.isActive() && !event.pivotCorrection && mapView.getCenter().distanceTo(pivot) > 1) {
        mapView.jumpTo({center:pivot}, {pivotCorrection:true});
      }
      sync2D(mapView);
    });
    enablePivotTouch(mapView);
    beginCommandDrag = enableCommandDrag(mapView, adaptiveResolution(mapView));
    installSummits(mapView);
    view.on('rotate', () => {document.querySelector('.north-arrow').style.transform = `rotate(${-view.getBearing()}deg)`;});
    if (finePointer) {
      view.on('mousemove', event => {
        if (commandDragging || mapView.isMoving()) return;
        const point = L.latLng(event.lngLat.lat,event.lngLat.lng);
        inspect(point);
        if (radarToggle.checked) {radarPointerIsCenter = false; updateRadarPoint(point);}
      });
      view.getCanvas().addEventListener('mouseleave', () => inspect(map.getCenter()));
    }
    if (!bridgeInstalled) {
      map.on('moveend', () => {
        if (!active || syncing) return;
        updatePivot(null);
        const center = map.getCenter();
        view.jumpTo({center:[center.lng,center.lat],zoom:map.getZoom()-1});
        schedule();
      });
      map.on('layeradd layerremove zoomend', schedule);
      window.addEventListener('tracevisibilitychange', schedule);
      document.addEventListener('input', schedule);
      document.addEventListener('change', schedule);
      document.addEventListener('click', schedule);
      bridgeInstalled = true;
    }
  }
  function restore2D() {
    if (!active) return;
    active = false; generation++;
    choosePivot(false);
    updatePivot(null);
    pivotButton.hidden = true;
    clearTimeout(timer);
    document.body.classList.remove('terrain-view');
    container.hidden = true;
    document.querySelector('.north-arrow').style.transform = '';
    document.getElementById('plus').onclick = handlers.plus;
    document.getElementById('minus').onclick = handlers.minus;
    document.getElementById('north').onclick = handlers.north;
    button.textContent = '3D'; button.title = 'Vue 3D'; button.setAttribute('aria-label','Activer la vue 3D');
    for (const entry of markerLayers.values()) entry.marker.remove();
    view?.remove(); view = null; beginCommandDrag = null;
    rasterLayers.clear(); tileDefinitions.clear(); markerLayers.clear(); imageLayers.clear();
    rasterOrder = ''; vectorSignature = '';
    resume2DTiles();
  }
  function waitForBase(mapView) {
    const id = 'r' + L.stamp(base);
    return new Promise(resolve => {
      let timeoutId;
      const finish = () => {clearTimeout(timeoutId); mapView.off('sourcedata', check); resolve();};
      const check = event => {
        if (event && event.sourceId !== id) return;
        if (mapView.getSource(id) && mapView.isSourceLoaded(id)) finish();
      };
      mapView.on('sourcedata', check);
      timeoutId = setTimeout(finish, 8000);
      check();
    });
  }
  async function activate3D() {
    if (document.body.classList.contains('trace-editing') || document.body.classList.contains('annotations-editing')) {
      notice('Terminez l’édition avant de passer en 3D.'); return;
    }
    const turn = ++generation;
    button.disabled = true;
    container.style.visibility = 'hidden';
    container.hidden = false;
    notice('Chargement de la vue 3D…', 0);
    try {
      if (!view) await createView();
      if (turn !== generation) return;
      if (document.body.classList.contains('trace-editing') || document.body.classList.contains('annotations-editing'))
        throw Error('Édition en cours');
      handlers = {plus:document.getElementById('plus').onclick,minus:document.getElementById('minus').onclick,
        north:document.getElementById('north').onclick};
      active = true;
      // Slopes normally join after the first 2D detail tile, which can still be pending.
      if (!firstTopoDetailPainted) addProduct();
      pointerPixel = null;
      const center = map.getCenter();
      view.resize();
      view.jumpTo({center:[center.lng,center.lat],zoom:map.getZoom()-1,pitch:45,bearing:0});
      syncLayers();
      await waitForBase(view);
      if (turn !== generation || !active) return;
      document.body.classList.add('terrain-view');
      container.style.visibility = '';
      clear2DTiles();
      document.getElementById('plus').onclick = () => view.zoomIn();
      document.getElementById('minus').onclick = () => view.zoomOut();
      document.getElementById('north').onclick = () => view.rotateTo(0);
      pivotButton.hidden = false;
      button.textContent = '2D'; button.title = 'Vue 2D'; button.setAttribute('aria-label','Revenir à la vue 2D');
      notice(finePointer ? '⌘ + glisser : tourner et incliner · dessin en 2D.' :
        'Deux doigts : tourner et incliner · dessin en 2D.', 6000);
      return view;
    } catch (error) {
      console.error('Vue 3D indisponible:', error);
      if (active) restore2D();
      view?.remove(); view = null; container.hidden = true; container.style.visibility = '';
      rasterLayers.clear(); tileDefinitions.clear(); markerLayers.clear(); imageLayers.clear();
      rasterOrder = ''; vectorSignature = '';
      notice('Vue 3D indisponible. La carte 2D reste accessible.');
    } finally {button.disabled = false;}
  }
  map.getContainer().addEventListener('mousedown', async event => {
    if (!event.metaKey || event.button !== 0 ||
        document.body.classList.contains('trace-editing') || document.body.classList.contains('annotations-editing') ||
        event.target.closest('a,button,input,textarea,select,[contenteditable],.leaflet-control,.leaflet-popup')) return;
    // Capture before Leaflet starts a pan, including repeat presses while loading.
    event.preventDefault(); event.stopImmediatePropagation();
    if (active || button.disabled) return;
    const start = {x:event.clientX,y:event.clientY};
    let point = {clientX:event.clientX,clientY:event.clientY}, held = true;
    function move(event) {point = {clientX:event.clientX,clientY:event.clientY};}
    function keyUp(event) {if (event.key === 'Meta') finish();}
    function finish() {
      held = false;
      window.removeEventListener('mousemove', move, true);
      window.removeEventListener('mouseup', finish, true);
      window.removeEventListener('keyup', keyUp, true);
      window.removeEventListener('blur', finish);
    }
    window.addEventListener('mousemove', move, true);
    window.addEventListener('mouseup', finish, true);
    window.addEventListener('keyup', keyUp, true);
    window.addEventListener('blur', finish, {once:true});
    try {
      const mapView = await activate3D();
      if (!mapView || !active || view !== mapView) return;
      mapView.jumpTo(commandCamera(0, 45, point.clientX - start.x, point.clientY - start.y));
      if (held) beginCommandDrag(point);
    } finally {finish();}
  }, true);
  button.addEventListener('click', () => active ? restore2D() : activate3D());
  document.addEventListener('click', event => {
    if (!active) return;
    const target = event.target.closest('button');
    if (target && (['trace-toggle','trace-new','crosshair','annotations-mode'].includes(target.id) ||
        (target.getAttribute('aria-label') || target.textContent || '').trim().startsWith('Annoter'))) restore2D();
  }, true);
  document.addEventListener('keydown', event => {
    if (active && event.key.toLowerCase() === 'w' && !event.ctrlKey && !event.metaKey && !event.altKey &&
        !event.target.closest?.('input,textarea,select,[contenteditable="true"]')) restore2D();
  }, true);
})();
