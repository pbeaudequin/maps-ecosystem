// MAPS_ORIGIN=http://maps:8000 node terrain-performance-check.mjs
// CANDIDATE_DIR substitutes local scripts; BASELINE=1 reports pre-change costs.
import assert from 'node:assert/strict';
import {chromium, webkit} from 'playwright';

const origin = process.env.MAPS_ORIGIN || 'http://maps:8000';
const baseline = process.env.BASELINE === '1';
const engine = process.env.PERFORMANCE_ENGINE === 'webkit' ? webkit : chromium;
const browser = await engine.launch({headless:true});
try {
  const page = await browser.newPage({viewport:{width:1000,height:700},deviceScaleFactor:2});
  const errors = [], requests = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (/^\/(tiles|preview|ready|prefetch|terrain)\b/.test(path)) requests.push(path);
  });
  if (process.env.CANDIDATE_DIR) for (const file of ['app.js','terrain-view.js']) {
    await page.route(`**/assets/${file}*`, route => route.fulfill({
      path:`${process.env.CANDIDATE_DIR}/${file}`,contentType:'application/javascript',
    }));
  }
  await page.goto(`${origin}/?lat=44.17079&lon=6.94911&z=15`, {waitUntil:'domcontentloaded'});
  await page.evaluate(async () => {
    const lib = await import('/assets/vendor/maplibre-gl.mjs');
    const addLayer = lib.Map.prototype.addLayer;
    lib.Map.prototype.addLayer = function (...args) {window.performanceMap = this; return addLayer.apply(this,args);};
    window.leafletStarts = 0;
    const watch = layer => {
      if (layer instanceof L.GridLayer) layer.on('tileloadstart', () => window.leafletStarts++);
    };
    map.eachLayer(watch);
    map.on('layeradd', event => watch(event.layer));
  });
  await page.locator('#map-mode').click();
  await page.waitForFunction(() => window.performanceMap && document.querySelector('#map-mode').textContent === '2D', null, {timeout:30000});
  async function settled() {
    await page.waitForFunction(() => performanceMap.loaded(), null, {timeout:90000});
    await page.waitForTimeout(500);
  }
  async function state() {
    return page.evaluate(() => ({
      pixelRatio:performanceMap.getPixelRatio(),
      canvasPixels:performanceMap.getCanvas().width * performanceMap.getCanvas().height,
      leafletStarts,leafletTiles:Object.values(map._layers).filter(layer => layer instanceof L.GridLayer)
        .reduce((sum,layer) => sum + Object.keys(layer._tiles || {}).length,0),
      sources:Object.entries(performanceMap.style.tileManagers)
        .filter(([,manager]) => manager.getSource().type === 'raster')
        .map(([id,manager]) => ({id,tiles:manager.getRenderableIds().length,
          zooms:[...new Set(manager.getRenderableIds().map(key => manager.getTileByID(key).tileID.canonical.z))]})),
    }));
  }
  await settled();
  const initial = await state();
  console.log(JSON.stringify({phase:'initial',baseline,...initial}));
  if (!baseline) {
    assert.equal(initial.pixelRatio,1.5);
    assert.equal(initial.canvasPixels,1575000);
    assert.equal(initial.leafletTiles,0);
    assert.equal(initial.sources.length,1);
  }
  await page.evaluate(() => {window.leafletStarts = 0;});
  requests.length = 0;
  for (const center of [[6.96,44.18],[6.98,44.19],[6.94911,44.17079]]) {
    await page.evaluate(center => performanceMap.jumpTo({center,pitch:65,bearing:35}),center);
    await settled();
  }
  await page.waitForTimeout(1800);
  const navigated = await state();
  const network = {requests:requests.length,previews:requests.filter(path => path.startsWith('/preview/')).length,
    readiness:requests.filter(path => path.startsWith('/ready/')).length,
    prefetch:requests.filter(path => path === '/prefetch').length};
  console.log(JSON.stringify({phase:'navigation',baseline,...navigated,network}));
  if (!baseline) {
    assert.equal(navigated.leafletStarts,0,'the hidden Leaflet map must not request tiles');
    assert.equal(navigated.leafletTiles,0);
    assert.equal(network.previews + network.readiness + network.prefetch,0,'2D preview/prefetch work must stay paused');
    assert.ok(navigated.sources.every(source => source.zooms.length <= 6),'raster zoom spread stays within the configured level budget');
    await page.evaluate(() => {
      product.setOpacity(.65);
      document.dispatchEvent(new Event('input',{bubbles:true}));
    });
    await page.waitForFunction(() => performanceMap.getLayer('r'+L.stamp(product)) && performanceMap.getPaintProperty('r'+L.stamp(product),'raster-opacity') === .65);
    await settled();
    assert.equal((await state()).sources.length,2,'custom opacity keeps the two layers');
    await page.evaluate(() => {
      product.setOpacity(.4);
      document.dispatchEvent(new Event('input',{bubbles:true}));
    });
    await page.waitForFunction(() => !performanceMap.getSource('r'+L.stamp(product)));
    await settled();
    assert.equal((await state()).sources.length,1,'default opacity uses the combined tile');
    await Promise.all([
      page.waitForRequest(request => new URL(request.url()).pathname.startsWith('/tiles/topo/')),
      page.evaluate(() => product.remove()),
    ]);
    await settled();
    assert.equal((await state()).sources.length,1,'removing slopes keeps the plain base');
    await Promise.all([
      page.waitForRequest(request => new URL(request.url()).pathname.startsWith('/tiles/topo-slopes/')),
      page.evaluate(() => product.addTo(map)),
    ]);
    await settled();
    assert.equal((await state()).sources.length,1,'reenabling slopes restores the composite');
    const added = await page.evaluate(() => {
      window.performanceOverlay = L.tileLayer('/tiles/topo/{z}/{x}/{y}.png', {minZoom:12,maxNativeZoom:12,opacity:.1}).addTo(map);
      return 'r'+L.stamp(performanceOverlay);
    });
    await page.waitForFunction(id => !!performanceMap.getSource(id),added);
    await settled();
    assert.equal((await state()).leafletStarts,0,'a layer added in 3D must not load 2D tiles');
    await page.evaluate(() => {
      performanceOverlay.setUrl('/tiles/topo-slopes/{z}/{x}/{y}.png');
      performanceMap.jumpTo({zoom:9});
    });
    await settled();
    const lowZoom = await page.evaluate(() => ({center:map.getCenter(),zoom:map.getZoom()}));
    await page.locator('#map-mode').click();
    const returned = await page.evaluate(() => ({center:map.getCenter(),zoom:map.getZoom(),extraTiles:Object.keys(performanceOverlay._tiles).length}));
    assert.deepEqual({center:returned.center,zoom:returned.zoom},lowZoom);
    assert.equal(returned.extraTiles,0,'returning to 2D must preserve the layer minimum zoom');
    await page.evaluate(() => map.setView([44.17079,6.94911],15,{animate:false}));
    await page.waitForFunction(() => leafletStarts > 0 && !base.isLoading(),null,{timeout:60000});
    await page.locator('#map-mode').click();
    await page.waitForFunction(() => document.querySelector('#map-mode').textContent === '2D');
    await settled();
    assert.equal((await state()).leafletTiles,0,'repeat switching releases 2D tiles again');
    await page.keyboard.press('w');
    await page.waitForFunction(() => document.querySelector('#map-mode').textContent === '3D' && document.body.classList.contains('trace-editing'));
  }
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({result:'ok',engine:process.env.PERFORMANCE_ENGINE || 'chromium',baseline,initial,navigated,network}));
} finally {await browser.close();}
