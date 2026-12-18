(() => {
  const toggle = $('vigilance-toggle');
  const legend = $('vigilance-legend');
  const warning = $('map-vigilance');
  const status = document.createElement('p');
  status.id = 'vigilance-status';
  status.setAttribute('role', 'status');
  status.textContent = 'Chargement des vigilances…';
  legend.append(status);

  const pane = map.createPane('vigilancePane');
  pane.style.zIndex = 305;
  let data = null;
  let layer = null;
  let request = null;
  const colors = {vert:'#5ebc76', jaune:'#ffeb3b', orange:'#ff9800', rouge:'#e53935'};

  function pointInRing(point, ring) {
    let inside = false;
    for (let i=0,j=ring.length-1;i<ring.length;j=i++) {
      const [xi,yi]=ring[i], [xj,yj]=ring[j];
      if (((yi>point.lat)!==(yj>point.lat)) &&
          point.lng < (xj-xi)*(point.lat-yi)/(yj-yi)+xi) inside=!inside;
    }
    return inside;
  }
  function pointInPolygon(point, rings) {
    return !!rings.length && pointInRing(point,rings[0]) &&
      !rings.slice(1).some(ring=>pointInRing(point,ring));
  }
  function contains(feature, point) {
    const geometry=feature.geometry;
    if (!geometry) return false;
    if (geometry.type==='Polygon') return pointInPolygon(point,geometry.coordinates);
    if (geometry.type==='MultiPolygon') return geometry.coordinates.some(poly=>pointInPolygon(point,poly));
    return false;
  }
  function departmentAt(point) {
    return data?.features.find(feature=>contains(feature,point)) || null;
  }
  function updateWarning() {
    if (!data || !toggle.checked) { warning.hidden=true; return; }
    const feature=departmentAt(map.getCenter());
    const props=feature?.properties;
    const hazards=(props?.hazards||[]).filter(item=>Number(item.color_id)>1);
    if (!hazards.length) { warning.hidden=true; return; }
    const level=hazards.reduce((best,item)=>Number(item.color_id)>Number(best.color_id)?item:best,hazards[0]);
    const color=level.color || props.color || 'jaune';
    const time=value=>new Date(value).toLocaleTimeString('fr-FR',{hour:'2-digit',minute:'2-digit'});
    warning.dataset.level=color;
    warning.replaceChildren();
    const title=document.createElement('div');
    title.className='vigilance-warning-title';
    title.textContent='⚠ Vigilance '+color+' · '+props.name;
    const list=document.createElement('ul');
    list.className='vigilance-warning-list';
    hazards.forEach(item=>{
      const row=document.createElement('li');
      row.textContent=item.name+' · '+item.color+' · '+time(item.begin_time)+'–'+time(item.end_time);
      list.append(row);
    });
    warning.append(title,list);
    if (data.cache?.stale) {
      const age=document.createElement('p');
      age.textContent='Dernière version conservée · cache de '+Math.floor(data.cache.age_seconds/60)+' min.';
      warning.append(age);
    }
    if (props.bulletin?.length) {
      const heading=document.createElement('strong');
      heading.className='vigilance-bulletin-heading';
      heading.textContent='Bulletin Météo-France';
      const paragraphs=document.createElement('div');
      paragraphs.className='vigilance-bulletin';
      props.bulletin.forEach(value=>{const p=document.createElement('p');p.textContent=value;paragraphs.append(p);});
      warning.append(heading,paragraphs);
    }
    const link=document.createElement('a');
    link.className='vigilance-official-link';
    link.href=props.official_url;
    link.target='_blank';
    link.rel='noopener';
    link.textContent='Bulletin officiel Météo-France ↗';
    warning.append(link);
    warning.hidden=false;
  }

  function showLayer() {
    if (!data || !toggle.checked) return;
    if (!layer) {
      layer=L.geoJSON(data,{
        pane:'vigilancePane',
        style:feature=>{
          const color=colors[feature.properties.color]||colors.vert;
          return {color:'#273a30',weight:.7,opacity:.75,fillColor:color,
            fillOpacity:feature.properties.color_id===1?.035:.28};
        },
        onEachFeature:(feature,vector)=>{
          const p=feature.properties;
          if (p.color_id<=1) return;
          const content=document.createElement('div');
          const title=document.createElement('strong');
          title.textContent=p.name;
          content.append(title);
          const hazards=p.hazards||[];
          const detail=document.createElement('div');
          detail.textContent=(hazards.length
            ? hazards.map(item=>item.name+' · '+item.color).join(' / ')
            : 'Vigilance '+p.color+' (maximum du jour)')+' ↗';
          content.append(detail);
          vector.bindTooltip(content,{className:'vigilance-tooltip',direction:'auto'});
          vector.on('click',()=>window.open(p.official_url,'_blank','noopener,noreferrer'));

        }
      });
    }
    layer.addTo(map);
  }
  async function load() {
    request?.abort();
    request=new AbortController();
    try {
      const response=await fetch('/vigilance',{signal:request.signal,cache:'no-store'});
      if (!response.ok) throw new Error('HTTP '+response.status);
      const result=await response.json();
      if (result.type!=='FeatureCollection'||!Array.isArray(result.features)) throw new Error('GeoJSON invalide');
      data=result;
      if (layer) map.removeLayer(layer);
      layer=null;
      if (toggle.checked) showLayer();
      const active=result.features.filter(f=>f.properties.color_id>1).length;
      status.textContent=active+' département'+(active>1?'s':'')+' en vigilance · produit Météo-France du '+new Date(result.updated_at).toLocaleString('fr-FR',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
      if (result.cache?.stale) status.textContent+=' · Cache ancien ('+Math.floor(result.cache.age_seconds/60)+' min), actualisation à la demande.';
      updateWarning();
    } catch(error) {
      if (error.name==='AbortError') return;
      status.textContent='Données de vigilance temporairement indisponibles.';
      if (data) { status.textContent+=' Dernière version conservée.'; return; }
      if (toggle.checked) {
        toggle.checked=false;
        legend.hidden=true;
      }
      warning.hidden=true;
    }
  }
  toggle.addEventListener('change',()=>{
    legend.hidden=!toggle.checked;
    if (toggle.checked) {
      if (data) showLayer();
      load();
    } else {
      request?.abort();
      if (layer) map.removeLayer(layer);
      warning.hidden=true;
    }
  });
  map.on('moveend',updateWarning);
})();
