'use strict';

(() => {
  const toggle = document.getElementById('ski-archive-toggle');
  const panel = document.getElementById('ski-archive-legend');
  const period = document.getElementById('ski-archive-period');
  const region = document.getElementById('ski-archive-region');
  const status = document.getElementById('ski-archive-status');
  const grades = ['1.1','1.2','1.3','2.1','2.2','2.3','3.1','3.2','3.3','4.1','4.2','4.3','5.1','5.2','5.3','5.4','5.5','5.6'];
  const low = document.getElementById('ski-archive-grade-min');
  const high = document.getElementById('ski-archive-grade-max');
  const output = document.querySelector('#ski-archive-grade-range output');
  const gainRange = document.getElementById('ski-archive-gain-range');
  const gainLow = document.getElementById('ski-archive-gain-min');
  const gainHigh = document.getElementById('ski-archive-gain-max');
  const gainLimit = Number(gainHigh.max);
  const cached = new Map();
  const params = new URLSearchParams(location.search);
  const regionBounds = {
    aravis: [[45.70, 6.28], [46.09, 6.65]],
    mercantour: [[43.60, 6.40], [44.50, 7.80]],
  };
  const regionFromUrl = ['aravis', 'mercantour'].includes(params.get('ski_archive_region'));
  let regionPinned = regionFromUrl;
  function regionAt(center) {
    return Object.entries(regionBounds).find(([, bounds]) =>
      center.lat >= bounds[0][0] && center.lat <= bounds[1][0] &&
      center.lng >= bounds[0][1] && center.lng <= bounds[1][1])?.[0];
  }
  if (regionFromUrl) region.value = params.get('ski_archive_region');
  else if (regionAt(map.getCenter())) region.value = regionAt(map.getCenter());
  const periodValue = params.get('ski_archive_months');
  if (['12','24'].includes(periodValue)) period.value = periodValue;
  low.min = high.min = '0';
  low.max = high.max = String(grades.length - 1);
  const lowGrade = params.get('ski_archive_grade_min');
  const highGrade = params.get('ski_archive_grade_max');
  low.value = String(Math.max(0, lowGrade ? grades.indexOf(lowGrade) : 0));
  high.value = String(Math.max(Number(low.value), highGrade && grades.includes(highGrade) ? grades.indexOf(highGrade) : grades.length - 1));
  const originalLayers = new Set((params.get('layers') || '').split(','));
  toggle.checked = originalLayers.has('ski-archive');
  let selectedId = params.get('ski_archive_trace');

  const allGrades = () => Number(low.value) === 0 && Number(high.value) === grades.length - 1;
  const mapLayer = L.layerGroup();
  const routeLayers = new Map();
  let archive = null;

  map.createPane('skiArchiveTrackPane');
  map.getPane('skiArchiveTrackPane').style.zIndex = '430';

  function updateRange() {
    if (Number(low.value) > Number(high.value)) low.value = high.value;
    const lo = Number(low.value), hi = Number(high.value);
    low.setAttribute('aria-valuetext', grades[lo]);
    high.setAttribute('aria-valuetext', grades[hi]);
    const fieldset = document.getElementById('ski-archive-grade-range');
    fieldset.style.setProperty('--ski-range-low', (100 * lo / (grades.length - 1)) + '%');
    fieldset.style.setProperty('--ski-range-high', (100 * hi / (grades.length - 1)) + '%');
    output.textContent = allGrades() ? 'Toutes' : grades[lo] + ' à ' + grades[hi];
    render();
    const url = new URL(location.href);
    if (allGrades()) {
      url.searchParams.delete('ski_archive_grade_min');
      url.searchParams.delete('ski_archive_grade_max');
    } else {
      url.searchParams.set('ski_archive_grade_min', grades[lo]);
      url.searchParams.set('ski_archive_grade_max', grades[hi]);
    }
    history.replaceState(null, '', url);
  }
  function inGainRange(outing) {
    const min = Number(gainLow.value), max = Number(gainHigh.value);
    if (gainRange.disabled || (min === 0 && max === gainLimit)) return true;
    const gain = outing.height_diff_up;
    return Number.isFinite(gain) && gain >= min && (max === gainLimit || gain <= max);
  }

  function updateGainRange(event) {
    const input = event?.currentTarget;
    if (Number(gainLow.value) > Number(gainHigh.value)) {
      input.value = input === gainLow ? gainHigh.value : gainLow.value;
    }
    const min = Number(gainLow.value), max = Number(gainHigh.value);
    gainRange.style.setProperty('--ski-range-low', (100 * min / gainLimit) + '%');
    gainRange.style.setProperty('--ski-range-high', (100 * max / gainLimit) + '%');
    gainLow.style.zIndex = min === gainLimit ? '1' : '0';
    gainLow.setAttribute('aria-valuetext', min + ' m');
    gainHigh.setAttribute('aria-valuetext', max === gainLimit ? 'Sans limite' : max + ' m');
    gainRange.querySelector('output').textContent = max === gainLimit
      ? (min === 0 ? 'Tous' : 'À partir de ' + min + ' m')
      : min + ' à ' + max + ' m';
    render();
  }

  function inRange(outing) {
    if (allGrades()) return true;
    if (!outing.grade) return false;
    const index = grades.indexOf(outing.grade);
    return index >= Number(low.value) && index <= Number(high.value);
  }
  function colorFor(outing) {
    const colors = {'1':'#48bd8a', '2':'#58b4d8', '3':'#e0c64c', '4':'#f09a48', '5':'#e36e7c'};
    return colors[outing.grade?.split('.')[0]] || '#d7c6e8';
  }
  function popupFor(outing) {
    const popup = document.createElement('div');
    popup.className = 'ski-archive-popup ski-outing-popup';
    const title = document.createElement('strong');
    title.textContent = outing.title;
    const detail = document.createElement('p');
    detail.textContent = [outing.date, outing.grade ? 'Ski ' + outing.grade : 'Cotation absente',
      Number.isFinite(outing.height_diff_up) ? 'D+ ' + outing.height_diff_up + ' m' : null, 'Trace Camptocamp']
      .filter(Boolean).join(' · ');
    const link = document.createElement('a');
    link.href = 'https://www.camptocamp.org/outings/' + encodeURIComponent(outing.id);
    link.target = '_blank';
    link.rel = 'noopener';
    link.textContent = 'Ouvrir la sortie sur Camptocamp';
    const profile = document.createElement('button');
    profile.type = 'button';
    profile.className = 'ski-outing-cta';
    profile.textContent = 'Afficher le profil';
    profile.addEventListener('click', () => showProfile(outing));
    popup.append(title, detail, link, profile);
    return popup;
  }
  function persistSelectedTrack() {
    const url = new URL(location.href);
    if (toggle.checked && selectedId) url.searchParams.set('ski_archive_trace', selectedId);
    else url.searchParams.delete('ski_archive_trace');
    history.replaceState(null, '', url);
  }
  function selectTrack(outing) {
    selectedId = outing.id;
    for (const [id, layer] of routeLayers) {
      layer.setStyle({color:id === selectedId ? '#ff59b8' : colorFor(archive.outings.find(item => item.id === id)),
        weight:id === selectedId ? 6 : 4});
      if (id === selectedId) layer.bringToFront();
    }
    persistSelectedTrack();
  }
  function showProfile(outing) {
    selectTrack(outing);
    map.closePopup();
    window.setSkiOutingProfile({
      id:'c2c-' + outing.id,
      title:outing.title,
      date:outing.date,
      color:colorFor(outing),
      segments:outing.lines.map(line => line.map(([lon, lat]) => [lat, lon])),
      originalUrl:'https://www.camptocamp.org/outings/' + encodeURIComponent(outing.id),
      originalGpx:false,
    });
    const route = routeLayers.get(outing.id);
    if (route) map.fitBounds(route.getBounds(), {paddingTopLeft:[48, 48], paddingBottomRight:[48, 48], maxZoom:15});
  }
  function render() {
    mapLayer.clearLayers();
    routeLayers.clear();
    if (!archive || !toggle.checked) return;
    gainRange.disabled = !archive.outings.some(outing => Number.isFinite(outing.height_diff_up));
    const items = archive.outings.filter(outing => inRange(outing) && inGainRange(outing));
    if (selectedId && !items.some(item => item.id === selectedId)) {
      selectedId = null;
      persistSelectedTrack();
    }
    for (const outing of items) {
      const selected = outing.id === selectedId;
      const color = selected ? '#ff59b8' : colorFor(outing);
      const route = L.geoJSON({type:'MultiLineString', coordinates:outing.lines}, {
        pane:'skiArchiveTrackPane',
        style:{color, weight:selected ? 6 : 4, opacity:1,
          className:selected ? 'ski-archive-track ski-archive-selected' : 'ski-archive-track'},
      });
      route.eachLayer(segment => {
        segment.bindPopup(popupFor(outing));
        segment.on('click', () => selectTrack(outing));
      });
      route.addTo(mapLayer);
      routeLayers.set(outing.id, route);
    }
    mapLayer.addTo(map);
    const updated = archive.cache?.fetched_at ? new Date(archive.cache.fetched_at * 1000).toLocaleDateString('fr-FR') : '—';
    const label = items.length === 1 ? 'trace GPX affichée' : 'traces GPX affichées';
    status.textContent = `${items.length} ${label}${archive.truncated ? ' · résultat limité aux 100 plus récentes pour une partie de la période' : ''} · du ${archive.from} au ${archive.to} · cache ${updated}`;
  }
  async function load() {
    const months = period.value;
    const key = region.value + ':' + months;
    const isCurrent = () => toggle.checked && key === region.value + ':' + period.value;
    if (cached.has(key)) { archive = cached.get(key); render(); return; }
    archive = null;
    gainRange.disabled = true;
    render();
    status.textContent = 'Lecture de l’archive locale ou premier chargement…';
    try {
      const response = await fetch('/api/ski-track-archive?months=' + months + '&region=' + region.value, {cache:'no-store'});
      if (!response.ok) throw new Error('archive unavailable');
      const snapshot = await response.json();
      if (snapshot.with_gain) cached.set(key, snapshot);
      if (!isCurrent()) return;
      archive = snapshot;
      render();
    } catch {
      if (!isCurrent()) return;
      status.textContent = 'Archive indisponible pour le moment. Les données déjà en cache restent conservées sur le NVMe.';
    }
  }
  function persistLayer() {
    const url = new URL(location.href);
    const layers = new Set((url.searchParams.get('layers') || '').split(',').filter(Boolean));
    if (toggle.checked) layers.add('ski-archive'); else layers.delete('ski-archive');
    if (layers.size) url.searchParams.set('layers', [...layers].join(',')); else url.searchParams.delete('layers');
    if (toggle.checked) url.searchParams.set('ski_archive_months', period.value);
    else { url.searchParams.delete('ski_archive_months'); url.searchParams.delete('ski_archive_trace'); }
    if (toggle.checked && region.value !== 'aravis') url.searchParams.set('ski_archive_region', region.value);
    else url.searchParams.delete('ski_archive_region');
    history.replaceState(null, '', url);
  }
  toggle.addEventListener('change', () => {
    panel.hidden = !toggle.checked;
    if (toggle.checked) {
      if (!regionPinned && regionAt(map.getCenter())) region.value = regionAt(map.getCenter());
      mapLayer.addTo(map);
      load();
    }
    else { map.removeLayer(mapLayer); selectedId = null; routeLayers.clear(); }
    persistLayer();
  });
  region.addEventListener('change', () => {
    regionPinned = true;
    selectedId = null;
    persistSelectedTrack();
    persistLayer();
    if (toggle.checked) load();
  });
  period.addEventListener('change', () => {
    const url = new URL(location.href);
    url.searchParams.set('ski_archive_months', period.value);
    if (region.value !== 'aravis') url.searchParams.set('ski_archive_region', region.value);
    history.replaceState(null, '', url);
    load();
  });
  for (const input of [low, high]) input.addEventListener('input', updateRange);
  for (const input of [gainLow, gainHigh]) input.addEventListener('input', updateGainRange);
  updateGainRange();
  updateRange();
  if (toggle.checked) {
    panel.hidden = false;
    mapLayer.addTo(map);
    load();
  }
})();
