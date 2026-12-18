'use strict';

const weatherBraHost=document.querySelector('#weather-bra');
const profileBraToggle=document.querySelector('#profile-athm');
let braPointer=null;
const latestBraLocation=()=>{
  if(weatherBraHost)return {lat:weatherPlace.lat,lon:weatherPlace.lon,label:weatherPlace.name};
  if(braPointer)return {...braPointer,label:'sous le pointeur'};
  const center=map.getCenter();
  return {lat:center.lat,lon:center.lng,label:'centre de la carte'};
};

// The compact result stays beside the selected profile; the full report gets its own reading space.
const braCard=document.createElement('button');
braCard.id='bra-card';braCard.type='button';braCard.setAttribute('aria-haspopup','dialog');
braCard.hidden=true;
braCard.innerHTML='<span class="bra-card-copy"><small id="bra-profile-label">Bulletin avalanche · Météo-France</small><strong id="bra-head">Recherche du BRA…</strong><span id="bra-subhead"></span></span><span id="bra-preview-risk" aria-hidden="true">—</span><span class="bra-card-arrow" aria-hidden="true">›</span>';
document.querySelector('#profile-legend')?.after(braCard);

const braDialog=document.createElement(weatherBraHost?'section':'dialog');
braDialog.id='bra-dialog';braDialog.setAttribute('aria-labelledby','bra-dialog-title');
braDialog.innerHTML='<div class="bra-dialog-header"><div><small id="bra-dialog-provider">Bulletin avalanche · Météo-France</small><h2 id="bra-dialog-title">Risque d’avalanche</h2><p id="bra-dialog-context"></p></div><button id="bra-close" type="button" aria-label="Fermer le bulletin">×</button></div><div class="bra-date"><label for="bra-date">Jour de la sortie</label><div class="bra-date-controls"><button class="bra-date-step" type="button" data-days="-4" aria-label="Reculer de 4 jours">«</button><button class="bra-date-step" type="button" data-days="-1" aria-label="Reculer de 1 jour">‹</button><input id="bra-date" type="date" min="2016-03-01"><button class="bra-date-step" type="button" data-days="1" aria-label="Avancer de 1 jour">›</button><button class="bra-date-step" type="button" data-days="4" aria-label="Avancer de 4 jours">»</button></div></div><div id="bra-content"></div><p class="bra-credit">Estimation à l’échelle du massif. Consultez le bulletin complet avant la sortie ; les conditions peuvent évoluer.</p>';
if(weatherBraHost){
  braDialog.hidden=true;
  braDialog.querySelector('#bra-close').remove();
}
(weatherBraHost||document.body).append(braDialog);

const braHead=braCard.querySelector('#bra-head');
braHead.setAttribute('aria-live','polite');
const braSubhead=braCard.querySelector('#bra-subhead');
const braPreviewRisk=braCard.querySelector('#bra-preview-risk');
const braDate=document.querySelector('#bra-date');
const braDateSteps=[...braDialog.querySelectorAll('.bra-date-step')];
const braDateLabel=braDialog.querySelector('label[for="bra-date"]');
const braContent=document.querySelector('#bra-content');
const braContext=document.querySelector('#bra-dialog-context');
const braDialogTitle=document.querySelector('#bra-dialog-title');
const braDialogProvider=document.querySelector('#bra-dialog-provider');
const braOverrides=new Map();
const braResponses=new Map();
const mapBraTeaser=document.createElement('section');
mapBraTeaser.id='map-bra-teaser';mapBraTeaser.hidden=true;mapBraTeaser.setAttribute('aria-label','Bulletin avalanche à la position consultée');mapBraTeaser.setAttribute('aria-live','polite');
if(!weatherBraHost)document.body.append(mapBraTeaser);
const latestBraResponses=new Map();
let latestBraKey=null;
let latestBraTimer=null;
let latestBraRefreshTimer=null;
let latestBraRequest=null;
let braCurrent=null;
let braDialogMode='profile';
let braRequest=null;
let braTimer=null;
let latestDialogRequest=null;
let latestDialogPoints=null;
let latestDialogLabel='';
const localDay=(offset=0)=>{
  const today=new Date();today.setDate(today.getDate()+offset);
  return `${today.getFullYear()}-${String(today.getMonth()+1).padStart(2,'0')}-${String(today.getDate()).padStart(2,'0')}`;
};
const frenchDay=value=>new Date(`${value}T12:00:00`).toLocaleDateString('fr-FR',{day:'numeric',month:'long',year:'numeric'});
const frenchTime=value=>value?`${frenchDay(value.slice(0,10))} à ${value.slice(11,16)}`:'';
const metres=value=>Number(value).toLocaleString('fr-FR');
function braElement(tag,className,content){
  const node=document.createElement(tag);node.className=className;
  if(content!=null)node.textContent=content;
  return node;
}
function braFun(item){
  const unavailable={eligible:false,emoji:'❔',label:'Données insuffisantes',score:null,parts:[]};
  if(!item||item.risk_max>3)return {...unavailable,label:'Hors indice',emoji:'⛔'};
  const text=(item.snow_quality||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
  let quality=null,qualityLabel='';
  if(/neige.*(ne permet|trop peu|insuffisante).*ski|ski.*(impossible|impraticable)/.test(text)){quality=0;qualityLabel='enneigement insuffisant';}
  else if(/neve residuel|neige residuelle/.test(text)){quality=15;qualityLabel='névé résiduel';}
  else if(/mouille|humid|regel.*(faible|absent|mediocre)|pas.*regel/.test(text)){quality=25;qualityLabel='neige humide ou peu regelée';}
  else if(/regel.*(bon|excellent)|neige de printemps.*(bonne|favorable)/.test(text)){quality=75;qualityLabel='neige de printemps regelée';}
  else if(/printemps|regel/.test(text)){quality=50;qualityLabel='neige de printemps variable';}
  else if(/fraiche|poudreuse|froide/.test(text)){quality=85;qualityLabel='neige fraîche ou froide';}
  else if(/croute|crust|dure|soufflee|ventee/.test(text)){quality=35;qualityLabel='neige dure ou travaillée par le vent';}
  else if(/heterogene|variable|inégale/.test(text)){quality=60;qualityLabel='neige hétérogène';}
  if(quality==null)return unavailable;
  const levels=item.snow_levels||[],level=levels.find(entry=>entry.altitude_m===2500);
  if(!level||!item.history)return unavailable;
  const coverage=(Math.min(level.north_cm/50,1)+Math.min(level.south_cm/50,1))/2;
  const target=item.valid_until.slice(0,10),dateOffset=(date,offset)=>{const d=new Date(`${date}T12:00:00Z`);d.setUTCDate(d.getUTCDate()+offset);return d.toISOString().slice(0,10);};
  const snowfall=new Map([...(item.history.days||[]),...(item.history.forecast||[])].map(day=>[day.date,day]));
  const bins=[1,2,3,4].map(offset=>snowfall.get(dateOffset(target,-offset)));
  if(bins.some(day=>!day||day.snow_min_cm==null||day.snow_max_cm==null))return unavailable;
  const fresh= Math.min(100,([1,1,.7,.4].reduce((sum,weight,index)=>sum+weight*((bins[index].snow_min_cm+bins[index].snow_max_cm)/2),0)/20)*100);
  const snow=coverage*(quality*.8+fresh*.2);
  const weatherDay=(item.history.forecast||[]).find(day=>day.date===target);
  const weatherCodes={0:100,1:90,2:75,3:55,4:40,5:70,6:80};
  const weatherValues=(weatherDay?.weather||[]).filter(slot=>slot.code!=null).map(slot=>slot.code===7?(slot.cloud_base_m==null?null:slot.cloud_base_m<1800?85:slot.cloud_base_m>2200?20:50):(weatherCodes[slot.code]??null)).filter(value=>value!=null);
  if(!weatherValues.length)return unavailable;
  const weather=weatherValues.reduce((a,b)=>a+b,0)/weatherValues.length;
  const windDay=weatherDay,windValues=[windDay?.wind_low_max_kmh,windDay?.wind_high_max_kmh].filter(value=>value!=null);
  if(!windValues.length)return unavailable;
  const windScore=speed=>speed<=10?100:speed<=20?100-(speed-10)*2.5:speed<=30?75-(speed-20)*3.5:speed<=40?40-(speed-30)*3:speed<=50?10-speed:0;
  const wind=windValues.reduce((sum,speed)=>sum+windScore(speed),0)/windValues.length;
  let total=(snow*.5+weather*.3+wind*.2)/20;
  const caps=[];if(Math.min(snow,weather,wind)<25||quality<40||coverage<.5){total=Math.min(total,2);caps.push('plafond 2/5 : neige limitante');}
  if(item.risk_max===3)total*=.85;
  total=Math.max(0,Math.min(5,total));
  const score=Math.round(total*10)/10;
  const bands=[[1,'🥶','Peu de fun'],[2,'😕','Fun limité'],[3,'🙂','Sortie correcte'],[4,'😄','Bon potentiel'],[5,'🤩','Très bon potentiel']];
  const band=bands[Math.min(4,Math.max(0,Math.ceil(score)-1))];
  return {eligible:true,score,emoji:band[1],label:band[2],parts:[['Neige',snow,`${qualityLabel} · ${Math.round(coverage*100)} % de couverture · fraîcheur ${Math.round(fresh)}/100`],['Météo',weather,'prévisions du jour'],['Vent',wind,`${windValues.join(' / ')} km/h · moyennes aux altitudes du BRA`],['BRA',item.risk_max===3?85:100,item.risk_max===3?'coefficient de réduction −15 %':'risque ≤ 2 · sans réduction']],caps};
}
function braFunPanel(item){
  const result=braFun(item),panel=braElement('div','bra-fun-panel');
  const header=braElement('div','bra-fun-heading');
  header.append(braElement('span','bra-fun-emoji',result.emoji),braElement('div','',null));
  const title=header.lastChild;title.append(braElement('strong','',result.eligible?`${result.score}/5 · ${result.label}`:result.label),braElement('small','','Indice ludique estimatif · massif entier'));
  panel.append(header);
  if(result.eligible){const rows=braElement('div','bra-fun-rows');for(const [name,value,detail] of result.parts){const row=braElement('div','bra-fun-row');row.append(braElement('strong','',name),braElement('span','',`${Math.round(value)}/100`),braElement('small','',detail));rows.append(row);}panel.append(rows);if(result.caps.length)panel.append(braElement('small','bra-fun-note',result.caps.join(' · ')));}
  else panel.append(braElement('p','bra-fun-note',result.label==='Hors indice'?'Risque supérieur à 3/5.':'Un ou plusieurs éléments du BRA manquent pour une estimation fiable.'));
  panel.append(braElement('small','bra-fun-method','Estimation indicative, calculée à partir du BRA.'));
  return panel;
}
function renderLatestBraTeaser(data,loading=false,error=false){
  if(weatherBraHost){
    braDialog.hidden=!data?.massif;
    if(data?.bulletin)openLatestBra(data,latestBraLocation());
    else if(data?.massif){
      braDialogTitle.textContent=data.massif;
      braDialogProvider.textContent=`Bulletin avalanche · ${data.provider||'Météo-France'}`;
      braContext.textContent=latestBraLocation().label;
      braDate.closest('.bra-date').hidden=true;
      braContent.replaceChildren();
      braNotice('Bulletin indisponible','Aucun bulletin valable pour cette zone.');
    }
    return;
  }
  mapBraTeaser.hidden=!loading&&!error&&(!data?.massif||(!data?.bulletin&&!data.provider));
  mapBraTeaser.replaceChildren();
  const heading=braElement('small','bra-teaser-eyebrow',data.massif?`Dernier bulletin avalanche · ${data.provider||'Météo-France'}`:'Bulletin avalanche');
  const body=braElement('div','bra-teaser-body');
  const copy=braElement('div','bra-teaser-copy');
  const title=loading?'Recherche du massif…':error?'BRA indisponible':data.massif||'Aucun massif couvert au centre';
  copy.append(braElement('strong','bra-teaser-title',title));
  if(loading)copy.append(braElement('span','bra-teaser-detail',`Lecture de la position · ${latestBraLocation().label}…`));
  else if(error)copy.append(braElement('span','bra-teaser-detail','Réessayez en déplaçant la carte.'));
  else if(!data.massif)copy.append(braElement('span','bra-teaser-detail','La position est hors des zones couvertes.'));
  else if(!data.bulletin)copy.append(braElement('span','bra-teaser-detail','Aucun bulletin valable pour cette zone.'));
  else if(data.bulletin.valid_until)copy.append(braElement('span','bra-teaser-detail',
    `Valable jusqu’au ${frenchTime(data.bulletin.valid_until)} · ${latestBraLocation().label}`));
  body.append(copy);
  if(data?.bulletin){
    if(!data.provider){
      const result=braFun(data.bulletin),fun=braElement('span','bra-teaser-fun',result.eligible?`${result.emoji} ${result.score}/5`:result.label==='Hors indice'?'—':'N/D');
      fun.title=result.label;fun.setAttribute('aria-label',`Indice fun : ${result.eligible?`${result.score}/5 · `:''}${result.label}`);body.append(fun);
    }
    const risk=braRiskBadge(data.bulletin.risk_max);risk.classList.add('bra-teaser-risk');body.append(risk);
  }
  mapBraTeaser.append(heading,body);
  if(data?.bulletin){
    const details=braElement('button','bra-teaser-details','Plus de détails');
    details.type='button';details.setAttribute('aria-haspopup','dialog');details.setAttribute('aria-controls','bra-dialog');
    const location=latestBraLocation();
    details.onclick=()=>openLatestBra(data,location);mapBraTeaser.append(details);
  }
}
function openLatestBra(data,location){
  const item=data.bulletin;
  latestDialogPoints=[[location.lat,location.lon]];
  latestDialogLabel=location.label;
  braDialogMode='latest';
  braDialogProvider.textContent=`Bulletin avalanche · ${data.provider||'Météo-France'}`;
  if(data.provider){
    latestDialogRequest?.abort();latestDialogRequest=null;
    braDialogTitle.textContent=data.massif;
    braContext.textContent=`Publié le ${frenchTime(item.issued_at)} · Valable du ${frenchTime(item.valid_from)} au ${frenchTime(item.valid_until)}`;
    braDate.closest('.bra-date').hidden=true;
    braDate.disabled=true;
    renderAineva(item);
    if(!weatherBraHost&&!braDialog.open)braDialog.showModal();
    return;
  }
  braDialogTitle.textContent=`BRA · ${data.massif}`;
  braContext.textContent=`Dernier bulletin · ${latestDialogLabel}`;
  braDate.closest('.bra-date').hidden=false;
  braDateLabel.textContent='Jour de validité';
  braDate.value=item.valid_until.slice(0,10);braDate.max=localDay(2);braDate.disabled=false;syncBraDateButtons();
  renderBra({date:item.valid_until.slice(0,10),massifs:[data.massif],bulletins:[item],omitted_massifs:[]},false);
  if(!weatherBraHost&&!braDialog.open)braDialog.showModal();
}
function restoreProfileBra(){
  if(braDialogMode!=='latest')return;
  latestDialogRequest?.abort();latestDialogRequest=null;
  braDialogMode='profile';braDialogTitle.textContent='Risque d’avalanche';
  braDialogProvider.textContent='Bulletin avalanche · Météo-France';
  braDate.closest('.bra-date').hidden=false;
  const input=window.getSelectedBraProfile?.();
  braDateLabel.textContent='Jour de la sortie';braDate.disabled=false;
  if(input){braDate.value=braOverrides.get(input.id)||input.date||localDay();braContext.textContent=input.title;}
  syncBraDateButtons();
  const cached=braResponses.get(braCurrent);
  if(cached)renderBra(cached.data);
}
function scheduleLatestBra(){
  if(!weatherBraHost&&!profileBraToggle.checked){
    clearTimeout(latestBraTimer);clearTimeout(latestBraRefreshTimer);latestBraRequest?.abort();latestBraRequest=null;
    latestBraKey=null;mapBraTeaser.hidden=true;return;
  }
  const {lat,lon}=latestBraLocation();
  const key=`${lat.toFixed(4)},${lon.toFixed(4)}`;
  if(key===latestBraKey)return;
  latestBraKey=key;
  if(weatherBraHost){
    latestDialogRequest?.abort();
    latestDialogRequest=null;
    braDialog.hidden=true;
  } else mapBraTeaser.hidden=false;
  clearTimeout(latestBraTimer);latestBraRequest?.abort();latestBraRequest=null;
  latestBraTimer=setTimeout(async()=>{
    const cached=latestBraResponses.get(key);
    if(cached&&Date.now()-cached.time<cached.ttl){renderLatestBraTeaser(cached.data);return;}
    renderLatestBraTeaser({},true);
    const controller=new AbortController();latestBraRequest=controller;
    try{
      const query=new URLSearchParams({lat:String(lat),lon:String(lon)});
      const response=await fetch(`/bra/latest?${query}`,{signal:controller.signal});
      if(!response.ok)throw Error(`HTTP ${response.status}`);
      const data=await response.json();
      if(controller.signal.aborted||key!==latestBraKey)return;
      const ttl=data.provider&&data.bulletin?Math.max(0,Math.min(300000,Date.parse(data.bulletin.valid_until)-Date.now())):300000;
      latestBraResponses.set(key,{data,time:Date.now(),ttl});
      clearTimeout(latestBraRefreshTimer);
      latestBraRefreshTimer=setTimeout(()=>{
        latestBraKey=null;scheduleLatestBra();
        const input=window.getSelectedBraProfile?.();
        if(input&&!braOverrides.has(input.id)&&!input.date){braCurrent=null;refreshBra();}
      },Math.max(1000,ttl));
      renderLatestBraTeaser(data);
    }catch(error){
      if(error.name==='AbortError'||key!==latestBraKey)return;
      renderLatestBraTeaser({},false,true);
    }finally{if(latestBraRequest===controller)latestBraRequest=null;}
  },450);
}
function braNotice(title,detail){
  const box=braElement('div','bra-notice');
  box.append(braElement('strong','',title),braElement('p','',detail));
  braContent.append(box);
}
function braRiskBadge(level,label){
  const badge=braElement('div','bra-risk-badge');badge.dataset.risk=String(level);
  badge.append(braElement('span','bra-risk-number',String(level)),braElement('span','bra-risk-denominator','/ 5'));
  if(label)badge.append(braElement('small','',label));
  return badge;
}
function braTextBlock(title,value){
  if(!value)return null;
  const block=braElement('div','bra-text-block');
  block.append(braElement('h4','',title),braElement('p','',value));
  return block;
}
function renderAineva(item){
  braContent.replaceChildren();
  const danger=['','Faible','Limité','Marqué','Fort','Très fort'];
  const periods={earlier:'matin',later:'après-midi'};
  const problems={new_snow:'Neige fraîche',wind_slab:'Neige ventée',persistent_weak_layers:'Couche fragile persistante',wet_snow:'Neige humide',gliding_snow:'Glissement',cornices:'Corniches'};
  const details=(entry)=>{
    const elevation=entry.elevation||{};
    const lower=elevation.lowerBound,upper=elevation.upperBound;
    const altitude=lower&&upper?`${metres(lower)} à ${metres(upper)} m`:lower?`Au-dessus de ${metres(lower)} m`:upper?`Sous ${metres(upper)} m`:'Toutes altitudes';
    return [altitude,periods[entry.validTimePeriod],entry.aspects?.map(value=>value.replace('W','O')).join(', ')].filter(Boolean).join(' · ');
  };
  const ratings=braElement('div','bra-text-block');
  ratings.append(braElement('h4','','Danger par altitude'));
  for(const entry of item.ratings){
    ratings.append(braElement('p','',`${entry.level}/5 · ${danger[entry.level]} · ${details(entry)}`));
  }
  braContent.append(ratings);
  for(const [title,content] of [
    ['Situation avalancheuse',[item.summary,item.avalanche_activity].filter(Boolean).join('\n\n')],
    ['Problèmes signalés',item.problems.map(entry=>`${problems[entry.problemType]||entry.problemType} · ${details(entry)}`).join('\n')],
    ['État du manteau neigeux',item.snow_quality],
  ]){
    const block=braTextBlock(title,content);
    if(block){block.querySelector('p').style.whiteSpace='pre-line';braContent.append(block);}
  }
  const link=braElement('a','bra-source','Ouvrir le bulletin AINEVA (PDF)');
  link.href=item.pdf_url;link.target='_blank';link.rel='noopener noreferrer';
  braContent.append(link);
}
function braRose(aspects){
  const wrapper=braElement('div','bra-rose-block');
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('viewBox','0 0 220 220');svg.setAttribute('class','bra-rose');
  svg.setAttribute('role','img');
  svg.setAttribute('aria-label',`Rosace des pentes signalées : ${aspects.length===8?'toutes orientations':aspects.length?aspects.join(', '):'aucune orientation spécifique'}`);
  const directions=['N','NE','E','SE','S','SW','W','NW'];
  const point=(radius,degrees)=>{
    const angle=degrees*Math.PI/180;
    return [110+radius*Math.cos(angle),110+radius*Math.sin(angle)].map(value=>value.toFixed(2)).join(' ');
  };
  directions.forEach((direction,index)=>{
    const centre=-90+index*45,start=centre-21,end=centre+21;
    const segment=document.createElementNS('http://www.w3.org/2000/svg','path');
    segment.setAttribute('d',`M ${point(36,start)} L ${point(78,start)} A 78 78 0 0 1 ${point(78,end)} L ${point(36,end)} A 36 36 0 0 0 ${point(36,start)} Z`);
    segment.setAttribute('data-active',String(aspects.includes(direction)));
    svg.append(segment);
    const label=document.createElementNS('http://www.w3.org/2000/svg','text');
    const [x,y]=point(97,centre).split(' ');
    label.setAttribute('x',x);label.setAttribute('y',y);
    label.textContent=direction;svg.append(label);
  });
  const centre=document.createElementNS('http://www.w3.org/2000/svg','text');
  centre.setAttribute('x','110');centre.setAttribute('y','115');centre.setAttribute('class','bra-rose-centre');
  centre.textContent='PENTES';svg.append(centre);
  const explanation=braElement('div','bra-rose-copy');
  explanation.append(braElement('h4','','Pentes les plus dangereuses'));
  explanation.append(braElement('p','',aspects.length===8?'Toutes orientations':aspects.length?aspects.join(' · '):'Aucune orientation particulière indiquée.'));
  explanation.append(braElement('small','','Rosace du bulletin valable pour le jour de sortie, à l’échelle du massif.'));
  wrapper.append(svg,explanation);return wrapper;
}
function braWindPlot(days,altitudes){
  const ns='http://www.w3.org/2000/svg';
  const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 560 132');svg.setAttribute('preserveAspectRatio','none');svg.setAttribute('class','bra-wind-plot');svg.setAttribute('role','img');svg.setAttribute('aria-label','Évolution de la vitesse du vent à deux altitudes, avec direction du vent fort');
  const max=Math.max(10,Math.ceil(Math.max(...days.flatMap(day=>[day.wind_low_max_kmh||0,day.wind_high_max_kmh||0]))/10)*10);
  const x=i=>28+(days.length<=1?0:i*504/(days.length-1));
  const y=value=>103-value/max*82;
  for(const level of [0,max/2,max]){
    const line=document.createElementNS(ns,'line');line.setAttribute('x1','26');line.setAttribute('x2','548');line.setAttribute('y1',String(y(level)));line.setAttribute('y2',String(y(level)));line.setAttribute('class','bra-plot-gridline');svg.append(line);
    const label=document.createElementNS(ns,'text');label.setAttribute('x','23');label.setAttribute('y',String(y(level)-3));label.setAttribute('text-anchor','end');label.setAttribute('class','bra-plot-axis');label.textContent=String(level);svg.append(label);
  }
  for(const [field,className,title] of [['wind_low_max_kmh','bra-wind-line-low',`à ${metres(altitudes?.[0]||2000)} m`],['wind_high_max_kmh','bra-wind-line-high',`à ${metres(altitudes?.[1]||3000)} m`]]){
    for(let i=1;i<days.length;i++){
      const previous=days[i-1][field],current=days[i][field];if(previous==null||current==null)continue;
      const segment=document.createElementNS(ns,'path');segment.setAttribute('d',`M ${x(i-1)} ${y(previous)} L ${x(i)} ${y(current)}`);segment.setAttribute('class',`bra-wind-segment ${className}`);if(days[i].period==='forecast')segment.setAttribute('stroke-dasharray','5 4');svg.append(segment);
    }
    days.forEach((day,i)=>{
      const value=day[field];if(value==null)return;
      const point=document.createElementNS(ns,'circle');point.setAttribute('cx',String(x(i)));point.setAttribute('cy',String(y(value)));point.setAttribute('r',day.period==='forecast'?'4.5':'3.5');point.setAttribute('class',`bra-wind-point ${className}${day.period==='forecast'?' is-forecast':''}`);
      const tip=document.createElementNS(ns,'title');tip.textContent=`${frenchDay(day.date)} · ${value} km/h ${title}`;point.append(tip);svg.append(point);
    });
  }
  return svg;
}
function braRangePlot(days){
  const ns='http://www.w3.org/2000/svg',values=days.flatMap(day=>day.rain_snow_max_m==null?[]:[day.rain_snow_min_m,day.rain_snow_max_m]);
  if(!values.length)return null;
  const minimum=Math.max(0,Math.floor((Math.min(...values)-250)/500)*500),maximum=Math.ceil((Math.max(...values)+250)/500)*500;
  const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 560 132');svg.setAttribute('preserveAspectRatio','none');svg.setAttribute('class','bra-range-plot');svg.setAttribute('role','img');svg.setAttribute('aria-label','Courbe de la limite pluie-neige en mètres');
  const x=i=>28+(days.length<=1?0:i*504/(days.length-1));
  const y=value=>103-(value-minimum)/(maximum-minimum||1)*82;
  for(const level of [minimum,(minimum+maximum)/2,maximum]){
    const line=document.createElementNS(ns,'line');line.setAttribute('x1','26');line.setAttribute('x2','548');line.setAttribute('y1',String(y(level)));line.setAttribute('y2',String(y(level)));line.setAttribute('class','bra-plot-gridline');svg.append(line);
    const label=document.createElementNS(ns,'text');label.setAttribute('x','23');label.setAttribute('y',String(y(level)-3));label.setAttribute('text-anchor','end');label.setAttribute('class','bra-plot-axis');label.textContent=(level/1000).toFixed(1).replace('.',',');svg.append(label);
  }
  for(let i=1;i<days.length;i++){
    const previous=days[i-1],current=days[i];if(previous.rain_snow_max_m==null||current.rain_snow_max_m==null)continue;
    const from=(previous.rain_snow_min_m+previous.rain_snow_max_m)/2,to=(current.rain_snow_min_m+current.rain_snow_max_m)/2;
    const segment=document.createElementNS(ns,'path');segment.setAttribute('d',`M ${x(i-1)} ${y(from)} L ${x(i)} ${y(to)}`);segment.setAttribute('class','bra-range-segment');if(current.period==='forecast')segment.setAttribute('stroke-dasharray','5 4');svg.append(segment);
  }
  days.forEach((day,i)=>{
    if(day.rain_snow_max_m==null)return;
    const low=day.rain_snow_min_m,high=day.rain_snow_max_m,mid=(low+high)/2;
    const range=document.createElementNS(ns,'line');range.setAttribute('x1',String(x(i)));range.setAttribute('x2',String(x(i)));range.setAttribute('y1',String(y(high)));range.setAttribute('y2',String(y(low)));range.setAttribute('class',`bra-range-whisker${day.period==='forecast'?' is-forecast':''}`);svg.append(range);
    const point=document.createElementNS(ns,'circle');point.setAttribute('cx',String(x(i)));point.setAttribute('cy',String(y(mid)));point.setAttribute('r',day.period==='forecast'?'4.5':'3.5');point.setAttribute('class',`bra-range-point${day.period==='forecast'?' is-forecast':''}`);const tip=document.createElementNS(ns,'title');tip.textContent=`${frenchDay(day.date)} · ${low} à ${high} m`;point.append(tip);svg.append(point);
  });
  return svg;
}
function braWindyPlot(history,days){
  const steps=history.weather_steps||[];
  if(!steps.length)return null;
  // Separate publication, weather and altitude rows. Wind bands extend 10 px above their altitude.
  const ns='http://www.w3.org/2000/svg',left=58,publicationY=16,weatherY=42,top=76,bottom=282,riskTop=303,riskHeight=24,snowTop=352,snowBottom=402;
  const maxWidth=Math.min(1080,Math.floor(window.innerWidth*.66)),slot=Math.max(18,(maxWidth-left-18)/steps.length),width=left+steps.length*slot+18,height=429;
  const altitudeValues=steps.flatMap(step=>[step.iso0_m,step.rain_snow_m,step.cloud_layer_m]).filter(value=>value!=null);
  const altitudes=history.wind_altitudes_m||[];
  const knownAltitudes=[...altitudeValues,...altitudes.filter(value=>value!=null)];
  const minimumAltitude=Math.max(0,Math.floor((Math.min(...knownAltitudes)-250)/500)*500);
  const maximumAltitude=Math.max(...knownAltitudes);
  const altitudeCeiling=Math.ceil(maximumAltitude/500)*500;
  const x=index=>left+index*slot+slot/2;
  const y=value=>bottom-(value-minimumAltitude)/(altitudeCeiling-minimumAltitude||1)*(bottom-top);
  const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox',`0 0 ${width} ${height}`);svg.setAttribute('width',String(width));svg.setAttribute('height',String(height));svg.setAttribute('class','bra-windy-plot');svg.setAttribute('role','img');svg.setAttribute('aria-label','Évolution météo du BRA : vent par altitude, isotherme 0 degré Celsius, limite pluie-neige, risque avalanche et neige fraîche');
  const make=(tag,attrs={})=>{const el=document.createElementNS(ns,tag);for(const [key,value] of Object.entries(attrs))if(value!=='')el.setAttribute(key,String(value));svg.append(el);return el;};
  const text=(xPos,yPos,value,className='bra-windy-label',anchor='middle')=>{const el=make('text',{x:xPos,y:yPos,class:className,'text-anchor':anchor});el.textContent=value;return el;};
  for(let level=minimumAltitude;level<=altitudeCeiling;level+=500){const yy=y(level);make('line',{x1:left-4,x2:width-8,y1:yy,y2:yy,class:'bra-plot-gridline'});text(left-8,yy+3,`${level} m`,'bra-windy-axis','end');}
  const riskColors={1:'#4b836c',2:'#94742a',3:'#b45f28',4:'#aa3f3f',5:'#74364e'};
  for(let index=0;index<steps.length;){
    const day=steps[index].time.slice(0,10);let end=index+1;while(end<steps.length&&steps[end].time.slice(0,10)===day)end++;
    const risk=steps[index].risk_max,fill=riskColors[risk]||'#aab9ac';
    make('rect',{x:left+index*slot,y:top,width:(end-index)*slot,height:bottom-top,fill,opacity:risk?'.08':'.025'});
    make('rect',{x:left+index*slot,y:riskTop,width:(end-index)*slot,height:riskHeight,fill,rx:3,class:'bra-windy-risk'});
    if(risk)text(left+(index+end)*slot/2,riskTop+16,String(risk),'bra-windy-risk-label');
    text(left+(index+end)*slot/2,riskTop-5,new Date(`${day}T12:00:00`).toLocaleDateString('fr-FR',{weekday:'short',day:'numeric',month:'short'}),'bra-windy-axis');
    index=end;
  }
  const arrows={N:'↑',NE:'↗',E:'→',SE:'↘',S:'↓',SO:'↙',O:'←',NO:'↖'};
  const windStops=[[0,[75,110,255]],[20,[48,190,220]],[40,[49,177,105]],[60,[239,199,55]],[80,[226,86,54]],[100,[153,51,125]]];
  const windColor=speed=>{const value=Math.max(0,Math.min(100,speed));let i=1;while(i<windStops.length&&windStops[i][0]<value)i++;const [a,ca]=windStops[i-1],[b,cb]=windStops[Math.min(i,windStops.length-1)],ratio=(value-a)/(b-a||1);return 'rgb('+ca.map((channel,index)=>Math.round(channel+(cb[index]-channel)*ratio)).join(',')+')';};
  for(const [speedKey,directionKey,altitudeIndex,className] of [['wind_low_kmh','wind_low_direction',0,'bra-windy-low'],['wind_high_kmh','wind_high_direction',1,'bra-windy-high']]){
    const altitude=altitudes[altitudeIndex];if(altitude==null)continue;
    steps.forEach((step,index)=>{const speed=step[speedKey];if(speed==null)return;const direction=step[directionKey],arrow=arrows[direction]||'·',cx=x(index),cy=y(altitude);const background=make('rect',{x:left+index*slot,y:cy-10,width:slot+.5,height:20,fill:windColor(speed),class:'bra-windy-wind-bg '+className});const tip=document.createElementNS(ns,'title');tip.textContent=`${step.time} · ${speed} km/h à ${altitude} m${direction?` · vent venant du ${direction}`:''}`;background.append(tip);const mark=text(cx,cy+4,arrow,'bra-windy-wind '+className);mark.setAttribute('fill','#111');mark.setAttribute('pointer-events','none');});
  }
  const weatherNames={0:'clair',1:'peu nuageux',2:'nuageux',3:'très nuageux',4:'couvert',6:'voilé',7:'mer de nuages',32:'brouillard',38:'brouillard givrant',51:'pluie faible',53:'pluie forte',58:'pluie et neige mêlées',59:'pluie verglaçante',61:'neige faible',63:'neige forte',70:'averses',71:'rares averses',77:'averses de pluie et neige mêlées',80:'averses de neige',85:'averses de grêle',90:'orages',99:'orages violents'};
  const weatherIcons={0:'☀️',1:'🌤️',2:'☁️',3:'☁️',4:'☁️',6:'🌥️',7:'🌫️',32:'🌫️',38:'🌫️',51:'🌧️',53:'🌧️',58:'🌨️',59:'🌧️',61:'🌨️',63:'🌨️',70:'🌦️',71:'🌦️',77:'🌨️',80:'🌨️',85:'🌨️',90:'⛈️',99:'⛈️'};
  steps.forEach((step,index)=>{if(step.weather_code==null)return;const mark=text(x(index),weatherY,weatherIcons[step.weather_code]||'·','bra-windy-weather');const tip=document.createElementNS(ns,'title');tip.textContent=step.time+' · '+(weatherNames[step.weather_code]||'temps non renseigné')+(step.cloud_layer_m!=null?' · mer de nuages '+step.cloud_layer_m+' m':'');mark.append(tip);});
  for(const key of ['rain_snow_m','cloud_layer_m']){let previous=null;steps.forEach((step,index)=>{const value=step[key];if(value==null){previous=null;return;}if(previous&&index-previous.index===1)make('path',{d:'M '+x(previous.index)+' '+y(previous.value)+' L '+x(index)+' '+y(value),class:key==='rain_snow_m'?'bra-windy-lpn-segment':'bra-windy-cloud-segment','stroke-dasharray':step.period==='forecast'?'5 4':''});const point=make('circle',{cx:x(index),cy:y(value),r:3.2,class:(key==='rain_snow_m'?'bra-windy-lpn-point':'bra-windy-cloud-point')+(step.period==='forecast'?' is-forecast':'')});const tip=document.createElementNS(ns,'title');tip.textContent=step.time+' · '+(key==='rain_snow_m'?'limite pluie-neige':'mer de nuages')+' '+value+' m';point.append(tip);previous={index,value};});}
  const isoPoints=[];steps.forEach((step,index)=>{if(step.iso0_m!=null)isoPoints.push({index,value:step.iso0_m,period:step.period});});
  for(let index=1;index<isoPoints.length;index++){const previous=isoPoints[index-1],current=isoPoints[index];if(current.index-previous.index>1)continue;make('path',{d:`M ${x(previous.index)} ${y(previous.value)} L ${x(current.index)} ${y(current.value)}`,class:'bra-windy-iso0-segment','stroke-dasharray':current.period==='forecast'?'5 4':''});}
  isoPoints.forEach(point=>{const circle=make('circle',{cx:x(point.index),cy:y(point.value),r:3.7,class:`bra-windy-iso0-point${point.period==='forecast'?' is-forecast':''}`});const tip=document.createElementNS(ns,'title');tip.textContent=`${steps[point.index].time} · Isotherme 0 °C : ${point.value} m`;circle.append(tip);});
  for(let index=0;index<steps.length;index++){const localTime=new Intl.DateTimeFormat('fr-FR',{hour:'2-digit',timeZone:'Europe/Paris'}).format(new Date(`${steps[index].time}Z`));text(x(index),riskTop+riskHeight+18,localTime,'bra-windy-axis');}
  const byDate=new Map(days.map(day=>[day.date,day]));
  const snowDays=[...byDate.values()].filter(day=>day.snow_max_cm!=null),maxSnow=Math.max(1,...snowDays.map(day=>day.snow_max_cm||0));
  for(const day of snowDays){const indexes=steps.map((step,index)=>step.time.slice(0,10)===day.date?index:-1).filter(index=>index>=0);if(!indexes.length)continue;const center=(x(indexes[0])+x(indexes[indexes.length-1]))/2,value=day.snow_max_cm,barHeight=value/maxSnow*(snowBottom-snowTop-16),forecast=day.period==='forecast';const bar=make('rect',{x:center-9,y:snowBottom-barHeight,width:18,height:Math.max(value?2:0,barHeight),rx:3,class:'bra-windy-snow-bar'+(forecast?' is-forecast':'')});const tip=document.createElementNS(ns,'title');tip.textContent=(forecast?'Chute de neige prévue':'Chute de neige observée')+' · '+day.snow_min_cm+' à '+value+' cm · '+day.date;bar.append(tip);text(center,snowBottom-barHeight-4,day.snow_min_cm===value?`${value}`:`${day.snow_min_cm}–${value}`,'bra-windy-snow-value');}
  text(left-8,snowBottom-2,'Neige (cm)','bra-windy-axis','end');
  if(history.published_at){const published=Date.parse(`${history.published_at}Z`),first=Date.parse(`${steps[0].time}Z`),last=Date.parse(`${steps.at(-1).time}Z`);if(Number.isFinite(published)&&published>=first&&published<=last){const fraction=(published-first)/(last-first||1),px=left+fraction*(steps.length-1)*slot+slot/2;make('line',{x1:px,x2:px,y1:top,y2:snowBottom,class:'bra-windy-published-line'});text(px+5,publicationY,'BRA publié','bra-windy-published-label','start');}}
  return svg;
}

function braSnowpackPlot(history){
  const records=history.snowpack||[];
  if(!records.length)return null;
  const ns='http://www.w3.org/2000/svg',width=1040,heatTop=56,rowH=34,panelY=12,panelH=166;
  const dates=records.map(record=>record.date),altitudes=[...new Set(records.flatMap(record=>record.levels.map(level=>level.altitude_m)))].sort((a,b)=>b-a);
  if(!altitudes.length)return null;
  const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 '+width+' 390');svg.setAttribute('preserveAspectRatio','xMidYMid meet');svg.setAttribute('class','bra-snowpack-svg');svg.setAttribute('role','img');svg.setAttribute('aria-label','Hauteur de neige par date, altitude et versant, avec limites d’enneigement nord et sud');
  const make=(tag,attrs={})=>{const el=document.createElementNS(ns,tag);for(const [key,value] of Object.entries(attrs))el.setAttribute(key,String(value));svg.append(el);return el;};
  const text=(x,y,value,size=11,fill='#52645a',weight=500,anchor='middle')=>{const el=make('text',{x,y,'font-size':size,fill,'font-weight':weight,'text-anchor':anchor});el.textContent=value;return el;};
  const color=value=>value<=10?'#edf5fb':value<=20?'#cfe5f3':value<=40?'#8fc7e3':value<=60?'#4c9ac9':value<=80?'#286b9e':'#173e6d';
  const foreground=value=>value>40?'#fff':'#203b4b';
  const panelW=500,panelGap=16,panels=[{name:'Versant nord',key:'north_cm',x:16,color:'#2878c8'},{name:'Versant sud',key:'south_cm',x:16+panelW+panelGap,color:'#d55b52'}];
  const lookup=new Map(records.map(record=>[record.date,new Map(record.levels.map(level=>[level.altitude_m,level]))]));
  for(const panel of panels){
    make('rect',{x:panel.x,y:panelY,width:panelW,height:panelH,rx:12,fill:'#fbfcfa',stroke:'#e1e9e0'});
    make('circle',{cx:panel.x+19,cy:panelY+20,r:5,fill:panel.color});text(panel.x+32,panelY+24,panel.name,14,'#35483d',700,'start');
    text(panel.x+panelW-14,panelY+24,'Hauteur (cm)',10,'#78867c',500,'end');
    const labelW=64,gridX=panel.x+labelW,gridW=panelW-labelW-12,cellW=gridW/dates.length;
    dates.forEach((day,index)=>{const label=new Date(day+'T12:00:00').toLocaleDateString('fr-FR',{day:'numeric',month:'short'});text(gridX+cellW*(index+.5),heatTop-8,label,9,'#64766a',550);});
    altitudes.forEach((altitude,row)=>{
      const cy=heatTop+row*rowH;text(panel.x+labelW-8,cy+rowH/2+4,altitude+' m',10,'#64766a',600,'end');
      dates.forEach((day,index)=>{const level=lookup.get(day)?.get(altitude),value=level?.[panel.key],x=gridX+index*cellW+1,y=cy+1,w=cellW-3,h=rowH-3;
        if(value==null){make('rect',{x,y,width:w,height:h,rx:5,fill:'#f1f3f0',stroke:'#fff'});text(x+w/2,y+h/2+4,'—',11,'#89958c',500);return;}
        const cell=make('rect',{x,y,width:w,height:h,rx:5,fill:color(value),stroke:'#fff','stroke-width':1});const title=document.createElementNS(ns,'title');title.textContent=panel.name+' · '+altitude+' m · '+value+' cm · '+day;cell.append(title);text(x+w/2,y+h/2+4,value,11,foreground(value),700);
      });
    });
  }
  const legendY=panelY+panelH+17;text(18,legendY+10,'Épaisseur de neige',10,'#617267',600,'start');
  const buckets=[['0–10',0],['11–20',20],['21–40',40],['41–60',60],['61–80',80],['>80',100]],legendX=146,sw=58;
  buckets.forEach(([label,value],index)=>{const x=legendX+index*sw;make('rect',{x,y:legendY,width:sw-4,height:12,rx:3,fill:color(value)});text(x+(sw-4)/2,legendY+26,label,9,'#718075',500);});
  const chartY=legendY+52,chartH=132,chartX=88,chartW=width-118;
  text(18,chartY+4,'Limite d’enneigement',13,'#35483d',700,'start');
  const limits=records.flatMap(record=>[record.north_limit_m,record.south_limit_m]).filter(value=>value!=null);
  if(!limits.length)return svg;
  const min=Math.max(0,Math.floor((Math.min(...limits)-100)/200)*200),max=Math.ceil((Math.max(...limits)+100)/200)*200;
  const plotTop=chartY+21,plotBottom=chartY+chartH-24,y=value=>plotBottom-(value-min)/(max-min||1)*(plotBottom-plotTop),x=index=>chartX+(dates.length<=1?0:index*chartW/(dates.length-1));
  for(let level=min;level<=max;level+=200){const yy=y(level);make('line',{x1:chartX,x2:chartX+chartW,y1:yy,y2:yy,stroke:'#dfe7de','stroke-dasharray':'3 4'});text(chartX-9,yy+3,level,9,'#7b897f',450,'end');}
  for(const [key,label,stroke] of [['north_limit_m','Nord','#2878c8'],['south_limit_m','Sud','#d55b52']]){
    const pts=records.map((record,index)=>record[key]==null?null:[x(index),y(record[key]),record[key]]);
    for(let i=1;i<pts.length;i++)if(pts[i-1]&&pts[i])make('line',{x1:pts[i-1][0],y1:pts[i-1][1],x2:pts[i][0],y2:pts[i][1],stroke,'stroke-width':2.5,'stroke-linecap':'round'});
    pts.forEach((point,index)=>{if(!point)return;make('circle',{cx:point[0],cy:point[1],r:4,fill:stroke,stroke:'#fff','stroke-width':1.5});text(point[0],point[1]-7,point[2],9,stroke,650);text(point[0],chartY+chartH-4,new Date(dates[index]+'T12:00:00').toLocaleDateString('fr-FR',{day:'numeric',month:'short'}),9,'#66766c',500);});
  }
  const labelY=chartY+4;make('line',{x1:width-178,x2:width-162,y1:labelY-4,y2:labelY-4,stroke:'#2878c8','stroke-width':2.5});text(width-157,labelY,'Nord',9,'#617267',550,'start');make('line',{x1:width-108,x2:width-92,y1:labelY-4,y2:labelY-4,stroke:'#d55b52','stroke-width':2.5});text(width-87,labelY,'Sud',9,'#617267',550,'start');
  return svg;
}

function braHistoryLegacy(item,first){
  const history=item.history;
  if(!history)return null;
  const days=[...(history.days||[]),...(history.forecast||[])];
  if(!days.length)return null;
  const section=braElement('section','bra-history');
  if(first)section.id='bra-history';
  section.append(braElement('h3','','Évolution récente et prévisions'));
  section.append(braElement('p','bra-history-intro',`${frenchDay(days[0].date)} – ${frenchDay(days.at(-1).date)} · prévisions du bulletin : vent et neige jusqu’à J+1, risque jusqu’à J+2 · pointillé bleu = prévision`));
  const chart=(name,note,className)=>{
    const block=braElement('div',`bra-history-chart ${className}`);
    block.append(braElement('h4','',name),braElement('p','bra-chart-note',note));
    const grid=braElement('div','bra-trend-grid');block.append(grid);
    return {block,grid};
  };
  const dayCell=(day,value,description,grid)=>{
    const cell=braElement('div','bra-trend-day');cell.dataset.date=day.date;
    cell.dataset.period=day.period||'history';
    cell.setAttribute('aria-label',`${frenchDay(day.date)} : ${description}`);
    cell.append(braElement('strong','bra-trend-value',value));
    const track=braElement('div','bra-trend-track');cell.append(track);
    cell.append(braElement('time','bra-trend-date',new Date(`${day.date}T12:00:00`).toLocaleDateString('fr-FR',{day:'numeric',month:'short'})));
    grid.style.gridTemplateColumns=`repeat(${grid.dataset.count||7},minmax(0,1fr))`;
    return {cell,track};
  };
  const addCells=(grid,items)=>{grid.dataset.count=String(items.length);grid.style.gridTemplateColumns=`repeat(${items.length},minmax(0,1fr))`;};
  const riskDays=days.filter(day=>day.risk_max!=null);
  const risk=chart('Risque d’avalanche','Indice maximal du massif · échelle 1 à 5','bra-history-risk');
  addCells(risk.grid,riskDays);
  for(const day of riskDays){
    const level=day.risk_max;
    const {cell,track}=dayCell(day,level?`${level}/5`:'—',level?`risque ${level} sur 5`:'risque non renseigné',risk.grid);
    if(level){const bar=braElement('span','bra-trend-bar');bar.dataset.risk=String(level);bar.style.height=`${level*20}%`;track.append(bar);}
    risk.grid.append(cell);
  }
  if(riskDays.length)section.append(risk.block);
  const highAltitude=history.wind_altitudes_m?.[1];
  const lowAltitude=history.wind_altitudes_m?.[0];
  const windDays=days.filter(day=>day.wind_low_max_kmh!=null||day.wind_high_max_kmh!=null);
  const wind=chart('Vent maximal',`km/h · 4 échéances par jour${highAltitude?` · ${metres(highAltitude)} m en foncé`:''}${lowAltitude?` · ${metres(lowAltitude)} m en clair`:''} · prévision incluse`,'bra-history-wind');
  addCells(wind.grid,windDays);
  wind.block.insertBefore(braWindPlot(windDays,history.wind_altitudes_m),wind.grid);
  const windLegend=braElement('div','bra-trend-legend');
  if(lowAltitude)windLegend.append(braElement('span','bra-legend-low',`${metres(lowAltitude)} m`));
  if(highAltitude)windLegend.append(braElement('span','bra-legend-high',`${metres(highAltitude)} m`));
  windLegend.append(braElement('small','','Flèche : provenance du vent haut'));
  wind.block.insertBefore(windLegend,wind.grid);
  for(const day of windDays){
    const low=day.wind_low_max_kmh,high=day.wind_high_max_kmh;
    const direction=day.wind_high_direction;
    const description=high==null?'vent non renseigné':`${high} km/h au niveau haut${direction?` de ${direction}`:''}${low==null?'':`, ${low} km/h au niveau bas`}`;
    const {cell,track}=dayCell(day,high==null?String(low):String(high),description,wind.grid);
    track.hidden=true;
    if(direction){
      const arrows={N:'↑',NE:'↗',E:'→',SE:'↘',S:'↓',SO:'↙',O:'←',NO:'↖'};
      const marker=braElement('span','bra-trend-direction',`${arrows[direction]||'↗'} ${direction}`);
      marker.title=`Vent venant du ${direction}`;cell.append(marker);
    }
    wind.grid.append(cell);
  }
  if(windDays.length)section.append(wind.block);
  const snowDays=days.filter(day=>day.snow_max_cm!=null);
  const snow=chart('Précipitations neigeuses',`Neige fraîche sur 24 h · fourchette en cm${history.snow_altitude_m?` · à ${metres(history.snow_altitude_m)}`:''} · prévisions incluses`,'bra-history-snow');
  addCells(snow.grid,snowDays);
  const snowScale=Math.max(1,...snowDays.map(day=>day.snow_max_cm||0));
  for(const day of snowDays){
    const low=day.snow_min_cm,high=day.snow_max_cm;
    const value=high==null?'—':low===high?String(high):`${low}–${high}`;
    const {cell,track}=dayCell(day,value,high==null?'neige fraîche non renseignée':`${low} à ${high} cm de neige fraîche`,snow.grid);
    if(high!=null){const bar=braElement('span','bra-trend-bar bra-snow-bar');bar.style.height=high?`${Math.max(2,high/snowScale*100)}%`:'0';track.append(bar);}
    snow.grid.append(cell);
  }
  if(snowDays.length)section.append(snow.block);
  const precipDays=days.filter(day=>day.wind_high_max_kmh!=null||day.rain_snow_max_m!=null);
  if(precipDays.length){
    const precip=chart('Limite pluie-neige','Altitude en km · point = milieu de fourchette, trait = plage · — = sec ou inconnue','bra-history-precip');
    addCells(precip.grid,precipDays);
    const plot=braRangePlot(precipDays);if(plot)precip.block.insertBefore(plot,precip.grid);
    for(const day of precipDays){
      const low=day.rain_snow_min_m,high=day.rain_snow_max_m;
      const altitude=value=>`${(value/1000).toFixed(1).replace('.',',')}`;
      const value=high==null?'—':altitude((low+high)/2);
      const description=high==null?'temps sec ou limite pluie-neige non renseignée':`limite pluie-neige entre ${low} et ${high} mètres`;
      const {cell,track}=dayCell(day,value,description,precip.grid);
      track.hidden=true;
      precip.grid.append(cell);
    }
    section.append(precip.block);
  }
  return section;
}
function braHistory(item,first){
  const history=item.history;
  const days=history&&[...(history.days||[]),...(history.forecast||[])];
  if(!history||!days.length)return null;
  const plot=braWindyPlot({...history,published_at:item.published_at},days);
  if(!plot)return braHistoryLegacy(item,first);
  const section=braElement('section','bra-history');
  if(first)section.id='bra-history';
  const chart=braElement('div','bra-history-chart bra-history-windy');
  chart.append(braElement('h4','','Météo du BRA'),braElement('p','bra-chart-note','Vent · météo sensible · limite pluie-neige · mer de nuages · isotherme 0 °C · risque · chute de neige'));
  const scroll=braElement('div','bra-windy-scroll');scroll.append(plot);chart.append(scroll);
  const scale=braElement('div','bra-wind-scale');scale.setAttribute('aria-label','Échelle de couleur du vent en kilomètres par heure');
  scale.append(braElement('span','','Vent (km/h)'),braElement('div','bra-wind-scale-bar'),braElement('div','bra-wind-scale-labels'));
  const ticks=scale.querySelector('.bra-wind-scale-labels');
  for(const speed of [0,20,40,60,80,100])ticks.append(braElement('span','',String(speed)));
  chart.append(scale);
  const legend=braElement('div','bra-trend-legend bra-windy-legend');
  legend.append(braElement('span','bra-legend-risk','Risque avalanche'),braElement('span','bra-legend-iso0','Isotherme 0 °C'),braElement('span','bra-legend-lpn','Limite pluie-neige'));
  chart.append(legend);section.append(chart);
  const snowpack=braSnowpackPlot(history);
  if(snowpack){const block=braElement('div','bra-history-chart bra-history-snowpack');block.append(braElement('h4','','Enneigement par versant et altitude'),braElement('p','bra-chart-note','Hauteur de neige (cm) par altitude · lignes du bas : limite d’enneigement (m)'),snowpack);section.append(block);}
  return section;
}
function renderBra(data,updatePreview=true){
  braContent.replaceChildren();
  if(updatePreview){braPreviewRisk.dataset.risk='0';braPreviewRisk.textContent='—';}
  const day=frenchDay(data.date);
  if(!data.massifs.length){
    if(updatePreview){braHead.textContent='Hors des massifs couverts';braSubhead.textContent=day;}
    braNotice('Aucun massif français couvert','La trace ne traverse pas un massif suivi par Météo-France.');return;
  }
  if(!data.bulletins.length){
    if(updatePreview){braHead.textContent='Aucun BRA pour ce jour';braSubhead.textContent=`${data.massifs.join(', ')} · ${day}`;}
    braNotice('Bulletin indisponible',`Aucun bulletin valable le ${day} pour ${data.massifs.join(', ')} dans les archives officielles. Vérifiez la date de la sortie.`);return;
  }
  const maximum=Math.max(...data.bulletins.map(item=>item.risk_max));
  if(updatePreview){
    braHead.textContent=data.bulletins.length===1?data.bulletins[0].massif:`${data.bulletins.length} massifs traversés`;
    const issued=[...new Set(data.bulletins.map(item=>item.issued_at?.slice(0,10)).filter(Boolean))];
    braSubhead.textContent=data.mode==='latest'?`Dernier bulletin · ${issued.map(frenchDay).join(' / ')}`:`${day} · Risque maximal ${maximum}/5`;
    braPreviewRisk.dataset.risk=String(maximum);braPreviewRisk.textContent=`${maximum}/5`;
  }
  for(const [index,item] of data.bulletins.entries()){
    const section=braElement('section','bra-bulletin');
    section.append(braElement('h3','',item.massif));
    const overview=braElement('div','bra-overview');
    overview.append(braRiskBadge(item.risk_max,'Indice maximal'));
    const overviewText=braElement('div','bra-overview-text');
    overviewText.append(braElement('strong','',item.risk_comment||`Risque maximal ${item.risk_max}/5`));
    overviewText.append(braElement('small','',`Valable jusqu’au ${frenchTime(item.valid_until)}`));
    overview.append(overviewText);
    const main=braElement('div','bra-main');
    const riskDetails=braElement('div','bra-risk-details');
    riskDetails.append(overview);
    if(item.risk_high&&item.altitude_m){
      const split=braElement('div','bra-altitudes');
      for(const [label,level] of [[`Sous ${metres(item.altitude_m)} m`,item.risk_low],[`Au-dessus de ${metres(item.altitude_m)} m`,item.risk_high]]){
        const band=braElement('div','bra-altitude');
        band.append(braElement('span','',label),braElement('strong','',`${level}/5`));
        split.append(band);
      }
      riskDetails.append(split);
    }
    main.append(riskDetails);
    main.append(braRose(item.aspects||[]),braFunPanel(item));section.append(main);
    const situations=braElement('div','bra-situations');
    const triggered=braTextBlock('Déclenchements par les skieurs',item.triggered);
    const natural=braTextBlock('Départs spontanés',item.natural);
    if(triggered)situations.append(triggered);
    if(natural)situations.append(natural);
    if(!triggered&&!natural){const summary=braTextBlock('Synthèse',item.summary);if(summary)situations.append(summary);}
    if(situations.childElementCount)section.append(situations);
    const source=braElement('div','bra-source-row');
    const link=braElement('a','bra-source-link',item.pdf_url?'Lire le bulletin complet · PDF ↗':'Lire le bulletin officiel · XML ↗');
    link.href=item.pdf_url||item.xml_source;link.target='_blank';link.rel='noopener';
    source.append(link);section.append(source);
    const history=braHistory(item,index===0);
    if(history)section.append(history);
    const footer=braElement('div','bra-bulletin-footer');
    footer.append(braElement('small','',`Émis le ${frenchTime(item.issued_at)}`));
    section.append(footer);
    braContent.append(section);
  }
  const missing=data.massifs.filter(name=>!data.bulletins.some(item=>item.massif===name));
  if(missing.length)braNotice('Sans bulletin valable',missing.join(', '));
  if(data.omitted_massifs?.length)braNotice('Autres massifs non consultés',data.omitted_massifs.join(', '));
}
function braLoading(title,detail){
  braHead.textContent=title;braSubhead.textContent=detail;
  braPreviewRisk.dataset.risk='0';braPreviewRisk.textContent='…';
  braContent.replaceChildren();braNotice(title,detail);
}
async function refreshBra(){
  const input=window.getSelectedBraProfile?.();
  const day=input&&(braOverrides.get(input.id)||input.date||localDay());
  const mode=input&&!braOverrides.has(input.id)&&!input.date?'latest':'dated';
  const key=input&&JSON.stringify([day,input.path,mode]);
  braCard.hidden=!input||!$('profile-athm').checked;
  if(!$('profile-athm').checked){
    clearTimeout(braTimer);braRequest?.abort();braRequest=null;braCurrent=null;
    if(braDialog.open)braDialog.close();return;
  }
  braCard.querySelector('#bra-profile-label').textContent=mode==='latest'
    ? 'Bulletin le plus récent sur la trace' : 'Bulletin à la date sélectionnée · Météo-France';
  if(key===braCurrent)return;
  braCurrent=key;
  clearTimeout(braTimer);braRequest?.abort();braRequest=null;
  if(!input){if(braDialog.open&&braDialogMode==='profile')braDialog.close();return;}
  if(braDialogMode==='profile'){
    braDate.value=day;braDate.max=localDay(2);syncBraDateButtons();
    braContext.textContent=input.title;
    braLoading('Recherche du BRA…',frenchDay(day));
  }
  const cached=braResponses.get(key);
  if(cached&&Date.now()-cached.time<(cached.data.bulletins.length?5*60*1000:60*1000)){
    if(!(braDialog.open&&braDialogMode==='latest'))renderBra(cached.data);return;
  }
  braTimer=setTimeout(async()=>{
    const controller=new AbortController();braRequest=controller;
    try{
      const response=await fetch('/bra',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({date:day,points:input.path,mode}),signal:controller.signal});
      if(!response.ok)throw Error(`HTTP ${response.status}`);
      const data=await response.json();
      if(key!==braCurrent)return;
      braResponses.set(key,{data,time:Date.now()});if(!(braDialog.open&&braDialogMode==='latest'))renderBra(data);
    }catch(error){if(error.name==='AbortError'||key!==braCurrent||(braDialog.open&&braDialogMode==='latest'))return;braLoading('Source indisponible','Impossible de consulter les bulletins Météo-France. Réessayez plus tard.');}
    finally{if(braRequest===controller)braRequest=null;}
  },300);
}
window.getPrintableBra=async profile=>{
  const day=braOverrides.get(profile.id)||profile.date||localDay();
  const mode=!braOverrides.has(profile.id)&&!profile.date?'latest':'dated';
  const key=JSON.stringify([day,profile.path,mode]);
  const cached=braResponses.get(key);
  if(cached&&Date.now()-cached.time<(cached.data.bulletins.length?5*60*1000:60*1000))return cached.data;
  const response=await fetch('/bra',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({date:day,points:profile.path,mode})});
  if(!response.ok)throw Error(`BRA indisponible (HTTP ${response.status})`);
  const data=await response.json();
  braResponses.set(key,{data,time:Date.now()});
  return data;
};
braCard.onclick=()=>{
  if(braDialog.open)return;
  restoreProfileBra();braDialogMode='profile';braDateLabel.textContent='Jour de la sortie';braDate.disabled=false;syncBraDateButtons();
  const cached=braResponses.get(braCurrent);if(cached)renderBra(cached.data);else refreshBra();
  braDialog.showModal();
};
if(!weatherBraHost){
  document.querySelector('#bra-close').onclick=()=>braDialog.close();
  braDialog.onclick=event=>{if(event.target===braDialog)braDialog.close();};
  braDialog.addEventListener('close',restoreProfileBra);
}
function syncBraDateButtons(){
  for(const button of braDateSteps){
    button.disabled=braDate.disabled||!braDate.value||(Number(button.dataset.days)<0?braDate.value<=braDate.min:braDate.value>=braDate.max);
  }
}
function shiftBraDate(days){
  if(braDate.disabled||!braDate.value)return;
  const date=new Date(`${braDate.value}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate()+days);
  const next=date.toISOString().slice(0,10);
  braDate.value=next<braDate.min?braDate.min:next>braDate.max?braDate.max:next;
  syncBraDateButtons();braDate.dispatchEvent(new Event('change',{bubbles:true}));
}
for(const button of braDateSteps)button.onclick=()=>shiftBraDate(Number(button.dataset.days));
async function loadLatestBraForDate(){
  latestDialogRequest?.abort();
  const controller=new AbortController();latestDialogRequest=controller;
  braContent.replaceChildren();braNotice('Recherche du BRA…',`${latestDialogLabel} · ${frenchDay(braDate.value)}`);
  try{
    const response=await fetch('/bra',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({date:braDate.value,points:latestDialogPoints}),signal:controller.signal});
    if(!response.ok)throw Error(`HTTP ${response.status}`);
    const data=await response.json();
    if(controller!==latestDialogRequest||braDialogMode!=='latest')return;
    braContext.textContent=`${latestDialogLabel} · ${frenchDay(data.date)}`;
    renderBra(data,false);
  }catch(error){
    if(error.name==='AbortError'||controller!==latestDialogRequest)return;
    braContent.replaceChildren();braNotice('Source indisponible','Impossible de consulter les archives Météo-France pour cette date. Réessayez plus tard.');
  }finally{if(latestDialogRequest===controller)latestDialogRequest=null;}
}
braDate.onchange=()=>{
  syncBraDateButtons();
  if(braDialogMode==='latest'){loadLatestBraForDate();return;}
  if(braDialogMode!=='profile')return;
  const input=window.getSelectedBraProfile?.();
  if(!input)return;
  braOverrides.set(input.id,braDate.value);refreshBra();
};
if(weatherBraHost){
  window.addEventListener('weatherplacechange',scheduleLatestBra);
  scheduleLatestBra();
} else {
  window.addEventListener('profileselectionchange',refreshBra);
  profileBraToggle.addEventListener('change',()=>{scheduleLatestBra();refreshBra();});
  map.on('mousemove',event=>{
    if(!profileBraToggle.checked||braDialog.open)return;
    braPointer={lat:event.latlng.lat,lon:event.latlng.lng};scheduleLatestBra();
  });
  map.on('movestart',()=>{braPointer=null;});
  map.on('moveend',scheduleLatestBra);
  map.whenReady(scheduleLatestBra);
  refreshBra();
}
