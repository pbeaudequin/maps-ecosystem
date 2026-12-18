'use strict';

let trace=TraceModel.load(null);
let currentTraceId='drawn-trace';
let cloudTrace=null;
const validTraceId=id=>typeof id==='string'&&/^(drawn-trace|saved-[\w-]{1,64})$/.test(id);
function loadTrace(stored) {
  const loaded=TraceModel.load(stored);
  if (window.isSharedMapLink() && TraceModel.geometry(loaded).length > 200) throw Error('Trace du lien trop longue.');
  trace=loaded;
  currentTraceId=validTraceId(stored?.id)?stored.id:'drawn-trace';
  cloudTrace=stored?.cloud&&typeof stored.cloud.id==='string'?stored.cloud:null;
}
try {
  const shared=window.isSharedMapLink()?viewParams.get('trk'):null;
  loadTrace(shared?.startsWith('~')?TraceModel.fromPolyline(shared.slice(1),viewParams.get('name')||'Ma trace'):
    JSON.parse(shared||(!viewParams.has('trace')?localStorage.getItem('b8n-trace'):null)||'null'));
} catch { notice('La trace est illisible. Les données enregistrées n’ont pas été remplacées.'); }

let traceLibrary=[];
function loadTraceLibrary() {
  const stored=JSON.parse(window.isSharedMapLink()?viewParams.get('trks')||'[]':localStorage.getItem('b8n-trace-library')||'[]');
  if(!Array.isArray(stored)||stored.length>50)throw Error('Bibliothèque illisible.');
  const loaded=stored.map(item=>{
    if(!item||!validTraceId(item.id))throw Error('Trace illisible.');
    return {id:item.id,trace:TraceModel.load(item.trace),cloud:item.cloud||null};
  });
  if(new Set(loaded.map(item=>item.id)).size!==loaded.length)throw Error('Traces dupliquées.');
  if(window.isSharedMapLink()&&loaded.reduce((sum,item)=>sum+TraceModel.geometry(item.trace).length,0)>200)throw Error('Lien trop long.');
  traceLibrary=loaded;
}
try {loadTraceLibrary();} catch {notice('Les traces conservées sont illisibles.');}
function saveTraceLibrary(next) {
  if(next.length>50){notice('Limite de 50 traces conservées. Exportez puis supprimez une trace.');return false;}
  if(!window.isSharedMapLink())try{localStorage.setItem('b8n-trace-library',JSON.stringify(next));}
  catch{notice('Enregistrement impossible. Exportez la trace avant d’en commencer une nouvelle.');return false;}
  traceLibrary=next;return true;
}

let editingTrace=false;
let traceMode=trace.segments.at(-1)?.mode || 'routed';
let traceBusy=false;
let traceDragging=false;
let editVersion=0;
let previewTarget=null;
const traceHistory=[];
for(const item of traceLibrary)pathColor(item.id);
const traceCasing=L.polyline([], {color:'#fff',weight:10,opacity:1,interactive:false}).addTo(map);
const traceLine=L.polyline([], {color:pathColor(currentTraceId),weight:6,opacity:1,className:'map-trace-line',bubblingMouseEvents:false}).addTo(map);
const traceMarkers=L.layerGroup().addTo(map);
const savedTraceLayers=L.layerGroup().addTo(map);
function deleteDrawnTrace() {commitTrace(TraceModel.load(null));setTraceEditing(false);}
bindPathMenu(traceLine,()=>pathMenu(trace.name,deleteDrawnTrace,()=>setTraceEditing(true)));
const previewCasing=L.polyline([], {color:'#fff',weight:9,dashArray:'7 7',opacity:1,interactive:false}).addTo(map);
const previewLine=L.polyline([], {color:'#7140b6',weight:5,dashArray:'7 7',opacity:1,interactive:false}).addTo(map);
const previewEnd=L.circleMarker([0,0],{radius:6,color:'#fff',weight:2,fillColor:'#b784f0',fillOpacity:.8,interactive:false});
const coordinates=point=>[Number(point.lat.toFixed(6)),Number(point.lng.toFixed(6))];

function traceProfile(draft) {
  const anchorDistances=[0];
  for (const segment of draft.segments) anchorDistances.push(anchorDistances.at(-1)+segment.points.slice(1).reduce((sum,p,i)=>sum+TraceModel.distance(segment.points[i],p),0));
  return {name:draft.name,points:TraceModel.geometry(draft),anchors:draft.points,names:draft.pointNames,anchorDistances};
}
window.currentMapTrace=()=>({...traceProfile(trace),id:currentTraceId,save:saveManagedTrace,cloud:cloudTrace});
window.serializeMapTrace=()=>({...trace,id:currentTraceId});
window.serializeSavedMapTraces=()=>traceLibrary.map(({id,trace})=>({id,trace}));
window.getSavedMapTraces=()=>traceLibrary.map(item=>({...traceProfile(item.trace),id:item.id,cloud:item.cloud,title:item.trace.name,color:pathColor(item.id),remove:()=>deleteSavedTrace(item.id),rename:name=>renameSavedTrace(item.id,name)}));
function renameDrawnTrace(name) {
  trace.name=name;persistTrace();renderTrace();
}
function renameDrawnTracePoint(index,name) {
  if(index<0||index>=trace.points.length)return;
  trace.pointNames[index]=name;persistTrace();renderTrace();
}
function promptRenameTracePoint(index) {
  const current=trace.pointNames[index]||`P${index+1}`;
  const name=prompt('Renommer le point',current)?.trim().slice(0,100);
  if(name&&name!==current)renameDrawnTracePoint(index,name);
}
function renameSavedTrace(id,name) {
  const next=traceLibrary.map(item=>item.id===id?{...item,trace:{...item.trace,name}}:item);
  if(!saveTraceLibrary(next))return;
  renderSavedTraces();updateLocation();window.dispatchEvent(new Event('tracechange'));
}
function renameSavedTracePoint(id,index,name) {
  const next=traceLibrary.map(item=>{
    if(item.id!==id||index<0||index>=item.trace.points.length)return item;
    const pointNames=[...item.trace.pointNames];pointNames[index]=name;
    return {...item,trace:{...item.trace,pointNames}};
  });
  if(!saveTraceLibrary(next))return;
  renderSavedTraces();updateLocation();window.dispatchEvent(new Event('tracechange'));
}
function deleteSavedTrace(id) {
  if(!saveTraceLibrary(traceLibrary.filter(item=>item.id!==id)))return;
  map.closePopup();renderSavedTraces();updateLocation();window.dispatchEvent(new Event('tracechange'));
}
function renderSavedTraces() {
  savedTraceLayers.clearLayers();
  for(const item of traceLibrary) {
    const points=TraceModel.geometry(item.trace),color=pathColor(item.id);
    L.polyline(points,{mapTraceId:item.id,color:'#fff',weight:10,opacity:1,interactive:false}).addTo(savedTraceLayers);
    const line=points.length===1?L.circleMarker(points[0],{mapTraceId:item.id,color,radius:6}):L.polyline(points,{mapTraceId:item.id,color,weight:6,opacity:1,className:'map-trace-line',bubblingMouseEvents:false});
    line.addTo(savedTraceLayers);bindPathMenu(line,()=>pathMenu(item.trace.name,()=>deleteSavedTrace(item.id),()=>resumeSavedTrace(item.id)));
    item.trace.points.forEach((point,index)=>{
      const tooltip=document.createElement('span');tooltip.textContent=`P${index+1}${item.trace.pointNames[index]?` · ${item.trace.pointNames[index]}`:''}`;
      const marker=L.marker(point,{mapTraceId:item.id,icon:L.divIcon({className:'saved-trace-vertex',iconSize:[14,14],iconAnchor:[7,7]})}).bindTooltip(tooltip).addTo(savedTraceLayers);
      marker.getElement().style.backgroundColor=color;
      marker.on('click',event=>L.DomEvent.stopPropagation(event.originalEvent));
      marker.on('dblclick',event=>{
        L.DomEvent.stop(event.originalEvent);
        const current=item.trace.pointNames[index]||`P${index+1}`;
        const name=prompt('Renommer le point',current)?.trim().slice(0,100);
        if(name&&name!==current)renameSavedTracePoint(item.id,index,name);
      });
      marker.on('contextmenu',event=>{L.DomEvent.stop(event.originalEvent);L.popup().setLatLng(event.latlng).setContent(pathMenu(item.trace.name,()=>deleteSavedTrace(item.id),()=>resumeSavedTrace(item.id))).openOn(map);});
    });
  }
}
function switchTrace(next,library) {
  if(trace.points.length)library.push({id:currentTraceId,trace:structuredClone(trace),cloud:cloudTrace});
  if(!saveTraceLibrary(library))return false;
  cancelTraceWork();traceHistory.length=0;loadTrace(next);
  traceMode=trace.segments.at(-1)?.mode||traceMode;
  persistTrace();renderSavedTraces();setTraceEditing(true);return true;
}
function startNewTrace() {
  const next=TraceModel.load(null);
  if(trace.points.length||traceLibrary.length) {
    next.id=`saved-${placeId()}`;
    let number=1;
    const names=new Set([trace.name,...traceLibrary.map(item=>item.trace.name)]);
    while(names.has(`Trace ${number}`))number++;
    next.name=`Trace ${number}`;
  }
  return switchTrace(next,[...traceLibrary]);
}
function resumeSavedTrace(id) {
  const item=traceLibrary.find(item=>item.id===id);if(!item)return;
  if(switchTrace({...item.trace,id:item.id,cloud:item.cloud},traceLibrary.filter(item=>item.id!==id)))map.closePopup();
}

async function fetchRoute(start,end) {
  const response=await fetch('/route',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({points:[start,end]})});
  const data=await response.json().catch(()=>({error:'unavailable'}));
  if (!response.ok) {
    const messages={
      invalid_points:'Coordonnées invalides.', same_point:'Choisissez un point un peu plus loin.',
      too_far:'Ajoutez un point à moins de 100 km.',
      off_network:'Aucun chemin à moins de 500 m. Rapprochez le point ou passez en ligne droite.',
      no_route:'Aucun itinéraire à pied. Déplacez le point ou passez en ligne droite.',
      outside_coverage:'Réseau de chemins non installé dans cette zone.',
      busy:'Le calculateur est occupé. Réessayez.', route_too_large:'Itinéraire trop long. Ajoutez une étape plus proche.',
      unavailable:'Calculateur indisponible. Réessayez ou passez en ligne droite.',
      invalid_route:'Le calculateur a renvoyé un itinéraire invalide.',
    };
    throw Error(messages[data.error] || messages.unavailable);
  }
  return data;
}
function routeStatus(message,loading=false) {
  $('route-status').textContent=message;
  $('route-status').classList.toggle('altitude-loading',loading);
}
let previewElevationRequest;
function clearPreviewElevation() {
  previewElevationRequest?.abort();
  previewElevationRequest = null;
  $('trace-preview-profile').hidden = true;
}

async function showPreviewElevation(points, distance) {
  const request = new AbortController();
  previewElevationRequest = request;
  const panel = $('trace-preview-profile');
  const graph = $('trace-preview-graph');
  const summary = $('trace-preview-summary');
  panel.hidden = false;
  graph.hidden = true;
  const label = distanceText(distance);
  summary.textContent = label + ' · Profil en cours…';
  // Keep the endpoints and stay within the elevation endpoint's vertex limit.
  const path = points.length <= 200 ? points : Array.from({length: 200},
    (_, index) => points[Math.round(index * (points.length - 1) / 199)]);
  try {
    const response = await fetch('/elevation-path-profile', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({points: path, samples: 81}),
      signal: request.signal,
    });
    if (!response.ok) throw Error('Profil indisponible');
    const data = await response.json();
    if (previewElevationRequest !== request) return;
    const heights = data.points.map(point => point.elevation_m);
    const valid = heights.filter(Number.isFinite);
    if (!valid.length || heights.length < 2) throw Error('Profil indisponible');
    const min = Math.min(...valid);
    const range = Math.max(1, Math.max(...valid) - min);
    const line = heights.map((height, index) => {
      if (!Number.isFinite(height)) return '';
      const command = Number.isFinite(heights[index - 1]) ? 'L' : 'M';
      return command + (4 + 312 * index / (heights.length - 1)) + ' ' + (44 - 40 * (height - min) / range);
    }).join(' ');
    $('trace-preview-curve').setAttribute('d', line);
    graph.hidden = false;
    const first = heights[0], last = heights.at(-1);
    const delta = Number.isFinite(first) && Number.isFinite(last) ? Math.round(last - first) : null;
    summary.textContent = label + (delta === null ? ' · Écart d’altitude indisponible' :
      ' · Δh ' + (delta > 0 ? '+' : '') + delta + ' m') +
      (valid.length < heights.length ? ' · Profil partiel' : '');
  } catch {
    if (previewElevationRequest === request) summary.textContent = label + ' · Profil indisponible';
  }
}

const routePreview=new RoutePreview(
  (start,end)=>traceMode==='routed'?fetchRoute(start,end):Promise.resolve({points:[start,end]}),
  result=>{
    clearPreviewElevation();
    previewCasing.setLatLngs([]);
    previewLine.setLatLngs([]);
    if (map.hasLayer(previewEnd)) map.removeLayer(previewEnd);
    $('route-retry').hidden=result.state!=='error';
    if (result.state==='ready') {
      previewCasing.setLatLngs(result.data.points);
      previewLine.setLatLngs(result.data.points);
      previewEnd.setLatLng(result.data.points.at(-1)).addTo(map);
      const distance=result.data.points.slice(1).reduce((sum,p,i)=>sum+TraceModel.distance(result.data.points[i],p),0);
      if (!traceBusy) showPreviewElevation(result.data.points, distance);
      routeStatus(`${distanceText(distance)} · ${finePointer?'Cliquez pour confirmer':'Touchez le réticule pour confirmer'}`);
    } else if (result.state==='loading') routeStatus(traceBusy?'Confirmation du point…':'Aperçu en cours…',true);
    else if (result.state==='error') routeStatus(result.error.message);
    else routeStatus(trace.points.length?'Déplacez le curseur ou la carte pour voir le prochain tronçon.':'Placez le premier point.');
  }
);
function cancelTraceWork() {
  editVersion++;
  traceBusy=false;
  routePreview.clear();
}
function persistTrace() {
  if (!window.isSharedMapLink()) try { localStorage.setItem('b8n-trace',JSON.stringify({...window.serializeMapTrace(),cloud:cloudTrace})); }
  catch { notice('Enregistrement local impossible. Exportez la trace avant de fermer la page.'); }
  updateLocation();
}
let cloudSavePromise=null;
async function saveManagedTrace() {
  if(cloudSavePromise)return cloudSavePromise;
  if(trace.points.length<2)throw Error('Ajoutez au moins deux points avant d’enregistrer la trace.');
  const model=structuredClone(trace), fingerprint=JSON.stringify(model);
  if(cloudTrace?.id&&cloudTrace.fingerprint===fingerprint)return cloudTrace;
  cloudTrace={...(cloudTrace||{}),clientKey:cloudTrace?.clientKey||crypto.randomUUID().replaceAll('-',''),pendingOperation:cloudTrace?.pendingOperation||crypto.randomUUID().replaceAll('-','')};
  persistTrace();
  const operationId=crypto.randomUUID().replaceAll('-','');
  cloudSavePromise=(async()=>{
    const update=cloudTrace?.id;
    const response=await fetch(update?`/api/traces/${encodeURIComponent(cloudTrace.id)}`:'/api/traces',{
      method:update?'PUT':'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(update?{trace:model,revision:cloudTrace.revision,operation_id:cloudTrace.pendingOperation||operationId}:
        {trace:model,client_key:cloudTrace.clientKey})
    });
    const data=await response.json().catch(()=>({error:'store_unavailable'}));
    if(response.status===409)throw Error('Cette trace a été modifiée ailleurs. Rechargez sa dernière version avant de l’enregistrer.');
    if(!response.ok)throw Error(data.error==='trace_store_full'?'Stockage des traces plein.':`Enregistrement impossible (${data.error||response.status}).`);
    cloudTrace={id:data.id,revision:data.revision,clientKey:cloudTrace.clientKey,fingerprint};
    persistTrace();window.dispatchEvent(new Event('tracechange'));window.dispatchEvent(new Event('managedtraceschange'));
    return data;
  })().finally(()=>{cloudSavePromise=null;});
  return cloudSavePromise;
}
window.saveManagedTrace=saveManagedTrace;
window.loadManagedTrace=async function(id){
  const response=await fetch(`/api/traces/${encodeURIComponent(id)}/model`);
  const data=await response.json().catch(()=>({error:'trace_not_found'}));
  if(!response.ok)throw Error('Trace enregistrée introuvable.');
  if(trace.points.length&&!confirm('La trace locale en cours sera conservée dans la bibliothèque avant ouverture. Continuer ?'))return false;
  if(!switchTrace({...TraceModel.load(data.trace),id:`saved-${data.id.slice(0,16)}`},[...traceLibrary]))return false;
  cloudTrace={id:data.id,revision:data.revision,clientKey:null,fingerprint:JSON.stringify(trace)};
  persistTrace();window.dispatchEvent(new Event('tracechange'));
  const url=new URL(location.href);url.searchParams.delete('trace');history.replaceState(null,'',url);
  return true;
};
function commitTrace(next) {
  traceHistory.push(structuredClone(trace));
  if (traceHistory.length>20) traceHistory.shift();
  trace=TraceModel.load(next);
  cancelTraceWork();
  persistTrace();
  renderTrace();
}
function traceDistance() {
  const points=TraceModel.geometry(trace);
  return points.slice(1).reduce((sum,p,i)=>sum+TraceModel.distance(points[i],p),0);
}
function renderTrace() {
  traceCasing.options.mapTraceId=currentTraceId;
  traceLine.options.mapTraceId=currentTraceId;
  applyMapTraceVisibility(traceCasing);applyMapTraceVisibility(traceLine);
  traceCasing.setLatLngs(TraceModel.geometry(trace));
  traceLine.setLatLngs(TraceModel.geometry(trace));traceLine.setStyle({color:pathColor(currentTraceId)});
  traceMarkers.clearLayers();
  $('trace-points').replaceChildren();
  trace.points.forEach((point,index)=>{
    const tooltip=document.createElement('span');tooltip.textContent=`P${index+1}${trace.pointNames[index]?` · ${trace.pointNames[index]}`:''}`;
    const marker=L.marker(point,{mapTraceId:currentTraceId,draggable:editingTrace&&!traceBusy,icon:L.divIcon({className:'trace-vertex',iconSize:[18,18],iconAnchor:[9,9]})}).bindTooltip(tooltip).addTo(traceMarkers);
    marker.getElement().style.backgroundColor=pathColor(currentTraceId);
    marker.on('click',event=>L.DomEvent.stopPropagation(event.originalEvent));
    marker.on('dblclick',event=>{L.DomEvent.stop(event.originalEvent);promptRenameTracePoint(index);});
    marker.on('contextmenu',event=>{L.DomEvent.stop(event.originalEvent);L.popup().setLatLng(event.latlng).setContent(pathMenu(trace.name,deleteDrawnTrace,()=>setTraceEditing(true))).openOn(map);});
    marker.on('dragstart',()=>{traceDragging=true;routePreview.clear();});
    marker.on('dragend',event=>{traceDragging=false;moveTracePoint(index,coordinates(event.target.getLatLng()));});
    const row=document.createElement('div');row.className='entry';
    const label=document.createElement('span');label.textContent=`P${index+1}${trace.pointNames[index]?` · ${trace.pointNames[index]}`:''} · ${positionText({lat:point[0],lng:point[1]})}`;
    const remove=document.createElement('button');remove.textContent='×';remove.disabled=traceBusy;
    remove.setAttribute('aria-label',`Supprimer le point ${index+1}`);
    remove.onclick=()=>removeTracePoint(index);
    row.append(label);
    if (index<trace.segments.length) {
      const insert=document.createElement('button');insert.textContent='+';insert.disabled=traceBusy;
      insert.setAttribute('aria-label',`Insérer un point après P${index+1}`);
      insert.onclick=()=>insertTracePoint(index);
      row.append(insert);
    }
    row.append(remove);$('trace-points').append(row);
  });
  $('trace-name').value=trace.name;
  $('trace-summary').textContent=`${trace.points.length} points de passage · ${distanceText(traceDistance())}`;
  $('trace-toolbar-count').textContent=`${trace.points.length} points`;
  $('trace-undo').disabled=!traceBusy&&!traceHistory.length&&!trace.points.length;
  $('trace-export').disabled=trace.points.length<2;
  $('trace-toggle').textContent=editingTrace?'Arrêter le dessin':trace.points.length?'Continuer la trace':'Dessiner une trace';
  for (const mode of ['routed','direct']) $('trace-mode-'+mode).setAttribute('aria-pressed',String(traceMode===mode));
  window.dispatchEvent(new Event('tracechange'));
}
function previewAt(point,delay=300) {
  if (!editingTrace || traceBusy || traceDragging) return;
  previewTarget=coordinates(point);
  const start=trace.points.at(-1);
  if (!start || TraceModel.distance(start,previewTarget)<1) {routePreview.clear();return;}
  routePreview.update(start,previewTarget,delay);
}
function previewCurrent() {
  previewAt(finePointer&&pointerPixel?map.containerPointToLatLng(pointerPixel):map.getCenter());
}
async function addTracePoint(point) {
  if (traceBusy) return;
  const target=coordinates(point);
  if (trace.points.length>=10000) {notice('Limite de points atteinte.');return;}
  if (!trace.points.length) {
    const next=structuredClone(trace);next.points.push(target);next.pointNames.push('');commitTrace(next);return;
  }
  if (TraceModel.distance(trace.points.at(-1),target)<1) return;
  const version=++editVersion;
  traceBusy=true;
  previewTarget=target;
  renderTrace();
  try {
    await routePreview.update(trace.points.at(-1),target,0);
    if (version!==editVersion) return;
    const result=routePreview.result;
    if (result?.state!=='ready') throw result?.error || Error('Aperçu annulé.');
    const next=structuredClone(trace), index=next.segments.length;
    next.points.push(target);
    next.pointNames.push('');
    next.segments.push({mode:traceMode,points:[next.points[index],target]});
    const resolved=await TraceModel.resolve(next,[index],async()=>result.data);
    if (version===editVersion) commitTrace(resolved);
  } catch (error) {
    if (version===editVersion) {routeStatus(error.message);$('route-retry').hidden=false;}
  } finally {
    if (version===editVersion) {traceBusy=false;renderTrace();}
  }
}
async function applyTraceEdit(next,changed) {
  cancelTraceWork();
  const version=editVersion;
  traceBusy=true;
  renderTrace();
  routeStatus('Mise à jour du tracé…',true);
  try {
    const resolved=await TraceModel.resolve(next,changed,fetchRoute);
    if (version===editVersion) commitTrace(resolved);
  } catch (error) {
    if (version===editVersion) {notice(error.message);routeStatus(error.message);}
  } finally {
    if (version===editVersion) {traceBusy=false;renderTrace();}
  }
}
function moveTracePoint(index,point) {
  const next=structuredClone(trace);next.points[index]=point;
  applyTraceEdit(next,[index-1,index].filter(i=>i>=0&&i<next.segments.length));
}
function insertTracePoint(index) {
  if (traceBusy) return;
  const next=structuredClone(trace), segment=next.segments[index];
  let remaining=segment.points.slice(1).reduce((sum,p,i)=>sum+TraceModel.distance(segment.points[i],p),0)/2;
  let middle=segment.points[0];
  for (let i=1;i<segment.points.length;i++) {
    const a=segment.points[i-1],b=segment.points[i],length=TraceModel.distance(a,b);
    if (remaining<=length) {
      const ratio=length?remaining/length:0;
      middle=a.map((value,j)=>value+(b[j]-value)*ratio);
      break;
    }
    remaining-=length;
  }
  next.points.splice(index+1,0,middle);
  next.pointNames.splice(index+1,0,'');
  next.segments.splice(index,1,
    {mode:segment.mode,points:[next.points[index],middle]},
    {mode:segment.mode,points:[middle,next.points[index+2]]});
  applyTraceEdit(next,[index,index+1]);
}
function removeTracePoint(index) {
  if (traceBusy) return;
  const next=structuredClone(trace);
  if (index===0) next.segments.shift();
  else if (index===next.points.length-1) next.segments.pop();
  else {
    // Keep the outgoing leg's mode when joining the two neighbours.
    const mode=next.segments[index].mode;
    next.segments.splice(index-1,2,{mode,points:[next.points[index-1],next.points[index+1]]});
  }
  next.points.splice(index,1);
  next.pointNames.splice(index,1);
  applyTraceEdit(next,index>0&&index<next.points.length?[index-1]:[]);
}
function setTraceEditing(active) {
  if (active) {window.setMapTraceVisible(currentTraceId,true);setWaypointPlacement(false);}
  cancelTraceWork();
  editingTrace=active;
  document.body.classList.toggle('trace-editing',active);
  $('trace-toolbar').hidden=!active;
  $('crosshair').setAttribute('aria-label',active?'Confirmer le point au centre':'Ajouter un point au centre');
  $('crosshair').onclick=active?()=>addTracePoint(map.getCenter()):()=>addPlace();
  if (active) {closeTools();map.doubleClickZoom.disable();previewCurrent();}
  else {map.doubleClickZoom.enable();notice('Trace conservée dans ce navigateur.');}
  renderTrace();
}
for (const mode of ['routed','direct']) $('trace-mode-'+mode).onclick=()=>{
  cancelTraceWork();traceMode=mode;renderTrace();previewCurrent();
};
window.addEventListener('tracevisibilitychange',event=>{
  if(!event.detail.visible&&event.detail.id===currentTraceId&&editingTrace)setTraceEditing(false);
});
$('trace-toggle').onclick=()=>setTraceEditing(!editingTrace);
$('trace-new').onclick=startNewTrace;
$('trace-done').onclick=()=>setTraceEditing(false);
$('route-retry').onclick=()=>{
  const target=previewTarget;
  routePreview.clear();
  if (target) previewAt({lat:target[0],lng:target[1]},0);
};
$('trace-undo').onclick=()=>{
  const wasBusy=traceBusy;
  cancelTraceWork();
  if (!wasBusy) {
    if (traceHistory.length) trace=traceHistory.pop();
    else {trace.points.pop();trace.pointNames.pop();trace.segments.pop();}
    persistTrace();
  }
  renderTrace();
};
$('trace-name').oninput=event=>{trace.name=event.target.value.slice(0,100);persistTrace();window.dispatchEvent(new Event('tracechange'));};
$('trace-delete').onclick=()=>{
  if (!trace.points.length||!confirm('Effacer la trace en cours ?')) return;
  commitTrace(TraceModel.load(null));setTraceEditing(false);
};
map.on('click',event=>{
  if (event.originalEvent?.shiftKey) return;
  if (movingWaypoint) {
    if (saved.includes(movingWaypoint)) {movingWaypoint.lat=event.latlng.lat;movingWaypoint.lng=event.latlng.lng;persist();renderPlaces();}
    setWaypointPlacement(false);
  } else if (placingWaypoints) addPlace(event.latlng);
  else if (editingTrace&&finePointer) addTracePoint(event.latlng);
});
map.on('mousemove',event=>{if(finePointer)previewAt(event.latlng);});
map.on('moveend zoomend',previewCurrent);
map.getContainer().addEventListener('mouseleave',()=>{if(!traceBusy)routePreview.clear();});
document.addEventListener('keydown',event=>{
  if(event.isComposing)return;
  if (event.key==='Escape'&&editingTrace) {event.preventDefault();setTraceEditing(false);}
  if(event.defaultPrevented||event.repeat||event.metaKey||event.ctrlKey||event.altKey)return;
  if(event.target.isContentEditable||event.target.closest?.('input, textarea, select'))return;
  if(event.key.toLowerCase()!=='w')return;
  event.preventDefault();
  const wasEditing=editingTrace;
  if(!wasEditing&&!startNewTrace())return;
  if(wasEditing&&trace.points.length&&pointerPixel)addTracePoint(map.containerPointToLatLng(pointerPixel));
});
function escapeXml(value) {
  return value.replace(/[&<>"']/g,character=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[character]));
}
function exportGpx(name,geometry,pointXml) {
  if (geometry.length<2) return;
  const points=pointXml||geometry.map(([lat,lon])=>`<trkpt lat="${lat.toFixed(6)}" lon="${lon.toFixed(6)}"/>`).join('');
  const xml=`<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="maps.example.invalid" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>${escapeXml(name)}</name><trkseg>${points}</trkseg></trk></gpx>`;
  const url=URL.createObjectURL(new Blob([xml],{type:'application/gpx+xml'}));
  const link=document.createElement('a');link.href=url;link.download=`${name.normalize('NFKD').replace(/[^a-zA-Z0-9_-]+/g,'-').replace(/^-|-$/g,'')||'trace'}.gpx`;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
$('trace-export').onclick=()=>exportGpx(trace.name.trim()||'Ma trace',TraceModel.geometry(trace));
window.addEventListener('restorelocaltrace',()=>{
  cancelTraceWork();traceHistory.length=0;
  try {loadTrace(JSON.parse(localStorage.getItem('b8n-trace')));}
  catch {notice('La trace locale est illisible.');}
  try {loadTraceLibrary();}catch {notice('Les traces conservées sont illisibles.');}
  renderSavedTraces();
  renderTrace();
});
window.clearMapTraceData=({clearLocal=true}={})=>{
  cancelTraceWork();setTraceEditing(false);traceHistory.length=0;
  traceLibrary=[];
  if(clearLocal)try{localStorage.removeItem('b8n-trace-library');}catch{}
  trace=TraceModel.load(null);currentTraceId='drawn-trace';
  if(clearLocal)try{localStorage.removeItem('b8n-trace');}catch{}
  renderSavedTraces();renderTrace();updateLocation();
};
renderSavedTraces();
renderTrace();
updateLocation();
