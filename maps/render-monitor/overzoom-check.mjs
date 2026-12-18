// Deterministic browser check; run: node stacks/maps/render-monitor/overzoom-check.mjs
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const origin = process.env.MAPS_ORIGIN || 'http://maps.test';
const staticRoot = fileURLToPath(new URL('../static/', import.meta.url));
const colors = JSON.parse(await readFile(new URL('./fixtures/tile-colors.json', import.meta.url)));
const browser = await chromium.launch({headless:true});
try {
  const page = await browser.newPage({viewport:{width:1280,height:900}});
  const errors = [], tileZooms = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/assets/app.js' && process.env.BASELINE_APP) return route.fulfill({path:process.env.BASELINE_APP});
    if (path === '/' || path.startsWith('/assets/')) {
      return process.env.MAPS_ORIGIN ? route.continue() : route.fulfill({path:staticRoot + (path === '/' ? 'index.html' : path.slice(8))});
    }
    if (path.startsWith('/tiles/') || path.startsWith('/preview/')) {
      tileZooms.push(Number(path.split('/')[path.startsWith('/tiles/') ? 3 : 2]));
      return route.fulfill({contentType:'image/png',body:Buffer.from(colors.red,'base64')});
    }
    if (path === '/assets/app.js' && process.env.BASELINE_APP) return route.fulfill({path:process.env.BASELINE_APP});
    if (path === '/' || path.startsWith('/assets/')) return process.env.MAPS_ORIGIN ? route.continue() : route.fulfill({path:staticRoot+(path==='/'?'index.html':path.slice(8))});
    if (path.startsWith('/ready/')) return route.fulfill({json:{ready:true}});
    if (path === '/elevation') return route.fulfill({json:{elevation_m:100}});
    return route.fulfill({json:{}});
  });
  page.setDefaultTimeout(10000);
  const zoom = () => page.evaluate(() => map.getZoom());
  const settle = () => page.waitForFunction(() => !map._animatingZoom);
  const click = async id => {await page.locator('#'+id).click();await page.waitForTimeout(350);await settle()};
  await page.goto(`${origin}/?lat=45.27193&lon=6.75485&z=16`);
  assert.equal(await zoom(),16);
  const distance = () => page.evaluate(() => map.latLngToContainerPoint([45.272,6.755]).distanceTo(map.latLngToContainerPoint([45.283,6.766])));
  const before = await distance();
  await click('plus');assert.equal(await zoom(),16,'first plus pauses');
  await click('plus');assert.equal(await zoom(),17,'second plus enlarges');
  await click('plus');assert.equal(await zoom(),18,'third plus reaches zoom 18');
  assert.ok(Math.abs(await distance()/before-4)<0.01,'geographical geometry is enlarged exactly 4×');
  await page.waitForFunction(() => Object.values(base._tiles).some(t => t.el.getContext('2d').getImageData(128,128,1,1).data[0]===255));
  assert.equal(await page.evaluate(() => Object.values(base._tiles)[0].el.getBoundingClientRect().width),1024,'native 256px tiles display at 1024px');
  const layers = await page.evaluate(() => [base,product,athm,radar,radarPacaRange,radarSnow].map(layer => {
    layer.addTo(map);
    return {visible:layer._tileZoom != null, zoom:layer._tileZoom};
  }));
  assert.ok(layers.every(layer=>layer.visible && layer.zoom<=16),'all tile layers remain visible at supported native zooms');
  await click('plus');assert.equal(await zoom(),18,'upper bound');
  await click('minus');assert.equal(await zoom(),17,'zoom out from 18 is immediate');
  await click('minus');assert.equal(await zoom(),16,'zoom out has no pause');
  await page.mouse.move(800,400);
  await page.mouse.wheel(0,-60);await page.waitForTimeout(350);
  assert.equal(await zoom(),16,'first wheel pauses again after returning');
  await page.mouse.wheel(0,-60);await page.waitForTimeout(350);await settle();
  assert.equal(await zoom(),17,'second wheel enlarges');
  await page.mouse.wheel(0,-60);await page.waitForTimeout(350);await settle();
  assert.equal(await zoom(),18,'third wheel reaches zoom 18');
  await click('minus');
  await click('minus');
  await page.mouse.move(800,400);
  await page.mouse.wheel(0,-60);await page.waitForTimeout(350);
  await click('plus');assert.equal(await zoom(),17,'wheel and plus share the pause');
  await page.goto(`${origin}/?lat=45.27193&lon=6.75485&z=18`);
  assert.equal(await zoom(),18,'shared link restores enlarged view');
  await page.waitForTimeout(350);
  assert.ok(tileZooms.every(z=>z<=16),'no unsupported overzoom tile requests');
  assert.deepEqual(errors,[]);
  if (process.env.SCREENSHOT) await page.screenshot({path:process.env.SCREENSHOT});
  console.log(JSON.stringify({plus:'16 → 16 → 17 → 18',wheel:'16 → 16 → 17 → 18',scale:4,layers,sharedZoom:await zoom(),maximumRequestedZoom:Math.max(...tileZooms),errors}));
} finally {await browser.close()}
