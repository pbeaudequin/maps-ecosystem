// MAPS_ORIGIN=http://maps-gesture-candidate:8000 node terrain-gesture-check.mjs
import assert from 'node:assert/strict';
import {chromium, webkit} from 'playwright';

const origin = process.env.MAPS_ORIGIN || 'http://maps:8000';
const engine = process.env.GESTURE_ENGINE === 'webkit' ? webkit : chromium;
const browser = await engine.launch(engine === chromium ? {headless:true,args:['--enable-unsafe-swiftshader']} : {headless:true});
try {
  const page = await browser.newPage({viewport:{width:1000,height:700}});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(`${origin}/?lat=44.57686&lon=6.670158&z=14`, {waitUntil:'domcontentloaded'});
  await page.evaluate(async () => {
    const lib = await import('/assets/vendor/maplibre-gl.mjs');
    const addLayer = lib.Map.prototype.addLayer;
    lib.Map.prototype.addLayer = function (...args) {window.testTerrainMap = this; return addLayer.apply(this,args);};
  });
  await page.locator('#map-mode').click();
  await page.waitForFunction(() => document.querySelector('#map-mode').textContent === '2D' && window.testTerrainMap, null, {timeout:30000});
  const initial = await page.evaluate(() => ({center:window.testTerrainMap.getCenter(),
    bearing:window.testTerrainMap.getBearing(),pitch:window.testTerrainMap.getPitch()}));

  await page.mouse.move(280,330);
  await page.keyboard.down('Meta');
  await page.mouse.down();
  await page.mouse.move(400,270,{steps:8});
  await page.mouse.up();
  await page.keyboard.up('Meta');
  await page.waitForFunction(() => Math.abs(window.testTerrainMap.getBearing()) > 30 && window.testTerrainMap.getPitch() > 55, null, {timeout:15000});
  const rotated = await page.evaluate(() => ({center:window.testTerrainMap.getCenter(),
    bearing:window.testTerrainMap.getBearing(),pitch:window.testTerrainMap.getPitch()}));
  assert.ok(Math.abs(rotated.center.lat-initial.center.lat)<0.00001 && Math.abs(rotated.center.lng-initial.center.lng)<0.00001,
    'Command-drag rotates without panning');
  assert.ok(rotated.pitch <= 75, 'tilt stays within supported limits');

  await page.mouse.move(280,330);
  await page.keyboard.down('Meta');
  await page.mouse.down();
  await page.mouse.move(300,330,{steps:3});
  await page.keyboard.up('Meta');
  await page.waitForFunction(() => !window.testTerrainMap.isMoving());
  const releasedBearing = await page.evaluate(() => window.testTerrainMap.getBearing());
  await page.mouse.move(350,330,{steps:3});
  await page.mouse.up();
  assert.ok(Math.abs((await page.evaluate(() => window.testTerrainMap.getBearing()))-releasedBearing)<.1,
    'releasing Command stops rotating even before the mouse is released');
  assert.equal(await page.locator('#north').isVisible(), true);
  const pitchBeforeNorth = await page.evaluate(() => window.testTerrainMap.getPitch());
  await page.locator('#north').click();
  await page.waitForFunction(() => Math.abs(window.testTerrainMap.getBearing()) < .1, null, {timeout:15000});
  assert.ok(Math.abs((await page.evaluate(() => window.testTerrainMap.getPitch()))-pitchBeforeNorth)<.1,
    'north resets the bearing without changing tilt');
  const northBearing = await page.evaluate(() => window.testTerrainMap.getBearing());

  await page.mouse.move(300,180);
  await page.keyboard.down('Meta');
  await page.mouse.down();
  await page.mouse.move(300,500,{steps:8});
  await page.mouse.up();
  await page.keyboard.up('Meta');
  await page.waitForFunction(() => window.testTerrainMap.getPitch() < 5, null, {timeout:15000});
  assert.ok(Math.abs((await page.evaluate(() => window.testTerrainMap.getBearing()))-northBearing)<.5,
    'vertical drag changes tilt without rotating');

  assert.equal(await page.locator('#north').isVisible(), true);
  await page.locator('#north').click();
  await page.waitForFunction(() => Math.abs(window.testTerrainMap.getBearing()) < .1, null, {timeout:15000});
  await page.locator('#terrain-pivot').click();
  await page.mouse.click(350,380);
  await page.locator('#terrain-pivot-target').waitFor();
  await page.mouse.click(400,380);
  assert.equal(await page.locator('#terrain-pivot-target').isVisible(), true, 'a click keeps the pivot');
  const beforePan = await page.evaluate(() => ({center:window.testTerrainMap.getCenter(),pitch:window.testTerrainMap.getPitch()}));
  await page.mouse.move(200,300);
  await page.mouse.down();
  await page.mouse.move(280,300,{steps:8});
  await page.mouse.up();
  await page.waitForFunction(({lat,lng}) => {
    const center = window.testTerrainMap.getCenter();
    return Math.abs(center.lat-lat)>0.00001 || Math.abs(center.lng-lng)>0.00001;
  }, beforePan.center, {timeout:15000});
  const afterPan = await page.evaluate(() => ({bearing:window.testTerrainMap.getBearing(),pitch:window.testTerrainMap.getPitch()}));
  assert.equal(await page.locator('#terrain-pivot-target').isVisible(), false, 'a plain drag releases the pivot');
  assert.ok(Math.abs(afterPan.bearing)<.1 && Math.abs(afterPan.pitch-beforePan.pitch)<.1, 'plain drag still pans');
  await page.evaluate(() => document.getElementById('shortcuts-toggle').click());
  assert.match(await page.locator('#shortcuts-list').textContent(), /Tourner et incliner la vue 3D.*⌘ \+ glisser/s);
  await page.locator('#shortcuts-dialog button').first().click();
  await page.locator('#map-mode').click();
  assert.equal(await page.locator('#map-mode').textContent(),'3D');
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({engine:process.env.GESTURE_ENGINE || 'chromium',result:'ok',bearing:rotated.bearing,
    pitch:rotated.pitch,releaseCommand:true,verticalTilt:true,northReset:true,plainPan:true,help:true,return2D:true}));
} finally {await browser.close();}
