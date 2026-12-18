import {chromium} from 'playwright';
import fs from 'node:fs/promises';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';
const candidate=await fs.readFile(process.env.APP_SCRIPT || new URL('../static/app.js', import.meta.url),'utf8');
const browser=await chromium.launch({headless:true,...(process.env.CHROME_CHANNEL?{channel:process.env.CHROME_CHANNEL}:{})});
try {
 for(const view of [{lat:45.28609,lon:6.51903,z:15},{lat:45.27193,lon:6.75485,z:16}]){
  const results=[];
  for(const variant of ['before','after']){
   const context=await browser.newContext({viewport:{width:1365,height:900}});const page=await context.newPage();
   await page.route('**/prefetch',r=>r.abort());
   if(variant==='after')await page.route('**/assets/app.js*',r=>r.fulfill({status:200,contentType:'text/javascript',body:candidate}));
   await page.addInitScript(()=>{window.fullKeys=new Set();let leaflet;Object.defineProperty(window,'L',{configurable:true,get(){return leaflet},set(value){leaflet=value;const fire=value.Evented.prototype.fire;value.Evented.prototype.fire=function(type,data,...args){if(type==='detailready'&&this._url?.startsWith('/tiles/topo/'))window.fullKeys.add(`${data.coords.x}:${data.coords.y}:${data.coords.z}`);return fire.call(this,type,data,...args)}}})});
   await page.goto(`${process.env.MAPS_ORIGIN || 'http://maps:8000'}/?lat=${view.lat}&lon=${view.lon}&z=${view.z}`,{waitUntil:'domcontentloaded'});
   await page.waitForFunction(()=>Object.values(base._tiles).length&&Object.values(base._tiles).every(t=>window.fullKeys.has(`${t.coords.x}:${t.coords.y}:${t.coords.z}`)));
   const pixels=await page.evaluate(()=>Object.values(base._tiles).map(t=>({key:`${t.coords.x}:${t.coords.y}:${t.coords.z}`,image:t.el.toDataURL('image/png')})).sort((a,b)=>a.key.localeCompare(b.key)));
   const hash=createHash('sha256').update(JSON.stringify(pixels)).digest('hex');results.push({variant,count:pixels.length,hash});await context.close();
  }
  assert.equal(results[0].hash,results[1].hash);console.log(JSON.stringify({view,results,equal:true}));
 }
}finally{await browser.close()}
