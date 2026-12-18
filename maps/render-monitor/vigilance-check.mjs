import { chromium } from 'playwright';
import fs from 'node:fs/promises';
import assert from 'node:assert/strict';
const browser = await chromium.launch({headless:true});
try {
 const page = await browser.newPage({viewport:{width:1365,height:900}});
 const script = await fs.readFile(process.env.VIGILANCE_SCRIPT || new URL('../static/vigilance.js', import.meta.url),'utf8');
 await page.route('**/assets/vigilance.js*',route=>route.fulfill({status:200,contentType:'text/javascript',body:script}));
 await page.route('**/prefetch',route=>route.abort());
 let calls=0;
 await page.route('**/vigilance',route=>{
  calls++;
  return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({type:'FeatureCollection',updated_at:'2026-11-15T16:00:00Z',cache:{stale:true,age_seconds:3601},features:[{type:'Feature',geometry:{type:'Polygon',coordinates:[[[5,44],[8,44],[8,47],[5,47],[5,44]]]},properties:{name:'Test',color:'orange',color_id:3,hazards:[{name:'Vent',color:'orange',color_id:3,begin_time:'2026-11-15T16:00:00Z',end_time:'2026-11-15T23:00:00Z'}],bulletin:[],official_url:'https://vigilance.meteofrance.fr/'}}]})});
 });
 await page.goto((process.env.MAPS_ORIGIN || 'http://maps:8000')+'/?lat=45.27193&lon=6.75485&z=14',{waitUntil:'domcontentloaded'});
 await page.waitForTimeout(1500);
 assert.equal(calls,0,'opening Maps must not fetch vigilance');
 await page.locator('#menu-toggle').click();
 await page.locator('[data-tab="layers"]').click();
 await page.locator('#vigilance-toggle').check();
 await page.waitForFunction(()=>document.querySelector('#vigilance-status').textContent.includes('Cache ancien (60 min)'));
 assert.equal(calls,1);
 assert.match(await page.locator('#map-vigilance').innerText(),/cache de 60 min/);
 if (process.env.SCREENSHOT_PATH) await page.screenshot({path:process.env.SCREENSHOT_PATH});
 await page.locator('#vigilance-toggle').uncheck();
 assert.equal(await page.locator('#map-vigilance').isVisible(),false);
 await page.locator('#vigilance-toggle').check();
 await page.waitForFunction(()=>document.querySelector('#vigilance-status').textContent.includes('Cache ancien'));
 await page.waitForTimeout(300);
 assert.equal(calls,2,'next consultation checks the server cache');
 assert.equal(await page.locator('#map .leaflet-vigilance-pane').locator('svg').count(),1);
 console.log(JSON.stringify({startupRequests:0,consultationRequests:calls,staleAgeVisible:true,warningHiddenWhenDisabled:true}));
} finally {await browser.close();}
