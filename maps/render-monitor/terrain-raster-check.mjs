// MAPS_ORIGIN=http://maps:8000 node terrain-raster-check.mjs
// TERRAIN_SCRIPT can substitute the candidate or the pre-fix script for a negative control.
import assert from 'node:assert/strict';
import {chromium, webkit} from 'playwright';

const origin = process.env.MAPS_ORIGIN || 'http://maps:8000';
const engine = process.env.RASTER_ENGINE === 'webkit' ? webkit : chromium;
const browser = await engine.launch({headless:true});
try {
  const page = await browser.newPage({viewport:{width:1000,height:700}});
  const errors = [], results = [];
  page.on('pageerror', error => errors.push(error.message));
  if (process.env.TERRAIN_SCRIPT) await page.route('**/assets/terrain-view.js*', route =>
    route.fulfill({path:process.env.TERRAIN_SCRIPT,contentType:'application/javascript'}));
  await page.goto(`${origin}/?lat=44.17079&lon=6.94911&z=15`, {waitUntil:'domcontentloaded'});
  await page.evaluate(async () => {
    const lib = await import('/assets/vendor/maplibre-gl.mjs');
    const addLayer = lib.Map.prototype.addLayer;
    lib.Map.prototype.addLayer = function (...args) {window.rasterMap = this; return addLayer.apply(this,args);};
  });
  await page.locator('#map-mode').click();
  await page.waitForFunction(() => window.rasterMap && document.querySelector('#map-mode').textContent === '2D', null, {timeout:30000});
  async function check(name) {
    await page.waitForFunction(() => rasterMap.loaded(), null, {timeout:60000});
    const state = await page.evaluate(() => ({
      zoom:rasterMap.getZoom(),pitch:rasterMap.getPitch(),
      sources:Object.entries(rasterMap.style.tileManagers)
        .filter(([,manager]) => manager.getSource().type === 'raster')
        .map(([id,manager]) => ({id,maxzoom:manager.getSource().maxzoom,
          tiles:manager.getRenderableIds().map(key => manager.getTileByID(key).tileID.canonical.z)})),
    }));
    for (const source of state.sources) {
      const zooms = [...new Set(source.tiles)];
      if (state.pitch === 0) assert.equal(zooms.length, 1, `${name}: inconsistent flat raster scale ${zooms}`);
      assert.ok(Math.max(...zooms) <= source.maxzoom, `${name}: exceeds native resolution`);
    }
    results.push({name,zoom:state.zoom,pitch:state.pitch,
      sources:state.sources.map(source => ({id:source.id,zooms:[...new Set(source.tiles)],tiles:source.tiles.length}))});
    if (process.env.ARTIFACT_DIR) await page.screenshot({path:`${process.env.ARTIFACT_DIR}/${name}.png`});
  }
  await check('mercantour-45');
  await page.evaluate(() => rasterMap.jumpTo({pitch:0}));
  await check('mercantour-0');
  await page.evaluate(() => rasterMap.jumpTo({center:[6.8694,45.9237],zoom:13,pitch:70}));
  await check('chamonix-70');
  const detail = await page.evaluate(() => {
    const source = rasterMap.getStyle().layers.find(layer => layer.type === 'raster').source;
    const tiles = rasterMap.style.tileManagers[source].getVisibleCoordinates().map(tile => tile.canonical);
    const center = rasterMap.getCenter();
    const x = (center.lng + 180) / 360;
    const y = (1 - Math.asinh(Math.tan(center.lat * Math.PI / 180)) / Math.PI) / 2;
    const local = tiles.filter(tile =>
      tile.x === Math.floor(x * 2 ** tile.z) && tile.y === Math.floor(y * 2 ** tile.z));
    return {near:Math.max(...local.map(tile => tile.z)), far:Math.min(...tiles.map(tile => tile.z))};
  });
  assert.ok(detail.near >= 14 && detail.far <= 12, `expected detailed center and coarser horizon: ${JSON.stringify(detail)}`);
  results.at(-1).detail = detail;
  await page.evaluate(() => rasterMap.jumpTo({center:[6.94911,44.17079],zoom:14,pitch:0}));
  const overlay = await page.evaluate(() => {
    window.rasterTestOverlay = L.tileLayer('/tiles/topo/{z}/{x}/{y}.png',{maxNativeZoom:12,opacity:.1}).addTo(map);
    return 'r'+L.stamp(rasterTestOverlay);
  });
  await page.waitForFunction(id => !!rasterMap.getSource(id), overlay);
  await check('native-cap');
  await page.evaluate(() => rasterTestOverlay.remove());
  await page.waitForFunction(id => !rasterMap.getSource(id), overlay);
  await page.evaluate(() => rasterTestOverlay.addTo(map));
  await page.waitForFunction(id => !!rasterMap.getSource(id), overlay);
  await page.evaluate(() => rasterMap.jumpTo({zoom:17,pitch:45,bearing:35}));
  await check('overzoom-18');
  await page.evaluate(() => rasterTestOverlay.remove());
  await page.waitForFunction(id => !rasterMap.getSource(id), overlay);
  await page.setViewportSize({width:1000,height:1540});
  await page.evaluate(() => rasterMap.jumpTo({center:[6.94911,44.17079],zoom:14,pitch:45,bearing:0}));
  await check('portrait-45');
  await page.evaluate(() => rasterMap.jumpTo({pitch:65}));
  await check('portrait-65');
  await page.evaluate(() => rasterMap.jumpTo({pitch:75}));
  await check('portrait-75');
  const before = await page.evaluate(() => ({zoom:map.getZoom(),center:map.getCenter()}));
  await page.locator('#map-mode').click();
  const after = await page.evaluate(() => ({zoom:map.getZoom(),center:map.getCenter()}));
  assert.deepEqual(after,before);
  assert.equal(await page.locator('#map-mode').textContent(),'3D');
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({result:'ok',engine:process.env.RASTER_ENGINE || 'chromium',results}));
} finally {await browser.close();}
