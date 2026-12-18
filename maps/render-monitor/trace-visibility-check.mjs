// MAPS_ORIGIN=http://maps:8000 node trace-visibility-check.mjs
import assert from 'node:assert/strict';
import {chromium, webkit} from 'playwright';
const origin = process.env.MAPS_ORIGIN || 'http://maps:8000';
const browser = await (process.env.BROWSER_ENGINE === 'webkit' ? webkit : chromium).launch({headless:true});
try {
  const page = await browser.newPage({viewport:{width:1200,height:850}}), errors=[];
  page.on('pageerror', error => errors.push(error.message));
  if (process.env.ASSET_DIR) for (const name of ['app','profile','trace-editor','terrain-view','ski-outings'])
    await page.route(`**/assets/${name}.js*`, route => route.fulfill({path:`${process.env.ASSET_DIR}/${name}.js`,contentType:'application/javascript'}));
  await page.route('**/elevation-path-profile', async route => {
    const {points}=route.request().postDataJSON();
    await route.fulfill({json:{source:'fixture',points:points.map(([lat,lon],i)=>({lat,lon,elevation_m:500+i*10}))}});
  });
  const outing={id:'gulliver-test',source:'gulliver',title:'Sortie test',date:new Date().toISOString().slice(0,10),point:[6.950,44.172],has_track:true};
  await page.route('**/api/ski-outings',route=>route.fulfill({json:{outings:[outing],sources:{gulliver:{}}}}));
  await page.route('**/api/ski-outings/gulliver-test/track',route=>route.fulfill({json:{geometry:{type:'MultiLineString',coordinates:[[[6.949,44.17],[6.952,44.173]],[[6.950,44.174],[6.953,44.176]]]},attribution:'Fixture',license:'Test'}}));
  await page.addInitScript(() => {
    const trace = (name,lat) => ({version:2,name,points:[[lat,6.949],[lat+.002,6.951]],pointNames:['',''],segments:[{mode:'direct',points:[[lat,6.949],[lat+.002,6.951]]}]});
    localStorage.setItem('b8n-trace',JSON.stringify(trace('Trace active',44.17)));
    localStorage.setItem('b8n-trace-library',JSON.stringify([{id:'saved-test',trace:trace('Trace conservée',44.175)}]));
    localStorage.setItem('b8n-waypoints',JSON.stringify([
      {id:'p1',lat:44.17,lng:6.955,name:'Point 1',traceId:'repere',traceName:'Repères'},
      {id:'p2',lat:44.172,lng:6.957,name:'Point 2',traceId:'repere',traceName:'Repères'}]));
  });
  await page.goto(`${origin}/?lat=44.17079&lon=6.94911&z=15`,{waitUntil:'domcontentloaded'});
  await page.getByRole('button',{name:'Masquer Trace active',exact:true}).waitFor();
  const row = id => page.locator(`.profile-entry[data-id="${id}"]`);
  async function visible(id,wanted) {
    const state = await page.evaluate(id => {
      const layers=Object.values(map._layers).filter(layer=>layer.options?.mapTraceId===id && layer.getElement?.());
      return {count:layers.length,visible:layers.map(layer=>getComputedStyle(layer.getElement()).display!=='none')};
    },id);
    assert.ok(state.count>=2,`${id} has geometry`);
    assert.ok(state.visible.every(value=>value===wanted),`${id} visibility = ${wanted}: ${JSON.stringify(state)}`);
    assert.equal(await row(id).getAttribute('data-hidden'),String(!wanted));
  }
  const original = await page.evaluate(()=>JSON.stringify([window.serializeMapTrace(),window.serializeSavedMapTraces(),window.getMapWaypoints()]));
  for(const [id,title] of [['drawn-trace','Trace active'],['saved-test','Trace conservée'],['waypoints-repere','Repères']]) {
    await visible(id,true);
    await page.getByRole('button',{name:`Masquer ${title}`,exact:true}).click();
    await visible(id,false);
  }
  assert.equal(await page.locator('#profile-hover').textContent(),'Toutes les traces sont masquées.');
  await page.evaluate(()=>{renderTrace();renderSavedTraces();renderPlaces();});
  for(const id of ['drawn-trace','saved-test','waypoints-repere'])await visible(id,false);
  assert.equal(await page.evaluate(()=>JSON.stringify([window.serializeMapTrace(),window.serializeSavedMapTraces(),window.getMapWaypoints()])),original,'hiding does not change data');
  await row('saved-test').locator('.profile-select').click();
  await visible('saved-test',true);await visible('drawn-trace',false);
  await page.getByRole('button',{name:'Afficher Trace active',exact:true}).click();
  await visible('drawn-trace',true);
  await page.evaluate(()=>setTraceEditing(true));
  await page.getByRole('button',{name:'Masquer Trace active',exact:true}).click();
  assert.equal(await page.evaluate(()=>editingTrace),false,'hiding stops editing');
  await visible('drawn-trace',false);
  await page.evaluate(()=>setTraceEditing(true));
  await visible('drawn-trace',true);
  await page.evaluate(()=>setTraceEditing(false));
  await page.getByRole('button',{name:'Masquer Trace conservée',exact:true}).click();
  await page.evaluate(()=>renameSavedTrace('saved-test','Trace renommée'));
  await visible('saved-test',false);

  const gpx='<gpx version="1.1"><trk><trkseg><trkpt lat="44.170" lon="6.950"><ele>500</ele></trkpt><trkpt lat="44.173" lon="6.953"><ele>600</ele></trkpt></trkseg><trkseg><trkpt lat="44.174" lon="6.951"><ele>600</ele></trkpt><trkpt lat="44.177" lon="6.954"><ele>700</ele></trkpt></trkseg></trk></gpx>';
  await page.locator('#gpx').setInputFiles({name:'Segments.gpx',mimeType:'application/gpx+xml',buffer:Buffer.from(gpx)});
  await page.getByRole('button',{name:'Masquer Segments.gpx · 1',exact:true}).waitFor();
  const imported = await page.evaluate(()=>window.getImportedProfiles().map(p=>p.id));
  await page.getByRole('button',{name:'Masquer Segments.gpx · 1',exact:true}).click();
  await visible(imported[0],false);await visible(imported[1],true);

  await page.evaluate(async()=>{
    const lib=await import('/assets/vendor/maplibre-gl.mjs');
    const addLayer=lib.Map.prototype.addLayer;
    lib.Map.prototype.addLayer=function(...args){window.testMap=this;return addLayer.apply(this,args);};
    const setData=lib.GeoJSONSource.prototype.setData;
    lib.GeoJSONSource.prototype.setData=function(data){if(this.id==='leaflet-vectors')window.testData=data;return setData.call(this,data);};
  });
  const ids=await page.evaluate(()=>Object.fromEntries(Object.values(map._layers).filter(layer=>layer.options?.mapTraceId).map(layer=>[String(L.stamp(layer)),layer.options.mapTraceId])));
  await page.locator('#map-mode').click();
  await page.waitForFunction(()=>document.querySelector('#map-mode').textContent==='2D'&&window.testData,null,{timeout:30000});
  async function vectorVisible(traceId,wanted) {
    await page.waitForFunction(({ids,traceId,wanted})=>(window.testData?.features.some(f=>ids[f.properties.id]===traceId)??false)===wanted,{ids,traceId,wanted});
  }
  await vectorVisible('drawn-trace',true);await vectorVisible('saved-test',false);
  await vectorVisible('waypoints-repere',false);await vectorVisible(imported[0],false);await vectorVisible(imported[1],true);
  assert.equal(await page.locator('#map-3d .trace-vertex').count(),2);
  assert.equal(await page.locator('#map-3d .saved-trace-vertex').count(),0);
  await page.getByRole('button',{name:'Masquer Trace active',exact:true}).click();
  await vectorVisible('drawn-trace',false);
  await page.waitForFunction(()=>document.querySelectorAll('#map-3d .trace-vertex').length===0);
  await page.getByRole('button',{name:'Afficher Trace active',exact:true}).click();
  await vectorVisible('drawn-trace',true);
  await page.waitForFunction(()=>document.querySelectorAll('#map-3d .trace-vertex').length===2);
  await page.getByRole('button',{name:'Afficher Trace renommée',exact:true}).click();
  await vectorVisible('saved-test',true);
  await page.getByRole('button',{name:'Afficher Segments.gpx · 1',exact:true}).click();
  await vectorVisible(imported[0],true);await vectorVisible(imported[1],true);
  await page.locator('#map-mode').click();
  await visible('drawn-trace',true);await visible('saved-test',true);await visible('waypoints-repere',false);
  await page.evaluate(()=>{document.getElementById('ski-outings-toggle').checked=true;document.getElementById('ski-outings-toggle').dispatchEvent(new Event('change'));});
  await page.locator('.ski-outing-marker').click();
  await page.getByRole('button',{name:'Afficher la trace',exact:true}).click();
  await page.getByRole('button',{name:'Masquer Sortie test · segment 1',exact:true}).click();
  await visible('ski-outing-gulliver-test-0',false);await visible('ski-outing-gulliver-test-1',true);
  await page.getByRole('button',{name:'Afficher Sortie test · segment 1',exact:true}).click();
  await visible('ski-outing-gulliver-test-0',true);
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({result:'ok',engine:process.env.BROWSER_ENGINE||'chromium',checks:['2D lines/points','3D lines/points','independent traces','GPX segments','ski outing segments and overview','rerender/rename','all hidden','selection restores','editing','data retained','2D/3D roundtrip']}));
} finally {await browser.close();}
