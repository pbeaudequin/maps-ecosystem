'use strict';

(() => {
  const toggle = $('ski-runs-toggle');
  const status = $('ski-runs-status');
  const grades = new Map([
    ['novice', ['Verte', '#008743']],
    ['easy', ['Bleue', '#005ce6']],
    ['intermediate', ['Rouge', '#dc1826']],
    ['advanced', ['Noire', '#151515']],
    ['expert', ['Expert', '#151515']],
    ['extreme', ['Extrême', '#151515']],
    ['freeride', ['Freeride', '#ed7400']],
  ]);
  const layer = L.layerGroup();
  const pane = map.createPane('skiRuns');
  pane.style.zIndex = '390';
  const credit = document.createElement('a');
  credit.href = 'https://openskidata.org/';
  credit.textContent = ' · OpenSkiData';
  credit.target = '_blank';
  credit.rel = 'noopener';
  osmCredit.getContainer().append(credit);
  let pending;
  let loaded;

  function draw(data) {
    layer.clearLayers();
    const lines = data.features.filter(f => f.geometry.type === 'LineString');
    const areas = data.features.filter(f => f.geometry.type === 'Polygon');
    L.geoJSON(areas.concat(lines), {
      pane:'skiRuns', interactive:false, style:{color:'#fff', weight:6, fill:false},
    }).addTo(layer);
    for (const feature of areas.concat(lines)) {
      const {difficulty, name, ref} = feature.properties;
      const [grade, color] = grades.get(difficulty) || ['Difficulté inconnue', '#737880'];
      const area = feature.geometry.type === 'Polygon';
      const label = document.createElement('span');
      label.textContent = [[ref, name].filter(Boolean).join(' · ') || 'Piste de ski', grade].join(' — ');
      L.geoJSON(feature, {
        pane:'skiRuns',
        style:{color, weight:area ? 1.5 : 3.5, fillOpacity:0.22, className:'ski-run',
          dashArray:difficulty === 'freeride' ? '6 5' : null},
      }).bindTooltip(label, {sticky:true}).bindPopup(label.cloneNode(true)).addTo(layer);
    }
  }

  async function load(activated = false) {
    pending?.abort();
    credit.hidden = !toggle.checked;
    if (!toggle.checked || map.getZoom() < 12) {
      layer.clearLayers();
      loaded = null;
      status.textContent = 'Zoomez au niveau 12 pour afficher les pistes.';
      if (toggle.checked && activated) notice(status.textContent);
      return;
    }
    const bounds = map.getBounds();
    if (loaded?.contains(bounds)) return;
    const padded = bounds.pad(0.15);
    const request = new AbortController();
    pending = request;
    status.textContent = 'Chargement des pistes…';
    try {
      const response = await fetch('/api/ski-runs?bbox=' + padded.toBBoxString(), {signal:request.signal});
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (request.signal.aborted) return;
      if (data.zoom_required) {
        loaded = null;
        layer.clearLayers();
        status.textContent = 'Zoomez pour afficher les pistes.';
        notice(status.textContent);
        return;
      }
      draw(data);
      loaded = padded;
      status.textContent = data.features.length ? '' : 'Aucune piste sur cette vue.';
    } catch {
      if (!request.signal.aborted) {
        status.textContent = 'Pistes indisponibles pour le moment.';
        notice(status.textContent);
      }
    }
  }

  function update() {
    if (toggle.checked) layer.addTo(map);
    else map.removeLayer(layer);
    load(true);
  }
  map.on('moveend', () => { if (toggle.checked) load(); });
  toggle.addEventListener('change', update);
  update();
})();
