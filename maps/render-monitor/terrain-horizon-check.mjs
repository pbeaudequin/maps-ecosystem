// MAPS_ORIGIN=http://maps-horizon-candidate:8000 PITCH=75 node terrain-horizon-check.mjs
import assert from 'node:assert/strict';
import {writeFile} from 'node:fs/promises';
import {chromium, webkit} from 'playwright';

const origin = process.env.MAPS_ORIGIN || 'http://maps:8000';
const pitch = Number(process.env.PITCH || 75);
const engine = process.env.HORIZON_ENGINE === 'webkit' ? webkit : chromium;
const browser = await engine.launch(engine === chromium ? {headless:true,args:['--enable-unsafe-swiftshader']} : {headless:true});
try {
  const page = await browser.newPage({viewport:{width:800,height:520}});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const fixtures = await page.evaluate(() => {
    // Flat Terrarium tiles and one fixed raster color avoid changes caused by
    // late terrain or cartography LOD updates between the two screenshots.
    const dem = document.createElement('canvas'); dem.width = dem.height = 512;
    const terrain = dem.getContext('2d'); terrain.fillStyle = '#800000'; terrain.fillRect(0,0,512,512);
    const tile = document.createElement('canvas'); tile.width = tile.height = 256;
    const paint = tile.getContext('2d'); paint.fillStyle = '#b33a98'; paint.fillRect(0,0,256,256);
    const color = tile.toDataURL('image/png').split(',')[1];
    return {dem:dem.toDataURL('image/png').split(',')[1],topo:color,slopes:color,athm:color};
  });
  const image = name => Buffer.from(fixtures[name],'base64');
  await page.route('**/terrain/**', route => route.fulfill({contentType:'image/png',body:image('dem')}));
  await page.route('**/tiles/**', route => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({contentType:'image/png',body:image(path.includes('/athm/') ? 'athm' : path.includes('/topo-slopes') ? 'slopes' : 'topo')});
  });
  await page.route('**/preview/**', route => route.fulfill({contentType:'image/png',body:image('topo')}));
  await page.route('**/ready/**', route => route.fulfill({json:{ready:true}}));
  await page.route('**/prefetch', route => route.abort());
  await page.goto(`${origin}/?lat=46.16063&lon=7.21476&z=14`, {waitUntil:'domcontentloaded'});
  await page.evaluate(async () => {
    const lib = await import('/assets/vendor/maplibre-gl.mjs');
    const addLayer = lib.Map.prototype.addLayer;
    lib.Map.prototype.addLayer = function (...args) {window.horizonMap = this; return addLayer.apply(this,args);};
    athm.addTo(map);
  });
  await page.locator('#map-mode').click();
  await page.waitForFunction(() => window.horizonMap && document.querySelector('#map-mode').textContent === '2D', null, {timeout:30000});
  assert.match(await page.locator('[data-section="info"]').textContent(), /lointain est estompé/);
  await page.evaluate(pitch => horizonMap.jumpTo({center:[7.21476,46.16063],zoom:13,bearing:65,pitch}), pitch);
  await page.waitForTimeout(20000);
  await page.addStyleTag({content:'body>*:not(#map-3d){visibility:hidden!important}'});
  const withSky = await page.screenshot();
  if (process.env.ARTIFACT_DIR) await writeFile(`${process.env.ARTIFACT_DIR}/fixture-sky-${pitch}.png`,withSky);
  await page.evaluate(() => horizonMap.setSky(undefined));
  await page.waitForTimeout(3000);
  const withoutSky = await page.screenshot();
  if (process.env.ARTIFACT_DIR) await writeFile(`${process.env.ARTIFACT_DIR}/fixture-no-sky-${pitch}.png`,withoutSky);
  const differences = await page.evaluate(async ({a,b}) => {
    async function pixels(encoded) {
      const bytes = Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
      const image = await createImageBitmap(new Blob([bytes], {type:'image/png'}));
      const canvas = document.createElement('canvas'); canvas.width = image.width; canvas.height = image.height;
      const context = canvas.getContext('2d'); context.drawImage(image,0,0); image.close();
      return context.getImageData(0,0,canvas.width,canvas.height).data;
    }
    const first = await pixels(a), second = await pixels(b);
    const result = [];
    for (const [start,end] of [[0,130],[130,260],[260,390],[390,520]]) {
      let total = 0;
      for (let y=start;y<end;y++) for (let x=0;x<800;x++) {
        const index = (y*800+x)*4;
        for (let channel=0;channel<3;channel++) total += Math.abs(first[index+channel]-second[index+channel]);
      }
      result.push(total / ((end-start)*800*3));
    }
    return result;
  }, {a:withSky.toString('base64'),b:withoutSky.toString('base64')});
  console.log(JSON.stringify({pitch,meanRgbDifferenceByQuarter:differences}));
  if (pitch === 45) assert.ok(differences.every(value => value < .5), `ordinary view changed: ${differences}`);
  else {
    assert.ok(differences[0] > 5, `horizon did not change: ${differences}`);
    assert.ok(differences[2] < 1 && differences[3] < 1, `foreground changed: ${differences}`);
  }
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({result:'ok',engine:process.env.HORIZON_ENGINE || 'chromium',pitch,meanRgbDifferenceByQuarter:differences}));
} finally {await browser.close();}
