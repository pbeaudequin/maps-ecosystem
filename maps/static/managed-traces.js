'use strict';

const savedServerSection=document.createElement('section');
savedServerSection.className='server-traces';
savedServerSection.innerHTML='<h2>Traces enregistrées</h2><p class="footnote">Enregistrées sur le serveur.</p><div class="server-traces-list" role="list"></div>';
document.querySelector('[data-section="tracks"] #track-list').before(savedServerSection);
const serverTraceList=savedServerSection.querySelector('.server-traces-list');

function traceButton(label,action){const button=document.createElement('button');button.type='button';button.textContent=label;button.onclick=action;return button;}
function renderServerTraces(items){
  serverTraceList.replaceChildren();
  for(const item of items){
    const row=document.createElement('article');row.className='server-trace-entry';row.setAttribute('role','listitem');
    const title=document.createElement('strong');title.textContent=item.name;
    const meta=document.createElement('small');meta.textContent=`${(item.distance_m/1000).toFixed(1)} km · v${item.revision}`;
    const actions=document.createElement('div');actions.className='server-trace-actions';
    actions.append(traceButton('Ouvrir',()=>openServerTrace(item).catch(error=>notice(error.message))));
    actions.append(traceButton('Annoter',async()=>{try{await openServerTrace(item);await window.openTraceAnnotations(item);}catch(error){notice(error.message);}}));
    const download=document.createElement('a');download.href=item.kind==='imported_gpx'?`/api/imports/${encodeURIComponent(item.id)}/gpx`:`/api/traces/${encodeURIComponent(item.id)}/gpx`;download.textContent='GPX';download.setAttribute('download','');
    actions.append(download,traceButton('Supprimer',async()=>{
      if(!confirm(`Supprimer définitivement « ${item.name} » ?`))return;
      const response=await fetch(`/api/traces/${encodeURIComponent(item.id)}`,{method:'DELETE'});
      if(response.ok)await refreshServerTraces();
      else notice('Suppression impossible.');
    }));
    row.append(title,meta,actions);serverTraceList.append(row);
  }
  if(!items.length){const empty=document.createElement('p');empty.className='footnote';empty.textContent='Aucune trace enregistrée.';serverTraceList.append(empty);}
}
async function refreshServerTraces(){
  const response=await fetch('/api/traces');
  if(!response.ok)throw Error('Liste des traces indisponible.');
  const data=await response.json();renderServerTraces(data.traces||[]);
}
async function openServerTrace(record){
  if(typeof record==='string'){
    const response=await fetch(`/api/traces/${encodeURIComponent(record)}/preview`);
    if(!response.ok)throw Error('Trace enregistrée indisponible.');
    record={...await response.json(),id:record};
  }
  if(record.kind==='imported_gpx')await window.openSavedGpx(record);
  else if(await window.loadManagedTrace(record.id)){
    closeTools();
    const bounds=traceLine.getBounds();
    if(bounds.isValid())map.fitBounds(bounds,{padding:[60,60],maxZoom:15});
  }
}
window.addEventListener('managedtraceschange',()=>refreshServerTraces().catch(error=>notice(error.message)));
refreshServerTraces().catch(()=>{const message=document.createElement('p');message.className='footnote';message.textContent='Stockage serveur indisponible.';serverTraceList.replaceChildren(message);});

const requestedTrace=new URLSearchParams(location.search).get('trace');
if(requestedTrace&&/^[A-Za-z0-9_-]{22}$/.test(requestedTrace))openServerTrace(requestedTrace).catch(error=>notice(error.message));
