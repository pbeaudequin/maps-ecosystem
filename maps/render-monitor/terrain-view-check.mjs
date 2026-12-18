// Run against the private candidate: MAPS_ORIGIN=http://maps-3d-candidate:8000 node terrain-view-check.mjs
import assert from 'node:assert/strict';
import {chromium} from 'playwright';

const origin = process.env.MAPS_ORIGIN || 'http://maps:8000';
const browser = await chromium.launch({headless:true, args:['--enable-unsafe-swiftshader']});
try {
  const page = await browser.newPage({viewport:{width:1000,height:700}});
  const errors = [], terrainResponses = [], athmFetches = [];
  const transparent = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64');
  const sunshineAttempts = new Map();
  await page.route('**/sunshine/v1/**', async route => {
    const url = route.request().url(), count = (sunshineAttempts.get(url) || 0) + 1;
    sunshineAttempts.set(url,count);
    if (count === 1) return route.fulfill({status:202,headers:{'Retry-After':'2'}});
    return route.fulfill({status:200,contentType:'image/png',body:transparent});
  });
  await page.route('**/tiles/snow-depth/**', route => route.fulfill({status:200,contentType:'image/png',body:transparent}));
  await page.route('**/tiles/radar/**', route => route.fulfill({status:200,contentType:'image/png',body:transparent}));
  page.on('pageerror', error => errors.push(error.message));
  page.on('response', response => {
    const path = new URL(response.url()).pathname;
    if (path.startsWith('/terrain/')) terrainResponses.push(response.status());
    if (path.startsWith('/tiles/athm/') && response.request().resourceType() === 'fetch') athmFetches.push(response.status());
  });
  await page.goto(`${origin}/?lat=44.57686&lon=6.670158&z=14`, {waitUntil:'domcontentloaded'});
  await page.evaluate(async () => {
    const lib = await import('/assets/vendor/maplibre-gl.mjs');
    const original = lib.Map.prototype.addLayer;
    lib.Map.prototype.addLayer = function (...args) {window.testTerrainMap = this; return original.apply(this,args);};
    const setData = lib.GeoJSONSource.prototype.setData;
    lib.GeoJSONSource.prototype.setData = function (data) {if (this.id === 'leaflet-vectors') window.testTerrainData = data; return setData.call(this,data);};
    window.testLine = L.polyline([[44.576,6.668],[44.578,6.673]],{color:'#ff00ff',weight:6}).addTo(map);
    athm.addTo(map);
  });
  const start = await page.evaluate(() => ({center:map.getCenter(),zoom:map.getZoom(), athm:'r'+L.stamp(athm), line:String(L.stamp(window.testLine))}));
  await page.locator('#map-mode').click();
  await page.waitForFunction(({athm,line}) => {
    const m = window.testTerrainMap, data = window.testTerrainData;
    return document.querySelector('#map-mode').textContent === '2D' && m?.getLayer(athm) &&
      data?.features?.some(feature => feature.properties.id === line);
  }, start, {timeout:30000});
  if (!terrainResponses.some(status => status === 200)) await page.waitForResponse(response => new URL(response.url()).pathname.startsWith('/terrain/') && response.status() === 200, {timeout:30000});
  if (!athmFetches.some(status => status === 200)) await page.waitForResponse(response => new URL(response.url()).pathname.startsWith('/tiles/athm/') && response.request().resourceType() === 'fetch' && response.status() === 200, {timeout:30000});
  const state = await page.evaluate(athm => ({pitch:window.testTerrainMap.getPitch(),zoom:window.testTerrainMap.getZoom(),
    sources:Object.keys(window.testTerrainMap.getStyle().sources),
    athmOpacity:window.testTerrainMap.getPaintProperty(athm,'raster-opacity')}), start.athm);
  assert.equal(state.pitch,45);
  assert.equal(state.zoom,start.zoom-1);
  assert.ok(state.sources.includes('terrain'));
  assert.ok(terrainResponses.some(status => status === 200), 'real terrain tiles are available');
  assert.ok(athmFetches.some(status => status === 200), 'ATHM tile is loaded into the 3D view');
  await page.evaluate(() => map.removeLayer(athm));
  await page.waitForFunction(id => !window.testTerrainMap.getLayer(id), start.athm, {timeout:10000});
  await page.evaluate(() => athm.addTo(map));
  await page.waitForFunction(id => !!window.testTerrainMap.getLayer(id), start.athm, {timeout:10000});
  await page.evaluate(() => {
    athm.setOpacity(.35);
    document.dispatchEvent(new Event('input', {bubbles:true}));
  });
  await page.waitForFunction(id => window.testTerrainMap.getPaintProperty(id,'raster-opacity') === .35, start.athm, {timeout:10000});
  const extra = await page.evaluate(() => {
    snowDepthLayer.addTo(map);
    radar.addTo(map);
    window.testPolygon = L.polygon([[44.576,6.669],[44.577,6.669],[44.577,6.671]],{color:'#00aa00',fillOpacity:.3}).addTo(map);
    window.testCircle = L.circle([44.57686,6.670158], {radius:100,color:'#0000ff'}).addTo(map);
    window.testMarker = L.marker([44.57686,6.670158],{icon:L.divIcon({className:'terrain-test-marker',html:'TEST',iconSize:[40,24]})})
      .bindPopup('Repère test').addTo(map);
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50"><path d="M 0 0 L 50 50" stroke="red" stroke-width="4"/></svg>';
    window.testImage = L.imageOverlay(URL.createObjectURL(new Blob([svg],{type:'image/svg+xml'})),
      [[44.575,6.667],[44.578,6.674]]).addTo(map);
    document.getElementById('annual-sun-toggle').click();
    return {snow:'r'+L.stamp(snowDepthLayer),radar:'r'+L.stamp(radar),
      polygon:String(L.stamp(testPolygon)),circle:String(L.stamp(testCircle)),image:'i'+L.stamp(testImage)};
  });
  await page.waitForFunction(ids => {
    const m = window.testTerrainMap, f = window.testTerrainData?.features || [];
    return m?.getLayer(ids.snow) && m.getLayer(ids.radar) && m.getLayer(ids.image) &&
      f.some(feature => feature.properties.id === ids.polygon) &&
      f.some(feature => feature.properties.id === ids.circle && feature.geometry.type === 'Polygon') &&
      document.querySelector('.maplibregl-marker .terrain-test-marker') &&
      Object.values(map._layers).some(layer => layer instanceof L.GridLayer && !(layer instanceof L.TileLayer) &&
        layer.options.pane === 'annualSunPane' && m.getLayer('r'+L.stamp(layer)));
  }, extra, {timeout:30000});
  await page.waitForFunction(id => window.testTerrainMap.isSourceLoaded(id), extra.image, {timeout:30000});
  const hit = await page.locator('.maplibregl-marker .terrain-test-marker').evaluate(element => {
    const r = element.getBoundingClientRect(), x = r.left + r.width/2, y = r.top + r.height/2;
    return {x,y,target:document.elementFromPoint(x,y)?.outerHTML.slice(0,200)};
  });
  await page.mouse.click(hit.x,hit.y);
  await page.waitForFunction(() => document.querySelector('.maplibregl-popup-content')?.textContent.includes('Repère test'), null,
    {timeout:30000,polling:250}).catch(error => {throw new Error(`${error.message} hit=${JSON.stringify(hit)}`);});
  await page.evaluate(() => testLine.remove());
  await page.waitForFunction(id => !window.testTerrainData.features.some(feature => feature.properties.id === id), start.line, {timeout:10000});
  await page.locator('#map-mode').click();
  const back = await page.evaluate(() => ({center:map.getCenter(),zoom:map.getZoom(),hidden:document.getElementById('map-3d').hidden}));
  assert.equal(back.zoom,start.zoom);
  assert.ok(Math.abs(back.center.lat-start.center.lat)<0.000001 && Math.abs(back.center.lng-start.center.lng)<0.000001);
  assert.equal(back.hidden,true);
  await page.locator('#map-mode').click();
  await page.waitForFunction(() => document.getElementById('map-mode').textContent === '2D', null, {timeout:30000});
  await page.keyboard.press('w');
  await page.waitForFunction(() => document.getElementById('map-mode').textContent === '3D' && document.body.classList.contains('trace-editing'), null, {timeout:10000});
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({result:'ok',pitch:state.pitch,zoom:back.zoom,terrainResponses:terrainResponses.length,athmFetches:athmFetches.length,layerToggle:true,opacity:true,weather:true,sunshine:true,annotations:true,markerPopup:true,traceRemoval:true,centerPreserved:true,repeatSwitch:true,editingReturnsTo2D:true}));
} finally {await browser.close();}
