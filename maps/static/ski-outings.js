'use strict';

(() => {
  const toggle = $('ski-outings-toggle');
  const legend = $('ski-outings-legend');
  const period = $('ski-outings-period');
  const source = $('ski-outings-source');
  const status = $('ski-outings-status');
  const reload = $('ski-outings-reload');
  const sources = {
    c2c: {name:'Camptocamp', color:'#006d78'},
    skitour: {name:'Skitour', color:'#934296'},
    gulliver: {name:'Gulliver', color:'#397327'},
    gipfelbuch: {name:'Gipfelbuch', color:'#9e4428'},
    bivouak: {name:'Bivouak', color:'#2b56a0'},
    skitourenportal: {name:'Skitourenportal', color:'#9d265d'},
    onice: {name:'On-Ice', color:'#7c5a15'},
  };
  for (const [id, provider] of Object.entries(sources)) {
    source.add(new Option(provider.name, id));
    const key = document.createElement('span');
    const swatch = document.createElement('i');
    swatch.className = 'ski-outings-key';
    swatch.style.backgroundColor = provider.color;
    key.append(swatch, provider.name);
    $('ski-outings-key').append(key);
  }
  const conditions = {excellent: 'Excellentes', good: 'Bonnes', average: 'Moyennes',
    poor: 'Mauvaises', awful: 'Très mauvaises'};
  const dateFormat = new Intl.DateTimeFormat('fr-FR', {dateStyle:'medium', timeZone:'Europe/Paris'});
  const calendar = new Intl.DateTimeFormat('en-CA', {timeZone:'Europe/Paris',
    year:'numeric', month:'2-digit', day:'2-digit'});
  const markers = L.layerGroup();
  const tracks = L.layerGroup();
  const selectedTrack = L.layerGroup();
  const visibleMarkers = new Map();
  const visibleTracks = new Map();
  const requests = new Map();
  const snowRequests = new Map();
  const snowValues = new Map();
  const gradeLabels = ['1.1','1.2','1.3','2.1','2.2','2.3','3.1','3.2','3.3','4.1','4.2','4.3',
    '5.1','5.2','5.3','5.4','5.5','5.6'];
  const snowLabels = ['Mauvaise','Médiocre','Correcte','Bonne','Excellente'];
  const difficulty = rangeFilter('grade', gradeLabels);
  const skiability = rangeFilter('snow', snowLabels, ['1','2','3','4','5']);
  const validDays = [...period.options].map(option => option.value);
  const linkedDays = viewParams.get('ski_days');
  const linkedSource = viewParams.get('ski_source');
  let pendingOuting = viewParams.get('ski_outing');
  let selectedOuting = null;
  if (validDays.includes(linkedDays)) period.value = linkedDays;
  if (Object.hasOwn(sources, linkedSource)) source.value = linkedSource;
  let snapshot;
  let loading = false;
  let failed = false;
  let renderId = 0;
  let snowRenderId = 0;
  let selectionRequest = 0;

  map.createPane('skiOutingTracks');
  map.getPane('skiOutingTracks').style.zIndex = '415';
  map.createPane('skiSelectedTrack');
  map.getPane('skiSelectedTrack').style.zIndex = '450';

  function rangeFilter(name, labels, values = labels) {
    const fieldset = $('ski-' + name + '-range');
    const low = $('ski-' + name + '-min');
    const high = $('ski-' + name + '-max');
    const output = fieldset.querySelector('output');
    const last = labels.length - 1;
    const param = 'ski_' + name;
    const linked = (viewParams.get(param) || '').split(',').map(value => values.indexOf(value));
    for (const control of [low, high]) {
      control.min = '0';
      control.max = String(last);
      control.step = '1';
    }
    const valid = linked.length === 2 && linked[0] >= 0 && linked[1] >= linked[0];
    low.value = String(valid ? linked[0] : 0);
    high.value = String(valid ? linked[1] : last);
    const active = () => Number(low.value) > 0 || Number(high.value) < last;
    function update() {
      const min = Number(low.value), max = Number(high.value);
      low.setAttribute('aria-valuetext', labels[min]);
      high.setAttribute('aria-valuetext', labels[max]);
      fieldset.style.setProperty('--ski-range-low', (100 * min / last) + '%');
      fieldset.style.setProperty('--ski-range-high', (100 * max / last) + '%');
      low.style.zIndex = min === last ? '1' : '0';
      output.textContent = !active() ? 'Toutes' : min === max ? labels[min] : labels[min] + ' à ' + labels[max];
    }
    for (const control of [low, high]) {
      control.addEventListener('input', () => {
        if (Number(low.value) > Number(high.value)) control.value = control === low ? high.value : low.value;
        update();
        clearSelection();
        render();
      });
    }
    update();
    return {
      active,
      encoded: () => active() ? [values[Number(low.value)], values[Number(high.value)]].join(',') : '',
      includes: (start, end = start) => !active() || (values.indexOf(start) >= Number(low.value) &&
        values.indexOf(end) >= values.indexOf(start) && values.indexOf(end) <= Number(high.value)),
    };
  }

  function element(tag, value) {
    const node = document.createElement(tag);
    node.textContent = value;
    return node;
  }

  function link(label, url) {
    const anchor = element('a', label);
    anchor.href = url;
    anchor.target = '_blank';
    anchor.rel = 'noopener';
    return anchor;
  }

  function fetchTrack(item, topo = false) {
    const key = item.id + (topo ? '/topo' : '');
    if (requests.has(key)) return requests.get(key);
    const promise = fetch('/api/ski-outings/' + encodeURIComponent(item.id) + '/track' + (topo ? '?topo=1' : ''))
      .then(response => {
        if (response.status === 404) return null;
        if (!response.ok) throw new Error('Trace indisponible');
        return response.json();
      })
      .catch(error => {
        if (requests.get(key) === promise) requests.delete(key);
        throw error;
      });
    if (requests.size >= 48) requests.delete(requests.keys().next().value);
    requests.set(key, promise);
    return promise;
  }

  function drawTrack(item, result, topo = false, selected = false) {
    const geometry = topo ? result.geometry : {type:'FeatureCollection', features:result.geometry.coordinates.map((coordinates, index) => ({
      type:'Feature', properties:{mapTraceId:`ski-outing-${item.id}-${index}`}, geometry:{type:'LineString', coordinates},
    }))};
    const line = L.geoJSON(geometry, {
      onEachFeature:(feature, layer) => {layer.options.mapTraceId = feature.properties?.mapTraceId;},
      pane: selected ? 'skiSelectedTrack' : 'skiOutingTracks',
      style: {
        className: selected ? 'ski-outing-track ski-outing-selected' : 'ski-outing-track',
        weight: selected ? 5 : 4,
        opacity: selected ? 1 : 0.9,
        color:sources[item.source].color,
        dashArray:topo ? '7 6' : null,
      },
    });
    return line.bindPopup(() => popup(item, topo ? null : result, topo ? result : null), {maxWidth:320});
  }

  function persistOptions() {
    const url = new URL(location.href);
    const values = {ski_days: period.value, ski_source: source.value, ski_outing: selectedOuting || pendingOuting,
      ski_grade:difficulty.encoded(), ski_snow:skiability.encoded()};
    for (const [key, value] of Object.entries(values)) {
      if (toggle.checked && value && value !== 'all') url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    history.replaceState(null, '', url);
  }

  async function copyOutingLink(item) {
    const url = new URL('/', location.origin);
    const center = map.getCenter();
    url.search = new URLSearchParams({lat:center.lat.toFixed(5), lon:center.lng.toFixed(5),
      z:String(map.getZoom()), layers:'ski-outings', ski_days:period.value,
      ski_source:item.source, ski_outing:item.id});
    if (difficulty.active()) url.searchParams.set('ski_grade', difficulty.encoded());
    if (skiability.active()) url.searchParams.set('ski_snow', skiability.encoded());
    try {
      await navigator.clipboard.writeText(url.href);
      notice('Lien de la sortie copié.');
    } catch {
      window.prompt('Copier le lien de la sortie', url.href);
    }
  }

  function snowReport(item) {
    if (item.source !== 'skitour' && item.source !== 'c2c') return Promise.resolve(null);
    if (snowRequests.has(item.id)) return snowRequests.get(item.id);
    const request = fetch('/api/ski-outings/' + encodeURIComponent(item.id) + '/snow')
      .then(response => {
        if (!response.ok) throw Error('Appréciation indisponible');
        return response.json();
      }).then(data => {
        if (snowRequests.get(item.id) === request) snowValues.set(item.id, data.snow);
        return data.snow;
      }).catch(() => {
        if (snowRequests.get(item.id) === request) snowRequests.delete(item.id);
        return null;
      });
    if (snowRequests.size >= 96) {
      const oldest = snowRequests.keys().next().value;
      snowRequests.delete(oldest);
      snowValues.delete(oldest);
    }
    snowRequests.set(item.id, request);
    return request;
  }

  function applySnowBadge(item, report) {
    const badge = visibleMarkers.get(item.id)?.getElement()?.querySelector('span');
    if (!report || !badge) return;
    badge.dataset.snowIcon = report.icon;
    badge.title = report.label;
    badge.setAttribute('aria-label', [item.ski_rating, report.label].filter(Boolean).join(' · '));
  }

  async function renderSnow(items, cycle) {
    for (const item of items) {
      if (!toggle.checked || cycle !== snowRenderId) return;
      applySnowBadge(item, await snowReport(item));
    }
    if (skiability.active() && cycle === snowRenderId) render(false);
  }

  function clearSelection() {
    ++selectionRequest;
    selectedOuting = null;
    pendingOuting = null;
    selectedTrack.clearLayers();
    window.setSkiOutingProfile(null);
    persistOptions();
  }

  function showOutingTrack(item, data) {
    ++selectionRequest;
    selectedOuting = item.id;
    pendingOuting = null;
    persistOptions();
    selectedTrack.clearLayers();
    const line = drawTrack(item, data, false, true).addTo(selectedTrack);
    map.closePopup();
    closeTools();
    const segments = data.geometry.coordinates.map(segment => segment.map(([lon, lat]) => [lat, lon]));
    window.setSkiOutingProfile({...item, color:sources[item.source].color, segments,
      share:() => copyOutingLink(item), originalUrl:data.gpx_url || item.url, originalGpx:!!data.gpx_url});
    const profileRect = $('profile').getBoundingClientRect();
    const viewport = map.getSize();
    const bottom = profileRect.width > viewport.x * 0.6
      ? Math.min(viewport.y - profileRect.top + 16, viewport.y * 0.6) : 48;
    map.fitBounds(line.getBounds(), {paddingTopLeft:[48, 48], paddingBottomRight:[48, bottom], maxZoom:15});
  }

  function attribution(result) {
    const line = document.createElement('p');
    line.append(link(result.attribution, result.credit_url || result.url),
      ' · ', link(result.license, result.license_url));
    if (result.simplified) line.append(' · aperçu simplifié');
    if (result.gpx_url) line.append(' · ', link('GPX original', result.gpx_url));
    return line;
  }

  function popup(item, result = null, topo = null) {
    const node = document.createElement('div');
    node.className = 'ski-outing-popup';
    const details = [dateFormat.format(new Date(item.date + 'T12:00:00Z'))];
    if (item.ski_rating) {
      const label = item.rating_system === 'blachere' ? 'Blachère' :
        (item.rating_system === 'c2c_ski' || /^[0-9]/.test(item.ski_rating) ? 'Ski' : 'Cotation');
      details.push(label + ' ' + item.ski_rating);
    }
    if (item.labande_rating) details.push('Labande ' + item.labande_rating);
    if (Number.isFinite(item.height_diff_up)) details.push('D+ ' + item.height_diff_up + ' m');
    node.append(element('strong', item.title), element('p', details.join(' · ')));
    if (['area_centroid', 'summit_match'].includes(item.point_quality)) {
      node.append(element('p', 'Position approximative'));
    }
    if (Object.hasOwn(conditions, item.condition_rating)) {
      node.append(element('p', 'Conditions signalées · ' + conditions[item.condition_rating]));
    }
    snowReport(item).then(report => {
      applySnowBadge(item, report);
      if (report) node.querySelector('p')?.after(element('p', report.label));
    });
    if (item.url) node.append(link('Voir la sortie sur ' + sources[item.source].name, item.url));
    if (topo) node.append(element('p', 'Tracé du topo'), link('Voir le topo', topo.url), attribution(topo));
    if (result) {
      const button = element('button', 'Afficher le profil');
      button.type = 'button';
      button.className = 'ski-outing-cta';
      button.onclick = () => showOutingTrack(item, result);
      node.append(element('p', 'Trace de la sortie'), attribution(result), button);
    }
    if ((!result && !topo && item.has_track) ||
        (!topo && !item.has_track && (item.source === 'c2c' || item.topo_id))) {
      const isTopo = !item.has_track;
      const button = element('button', isTopo ? 'Afficher le tracé du topo' : 'Afficher la trace');
      button.type = 'button';
      button.className = 'ski-outing-cta';
      const report = element('p', '');
      report.setAttribute('role', 'status');
      button.addEventListener('click', async () => {
        const selection = ++selectionRequest;
        button.disabled = true;
        report.textContent = 'Chargement du tracé…';
        try {
          const data = await fetchTrack(item, isTopo);
          if (!toggle.checked || selection !== selectionRequest) return;
          if (!data) {
            report.textContent = isTopo ? 'Aucun tracé disponible pour le topo associé.' : 'Trace indisponible.';
            return;
          }
          if (!isTopo) {
            showOutingTrack(item, data);
            return;
          }
          clearSelection();
          drawTrack(item, data, true, true).addTo(selectedTrack);
          report.textContent = 'Tracé du topo affiché en pointillé.';
          node.append(link('Voir le topo', data.url));
          node.append(attribution(data));
          button.remove();
        } catch {
          report.textContent = 'Tracé temporairement indisponible.';
        } finally {
          button.disabled = false;
        }
      });
      node.append(document.createElement('br'), button, report);
    } else if (!topo && !result) {
      node.append(element('p', 'Repère de sortie'));
    }
    return node;
  }

  function makeMarker(item) {
    const badge = element('span', item.ski_rating || '•');
    badge.style.backgroundColor = sources[item.source].color;
    const width = Math.max(36, 16 + 7 * badge.textContent.length);
    const icon = L.divIcon({className: 'ski-outing-marker ski-outing-' + item.source,
      html:badge, iconSize:[width, 24], iconAnchor:[width / 2, 12], popupAnchor:[0, -13]});
    const marker = L.marker([item.point[1], item.point[0]], {
      icon, title:item.title, alt:item.title, riseOnHover:true,
    });
    return marker.bindPopup(() => popup(item), {maxWidth:320});
  }

  function cutoffDate(days) {
    const localDate = calendar.format(new Date());
    const cutoff = new Date(localDate + 'T12:00:00Z');
    cutoff.setUTCDate(cutoff.getUTCDate() - days + 1);
    return cutoff.toISOString().slice(0, 10);
  }

  async function renderTracks(items, currentRender) {
    for (let index = 0; index < items.length && currentRender === renderId; index += 3) {
      await Promise.all(items.slice(index, index + 3).map(async item => {
        try {
          const data = await fetchTrack(item);
          if (!data || currentRender !== renderId || visibleTracks.has(item.id)) return;
          visibleTracks.set(item.id, drawTrack(item, data).addTo(tracks));
        } catch { /* The marker and its source link stay available. */ }
      }));
    }
  }

  function render(refreshSnow = true) {
    const currentRender = ++renderId;
    if (!toggle.checked || !snapshot) return;
    const minDate = cutoffDate(Number(period.value));
    const bounds = map.getBounds();
    const inView = snapshot.outings.filter(item => item.date >= minDate &&
      (source.value === 'all' || source.value === item.source) &&
      item.point && bounds.contains([item.point[1], item.point[0]]));
    const zoom = map.getZoom();
    const graded = inView.filter(item => difficulty.includes(
      item.ski_rating_min || item.ski_rating, item.ski_rating_max || item.ski_rating));
    const matching = graded.filter(item => skiability.includes(String(snowValues.get(item.id)?.level)));
    const displayed = zoom >= 9 ? matching.slice(0, 65) : [];
    const markerIds = new Set(displayed.map(item => item.id));
    const candidates = zoom >= 11 ? displayed.filter(item => item.has_track).slice(0, 10) : [];
    const trackIds = new Set(candidates.map(item => item.id));
    for (const [id, marker] of visibleMarkers) {
      if (!markerIds.has(id)) {
        markers.removeLayer(marker);
        visibleMarkers.delete(id);
      }
    }
    for (const [id, track] of visibleTracks) {
      if (!trackIds.has(id)) {
        tracks.removeLayer(track);
        visibleTracks.delete(id);
      }
    }
    for (const item of displayed) {
      if (!visibleMarkers.has(item.id)) visibleMarkers.set(item.id, makeMarker(item).addTo(markers));
      applySnowBadge(item, snowValues.get(item.id));
    }
    renderTracks(candidates.filter(item => !visibleTracks.has(item.id)), currentRender);
    const center = map.getCenter();
    const eligible = (skiability.active() ? graded : displayed)
      .filter(item => item.source === 'c2c' || item.source === 'skitour')
      .map(item => ({item, distance: map.distance(center, [item.point[1], item.point[0]])}))
      .sort((a, b) => a.distance - b.distance);
    const lookupLimit = skiability.active() ? 16 : 4;
    const pending = zoom >= 11 ? eligible.slice(0, lookupLimit)
      .map(entry => entry.item).filter(item => !snowValues.has(item.id)) : [];
    if (refreshSnow !== false) {
      const cycle = ++snowRenderId;
      if (pending.length) renderSnow(pending, cycle);
    }
    const count = displayed.length;
    const countText = count ? count + ' sortie' + (count > 1 ? 's' : '') + ' sur la carte.' : 'Aucune sortie sur cette vue.';
    const overview = zoom < 9 ? 'Zoomez sur un massif pour voir les sorties.' :
      countText + (matching.length > count ? ' Zoomez pour affiner.' : '') +
      (count && zoom < 11 ? ' Zoomez pour afficher les traces.' : '') +
      (period.value === '1' ? ' Sorties datées d’aujourd’hui.' : '');
    const snowStatus = !skiability.active() ? '' : zoom < 11 && eligible.length ?
      'Zoomez sur le massif pour vérifier la skiabilité.' :
      refreshSnow !== false && pending.length ? 'Lecture des appréciations…' :
      eligible.length > lookupLimit && eligible.slice(lookupLimit).some(entry => !snowValues.has(entry.item.id))
        ? 'Zoomer permet de vérifier davantage de sorties.' : pending.length ?
          'Certaines appréciations restent indisponibles.' : '';
    const states = Object.entries(snapshot.sources).filter(([id]) => source.value === 'all' || source.value === id);
    const health = states.flatMap(([id, state]) => {
      const name = sources[id].name;
      if (state.unavailable) return [name + ' · indisponible.'];
      if (state.stale) return [name + ' · cache ancien.'];
      if (state.upstream_status && state.upstream_status !== 'ok') {
        return [name + (state.upstream_status === 'degraded' ? ' · collecte partielle.' : ' · collecte indisponible.')];
      }
      return [];
    });
    const fetched = Math.max(0, ...states.map(([, state]) => state.fetched_at || 0));
    const freshness = fetched ? 'Catalogue actualisé le ' +
      new Date(fetched * 1000).toLocaleString('fr-FR', {timeZone:'Europe/Paris'}) + '.' : '';
    status.textContent = [failed ? 'Actualisation indisponible.' : '', overview, snowStatus, ...health, freshness]
      .filter(Boolean).join(' ');
  }

  async function load() {
    if (loading) return;
    loading = true;
    reload.disabled = true;
    if (!snapshot) status.textContent = 'Recherche des sorties…';
    try {
      const response = await fetch('/api/ski-outings', {cache:'no-store'});
      if (!response.ok) throw new Error('Sources indisponibles');
      const data = await response.json();
      if (!Array.isArray(data.outings)) throw new Error('Catalogue invalide');
      if (snapshot && Object.entries(data.sources).some(([id, state]) =>
        state.fetched_at !== snapshot.sources[id]?.fetched_at)) {
        markers.clearLayers();
        tracks.clearLayers();
        visibleMarkers.clear();
        visibleTracks.clear();
        requests.clear();
        snowRequests.clear();
        snowValues.clear();
      }
      snapshot = data;
      failed = false;
      render();
      if (pendingOuting && toggle.checked) {
        const requested = pendingOuting;
        const item = data.outings.find(outing => outing.id === requested && outing.has_track);
        try {
          const track = item ? await fetchTrack(item) : null;
          if (!toggle.checked || pendingOuting !== requested) return;
          if (track) showOutingTrack(item, track);
          else {
            pendingOuting = null;
            persistOptions();
            notice('La trace de cette sortie est indisponible dans le catalogue récent.');
          }
        } catch {
          notice('Impossible de charger la trace liée.');
        }
      }
    } catch {
      failed = true;
      if (snapshot) render();
      else status.textContent = 'Sorties indisponibles. Réessayez avec « Actualiser ».';
    } finally {
      loading = false;
      reload.disabled = false;
    }
  }

  toggle.addEventListener('change', () => {
    legend.hidden = !toggle.checked;
    persistOptions();
    if (toggle.checked) {
      tracks.addTo(map);
      markers.addTo(map);
      selectedTrack.addTo(map);
      render();
      load();
    } else {
      ++renderId;
      ++snowRenderId;
      clearSelection();
      map.removeLayer(selectedTrack);
      map.removeLayer(tracks);
      map.removeLayer(markers);
    }
  });
  for (const filter of [period, source]) filter.addEventListener('change', () => {
    clearSelection();
    render();
  });
  map.on('moveend', render);
  reload.addEventListener('click', load);
  setInterval(() => { if (toggle.checked) load(); }, 5 * 60 * 1000);
  if (toggle.checked || pendingOuting) {
    toggle.checked = true;
    toggle.dispatchEvent(new Event('change', {bubbles:true}));
  }
})();
