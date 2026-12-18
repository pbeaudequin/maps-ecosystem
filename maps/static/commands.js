'use strict';

// Commands reuse the map controls; descriptions and shortcut help share this registry.
(() => {
  const byId = id => document.getElementById(id);
  const click = id => () => byId(id).click();
  const editing = () => !byId('trace-toolbar').hidden;
  const normalize = value => value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const commandKey = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘K' : 'Ctrl+K';
  let bera = {description: 'Recherche du bulletin au centre de la carte…', disabled: true};
  let beraRequest;
  const weatherLink = byId('weather-nav');
  const weather = {id:'weather', group:'Navigation', title:'Météo', description:'Consulter les précipitations et les prévisions par lieu.', keywords:'pluie neige radar precipitation', run:()=>weatherLink.click()};
  const horizonLink = byId('horizon-nav');
  const commands = [
    ...(weatherLink ? [weather] : []),
    ...(horizonLink ? [{id:'horizon', group:'Navigation', title:'Ouvrir Horizon', description:'Afficher le panorama du relief au centre de la carte.', keywords:'panorama relief sommets peakfinder', run:()=>horizonLink.click()}] : []),
    {id:'place', group:'Navigation', title:'Rechercher un lieu', description:'Trouver une ville, un sommet ou un refuge.', keywords:'ville sommet refuge adresse', shortcut:'/', run:openPlaceSearch},
    {id:'locate', group:'Navigation', title:'Me localiser', description:'Centrer la carte sur ma position, après autorisation du navigateur.', keywords:'gps position', run:click('locate')},
    {id:'north', group:'Navigation', title:'Orienter au nord', description:'Ramener le nord en haut de la carte.', run:click('north')},
    {id:'share', group:'Navigation', title:'Copier le lien de cette vue', description:'Copier le lien avec la vue et les éléments partageables de la carte.', keywords:'partager url', run:click('share-view')},
    {id:'draw', group:'Traces', title:'Dessiner une nouvelle trace', description:'Créer un itinéraire en suivant les chemins ; conserver le brouillon précédent.', keywords:'itineraire chemin parcours', shortcut:'W', shortcutDescription:'Commencer une trace ; pendant le dessin, confirmer le prochain point.', disabled:editing, run:click('trace-new')},
    {id:'finish', group:'Traces', title:'Terminer la trace', description:'Arrêter le dessin et conserver les points placés.', visible:editing, run:click('trace-done')},
    {id:'undo', group:'Traces', title:'Annuler le dernier point', description:'Annuler la dernière modification de la trace.', visible:editing, disabled:()=>byId('trace-undo').disabled, run:click('trace-undo')},
    {id:'import', group:'Traces', title:'Importer un GPX', description:'Ouvrir un fichier et afficher sa trace sur la carte.', keywords:'charger fichier itineraire', run:click('gpx')},
    {id:'export', group:'Traces', title:'Exporter la trace en GPX', description:()=>byId('trace-export').disabled?'Aucune trace exportable : placez au moins deux points.':'Télécharger la trace en cours au format GPX.', disabled:()=>byId('trace-export').disabled, keywords:'telecharger fichier itineraire', run:click('trace-export')},
    {id:'layers', group:'Calques', title:'Ouvrir les calques', description:'Choisir les informations affichées sur la carte.', shortcut:'C', run:()=>tab('layers')},
    ...[
      ['athm', 'le terrain avalancheux', 'Terrain statique ATHM, indépendant du risque du jour.', 'avalanche athm'],
      ['radar', 'la pluie observée', 'Observations radar et cumuls des précipitations.', 'meteo precipitation radar'],
      ['avalanches', 'les avalanches observées', 'Signalements Data-Avalanche ; leur absence ne signifie pas absence de danger.', 'data avalanche'],
      ['solar', 'les ombres du relief', 'Calculer les ombres du soleil selon la date et l’heure.', 'ombre ombres soleil solaire shadow'],
    ].filter(([id])=>byId(`${id}-toggle`)).map(([id, label, description, keywords])=>({
      id, group:'Calques', title:()=>`${byId(`${id}-toggle`).checked?'Masquer':'Afficher'} ${label}`,
      description, keywords, state:()=>byId(`${id}-toggle`).checked?'Activé':'Désactivé', run:click(`${id}-toggle`),
    })),
    {id:'bera', group:'Bulletins', title:'Ouvrir le BERA PDF de cette zone', description:()=>bera.description, keywords:'bra bulletin avalanche massif meteo france', disabled:()=>bera.disabled, run:()=>window.open(bera.url, '_blank', 'noopener')},
    {id:'shortcuts', group:'Aide', title:'Afficher les raccourcis clavier', description:'Retrouver les principales commandes de navigation et de dessin.', shortcut:'?', run:()=>openDialog(help)},
    {id:'palette', group:'Commandes', title:'Ouvrir la palette de commandes', shortcut:commandKey, helpOnly:true},
    {id:'pan', group:'Navigation', title:'Déplacer la carte', shortcut:'↑ ↓ ← →', helpOnly:true},
    {id:'pivot-3d', group:'Navigation', title:'Choisir le pivot en 3D', shortcut:'@', helpOnly:true},
    {id:'rotate-3d', group:'Navigation', title:'Tourner et incliner la vue 3D (activation automatique)', shortcut:'⌘ + glisser', helpOnly:true},
    {id:'pan-fast', group:'Navigation', title:'Déplacer la carte plus rapidement', shortcut:'Maj + flèches', helpOnly:true},
    {id:'pan-half-view', group:'Navigation', title:'Déplacer la carte d’une demi-vue', shortcut:'⌘ + Maj + flèches', helpOnly:true},
    {id:'box', group:'Navigation', title:'Zoomer sur un rectangle', shortcut:'Maj + glisser', helpOnly:true},
    {id:'escape', group:'Traces', title:'Fermer la fenêtre active ; sur la carte, annuler le placement ou terminer le dessin', shortcut:'Échap', helpOnly:true},
  ];
  const value = field => typeof field === 'function' ? field() : field;
  const make = (tag, className, text) => {
    const element=document.createElement(tag);
    element.className=className;
    if(text!==undefined)element.textContent=text;
    return element;
  };
  const palette=make('dialog','command-modal');
  palette.id='command-dialog';palette.setAttribute('aria-labelledby','command-title');
  palette.innerHTML='<div class="command-heading"><h2 id="command-title">Commandes</h2><button type="button" aria-label="Fermer les commandes">×</button></div><label class="command-label" for="command-query">Rechercher une action</label><input id="command-query" type="search" placeholder="Lieu, trace, calque, BERA…" autocomplete="off" role="combobox" aria-autocomplete="list" aria-expanded="true" aria-controls="command-results"><div id="command-results" role="listbox" aria-label="Actions disponibles"></div><p id="command-empty" role="status" hidden>Aucune commande trouvée. Essayez « GPX », « pluie » ou « lieu ».</p><p class="command-footer">↑↓ Naviguer · Entrée Exécuter · Échap Fermer</p>';
  const help=make('dialog','command-modal');
  help.id='shortcuts-dialog';help.setAttribute('aria-labelledby','shortcuts-title');
  help.innerHTML='<div class="command-heading"><h2 id="shortcuts-title">Raccourcis clavier</h2><button type="button" aria-label="Fermer les raccourcis">×</button></div><p class="command-intro">Les touches simples s’appliquent hors des champs de saisie.</p><div id="shortcuts-list"></div>';
  document.body.append(palette,help);
  for(const group of ['Commandes','Navigation','Traces','Calques','Aide']){
    const entries=commands.filter(command=>command.group===group&&command.shortcut);
    if(!entries.length)continue;
    byId('shortcuts-list').append(make('h3','command-group',group));
    for(const command of entries){
      const row=make('div','shortcut-row');
      row.append(make('span','',command.shortcutDescription||value(command.title)),make('kbd','',command.shortcut));
      byId('shortcuts-list').append(row);
    }
  }
  let returnFocus, active=0, matches=[];
  const query=byId('command-query'), results=byId('command-results');
  function restoreFocus(){
    const target=returnFocus?.isConnected&&!returnFocus.closest('[hidden]')?returnFocus:map.getContainer();
    target.focus({preventScroll:true});
  }
  function closeDialog(dialog,restore=true){
    if(!dialog.open)return;
    dialog.close();
    if(dialog===palette){beraRequest?.abort();beraRequest=null;}
    if(restore)restoreFocus();
  }
  function openDialog(dialog){
    if(!palette.open&&!help.open)returnFocus=document.activeElement;
    closeDialog(dialog===palette?help:palette,false);
    closePlaceSearch();
    if(!dialog.open)dialog.showModal();
    if(dialog===palette){query.value='';active=0;render();query.focus();loadBera();}
    else help.querySelector('button').focus();
  }
  function select(index){
    active=index;
    [...results.querySelectorAll('[role=option]')].forEach((row,i)=>row.setAttribute('aria-selected',String(i===active)));
    const selected=results.querySelectorAll('[role=option]')[active];
    if(selected){query.setAttribute('aria-activedescendant',selected.id);selected.scrollIntoView({block:'nearest'});}
    else query.removeAttribute('aria-activedescendant');
  }
  function execute(command){
    if(value(command.disabled))return;
    closeDialog(palette);
    command.run();
  }
  function render(){
    const terms=normalize(query.value).trim().split(/\s+/).filter(Boolean);
    matches=commands.filter(command=>!command.helpOnly&&(!command.visible||command.visible())&&terms.every(term=>normalize([value(command.title),value(command.description),command.keywords||''].join(' ')).includes(term)));
    results.replaceChildren();
    let group;
    for(const [index,command] of matches.entries()){
      if(command.group!==group){group=command.group;const heading=make('div','command-group',group);heading.setAttribute('role','presentation');results.append(heading);}
      const row=make('div','command-option');row.id=`command-${command.id}`;row.setAttribute('role','option');
      row.setAttribute('aria-label',value(command.title));row.setAttribute('aria-disabled',String(!!value(command.disabled)));
      const copy=make('div','command-copy');
      copy.append(make('strong','',value(command.title)),make('span','command-description',value(command.description)));
      row.append(copy);
      if(command.shortcut||command.state)row.append(make('kbd','',command.shortcut||command.state()));
      row.addEventListener('pointermove',()=>select(index));
      row.addEventListener('click',()=>execute(command));
      results.append(row);
    }
    byId('command-empty').hidden=!!matches.length;
    select(Math.min(active,Math.max(0,matches.length-1)));
  }
  async function loadBera(){
    beraRequest?.abort();
    const controller=new AbortController();beraRequest=controller;
    bera={description:'Recherche du bulletin au centre de la carte…',disabled:true};render();
    const center=map.getCenter();
    try{
      const response=await fetch(`/bra/latest?${new URLSearchParams({lat:center.lat,lon:center.lng})}`,{signal:controller.signal});
      if(!response.ok)throw Error('Bulletin indisponible');
      const data=await response.json();
      if(controller!==beraRequest||!palette.open)return;
      const pdf=data.bulletin?.pdf_url;
      const validPdf=typeof pdf==='string'&&(
        /^\/bra\/source\/(?:live\/[0-9]{1,2}\/[0-9]{14}|20\d\d\/(0[1-9]|1[0-2])\/[0-3]\d\/pdf\/[A-Za-z0-9%._-]+)\.pdf$/.test(pdf)||
        /^https:\/\/bollettini\.aineva\.it\/albina_files\/(20\d\d-[01]\d-[0-3]\d)\/\1_IT-(?:21|23|25|32-BZ|32-TN|34|36|57)_fr\.pdf$/.test(pdf)
      );
      const validDay=data.bulletin?.valid_from||data.bulletin?.valid_until;
      bera={url:validPdf?pdf:null,disabled:!validPdf,description:validPdf?`${data.massif} · dernier bulletin disponible${validDay?' · valable le '+validDay.slice(0,10).split('-').reverse().join('/'):''}. Ouvrir le PDF dans un nouvel onglet.`:data.massif?`${data.massif} · aucun PDF disponible.`:'Hors des zones couvertes au centre de la carte.'};
    }catch(error){
      if(controller!==beraRequest||error.name==='AbortError')return;
      bera={description:'Bulletin indisponible. Rouvrez les commandes pour réessayer.',disabled:true};
    }
    if(controller===beraRequest&&palette.open)render();
  }
  query.addEventListener('input',()=>{active=0;render();});
  for(const dialog of [palette,help]){
    dialog.querySelector('button').onclick=()=>closeDialog(dialog);
    dialog.addEventListener('cancel',event=>{event.preventDefault();closeDialog(dialog);});
    dialog.addEventListener('click',event=>{
      const rect=dialog.getBoundingClientRect();
      if(event.target===dialog&&(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom))closeDialog(dialog);
    });
  }
  const controls=make('div','command-menu');
  for(const [id,label,dialog,shortcut] of [['commands-toggle','Commandes',palette,commandKey],['shortcuts-toggle','Raccourcis clavier',help,'?']]){
    const button=make('button','',label);button.type='button';button.id=id;button.setAttribute('aria-haspopup','dialog');
    button.append(make('kbd','',shortcut));button.onclick=()=>openDialog(dialog);controls.append(button);
  }
  if(weatherLink){
    const link=make('a','',weather.title);
    link.href=weatherLink.href;
    controls.prepend(link);
  }
  byId('panel').append(controls);
  map.on('moveend',()=>{if(palette.open)loadBera();});
  window.addEventListener('tracechange',()=>{if(palette.open)render();});
  // Capture prevents existing map shortcuts (notably Escape/W) from reaching the editor.
  document.addEventListener('keydown',event=>{
    if(event.isComposing)return;
    const toggle=(event.metaKey||event.ctrlKey)&&!event.altKey&&!event.shiftKey&&event.key.toLowerCase()==='k';
    if(toggle&&!event.repeat){event.preventDefault();event.stopImmediatePropagation();if(palette.open)closeDialog(palette);else openDialog(palette);return;}
    const current=palette.open?palette:help.open?help:null;
    if(current){
      event.stopImmediatePropagation();
      if(event.key==='Escape'){event.preventDefault();closeDialog(current);}
      else if(event.key==='Tab'){
        const focusable=[...current.querySelectorAll('button,input')].filter(element=>!element.disabled);
        const index=focusable.indexOf(document.activeElement);
        event.preventDefault();focusable[(index+(event.shiftKey?-1:1)+focusable.length)%focusable.length].focus();
      }
      else if(current===palette&&!event.metaKey&&!event.ctrlKey&&!event.altKey){
        if(['ArrowDown','ArrowUp'].includes(event.key)){event.preventDefault();if(matches.length)select((active+(event.key==='ArrowDown'?1:-1)+matches.length)%matches.length);}
        else if(event.key==='Enter'&&event.target===query){event.preventDefault();if(matches[active])execute(matches[active]);}
      }
      return;
    }
    if(event.key!=='?'||event.repeat||event.metaKey||event.ctrlKey||event.altKey||event.target.isContentEditable||event.target.closest?.('input,textarea,select')||document.querySelector('dialog[open]'))return;
    event.preventDefault();event.stopImmediatePropagation();openDialog(help);
  },true);
})();
