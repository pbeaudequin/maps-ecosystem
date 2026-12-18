'use strict';

const data=JSON.parse(document.querySelector('#course-data').textContent);
const {profile,bra,shareUrl,annotations}=data;
const byId=id=>document.getElementById(id);
const text=(parent,tag,className,value)=>{const node=document.createElement(tag);if(className)node.className=className;node.textContent=value;parent.append(node);return node;};
const formatDistance=metres=>metres<1000?`${Math.round(metres)} m`:`${(metres/1000).toFixed(1).replace('.',',')} km`;
const formatNumber=value=>Number.isFinite(value)?Math.round(value).toLocaleString('fr-FR'):'—';

function addMetric(container,label,value){const item=document.createElement('div');item.className='metric';text(item,'strong','',value);text(item,'small','',label);container.append(item);}
byId('course-title').textContent=profile.title;
document.title=`${profile.title} - préparation de course`;
byId('edit-title').value=profile.title;
byId('edit-title').addEventListener('input',event=>{
  const title=event.target.value.trim()||profile.title;
  byId('course-title').textContent=title;
  document.title=`${title} - préparation de course`;
});
byId('edit-notes').addEventListener('input',event=>{
  const notes=event.target.value.trim();
  byId('course-notes-text').textContent=notes;
  byId('course-notes').hidden=!notes;
});
addMetric(byId('metrics'),'DISTANCE',formatDistance(profile.distance));
addMetric(byId('metrics'),'D+',profile.gain?`+${formatNumber(profile.gain.ascent)} m${profile.gain.partial?'*':''}`:'—');
addMetric(byId('metrics'),'D−',profile.gain?`−${formatNumber(profile.gain.descent)} m${profile.gain.partial?'*':''}`:'—');
addMetric(byId('metrics'),'DURÉE',profile.duration||'—');
addMetric(byId('profile-metrics'),'ALTITUDE',profile.elevations.some(point=>Number.isFinite(point.elevation_m))?`${formatNumber(Math.min(...profile.elevations.map(point=>point.elevation_m).filter(Number.isFinite)))} – ${formatNumber(Math.max(...profile.elevations.map(point=>point.elevation_m).filter(Number.isFinite)))} m`:'Profil indisponible');
if(profile.gain?.partial)text(byId('profile-metrics'),'small','partial-note','* Dénivelé partiel');

function renderProfile(){
  const valid=profile.elevations.filter(point=>Number.isFinite(point.elevation_m));
  const svg=byId('profile-chart'),ns='http://www.w3.org/2000/svg';
  if(valid.length<2){svg.hidden=true;text(byId('profile-chart').parentElement,'p','empty-profile','Le profil altimétrique est indisponible pour cette trace.');return;}
  const low=Math.min(...valid.map(point=>point.elevation_m)),high=Math.max(...valid.map(point=>point.elevation_m)),range=Math.max(1,high-low);
  const path=profile.elevations.map((point,index)=>{
    if(!Number.isFinite(point.elevation_m))return '';
    const x=32+836*index/(profile.elevations.length-1),y=198-156*(point.elevation_m-low)/range;
    return `${index===0||!Number.isFinite(profile.elevations[index-1]?.elevation_m)?'M':'L'}${x.toFixed(1)},${y.toFixed(1)}`;
  }).filter(Boolean).join(' ');
  for(const [y,value] of [[42,high],[120,(high+low)/2],[198,low]]){
    const line=document.createElementNS(ns,'line');line.setAttribute('x1','32');line.setAttribute('x2','868');line.setAttribute('y1',String(y));line.setAttribute('y2',String(y));line.setAttribute('class','gridline');svg.append(line);
    const label=document.createElementNS(ns,'text');label.setAttribute('x','25');label.setAttribute('y',String(y+4));label.setAttribute('text-anchor','end');label.textContent=`${formatNumber(value)} m`;svg.append(label);
  }
  if(Array.isArray(profile.athm)){
    let category=null,start=0;
    const drawRun=(end)=>{
      if(!['blue','red'].includes(category))return;
      const rect=document.createElementNS(ns,'rect');
      rect.setAttribute('x',String(32+836*start/(profile.athm.length-1)));
      rect.setAttribute('y','42');rect.setAttribute('width',String(Math.max(.8,836*(end-start)/(profile.athm.length-1))));rect.setAttribute('height','156');
      rect.setAttribute('fill',category==='red'?'#e31a1c':'#287fba');rect.setAttribute('fill-opacity',category==='red'?'.16':'.13');rect.setAttribute('class',`athm-band athm-${category}`);svg.append(rect);
    };
    for(let index=0;index<=profile.athm.length;index++){
      const next=index<profile.athm.length?profile.athm[index]:null;
      if(next===category)continue;
      drawRun(index);category=next;start=index;
    }
  }
  (profile.slopes||[]).forEach((slope,index)=>{
    if(!slope?.color)return;
    const a=profile.elevations[index],b=profile.elevations[index+1];
    if(!Number.isFinite(a?.elevation_m)||!Number.isFinite(b?.elevation_m))return;
    const x1=32+836*index/(profile.elevations.length-1),x2=32+836*(index+1)/(profile.elevations.length-1);
    const y1=198-156*(a.elevation_m-low)/range,y2=198-156*(b.elevation_m-low)/range;
    const band=document.createElementNS(ns,'polygon');band.setAttribute('points',`${x1},198 ${x1},${y1} ${x2},${y2} ${x2},198`);
    band.setAttribute('fill',slope.color);band.setAttribute('fill-opacity','.48');band.setAttribute('class','slope-band');svg.append(band);
  });
  const vertices=[];
  for(const vertex of profile.vertices||[]){
    if(!Number.isFinite(vertex.distance)||vertex.distance<0||vertex.distance>profile.distance+1)continue;
    const x=Math.min(868,32+836*vertex.distance/profile.distance);
    if(x-(vertices.at(-1)?.x??-Infinity)<40)continue;
    vertices.push({vertex,x});
  }
  vertices.forEach(({vertex,x},index)=>{
    const guide=document.createElementNS(ns,'line');guide.setAttribute('x1',x);guide.setAttribute('x2',x);
    guide.setAttribute('y1','34');guide.setAttribute('y2','198');guide.setAttribute('class','waypoint-guide');
    guide.style.setProperty('--trace-color',profile.color||'#d97856');svg.append(guide);
    const previous=vertices[index-1]?.x??32,next=vertices[index+1]?.x??868;
    const anchor=index===0?'start':index===vertices.length-1?'end':'middle';
    const available=anchor==='start'?next-x-8:anchor==='end'?x-previous-8:2*Math.min(x-previous,next-x)-12;
    const label=document.createElementNS(ns,'text');label.setAttribute('x',x);label.setAttribute('y','27');
    label.setAttribute('text-anchor',anchor);label.setAttribute('class','waypoint-label');
    label.style.setProperty('--trace-color',profile.color||'#d97856');
    const name=vertex.name||vertex.label;
    label.textContent=name;const title=document.createElementNS(ns,'title');title.textContent=name;label.append(title);svg.append(label);
    if(vertex.name&&label.getComputedTextLength()>available){
      let shortName=vertex.name;
      do{shortName=shortName.slice(0,-1);label.firstChild.textContent=`${shortName}…`;}while(shortName&&label.getComputedTextLength()>available);
    }
  });
  const curve=document.createElementNS(ns,'path');curve.setAttribute('d',path);curve.setAttribute('class','profile-line');curve.style.setProperty('--trace-color',profile.color||'#d97856');svg.append(curve);
  const end=document.createElementNS(ns,'text');end.setAttribute('x','868');end.setAttribute('y','225');end.setAttribute('text-anchor','end');end.textContent=formatDistance(profile.distance);svg.append(end);
  const legend=byId('profile-chart-legend');
  for(const [color,label] of [['#f1e70b','30–35°'],['#f86f21','35–40°'],['#e3035b','40–45°'],['#cb87ba','45°+'],['#287fba','ATHM typique'],['#e31a1c','ATHM très typique']]){
    const item=text(legend,'span','chart-legend-item',label),swatch=document.createElement('i');swatch.style.backgroundColor=color;item.prepend(swatch);
  }
  if(!profile.athmTileCoverage)text(legend,'small','chart-legend-note','ATHM non couverte sur cette trace.');
}

function renderBra(){
  const container=byId('bra-copy');
  const bulletins=bra?.bulletins||[];
  if(!bulletins.length){byId('bra-card').hidden=true;return;}
  for(const item of bulletins){
    const section=document.createElement('article');section.className='bra-bulletin';
    const title=document.createElement('h3');title.textContent=item.massif;section.append(title);
    if(item.history&&!container.querySelector('.history-card'))renderHistory(item.history,container);
    text(section,'p','bra-validity',`Risque maximal ${item.risk_max}/5 · émis le ${item.issued_at?new Date(item.issued_at).toLocaleString('fr-FR'): 'date inconnue'} · valable jusqu’au ${item.valid_until?new Date(item.valid_until).toLocaleString('fr-FR'):'date inconnue'}`);
    if(item.risk_low!=null&&item.risk_high!=null&&item.altitude_m)text(section,'p','bra-levels',`Sous ${formatNumber(item.altitude_m)} m : ${item.risk_low}/5 · Au-dessus : ${item.risk_high}/5`);
    if(item.risk_comment)text(section,'p','bra-summary',item.risk_comment);
    if(item.triggered)text(section,'p','bra-text',item.triggered);
    if(item.natural)text(section,'p','bra-text',item.natural);
    if(!item.triggered&&!item.natural&&item.summary)text(section,'p','bra-text',item.summary);
    if(item.pdf_url){const link=text(section,'a','bra-link','Lire le bulletin complet · PDF');link.href=item.pdf_url;link.target='_blank';link.rel='noopener';}
    container.append(section);
  }
}

function renderHistory(history,container){
  const days=[...(history.days||[]),...(history.forecast||[])];
  if(!days.length)return;
  const card=document.createElement('section');card.className='history-card';
  text(card,'h3','','Historique du BRA et prévisions');
  text(card,'small','history-note','Données du bulletin archivé · les jours prévus sont signalés en pointillés.');
  const grid=document.createElement('div');grid.className='history-grid';grid.style.setProperty('--days',days.length);
  const addRow=(label,values)=>{
    const labelNode=text(grid,'strong','history-label',label);labelNode.style.gridColumn='1';
    days.forEach((day,index)=>{
      const cell=text(grid,'span',`history-value${day.period==='forecast'?' forecast':''}`,values(day));
      cell.style.gridColumn=String(index+2);
      if(day.period==='forecast')cell.dataset.period='forecast';
      if(label==='Risque'&&day.risk_max)cell.dataset.risk=String(day.risk_max);
    });
  };
  addRow('Jour',day=>new Date(`${day.date}T12:00:00`).toLocaleDateString('fr-FR',{day:'numeric',month:'short'}));
  addRow('Risque',day=>day.risk_max==null?'—':`${day.risk_max}/5`);
  const altitudes=history.wind_altitudes_m||[2000,3000];
  addRow(`Vent ${formatNumber(altitudes[0])}/${formatNumber(altitudes[1])} m`,day=>{
    const low=day.wind_low_max_kmh,high=day.wind_high_max_kmh;
    const direction={N:'↑',NE:'↗',E:'→',SE:'↘',S:'↓',SW:'↙',W:'←',NW:'↖'}[day.wind_high_direction]||'';
    return low==null&&high==null?'—':`${low??'—'}/${high??'—'} ${direction}`;
  });
  addRow('Neige / 24 h',day=>day.snow_max_cm==null?'—':`${day.snow_min_cm}–${day.snow_max_cm} cm`);
  addRow('Pluie-neige',day=>day.rain_snow_max_m==null?'—':`${day.rain_snow_min_m}–${day.rain_snow_max_m} m`);
  card.append(grid);container.append(card);
}

function printablePath(points,projectionMap,maxPoints=1200){
  const clean=points.filter(point=>Array.isArray(point)&&point.length===2&&point.every(Number.isFinite));
  if(clean.length<=maxPoints)return clean;
  const projected=clean.map(point=>projectionMap.project(point,15));let tolerance=.5,result;
  do{result=L.LineUtil.simplify(projected,tolerance);tolerance*=2;}while(result.length>maxPoints);
  return result.map(point=>{const ll=projectionMap.unproject(point,15);return [ll.lat,ll.lng];});
}

function loadMapTile(url){
  return new Promise(resolve=>{
    const image=new Image();let finished=false;
    const done=ok=>{if(finished)return;finished=true;resolve(ok?image:null);};
    image.onload=()=>done(true);image.onerror=()=>done(false);
    image.src=url;setTimeout(()=>done(false),10000);
  });
}

async function renderMap(shareReady){
  byId('document').hidden=false;
  const target=byId('print-map');
  const printMap=L.map(target,{zoomControl:false,attributionControl:false,scrollWheelZoom:false,dragging:false,doubleClickZoom:false,boxZoom:false,keyboard:false});
  const points=printablePath(profile.points,printMap);
  if(points.length)printMap.fitBounds(L.latLngBounds(points),{padding:[42,42],maxZoom:14});
  printMap.invalidateSize();
  const size=printMap.getSize(),bounds=printMap.getPixelBounds(),zoom=printMap.getZoom();
  const canvas=document.createElement('canvas');canvas.width=Math.round(size.x*2);canvas.height=Math.round(size.y*2);
  const ctx=canvas.getContext('2d');ctx.scale(2,2);ctx.fillStyle='#e6e9e5';ctx.fillRect(0,0,size.x,size.y);
  const tiles=[];
  for(let y=Math.floor(bounds.min.y/256);y<=Math.floor((bounds.max.y-1)/256);y++)
    for(let x=Math.floor(bounds.min.x/256);x<=Math.floor((bounds.max.x-1)/256);x++)
      tiles.push({x:x*256-bounds.min.x,y:y*256-bounds.min.y,z:zoom,tileX:x,tileY:y});
  let failures=0;
  for(const [layer,opacity] of [['topo',1],['topo-slopes-full',.72]]){
    const images=await Promise.all(tiles.map(tile=>loadMapTile(`/tiles/${layer}/${tile.z}/${tile.tileX}/${tile.tileY}.png`)));
    ctx.globalAlpha=opacity;
    images.forEach((image,index)=>{
      if(image)ctx.drawImage(image,tiles[index].x,tiles[index].y,256,256);
      else failures++;
    });
  }
  ctx.globalAlpha=1;
  const route=points.map(point=>printMap.latLngToContainerPoint(point));
  if(route.length){
    for(const [color,width] of [['#fff',9],[profile.color||'#d97856',5]]){
      ctx.beginPath();ctx.moveTo(route[0].x,route[0].y);
      for(const point of route.slice(1))ctx.lineTo(point.x,point.y);
      ctx.strokeStyle=color;ctx.lineWidth=width;ctx.lineCap='round';ctx.lineJoin='round';ctx.stroke();
    }
  }
  const marker=(position,color,radius)=>{
    const point=printMap.latLngToContainerPoint(position);
    ctx.beginPath();ctx.arc(point.x,point.y,radius,0,2*Math.PI);
    ctx.fillStyle=color;ctx.fill();ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.stroke();
    return point;
  };
  if(points.length){marker(points[0],'#2c805c',6);marker(points.at(-1),'#d97856',6);}
  for(const waypoint of profile.waypoints||[]){
    const point=marker([waypoint.lat,waypoint.lng],profile.color||'#d97856',5);
    ctx.font='bold 12px Arial, Helvetica, sans-serif';
    let label=waypoint.name;
    while(ctx.measureText(label).width>Math.min(220,size.x-20)&&label.length>1)label=`${label.slice(0,-2)}…`;
    const width=ctx.measureText(label).width+12,left=Math.max(4,Math.min(size.x-width-4,point.x-width/2)),top=Math.max(4,point.y-34);
    ctx.fillStyle='#fff';ctx.strokeStyle='#245747';ctx.lineWidth=1;
    ctx.beginPath();ctx.roundRect(left,top,width,22,5);ctx.fill();ctx.stroke();
    ctx.fillStyle='#20352b';ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillText(label,left+width/2,top+11);
  }
  if(annotations?.elements?.length){
    const {drawAnnotationsForPrint}=await import('/assets/annotations/editor.js');
    await drawAnnotationsForPrint(ctx,printMap,annotations);
  }
  const image=document.createElement('img');image.className='print-map-image';image.alt='';image.src=canvas.toDataURL('image/png');target.append(image);
  if(failures)text(target,'span','tile-warning','Certaines tuiles n’ont pas chargé.');
  await Promise.all([shareReady,document.fonts?.ready]);
  byId('loading').hidden=true;byId('pdf-editor').hidden=false;
}

function renderShare(){
  if(!shareUrl){byId('share-card').hidden=true;return Promise.resolve();}
  byId('share-link').href=shareUrl;byId('share-link').textContent='Télécharger le GPX directement';
  const qr=byId('share-qr');
  qr.addEventListener('error',()=>{qr.hidden=true;});
  return fetch('/qr.svg',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:shareUrl})})
    .then(response=>{if(!response.ok)throw Error(`QR HTTP ${response.status}`);return response.blob();})
    .then(blob=>{qr.src=URL.createObjectURL(blob);return new Promise(resolve=>{qr.onload=resolve;qr.onerror=resolve;});})
    .catch(()=>{qr.hidden=true;});
}

async function downloadPdf(){
  const button=byId('download-pdf');button.disabled=true;button.textContent='Création du PDF…';
  document.body.classList.add('exporting');
  try{
    await html2pdf().set({margin:10,filename:`${byId('course-title').textContent.replace(/[\\/:*?"<>|]/g,'-')}.pdf`,image:{type:'jpeg',quality:.95},html2canvas:{scale:2,useCORS:true},jsPDF:{unit:'mm',format:'a4',orientation:'portrait',compressPDF:true},pagebreak:{mode:['css'],before:'.details'}}).from(byId('document')).save();
  }catch(error){byId('loading').hidden=false;byId('loading').textContent=`Création du PDF impossible : ${error.message}`;}
  finally{document.body.classList.remove('exporting');button.disabled=false;button.textContent='Télécharger le PDF';}
}
byId('download-pdf').addEventListener('click',downloadPdf);
byId('document').hidden=false;
renderProfile();renderBra();const shareReady=renderShare();renderMap(shareReady).catch(error=>{
  byId('loading').textContent=`Création du PDF impossible : ${error.message}`;
});
