'use strict';

function shareGeometry(points,maxPoints=200){
  const distinct=points.filter((point,index)=>!index||point[0]!==points[index-1][0]||point[1]!==points[index-1][1]);
  if(distinct.length<=maxPoints)return distinct;
  const projected=distinct.map(point=>map.project(point,15));
  let tolerance=.5,result;
  do{result=L.LineUtil.simplify(projected,tolerance);tolerance*=2;}while(result.length>maxPoints);
  return result.map(point=>{const position=map.unproject(point,15);return [Number(position.lat.toFixed(5)),Number(position.lng.toFixed(5))];});
}

function courseShareUrl(profile,traceId){
  return new URL(`/api/traces/${encodeURIComponent(traceId)}/gpx`,location.origin).href;
}

function coursePrintDocument(profile,bra,shareUrl,annotations=null){
  const data=JSON.stringify({profile,bra,shareUrl,annotations}).replaceAll('<','\\u003c').replaceAll('\u2028','\\u2028').replaceAll('\u2029','\\u2029');
  return `<!doctype html><html lang="fr"><head><meta charset="utf-8"><base href="${location.origin}/"><meta name="viewport" content="width=device-width,initial-scale=1"><title></title><link rel="stylesheet" href="/assets/vendor/leaflet.css"><link rel="stylesheet" href="/assets/course-print.css?v=20261030-import-pdf-1"></head><body><div id="loading" role="status">Préparation du document…</div><div id="pdf-editor" hidden><label>Titre <input id="edit-title" type="text" maxlength="100"></label><label>Notes de course <textarea id="edit-notes" rows="2" maxlength="2000" placeholder="Notes à ajouter au topo"></textarea></label><button id="download-pdf" type="button">Télécharger le PDF</button></div><script id="course-data" type="application/json">${data}</script><main id="document" hidden><section class="sheet cover"><header><h1 id="course-title"></h1><div id="metrics" class="metrics"></div></header><div id="print-map" role="img" aria-label="Carte de la trace"><span class="map-legend">PENTES IGN</span></div><footer>Carte topographique et pente IGN · Trace affichée dans Maps</footer></section><section class="sheet details"><h2>Relief et conditions</h2><div id="course-notes" class="course-notes" hidden><h2>Notes de course</h2><p id="course-notes-text"></p></div><div class="profile-card"><div id="profile-metrics" class="metrics"></div><svg id="profile-chart" viewBox="0 0 900 240" role="img" aria-label="Profil d’altitude, pente de la trace et classes ATHM"></svg><div id="profile-chart-legend" class="profile-chart-legend"></div></div><section id="bra-card" class="bra-card"><h2>Bulletin d’estimation du risque d’avalanche</h2><div id="bra-copy"></div></section><section id="share-card" class="share-card"><img id="share-qr" alt="QR code : scanner pour télécharger directement le fichier GPX"><div><strong>Scanner pour télécharger le GPX</strong><a id="share-link"></a><small>Le QR code permet de télécharger publiquement la dernière révision GPX de cette trace. Toute personne ayant le lien peut la télécharger.</small></div></section><footer class="credits">Fond : © IGN · IGM/Istat · © swisstopo · basemap.at · Sorbetto / OpenStreetMap contributors · Pentes : IGN · BRA : Météo-France.</footer></section></main><script src="/assets/vendor/leaflet.js"></script><script src="/assets/vendor/html2pdf.bundle.min.js"></script><script src="/assets/course-print-view.js?v=20261030-import-pdf-1"></script></body></html>`;
}

async function printCourse(profileId){
  const printWindow=window.open('about:blank','_blank');
  if(!printWindow){notice('Autorisez l’ouverture de la fenêtre pour générer le PDF.');return;}
  let documentHtml=null;
  const render=()=>{
    if(!documentHtml||printWindow.closed)return;
    const url=URL.createObjectURL(new Blob([documentHtml],{type:'text/html'}));
    printWindow.addEventListener('load',()=>URL.revokeObjectURL(url),{once:true});
    printWindow.location.replace(url);
  };
  let profile,shareUrl=null,annotations=null,traceId=null;
  try{
    profile=await window.getPrintableProfile(profileId);
    const current=window.currentMapTrace();
    if(profileId===current.id&&current.save){
      const saved=await current.save();traceId=saved.id;shareUrl=courseShareUrl(profile,saved.id);
    }else if(!(window.getImportedProfiles?.()||[]).some(item=>item.id===profileId)){
      throw Error('Trace indisponible pour le PDF.');
    }
    const imported=(window.getImportedProfiles?.()||[]).find(item=>item.id===profileId);
    traceId=traceId||imported?.cloud?.id;
    if(traceId)annotations=await window.getTraceAnnotationsForPrint(traceId);
  }
  catch(error){printWindow.close();notice(error.message);return;}
  window.getPrintableBra(profile).catch(error=>({date:profile.date||new Date().toISOString().slice(0,10),massifs:[],bulletins:[],error:error.message})).then(bra=>{
    if(printWindow.closed)return;
    documentHtml=coursePrintDocument(profile,bra,shareUrl,annotations);render();
  });
}

window.printCourse=printCourse;
