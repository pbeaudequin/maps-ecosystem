// MAPS_ORIGIN=http://maps:8000 node terrain-auto-3d-check.mjs
import assert from 'node:assert/strict';
import {chromium, webkit} from 'playwright';

const origin = process.env.MAPS_ORIGIN || 'http://maps:8000';
const engine = process.env.GESTURE_ENGINE === 'webkit' ? webkit : chromium;
const browser = await engine.launch({headless:true});
try {
  const page = await browser.newPage({viewport:{width:1000,height:700}});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  if (process.env.TERRAIN_SCRIPT) await page.route('**/assets/terrain-view.js*', route =>
    route.fulfill({path:process.env.TERRAIN_SCRIPT,contentType:'application/javascript'}));
  let terrainGate = Promise.resolve(), releaseTerrain;
  await page.route('**/terrain/**', async route => {await terrainGate; await route.continue();});
  const delayTerrain = () => {terrainGate = new Promise(resolve => {releaseTerrain = resolve;});};
  await page.goto(`${origin}/?lat=44.17079&lon=6.94911&z=15`, {waitUntil:'domcontentloaded'});
  await page.evaluate(async () => {
    const lib = await import('/assets/vendor/maplibre-gl.mjs');
    const addLayer = lib.Map.prototype.addLayer;
    lib.Map.prototype.addLayer = function (...args) {window.autoMap = this; return addLayer.apply(this,args);};
  });
  const initial = await page.evaluate(() => map.getCenter());
  await page.mouse.move(280,250);
  await page.mouse.down();
  await page.mouse.move(380,250,{steps:5});
  await page.mouse.up();
  await page.waitForFunction(({lat,lng}) => Math.abs(map.getCenter().lat-lat)+Math.abs(map.getCenter().lng-lng)>.00001, initial);
  assert.equal(await page.locator('#map-mode').textContent(),'3D','plain drag stays in 2D');
  await page.evaluate(center => map.setView(center,15,{animate:false}),initial);
  await page.locator('.leaflet-control-scale').click({modifiers:['Meta']});
  assert.equal(await page.locator('#map-mode').textContent(),'3D','map controls do not activate 3D');

  async function start() {
    delayTerrain();
    await page.mouse.move(280,330);
    await page.keyboard.down('Meta');
    assert.equal(await page.locator('#map-mode').textContent(),'3D','Command alone stays in 2D');
    await page.mouse.down();
    await page.waitForFunction(() => document.querySelector('#map-mode').disabled);
  }
  async function ready(bearing,pitch) {
    releaseTerrain();
    await page.waitForFunction(() => document.querySelector('#map-mode').textContent === '2D',null,{timeout:30000});
    await page.waitForFunction(({bearing,pitch}) => Math.abs(autoMap.getBearing()-bearing)<.1 && Math.abs(autoMap.getPitch()-pitch)<.1,
      {bearing,pitch},{timeout:10000});
    const center = await page.evaluate(() => autoMap.getCenter());
    assert.ok(Math.abs(center.lat-initial.lat)<.00001 && Math.abs(center.lng-initial.lng)<.00001,'automatic gesture must not pan the map');
  }
  // The entire gesture can finish before terrain arrives.
  await start();
  await page.mouse.move(400,270,{steps:6});
  await page.mouse.up();
  await page.keyboard.up('Meta');
  await page.mouse.move(700,250);
  assert.equal(await page.locator('#map-mode').textContent(),'3D','loading is deliberately held');
  await ready(48,66);
  await page.locator('#map-mode').click();

  // Transfer an ongoing press to the 3D controller without restarting the drag.
  await start();
  await page.mouse.move(320,310,{steps:3});
  await ready(16,52);
  await page.mouse.move(400,270,{steps:6});
  await page.mouse.up();
  await page.keyboard.up('Meta');
  await page.waitForFunction(() => Math.abs(autoMap.getBearing()-48)<.1 && Math.abs(autoMap.getPitch()-66)<.1);
  await page.locator('#map-mode').click();

  // Releasing Command during loading stops the pending gesture, even if held down.
  await start();
  await page.mouse.move(300,320,{steps:3});
  await page.keyboard.up('Meta');
  await page.mouse.move(500,200,{steps:4});
  await page.mouse.up();
  await ready(8,48.5);
  await page.locator('#map-mode').click();

  await start();
  await page.mouse.up();
  await page.keyboard.up('Meta');
  await ready(0,45);
  await page.locator('#map-mode').click();

  await start();
  await page.mouse.up();
  await page.keyboard.up('Meta');
  await page.keyboard.press('w');
  await page.waitForFunction(() => document.body.classList.contains('trace-editing'));
  releaseTerrain();
  await page.waitForFunction(() => !document.querySelector('#map-mode').disabled && document.querySelector('#map-3d').hidden, null, {timeout:30000});

  await page.mouse.move(280,250);
  await page.keyboard.down('Meta');
  await page.mouse.down();
  await page.mouse.move(350,230,{steps:4});
  await page.mouse.up();
  await page.keyboard.up('Meta');
  assert.equal(await page.locator('#map-mode').textContent(),'3D','trace editing stays in 2D');
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({result:'ok',engine:process.env.GESTURE_ENGINE || 'chromium',
    automaticActivation:true,earlyRelease:true,continuousDrag:true,releaseCommand:true,centerPreserved:true,
    plainPan:true,controls:true,clickOnly:true,editingDuringLoad:true,editing:true}));
} finally {await browser.close();}
