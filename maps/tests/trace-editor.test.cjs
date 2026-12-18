const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

function editor({stored=null,route,elevation=async()=>({points:[{elevation_m:100},{elevation_m:130}]}),coarse=false}={}) {
  class Element {
    constructor(){this.classList={toggle(){}};this.value='';this.hidden=false;this.children=[];}
    setAttribute(){} append(...children){this.children.push(...children);} replaceChildren(){this.children=[];} click(){return this.onclick?.();}
  }
  const elements=new Map(),storage=new Map(),events=new Map(),layers=new Set(),downloads=[];
  if(stored)storage.set('b8n-trace',JSON.stringify(stored));
  const element=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
  const map={
    center:{lat:45,lng:6},getCenter(){return this.center;},
    on(names,fn){for(const name of names.split(' ')){if(!events.has(name))events.set(name,[]);events.get(name).push(fn);}return this;},
    hasLayer(layer){return layers.has(layer);},removeLayer(layer){layers.delete(layer);},
    getContainer(){return {addEventListener(){}};},doubleClickZoom:{enable(){},disable(){}},
  };
  const layer=()=>({options:{},points:[],setStyle(){return this;},setLatLngs(points){this.points=points;return this;},setLatLng(p){this.point=p;return this;},addTo(){layers.add(this);return this;},getElement(){return {style:{}};},clearLayers(){},bindTooltip(){return this;},on(){return this;}});
  const window={setMapTraceVisible(){},isSharedMapLink:()=>false,dispatchEvent(){},addEventListener(){}};
  const sandbox={window,map,L:{polyline:layer,layerGroup:layer,circleMarker:layer,marker:layer,divIcon:()=>({})},
    $:element,localStorage:{getItem:key=>storage.get(key)||null,setItem:(key,value)=>storage.set(key,value)},
    document:{body:new Element(),createElement:()=>new Element(),addEventListener(){}},
    AbortController,
    fetch:async(url,request)=>({ok:true,json:async()=>{
      const points=JSON.parse(request.body).points;
      return url==='/elevation-path-profile'?elevation(points):route(...points);
    }}),
    finePointer:!coarse,pointerPixel:null,viewParams:new URLSearchParams(),
    applyMapTraceVisibility(){},pathColor:()=>'#b784f0',bindPathMenu(){},pathMenu(){},notice(){},closeTools(){},setWaypointPlacement(){},addPlace(){},updateLocation(){return true;},
    positionText:()=>'',distanceText:m=>String(m),movingWaypoint:null,placingWaypoints:false,
    setTimeout(fn,ms){const timer=setTimeout(fn,ms);if(ms>=1000)timer.unref();return timer;},clearTimeout,structuredClone,Event,Blob,URL:{createObjectURL(blob){downloads.push(blob);return 'blob:test';},revokeObjectURL(){}},
  };
  const context=vm.createContext(sandbox);
  for(const file of ['trace-model.js','route-preview.js','trace-editor.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,'../static',file),'utf8'),context);
  return {window,storage,map,downloads,layers,button:element,
    async add(point){map.center={lat:point[0],lng:point[1]};return element('crosshair').onclick();},
    move(point){map.center={lat:point[0],lng:point[1]};for(const fn of events.get('moveend')||[])fn();},
  };
}
const plain=value=>JSON.parse(JSON.stringify(value));

test('confirming a route keeps only its anchors editable and exports every bend',async()=>{
  // Given a route engine returning a bend between the requested points.
  const a=[45,6],bend=[45.001,6.002],b=[45.003,6.003];
  const ui=editor({route:async()=>({points:[a,bend,b]})});
  ui.button('trace-toggle').click();
  // When two points are placed and the trace is exported.
  await ui.add(a);await ui.add(b);ui.button('trace-export').click();
  // Then the saved and exported geometry includes the bend, with only two handles.
  const saved=JSON.parse(ui.storage.get('b8n-trace'));
  assert.deepEqual(saved.points,[a,b]);
  assert.deepEqual(plain(ui.window.currentMapTrace().points),[a,bend,b]);
  const gpx=await ui.downloads[0].text();
  assert.equal((gpx.match(/<trkpt /g)||[]).length,3);
  assert.match(gpx,/lat="45.001000" lon="6.002000"/);
  assert.doesNotMatch(gpx,/<ele>|<time>/);
});

test('undo during confirmation discards the late result and preserves the previous draft',async()=>{
  // Given a second point whose route is still pending.
  let resolve;const pending=new Promise(r=>resolve=r);
  const ui=editor({route:()=>pending});ui.button('trace-toggle').click();
  await ui.add([45,6]);
  const saved=ui.storage.get('b8n-trace');
  const confirmation=ui.add([45.003,6.003]);
  // When the user cancels before the engine responds.
  ui.button('trace-undo').click();
  resolve({points:[[45,6],[45.003,6.003]]});await confirmation;
  // Then neither local storage nor the visible confirmed path includes that point.
  assert.equal(ui.storage.get('b8n-trace'),saved);
  assert.deepEqual(plain(ui.window.currentMapTrace().points),[[45,6]]);
});

test('a touch user gets a centre preview without confirming another point',async()=>{
  // Given touch input and one confirmed starting point.
  let done;const ready=new Promise(r=>done=r);
  const ui=editor({coarse:true,route:async(a,b)=>{done();return {points:[a,b]};}});
  ui.button('trace-toggle').click();await ui.add([45,6]);
  // When panning to a new centre, wait for the route response, not an arbitrary timeout.
  ui.move([45.003,6.003]);await ready;
  await new Promise(resolve=>setImmediate(resolve));
  // Then an uncommitted preview is visible while the saved trace still has one point.
  assert.match(ui.button('route-status').textContent,/Touchez le réticule pour confirmer/);
  assert.equal(ui.button('trace-preview-profile').hidden,false);
  assert.match(ui.button('trace-preview-summary').textContent,/Δh \+30 m/);
  assert.equal(JSON.parse(ui.storage.get('b8n-trace')).points.length,1);
});
