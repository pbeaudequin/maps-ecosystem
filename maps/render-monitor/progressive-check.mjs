import { chromium } from 'playwright';
import fs from 'node:fs/promises';
import assert from 'node:assert/strict';
const origin = process.env.MAPS_ORIGIN || 'http://maps:8000';
const candidate = await fs.readFile(process.env.APP_SCRIPT || new URL('../static/app.js', import.meta.url), 'utf8');
const colors = JSON.parse(await fs.readFile(process.env.COLORS || new URL('./fixtures/tile-colors.json', import.meta.url), 'utf8'));
const browser = await chromium.launch({ headless: true, ...(process.env.CHROME_CHANNEL ? {channel:process.env.CHROME_CHANNEL} : {}) });
const x=33997,y=23504;
try {
    for (const scenario of ['warm', 'cold', 'stalled-parent', 'pan', 'error']) {
        const context = await browser.newContext({viewport:{width:1365,height:900}});
        const page = await context.newPage();
        const held=[];
        let released=false,parents=0,ready=0,requests=0;
        const readiness={z:16,bounds:[x-8,y-8,x+8,y+8],ready:[]};
        if (!['cold','stalled-parent'].includes(scenario)) for(let tx=x-8;tx<=x+8;tx++) for(let ty=y-8;ty<=y+8;ty++) readiness.ready.push(`${tx}:${ty}`);
        const png=(route,color)=>route.fulfill({status:200,contentType:'image/png',body:Buffer.from(colors[color],'base64')});
        await page.route('**/assets/app.js*',route=>route.fulfill({status:200,contentType:'text/javascript',body:`window.topoReadiness=${JSON.stringify(readiness)};\n`+candidate}));
        await page.route('**/prefetch',route=>route.abort());
        await page.route('**/bra/latest?*',route=>route.fulfill({json:{massif:null,bulletin:null}}));
        await page.route('**/ready/**',route=>{ready++;return route.fulfill({json:{ready:true}})});
        await page.route('**/preview/**',route=>png(route,'blue'));
        await page.route('**/tiles/**',async route=>{
            const pathname=new URL(route.request().url()).pathname;
            if (pathname.startsWith('/tiles/topo/15/')) {
                parents++;
                if(scenario==='stalled-parent')return;
                return png(route,'green');
            }
            if(pathname.startsWith('/tiles/topo/16/')) {
                requests++;
                if(scenario==='error'&&requests<=4)return route.fulfill({status:503,body:'unavailable'});
                if(!released){held.push(route);return}
            }
            return png(route,scenario==='pan'?'green':'red');
        });
        const errors=[];page.on('pageerror',error=>errors.push(error.message));
        await page.goto(`${origin}/?lat=45.27193&lon=6.75485&z=16`,{waitUntil:'domcontentloaded'});
        await page.waitForFunction(()=>activeTopoRequests===4);
        for(let attempt=0;held.length<4&&attempt<500;attempt++)await page.waitForTimeout(10);
        if(scenario==='warm'){
            assert.equal(held.length,4,'central detail downloads start first');
            assert.equal(parents,0);assert.equal(ready,0);
        }
        if(scenario==='cold'){
            await page.waitForFunction(()=>Object.values(base._tiles).some(t=>t.el.getContext('2d').getImageData(128,128,1,1).data[1]===255));
            assert.ok(parents>0,'cold view gets its readable z15 preview before full detail');
        }
        if(scenario==='stalled-parent')assert.ok(held.length>0,'700ms fallback starts detail without parent');
        if(scenario==='pan'){
            released=true;
            await page.evaluate(()=>map.setView([44.96726,6.21994],16,{animate:false}));
            await page.waitForFunction(()=>Object.values(base._tiles).every(t=>t.el.getContext('2d').getImageData(128,128,1,1).data[1]===255));
            assert.ok(ready>0,'pans outside the initial manifest keep the HTTP fallback');
        }else{
            released=true;
            await Promise.all(held.map(route=>png(route,'red')));
            if(scenario==='error')await page.waitForFunction(()=>activeTopoRequests===0&&topoQueue.length===0);
            else await page.waitForFunction(()=>Object.values(base._tiles).every(t=>t.el.getContext('2d').getImageData(128,128,1,1).data[0]===255&&t.el.getContext('2d').getImageData(128,128,1,1).data[1]===0));
        }
        await page.waitForFunction(()=>performance.getEntriesByName('maps:topo:first-detail').length===1);
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({scenario,requests,parents,ready,errors}));
        await context.close();
    }
} finally {await browser.close()}
