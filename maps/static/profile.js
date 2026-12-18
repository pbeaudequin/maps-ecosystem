'use strict';

const profilePanel=$('profile');
const profileGraph=$('profile-graph');
const profileDialog=$('profile-dialog');
const profileDialogContent=profileDialog.querySelector('.profile-dialog-content');
let profileDock;
const profileHeading=profilePanel.querySelector('.profile-heading');
let profileOffset={x:0,y:0};
let profileWindowDrag=null;
function positionProfile(x,y) {
  const target=$('map-panels')||profilePanel;
  const rect=target.getBoundingClientRect();
  const baseLeft=rect.left-profileOffset.x,baseTop=rect.top-profileOffset.y;
  profileOffset={
    x:Math.max(-baseLeft,Math.min(x,window.innerWidth-(baseLeft+rect.width))),
    y:Math.max(-baseTop,Math.min(y,window.innerHeight-(baseTop+rect.height)))
  };
  target.style.transform=`translate(${profileOffset.x}px, ${profileOffset.y}px)`;
}
profileHeading.addEventListener('pointerdown',event=>{
  if(profileDialog.open||event.button!==0||event.target.closest('button, label'))return;
  profileWindowDrag={id:event.pointerId,x:event.clientX,y:event.clientY,offset:profileOffset};
  profileHeading.setPointerCapture(event.pointerId);
  event.preventDefault();
});
profileHeading.addEventListener('pointermove',event=>{
  if(profileWindowDrag?.id!==event.pointerId)return;
  positionProfile(profileWindowDrag.offset.x+event.clientX-profileWindowDrag.x,profileWindowDrag.offset.y+event.clientY-profileWindowDrag.y);
});
function endProfileWindowDrag(event){if(profileWindowDrag?.id===event.pointerId)profileWindowDrag=null;}
profileHeading.addEventListener('pointerup',endProfileWindowDrag);
profileHeading.addEventListener('pointercancel',endProfileWindowDrag);
window.addEventListener('resize',()=>{
  if(profilePanel.hidden)return;
  if(profileDialog.open)renderProfileGraph();
  else positionProfile(profileOffset.x,profileOffset.y);
});
$('profile-legend').addEventListener('dblclick',event=>{
  const button=event.target.closest('.profile-select');
  const item=button&&profileSeries.get(button.closest('.profile-entry')?.dataset.id);
  if(!item)return;
  event.preventDefault();
  map.fitBounds(L.latLngBounds(item.input.points),{padding:[48,48],maxZoom:map.getMaxZoom()});
});
const profileLine=L.polyline([], {mapTraceId:'section',color:'#c9a3ff',weight:3,dashArray:'8 6',interactive:false}).addTo(map);
const profileCursor=L.circleMarker([0,0], {radius:7,color:'#203127',weight:2,fillColor:'#c9a3ff',fillOpacity:1,interactive:false});
const profilePlot={left:56,right:590,top:26,bottom:108,width:600};
const profileSeries=new Map();
let selectedProfile=null;
let skiOutingProfiles=[];
let sectionProfile=false;
let profileTotal=1;
let profileZoom=null;
let profileDrag=null;
function profileRange() {
  if(!profileZoom)return [0,profileTotal];
  const start=Math.max(0,Math.min(profileZoom[0],profileTotal));
  const end=Math.max(start,Math.min(profileZoom[1],profileTotal));
  return end-start>=1?[start,end]:[0,profileTotal];
}
function profileX(distance) {
  const [start,end]=profileRange();
  const from=profileSolar.timeAt(start), to=profileSolar.timeAt(end);
  return profilePlot.left+(profileSolar.timeAt(distance)-from)/(to-from)*(profilePlot.right-profilePlot.left);
}
function profileDistanceAtX(x,[start,end]=profileRange()) {
  const from=profileSolar.timeAt(start), to=profileSolar.timeAt(end);
  return profileSolar.distanceAt(from+(x-profilePlot.left)/(profilePlot.right-profilePlot.left)*(to-from));
}
function profilePointerX(event) {
  const rect=profileGraph.getBoundingClientRect();
  return Math.max(profilePlot.left,Math.min(profilePlot.right,(event.clientX-rect.left)/rect.width*profilePlot.width));
}
const profileSlopeColors=[{min:45,color:'#cb87ba'},{min:40,color:'#e3035b'},{min:35,color:'#f86f21'},{min:30,color:'#f1e70b'}];
function profileSlope(a,b) {
  if(!Number.isFinite(a?.elevation_m)||!Number.isFinite(b?.elevation_m))return null;
  const distance=map.distance([a.lat,a.lon],[b.lat,b.lon]);
  return distance>0?Math.atan2(b.elevation_m-a.elevation_m,distance)*180/Math.PI:null;
}
function profileSlopeColor(degrees) {
  return profileSlopeColors.find(category=>Math.abs(degrees)>=category.min)?.color||null;
}
const ATHM_ZOOM=15;
const ATHM_BOUNDS={south:43.487,north:46.506,west:4.972,east:9.007};
const athmTileCache=new Map();
function athmTileLocation(point) {
  const [lat,lon]=point;
  if(lat<ATHM_BOUNDS.south||lat>ATHM_BOUNDS.north||lon<ATHM_BOUNDS.west||lon>ATHM_BOUNDS.east)return null;
  const count=2**ATHM_ZOOM,radians=Math.PI/180;
  const x=(lon+180)/360*count;
  const y=(1-Math.asinh(Math.tan(lat*radians))/Math.PI)/2*count;
  const tileX=Math.floor(x),tileY=Math.floor(y);
  return {tileX,tileY,pixelX:Math.max(0,Math.min(255,Math.floor((x-tileX)*256))),pixelY:Math.max(0,Math.min(255,Math.floor((y-tileY)*256)))};
}
function athmTilePixels(tileX,tileY) {
  const key=`${ATHM_ZOOM}/${tileX}/${tileY}`;
  if(athmTileCache.has(key))return athmTileCache.get(key);
  const request=fetch(`/tiles/athm/${key}.png`,{credentials:'same-origin'}).then(async response=>{
    if(response.status===404)return null;
    if(!response.ok)throw Error('Tuile ATHM indisponible');
    const image=new Image(),url=URL.createObjectURL(await response.blob());
    try {
      image.src=url;
      if(image.decode)await image.decode();else await new Promise((resolve,reject)=>{image.onload=resolve;image.onerror=reject;});
      const canvas=document.createElement('canvas');canvas.width=image.naturalWidth;canvas.height=image.naturalHeight;
      const context=canvas.getContext('2d',{willReadFrequently:true});context.drawImage(image,0,0);
      return {width:canvas.width,height:canvas.height,pixels:context.getImageData(0,0,canvas.width,canvas.height).data};
    } finally {URL.revokeObjectURL(url);}
  }).catch(error=>{athmTileCache.delete(key);throw error;});
  athmTileCache.set(key,request);
  while(athmTileCache.size>96)athmTileCache.delete(athmTileCache.keys().next().value);
  return request;
}
function athmPixelClass(r,g,b,alpha) {
  if(alpha<48)return null;
  const max=Math.max(r,g,b),min=Math.min(r,g,b),delta=max-min;
  if(!max||delta/max<.28)return null;
  let hue;
  if(max===r)hue=60*((g-b)/delta%6);
  else if(max===g)hue=60*((b-r)/delta+2);
  else hue=60*((r-g)/delta+4);
  if(hue<0)hue+=360;
  if(hue<30||hue>=330)return 'red';
  if(hue>=170&&hue<270)return 'blue';
  if(hue>=75&&hue<165)return 'green';
  return null;
}
async function sampleAthm(points) {
  const locations=points.map(athmTileLocation),tiles=new Map();
  for(const location of locations)if(location)tiles.set(`${location.tileX}/${location.tileY}`,location);
  if(tiles.size>96)throw Error('Trace trop longue pour l’échantillonnage ATHM');
  const tileData=new Map(await Promise.all([...tiles].map(async([key,location])=>[key,await athmTilePixels(location.tileX,location.tileY)])));
  let covered=0,tileCoverage=0;
  const classes=locations.map(location=>{
    if(!location)return null;
    const tile=tileData.get(`${location.tileX}/${location.tileY}`);
    if(!tile||location.pixelX>=tile.width||location.pixelY>=tile.height)return null;
    tileCoverage++;
    const offset=(location.pixelY*tile.width+location.pixelX)*4;
    const [r,g,b,alpha]=tile.pixels.subarray(offset,offset+4);
    if(alpha>=48)covered++;
    return athmPixelClass(r,g,b,alpha);
  });
  return {classes,covered,tileCoverage};
}
function athmMarkedRuns(classes,total) {
  const step=total/Math.max(1,classes.length-1),runs=[];
  let category=null,start=0;
  for(let index=0;index<=classes.length;index++) {
    const next=index<classes.length&&['blue','red'].includes(classes[index])?classes[index]:null;
    if(next===category)continue;
    if(category)runs.push({category,start:Math.max(0,(start-.5)*step),end:Math.min(total,(index-.5)*step)});
    category=next;start=index;
  }
  return runs;
}
function formatProfileDistance(metres) {
  return metres < 1000 ? `${Math.round(metres)} m` : `${(metres / 1000).toFixed(1)} km`;
}
function profilePath(points) {
  const distinct = points.filter((point, index) => !index || point[0] !== points[index-1][0] || point[1] !== points[index-1][1]);
  if (distinct.length <= 200) return distinct;
  const projected = distinct.map(point => map.project(point, 15));
  let tolerance = 0.5, simplified;
  do {
    simplified = L.LineUtil.simplify(projected, tolerance);
    tolerance *= 2;
  } while (simplified.length > 200);
  if (simplified.length < 3 && distinct[0][0] === distinct.at(-1)[0] && distinct[0][1] === distinct.at(-1)[1]) {
    simplified.splice(1, 0, projected[Math.floor(projected.length / 2)]);
  }
  return simplified.map(point => { const position = map.unproject(point, 15); return [position.lat, position.lng]; });
}
function importedElevationProfile(points,elevations,distances) {
  const total=distances.at(-1),samples=201;
  let segment=1;
  return Array.from({length:samples},(_,index)=>{
    const distance=total*index/(samples-1);
    while(segment<distances.length-1&&distances[segment]<distance)segment++;
    const start=distances[segment-1],end=distances[segment];
    const ratio=end>start?(distance-start)/(end-start):0;
    const a=points[segment-1],b=points[segment];
    return {lat:a[0]+(b[0]-a[0])*ratio,lon:a[1]+(b[1]-a[1])*ratio,elevation_m:elevations[segment-1]+(elevations[segment]-elevations[segment-1])*ratio};
  });
}
function profileInputs() {
  const sources=window.getWaypointTraces().map(trace=>({id:`waypoints-${trace.id}`,color:pathColor(trace.id),title:trace.name,points:trace.waypoints.map(point=>[point.lat,point.lng]),names:trace.waypoints.map(point=>point.name),remove:()=>deleteWaypointTrace(trace.id),rename:name=>window.renameMapWaypointTrace(trace.id,name)}));
  const trace=window.currentMapTrace();
  if(trace.points.length>=2)sources.push({id:trace.id,color:pathColor(trace.id),title:trace.name.trim()||'Ma trace',points:trace.points,anchors:trace.anchors,names:trace.names,anchorDistances:trace.anchorDistances,remove:deleteDrawnTrace,rename:renameDrawnTrace,save:trace.save,cloud:trace.cloud});
  sources.push(...window.getSavedMapTraces());
  sources.push(...(window.getImportedProfiles?.()||[]), ...skiOutingProfiles);
  const {a,b}=window.getSectionPlaces();
  const section=a&&b&&a.id!==b.id;
  $('profile-mode').hidden=!section;
  if(!section)sectionProfile=false;
  else if(!sources.some(source=>source.points.length>=2))sectionProfile=true;
  $('profile-mode').textContent=sectionProfile?'Voir les traces':'Voir A → B';
  profileLine.setLatLngs(sectionProfile?[[a.lat,a.lng],[b.lat,b.lng]]:[]);
  const inputs=sectionProfile?[{id:'section',color:'#c9a3ff',title:`${a.name} → ${b.name}`,points:[[a.lat,a.lng],[b.lat,b.lng]],names:[a.name,b.name]}]:sources;
  return inputs.filter(input=>input.points.length>=2).map(input=>{
    const distances=[0];
    for(let i=1;i<input.points.length;i++)distances.push(distances[i-1]+map.distance(input.points[i-1],input.points[i]));
    // Only editable anchors/named waypoints are guides, never raw GPX samples.
    const anchors=input.anchorDistances??(input.names?distances:[]);
    return {...input,path:profilePath(input.points),embeddedProfile:input.elevations?.length===input.points.length?importedElevationProfile(input.points,input.elevations,distances):null,total:distances.at(-1),vertices:anchors.map((distance,index)=>({distance,label:input.id==='section'?(index?'B':'A'):`P${index+1}`,name:input.names?.[index]||''}))};
  }).filter(input=>input.path.length>=2&&input.total>=1);
}
function svgNode(name,attrs) {
  const node=document.createElementNS('http://www.w3.org/2000/svg',name);
  for(const [key,value] of Object.entries(attrs))node.setAttribute(key,String(value));
  return node;
}
function profileAction(label,icon,onClick) {
  const button=document.createElement('button');button.type='button';button.className='profile-action';
  button.title=label;button.setAttribute('aria-label',label);button.onclick=onClick;
  const svg=svgNode('svg',{viewBox:'0 0 24 24',width:18,height:18,fill:'none',stroke:'currentColor','stroke-width':1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'});
  svg.append(svgNode('path',{d:icon}));button.append(svg);return button;
}
function profileGain(points) {
  let ascent=0,descent=0,segments=0;
  for(let i=1;i<points.length;i++) {
    const a=points[i-1].elevation_m,b=points[i].elevation_m;
    if(!Number.isFinite(a)||!Number.isFinite(b))continue;
    ascent+=Math.max(0,b-a);descent+=Math.max(0,a-b);segments++;
  }
  return segments?{ascent:Math.round(ascent),descent:Math.round(descent),partial:segments<points.length-1}:null;
}
function profileEstimatedDuration(distanceMetres,gain) {
  if(!gain||!Number.isFinite(distanceMetres)||distanceMetres<0)return null;
  const minutes=Math.round((distanceMetres/1000/4+gain.ascent/350+gain.descent/1400)*60);
  const hours=Math.floor(minutes/60),remainder=minutes%60;
  return `≈ ${hours} h ${String(remainder).padStart(2,'0')}${gain.partial?'*':''}`;
}
function profileElevationsInRange(series,start,end) {
  const elevations=[];
  for(const item of series) {
    const step=item.input.total/(item.points.length-1);
    for(let index=1;index<item.points.length;index++) {
      const segmentStart=(index-1)*step,segmentEnd=index*step;
      if(segmentEnd<start||segmentStart>end)continue;
      const a=item.points[index-1].elevation_m,b=item.points[index].elevation_m;
      if(!Number.isFinite(a)||!Number.isFinite(b))continue;
      const interpolate=distance=>a+(b-a)*(distance-segmentStart)/step;
      elevations.push(interpolate(Math.max(start,segmentStart)),interpolate(Math.min(end,segmentEnd)));
    }
  }
  return elevations;
}
function profileAthmSamples(item) {
  const intervals=Math.max(item.points.length-1,Math.min(1999,Math.ceil(item.input.total/25)));
  return Array.from({length:intervals+1},(_,index)=>{
    const position=index/intervals*(item.points.length-1),from=Math.floor(position),to=Math.min(item.points.length-1,from+1),ratio=position-from;
    const a=item.points[from],b=item.points[to];
    return [a.lat+(b.lat-a.lat)*ratio,a.lon+(b.lon-a.lon)*ratio];
  });
}
function ensureAthmProfile(item) {
  if(!$('profile-athm').checked||!item||item.state!=='ready'||item.athmState)return item?.athmPromise;
  item.athmState='loading';
  renderProfileGraph();
  item.athmPromise=sampleAthm(profileAthmSamples(item)).then(result=>{
    item.athm=result.classes;item.athmCovered=result.covered;item.athmTileCoverage=result.tileCoverage;item.athmState='ready';
  }).catch(error=>{item.athmState='error';item.athmError=error.message;}).finally(()=>{
    item.athmPromise=null;
    if(profileSeries.get(item.input.id)===item)renderProfileGraph();
  });
  return item.athmPromise;
}
function athmSummary(item) {
  if(!item)return '';
  if(item.athmState==='loading')return 'Lecture ATHM…';
  if(item.athmState==='error')return item.athmError==='Trace trop longue pour l’échantillonnage ATHM'?'Trace trop longue pour cette lecture ATHM':'Lecture ATHM indisponible';
  if(item.athmState!=='ready')return item.state==='loading'?'En attente du profil…':'Active ATHM pour afficher les zones';
  if(!item.athmTileCoverage)return 'Aucune tuile ATHM disponible';
  if(!item.athmCovered)return 'Terrain ATHM transparent sur la trace';
  const runs=athmMarkedRuns(item.athm,item.input.total);
  if(!runs.length)return 'Aucun segment bleu ou rouge détecté';
  const distance=runs.reduce((sum,run)=>sum+run.end-run.start,0);
  const blue=runs.filter(run=>run.category==='blue').length,red=runs.length-blue;
  return `${blue} typique${blue>1?'s':''} · ${red} très typique${red>1?'s':''} · ${formatProfileDistance(distance)}`;
}
function clearProfileCursor() {
  if(map.hasLayer(profileCursor))map.removeLayer(profileCursor);
  const cursor=$('profile-cursor-line');
  if(cursor)cursor.setAttribute('visibility','hidden');
}
function selectProfileCurve(id) {
  window.setMapTraceVisible(id,true);
  selectedProfile=id;
  renderProfileGraph();
  ensureAthmProfile(profileSeries.get(id));
  window.dispatchEvent(new Event('profileselectionchange'));
}
function renderProfileGraph() {
  clearProfileCursor();
  profileGraph.replaceChildren();
  const width=profileDialog.open?Math.max(300,profileGraph.clientWidth):600;
  const height=profileDialog.open?Math.max(180,profileGraph.clientHeight):140;
  Object.assign(profilePlot,{width,right:width-10,bottom:height-32});
  profileGraph.setAttribute('viewBox',`0 0 ${width} ${height}`);
  const allSeries=[...profileSeries.values()];
  let series=allSeries.filter(item=>window.isMapTraceVisible(item.input.id));
  if(!series.some(item=>item.input.id===selectedProfile))selectedProfile=series[0]?.input.id||null;
  const selected=profileSeries.get(selectedProfile);
  const solar=profileSolar.sync(selected);
  if(solar)series=[selected];
  profilePanel.classList.toggle('profile-solar-active',Boolean(solar));
  profileGraph.setAttribute('aria-label',solar?'Profil d’altitude selon l’heure de passage':'Profil d’altitude');
  $('profile-title').textContent=allSeries.length===1?allSeries[0].input.title:'Profils d’altitude';
  $('profile-gain').hidden=true;
  $('profile-loading').hidden=!series.some(item=>item.state==='loading');
  $('profile-retry').hidden=!series.some(item=>item.state==='error');
  $('profile-reset-zoom').hidden=!profileZoom;
  $('profile-reset-zoom').disabled=!profileZoom;
  const showSlopes=$('profile-slopes').checked;
  $('profile-slope-legend').hidden=!showSlopes;
  const showAthm=$('profile-athm').checked;
  $('profile-athm-legend').hidden=!showAthm;
  $('profile-athm-summary').textContent=showAthm?athmSummary(selected):'';
  const focusedRow=document.activeElement?.closest('.profile-entry');
  const focusedIndex=focusedRow?[...focusedRow.querySelectorAll('button')].indexOf(document.activeElement):-1;
  $('profile-legend').replaceChildren();
  for(const item of allSeries) {
    const hidden=!window.isMapTraceVisible(item.input.id);
    const row=document.createElement('div');row.className='profile-entry';row.dataset.hidden=String(hidden);row.dataset.id=item.input.id;
    row.style.setProperty('--trace-color',item.input.color);
    const button=document.createElement('button');button.type='button';button.className='profile-select';
    button.setAttribute('aria-pressed',String(item.input.id===selectedProfile));
    const title=document.createElement('span');title.textContent=item.input.title;
    const detail=document.createElement('small');detail.className='profile-metrics';
    const distance=document.createElement('span');distance.className='profile-distance';distance.textContent=formatProfileDistance(item.input.total);
    detail.append(distance);
    const gain=item.state==='ready'?profileGain(item.points):null;
    const gainText=item.state==='loading'?'chargement…':item.state==='error'?'altitude indisponible':gain?`Δ +${gain.ascent}/−${gain.descent} m${gain.partial?'*':''}`:'Δ —';
    const duration=profileEstimatedDuration(item.input.total,gain);
    if(gain) {
      for(const [className,value] of [['profile-delta','Δ '],['profile-ascent',`+${gain.ascent}`],['profile-slash','/'],['profile-descent',`−${gain.descent} m${gain.partial?'*':''}`]]) {
        const part=document.createElement('span');part.className=className;part.textContent=value;detail.append(part);
      }
      const estimate=document.createElement('span');estimate.className='profile-duration';estimate.textContent=duration;
      estimate.title=`Distance / 4 km/h + D+ / 350 m/h + D− / 1 400 m/h${gain.partial?' · dénivelé partiel':''}`;
      detail.append(estimate);
    } else {
      const status=document.createElement('span');status.className='profile-metric-status';status.textContent=gainText;detail.append(status);
    }
    button.title=`${item.input.title} · ${distance.textContent} · ${gainText}${duration?` · ${duration} hors pauses`:''}${gain?.partial?' · dénivelé partiel':''}`;
    button.append(title,detail);
    button.onclick=()=>{if(hidden||selectedProfile!==item.input.id)selectProfileCurve(item.input.id);};
    const actions=document.createElement('div');actions.className='profile-actions';
    if(item.input.save&&!(item.input.imported&&item.input.cloud?.id))actions.append(profileAction(item.input.cloud?.id?`Enregistrer les modifications de ${item.input.title}`:`Enregistrer ${item.input.title} sur le serveur`,
      'M5 3h12l4 4v14H3V3h2 M7 3v6h10V3 M7 21v-8h10v8',async event=>{
        const button=event.currentTarget;button.disabled=true;
        try{await item.input.save();notice(item.input.imported?'GPX enregistré dans Traces enregistrées.':'Trace enregistrée. Le QR pointera vers sa dernière version.');}
        catch(error){notice(error.message);}
        finally{button.disabled=false;}
      }));
    if(item.input.save||item.input.cloud?.id)actions.append(profileAction(`Annoter ${item.input.title}`,'M3 21c4 0 6-2 6-6l-3-3c-4 0-4 5-3 9 M8 12l9-9a2 2 0 0 1 4 4l-9 9z',()=>window.openTraceAnnotations(item.input)));
    if(item.input.rename)actions.append(profileAction(`Renommer ${item.input.title}`,'M4 20h4l11-11-4-4L4 16v4 M13 7l4 4',()=>{
      const name=prompt('Renommer la trace',item.input.title)?.trim().slice(0,100);
      if(name&&name!==item.input.title)item.input.rename(name);
    }));
    actions.append(profileAction(`${hidden?'Afficher':'Masquer'} ${item.input.title}`,
      `M2 12s3-7 10-7 10 7 10 7-3 7-10 7S2 12 2 12 M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0${hidden?' M3 3l18 18':''}`,
      ()=>{if(hidden)selectedProfile=item.input.id;window.setMapTraceVisible(item.input.id,hidden);}));
    if(item.input.share)actions.append(profileAction(`Copier le lien de ${item.input.title}`,
      'M10 13a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-2 2 M14 11a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l2-2',item.input.share));
    if(item.input.originalUrl)actions.append(profileAction(
      `${item.input.originalGpx?'GPX d’origine':'Page d’origine'} · ${item.input.title}`,
      'M13 5h6v6 m0-6-9 9 M17 13v6H5V7h6',
      ()=>window.open(item.input.originalUrl,'_blank','noopener,noreferrer')));
    if(!item.input.external)actions.append(profileAction(`Exporter ${item.input.title} en GPX`,'M12 3v12 m-5-5 5 5 5-5 M4 16v5h16v-5',()=>exportGpx(item.input.title,item.input.points,item.input.pointXml)));
    if((item.input.save||item.input.pointXml)&&item.state==='ready'&&item.points.length>=2)actions.append(profileAction(`Préparer un PDF pour ${item.input.title}`,'M6 2h9l5 5v15H6z M14 2v6h6 M9 14h8 M9 18h8',()=>window.printCourse(item.input.id)));
    if(item.input.remove)actions.append(profileAction(`Supprimer ${item.input.title}`,'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',()=>{window.setMapTraceVisible(item.input.id,true);item.input.remove();}));
    row.append(button,actions);$('profile-legend').append(row);
    if(focusedRow?.dataset.id===item.input.id)row.querySelectorAll('button')[focusedIndex]?.focus();
  }
  profileGraph.style.display=series.length?'':'none';
  if(!series.length){$('profile-hover').textContent='Toutes les traces sont masquées.';return;}
  const allElevations=series.flatMap(item=>item.points.map(point=>point.elevation_m)).filter(Number.isFinite);
  profileTotal=Math.max(1,...series.map(item=>item.input.total));
  const [rangeStart,rangeEnd]=profileRange();
  const valid=profileZoom?profileElevationsInRange(series,rangeStart,rangeEnd):allElevations;
  $('profile-hover').textContent=selected?`${selected.input.title} · survol · depuis le début`:'';
  if(!valid.length){if(series.every(item=>item.state==='ready'))$('profile-hover').textContent='Altitude hors couverture';return;}
  const low=Math.floor((Math.min(...valid)-20)/50)*50,high=Math.ceil((Math.max(...valid)+20)/50)*50;
  const {left,right,top,bottom}=profilePlot,plotWidth=right-left;
  const clip=svgNode('clipPath',{id:'profile-plot-clip'});
  clip.append(svgNode('rect',{x:left,y:top-5,width:plotWidth,height:bottom-top+5}));profileGraph.append(clip);
  profileGraph.append(svgNode('rect',{x:left,y:top,width:plotWidth,height:bottom-top,fill:'transparent','pointer-events':'all'}));
  if(showAthm&&selected?.athmState==='ready') {
    for(const run of athmMarkedRuns(selected.athm,selected.input.total)) {
      const x1=Math.max(left,profileX(run.start)),x2=Math.min(right,profileX(run.end));
      if(x2<=x1)continue;
      const color=run.category==='red'?'#e31a1c':'#287fba';
      const band=svgNode('rect',{class:`profile-athm-band profile-athm-${run.category}`,x:x1,y:top,width:x2-x1,height:bottom-top,fill:color,'fill-opacity':run.category==='red'?.2:.15,stroke:color,'stroke-opacity':.7,'stroke-width':.7,'clip-path':'url(#profile-plot-clip)','pointer-events':'none'});
      const title=svgNode('title',{});title.textContent=`ATHM ${run.category==='red'?'très typique':'typique'} · ${formatProfileDistance(run.start)}–${formatProfileDistance(run.end)}`;band.append(title);profileGraph.append(band);
    }
  }
  for(const altitude of [low,high]) {
    const y=bottom-(altitude-low)/(high-low)*(bottom-top);
    profileGraph.append(svgNode('line',{x1:left,y1:y,x2:right,y2:y,stroke:'#ffffff35','stroke-width':1}));
    const label=svgNode('text',{x:left-5,y:y+4,fill:'#eaf0e9','font-size':11,'text-anchor':'end'});label.textContent=`${altitude} m`;profileGraph.append(label);
  }
  if(solar)profileSolar.drawBands(profilePlot);
  for(let tick=0;tick<=4;tick++) {
    const x=left+plotWidth*tick/4;
    profileGraph.append(svgNode('line',{x1:x,y1:bottom,x2:x,y2:bottom+4,stroke:'#ffffff70','stroke-width':1}));
    const label=svgNode('text',{x,y:bottom+20,fill:'#eaf0e9','font-size':11,'text-anchor':tick===0?'start':tick===4?'end':'middle'});label.textContent=solar?profileSolar.label(profileSolar.timeAt(profileDistanceAtX(x))):formatProfileDistance(profileDistanceAtX(x));profileGraph.append(label);
  }
  if(showSlopes&&selected) {
    for(let index=1;index<selected.points.length;index++) {
      const a=selected.points[index-1],b=selected.points[index],degrees=profileSlope(a,b);
      const color=degrees===null?null:profileSlopeColor(degrees);
      if(!color)continue;
      const x1=profileX(selected.input.total*(index-1)/(selected.points.length-1));
      const x2=profileX(selected.input.total*index/(selected.points.length-1));
      const y1=bottom-(a.elevation_m-low)/(high-low)*(bottom-top);
      const y2=bottom-(b.elevation_m-low)/(high-low)*(bottom-top);
      profileGraph.append(svgNode('polygon',{class:'profile-slope-band',points:`${x1},${bottom} ${x1},${y1} ${x2},${y2} ${x2},${bottom}`,fill:color,'fill-opacity':.55,'pointer-events':'none','clip-path':'url(#profile-plot-clip)'}));
    }
  }
  const visibleVertices=[];
  for(const vertex of selected?.input.vertices||[]) {
    if(vertex.distance<rangeStart||vertex.distance>rangeEnd)continue;
    const x=profileX(vertex.distance);
    if(x-(visibleVertices.at(-1)?.x??-Infinity)<48)continue;
    visibleVertices.push({vertex,x});
  }
  visibleVertices.forEach(({vertex,x},position)=>{
    const line=svgNode('line',{x1:x,y1:top-5,x2:x,y2:bottom,stroke:selected.input.color,'stroke-opacity':.5,'stroke-width':1,'stroke-dasharray':'3 4'});
    const fullName=vertex.name||vertex.label;
    const title=svgNode('title',{});title.textContent=`${fullName} · ${formatProfileDistance(vertex.distance)}`;line.append(title);profileGraph.append(line);
    const previous=visibleVertices[position-1]?.x,next=visibleVertices[position+1]?.x;
    const first=position===0,last=position===visibleVertices.length-1;
    const anchor=last&&(position>0||x>right-120)?'end':first?'start':'middle';
    const available=anchor==='end'?(x-(previous??left))/2-6:first?Math.min(120,((next??right)-x)/2-6):Math.min(120,Math.min(x-previous,next-x)-12);
    const label=svgNode('text',{x,y:14,fill:selected.input.color,'font-size':11,'text-anchor':anchor});
    label.textContent=fullName;label.append(svgNode('title',{}));label.lastChild.textContent=fullName;
    profileGraph.append(label);
    if(label.getComputedTextLength()>available&&vertex.name) {
      let name=vertex.name;
      do {name=name.slice(0,-1);label.firstChild.textContent=`${name}…`;} while(name&&label.getComputedTextLength()>available);
    }
  });
  // Draw the selected curve last so its vertex guides and hover remain readable.
  for(const item of [...series.filter(item=>item!==selected),...(selected?[selected]:[])]) {
    let path='';
    item.points.forEach((point,index)=>{
      if(!Number.isFinite(point.elevation_m))return;
      const x=profileX(item.input.total*index/(item.points.length-1));
      const y=bottom-(point.elevation_m-low)/(high-low)*(bottom-top);
      path+=`${index===0||!Number.isFinite(item.points[index-1].elevation_m)?'M':'L'}${x.toFixed(1)},${y.toFixed(1)} `;
    });
    if(path) {
      const curve=svgNode('path',{d:path,fill:'none',stroke:item.input.color,'stroke-width':item===selected?3:2,'vector-effect':'non-scaling-stroke','clip-path':'url(#profile-plot-clip)'});
      const title=svgNode('title',{});title.textContent=item.input.title;curve.append(title);profileGraph.append(curve);
    }
  }
  profileGraph.append(svgNode('line',{id:'profile-cursor-line',x1:left,y1:top,x2:left,y2:bottom,stroke:'#fff','stroke-width':1,visibility:'hidden'}));
  profileGraph.append(svgNode('rect',{id:'profile-selection',x:left,y:top,width:0,height:bottom-top,fill:'#c9a3ff','fill-opacity':.25,stroke:'#c9a3ff','stroke-width':1,visibility:'hidden','pointer-events':'none'}));
}
function inspectProfile(event) {
  const item=profileSeries.get(selectedProfile);
  if(!item?.points.length)return;
  const distance=profileDistanceAtX(profilePointerX(event));
  if(distance>item.input.total){clearProfileCursor();$('profile-hover').textContent=`${item.input.title} · fin à ${formatProfileDistance(item.input.total)}`;return;}
  const last=item.points.length-1, position=distance/item.input.total*last;
  const index=Math.round(position), point=item.points[index];
  if(!point)return;
  const solar=profileSolar.detail(distance);
  profileSolar.followShadows(distance);
  const a=item.points[Math.floor(position)], b=item.points[Math.ceil(position)];
  const fraction=position-Math.floor(position);
  const cursorDistance=solar?distance:item.input.total*index/last;
  const elevation=solar&&a&&b&&Number.isFinite(a.elevation_m)&&Number.isFinite(b.elevation_m)?
    a.elevation_m+(b.elevation_m-a.elevation_m)*fraction:point.elevation_m;
  const location=solar&&a&&b?[
    a.lat+(b.lat-a.lat)*fraction,
    a.lon+((b.lon-a.lon+540)%360-180)*fraction,
  ]:[point.lat,point.lon];
  profileCursor.setStyle({fillColor:item.input.color});profileCursor.setLatLng(location);
  if(!map.hasLayer(profileCursor))profileCursor.addTo(map);
  const x=profileX(cursorDistance),cursor=$('profile-cursor-line');
  if(cursor){cursor.setAttribute('x1',x);cursor.setAttribute('x2',x);cursor.setAttribute('visibility','visible');}
  const degrees=$('profile-slopes').checked?profileSlope(item.points[Math.max(0,index-1)],item.points[Math.min(item.points.length-1,index||1)]):null;
  const athmIndex=item.athm?.length?Math.round(index/(item.points.length-1)*(item.athm.length-1)):0;
  const athmClass=$('profile-athm').checked&&item.athmState==='ready'?item.athm?.[athmIndex]:null;
  const athmLabel={blue:'ATHM typique',red:'ATHM très typique',green:'ATHM atypique'}[athmClass]||'';
  $('profile-hover').textContent=`${item.input.title} · ${formatProfileDistance(cursorDistance)} · ${Number.isFinite(elevation)?`${Math.round(elevation)} m`:'hors couverture'}${degrees===null?'':` · pente ${degrees>=0?'+':''}${Math.round(degrees)}°`}${athmLabel?` · ${athmLabel}`:''}${solar}`;
}
profileGraph.addEventListener('pointermove',event=>{
  if(!profileDrag){inspectProfile(event);return;}
  const x=profilePointerX(event),selection=$('profile-selection');
  if(selection){selection.setAttribute('x',Math.min(profileDrag.x,x));selection.setAttribute('width',Math.abs(x-profileDrag.x));selection.setAttribute('visibility','visible');}
});
profileGraph.addEventListener('pointerdown',event=>{
  if(event.button!==0||!profileSeries.get(selectedProfile)?.points.length)return;
  profileDrag={x:profilePointerX(event),range:profileRange()};
  profileGraph.setPointerCapture(event.pointerId);
  inspectProfile(event);
});
profileGraph.addEventListener('pointerup',event=>{
  if(!profileDrag)return;
  const start=profileDrag.x,end=profilePointerX(event),[rangeStart,rangeEnd]=profileDrag.range;
  profileDrag=null;
  if(Math.abs(end-start)<12){$('profile-selection')?.setAttribute('visibility','hidden');return;}
  const toDistance=x=>profileDistanceAtX(x,[rangeStart,rangeEnd]);
  profileZoom=[toDistance(Math.min(start,end)),toDistance(Math.max(start,end))];
  renderProfileGraph();
});
profileGraph.addEventListener('pointercancel',()=>{profileDrag=null;$('profile-selection')?.setAttribute('visibility','hidden');});
profileGraph.addEventListener('pointerleave',()=>{clearProfileCursor();const item=profileSeries.get(selectedProfile);if(item)$('profile-hover').textContent=`${item.input.title} · depuis le début · ${formatProfileDistance(item.input.total)}`;});
$('profile-close').onclick=()=>{profilePanel.hidden=true;clearProfileCursor();};
$('profile-reset-zoom').onclick=()=>{profileZoom=null;renderProfileGraph();};
$('profile-expand').onclick=()=>{
  profileDock=profilePanel.parentElement;
  profileDialogContent.append(profilePanel);
  profileDialog.showModal();
  renderProfileGraph();
};
$('profile-dialog-close').onclick=()=>profileDialog.close();
profileDialog.onclose=()=>{
  profileDock.append(profilePanel);
  if(!profilePanel.hidden){
    renderProfileGraph();
    $('profile-expand').focus();
  }
};
$('profile-mode').onclick=()=>{sectionProfile=!sectionProfile;updateProfile();};
$('profile-slopes').onchange=renderProfileGraph;
$('profile-athm').onchange=()=>{const item=profileSeries.get(selectedProfile);if($('profile-athm').checked){if(item?.athmState==='error')delete item.athmState;ensureAthmProfile(item);}renderProfileGraph();};
$('profile-retry').onclick=()=>{for(const item of profileSeries.values())if(item.state==='error')loadProfile(item);};
function disposeProfile(item) {clearTimeout(item.timer);item.request?.abort();}
function loadProfile(item) {
  item.state='loading';item.points=[];renderProfileGraph();
  item.timer=setTimeout(async()=>{
    item.request=new AbortController();
    try {
      const response=await fetch('/elevation-path-profile',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({points:item.input.path,samples:201}),signal:item.request.signal});
      if(!response.ok)throw Error('Profil indisponible');
      const data=await response.json();
      if(!Array.isArray(data.points)||data.points.length<2||!data.points.every(point=>point&&Number.isFinite(point.lat)&&Number.isFinite(point.lon)))throw Error('Profil invalide');
      item.points=data.points;item.source=data.source;item.state='ready';
    } catch(error) {if(error.name==='AbortError')return;item.state='error';}
    if(profileSeries.get(item.input.id)===item){renderProfileGraph();ensureAthmProfile(item);}
  },350);
}
function updateProfile() {
  const inputs=profileInputs(),ids=new Set(inputs.map(input=>input.id));
  for(const [id,item] of profileSeries)if(!ids.has(id)){disposeProfile(item);profileSeries.delete(id);}
  if(!ids.has(selectedProfile))selectedProfile=inputs[0]?.id||null;
  for(const input of inputs) {
    const key=JSON.stringify([input.path,input.total]);
    const old=profileSeries.get(input.id);
    if(old?.key===key){old.input=input;continue;}
    if(old)disposeProfile(old);
    const item={input,key,points:input.embeddedProfile||[],state:input.embeddedProfile?'ready':'loading'};
    profileSeries.set(input.id,item);
    if(!input.embeddedProfile)loadProfile(item);
  }
  if(!inputs.length)profileZoom=null;
  profilePanel.hidden=!inputs.length;
  if(profilePanel.hidden&&profileDialog.open)profileDialog.close();
  if(inputs.length)renderProfileGraph();else{profileSolar.sync(null);clearProfileCursor();}
  window.dispatchEvent(new Event('profileselectionchange'));
}
window.setSkiOutingProfile=outing=>{
  if(!outing&&!skiOutingProfiles.length)return;
  const wasHidden=profilePanel.hidden;
  for(const input of skiOutingProfiles)window.setMapTraceVisible(input.id,true);
  skiOutingProfiles=outing?outing.segments.map((points,index)=>({
    id:`ski-outing-${outing.id}-${index}`,
    title:outing.segments.length===1?outing.title:`${outing.title} · segment ${index+1}`,
    color:outing.color,date:outing.date,points,external:true,
    share:outing.share,originalUrl:outing.originalUrl,originalGpx:outing.originalGpx,
  })):[];
  profileZoom=null;
  if(outing)sectionProfile=false;
  updateProfile();
  if(outing) {
    const first=skiOutingProfiles.find(input=>profileSeries.has(input.id));
    if(first)selectProfileCurve(first.id);
  } else if(wasHidden) {
    profilePanel.hidden=true;
  }
};
window.getSelectedBraProfile=()=>profileSeries.get(selectedProfile)?.input;
window.getPrintableProfile=async id=>{
  const item=profileSeries.get(id);
  if(!item||item.state!=='ready'||item.points.length<2)throw Error('Profil d’altitude indisponible.');
  let athmResult=null;
  if(item.athmState==='ready')athmResult={classes:item.athm,covered:item.athmCovered,tileCoverage:item.athmTileCoverage};
  else {
    if(item.athmPromise)await item.athmPromise;
    if(item.athmState==='ready')athmResult={classes:item.athm,covered:item.athmCovered,tileCoverage:item.athmTileCoverage};
    else try{athmResult=await sampleAthm(profileAthmSamples(item));}catch{}
  }
  const slopes=item.points.slice(1).map((point,index)=>{
    const degrees=profileSlope(item.points[index],point);
    return {degrees,color:degrees===null?null:profileSlopeColor(degrees)};
  });
  return {
    id:item.input.id,
    title:item.input.title,
    color:item.input.color,
    points:item.input.points,
    vertices:item.input.vertices,
    waypoints:(item.input.anchors||[]).map((point,index)=>({lat:point[0],lng:point[1],name:item.input.names?.[index]?.trim()||`P${index+1}`})),
    path:item.input.path,
    elevations:item.points.map(point=>({lat:point.lat,lon:point.lon,elevation_m:point.elevation_m})),
    slopes,
    athm:athmResult?.classes||null,
    athmTileCoverage:athmResult?.tileCoverage||0,
    distance:item.input.total,
    gain:profileGain(item.points),
    duration:profileEstimatedDuration(item.input.total,profileGain(item.points)),
    date:item.input.date||null,
  };
};
window.addEventListener('tracevisibilitychange',()=>{
  renderProfileGraph();ensureAthmProfile(profileSeries.get(selectedProfile));
  window.dispatchEvent(new Event('profileselectionchange'));
});
window.addEventListener('waypointschange',updateProfile);
window.addEventListener('tracechange',updateProfile);
window.addEventListener('importedprofileschange',updateProfile);
updateProfile();
