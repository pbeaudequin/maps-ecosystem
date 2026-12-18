// MAPS_ORIGIN=http://maps:8000 node terrain-composite-check.mjs
import assert from 'node:assert/strict';
import {chromium} from 'playwright';
const origin=process.env.MAPS_ORIGIN || 'http://maps:8000';
const browser=await chromium.launch({headless:true});
try {
  const page=await browser.newPage({viewport:{width:1000,height:700},deviceScaleFactor:2});
  if (process.env.CANDIDATE_DIR) for (const file of ['app.js','terrain-view.js']) await page.route(`**/assets/${file}*`,route=>route.fulfill({path:`${process.env.CANDIDATE_DIR}/${file}`,contentType:'application/javascript'}));
  await page.goto(`${origin}/?lat=44.17079&lon=6.94911&z=15`,{waitUntil:'domcontentloaded'});
  await page.evaluate(async()=>{
    const lib=await import('/assets/vendor/maplibre-gl.mjs');
    const addLayer=lib.Map.prototype.addLayer;
    lib.Map.prototype.addLayer=function(...args){window.visualMap=this;return addLayer.apply(this,args);};
  });
  await page.locator('#map-mode').click();
  await page.waitForFunction(()=>window.visualMap && document.querySelector('#map-mode').textContent==='2D');
  await page.waitForFunction(()=>visualMap.loaded(),null,{timeout:90000});
  await page.waitForTimeout(2000);
  await page.addStyleTag({content:'body>*:not(#map-3d),#map-3d .maplibregl-control-container{visibility:hidden!important}'});
  const combined=await page.locator('#map-3d canvas').screenshot(process.env.ARTIFACT_DIR ? {path:`${process.env.ARTIFACT_DIR}/combined.png`} : {});
  // Near-identical opacity opts out of the precomposed 40% tile for comparison.
  await page.evaluate(()=>{product.setOpacity(.4000000001);document.dispatchEvent(new Event('input',{bubbles:true}));});
  await page.waitForFunction(()=>visualMap.getLayer('r'+L.stamp(product)));
  await page.waitForFunction(()=>visualMap.loaded(),null,{timeout:90000});
  await page.waitForTimeout(2000);
  const separate=await page.locator('#map-3d canvas').screenshot(process.env.ARTIFACT_DIR ? {path:`${process.env.ARTIFACT_DIR}/separate.png`} : {});
  const difference=await page.evaluate(async({a,b})=>{
    async function pixels(encoded){
      const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
      const img=await createImageBitmap(new Blob([bytes],{type:'image/png'}));
      const canvas=document.createElement('canvas');canvas.width=img.width;canvas.height=img.height;
      const ctx=canvas.getContext('2d');ctx.drawImage(img,0,0);img.close();
      return ctx.getImageData(0,0,canvas.width,canvas.height).data;
    }
    const first=await pixels(a),second=await pixels(b);
    let sum=0,changed=0,max=0;
    for(let i=0;i<first.length;i+=4){
      let pixelMax=0;
      for(let c=0;c<3;c++){const delta=Math.abs(first[i+c]-second[i+c]);sum+=delta;pixelMax=Math.max(pixelMax,delta);}
      if(pixelMax>3)changed++;
      max=Math.max(max,pixelMax);
    }
    return {meanRgb:sum/(first.length/4*3),over3Fraction:changed/(first.length/4),max};
  },{a:combined.toString('base64'),b:separate.toString('base64')});
  console.log(JSON.stringify(difference));
  assert.ok(difference.meanRgb<1 && difference.over3Fraction<.01,'combined cartography changed materially');
} finally {await browser.close();}
