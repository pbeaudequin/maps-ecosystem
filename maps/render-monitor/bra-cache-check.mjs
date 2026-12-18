import {chromium} from 'playwright';
import fs from 'node:fs/promises';
import assert from 'node:assert/strict';
const browser=await chromium.launch({headless:true});
try {
 const page=await browser.newPage({viewport:{width:1365,height:900}});
 const source=await fs.readFile(process.env.BRA_SCRIPT || new URL('../static/bra.js', import.meta.url),'utf8');
 await page.route('**/assets/bra.js*',r=>r.fulfill({status:200,contentType:'text/javascript',body:source}));
 await page.route('**/prefetch',r=>r.abort());
 await page.route('**/bra/latest?*',r=>r.fulfill({status:200,contentType:'application/json',body:JSON.stringify({massif:'Vanoise',bulletin:{issued_at:'2026-11-14T16:00:00',valid_until:'2026-11-15T18:00:00',risk_max:2,cache:{stale:true}}})}));
 await page.goto((process.env.MAPS_ORIGIN || 'http://maps:8000')+'/?lat=45.27193&lon=6.75485&z=14',{waitUntil:'domcontentloaded'});
 await page.evaluate(()=>renderLatestBraTeaser({massif:'Vanoise',bulletin:{issued_at:'2026-11-14T16:00:00',valid_until:'2026-11-15T18:00:00',risk_max:2,cache:{stale:true}}}));
 assert.match(await page.locator('#map-bra-teaser').innerText(),/Ancien bulletin conservé/);
 if(process.env.SCREENSHOT_PATH)await page.screenshot({path:process.env.SCREENSHOT_PATH});
 console.log('stale BRA label visible');
}finally{await browser.close()}
