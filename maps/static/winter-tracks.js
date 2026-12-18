'use strict';

(() => {
  const panel = document.querySelector('[data-section="layers"]');
  const settings = [...panel.querySelectorAll('.layer-settings')];
  for (const button of settings) {
    const control = button.parentElement.querySelector('input[type="checkbox"]');
    function syncSettings() {
      button.disabled = !control.checked;
      if (button.disabled) {
        button.setAttribute('aria-expanded', 'false');
        $(button.getAttribute('aria-controls')).hidden = true;
      }
    }
    control.addEventListener('change', syncSettings);
    syncSettings();
    button.addEventListener('click', () => {
      const open = button.getAttribute('aria-expanded') === 'false';
      for (const other of settings) {
        const expanded = other === button && open;
        other.setAttribute('aria-expanded', String(expanded));
        document.getElementById(other.getAttribute('aria-controls')).hidden = !expanded;
      }
    });
  }

  const toggle = $('winter-tracks-toggle');
  const status = $('winter-tracks-status');
  const source = 'https://cartes.gouv.fr/rechercher-une-donnee/dataset/PETZL_TRACES-RANDO-HIVERNALE';
  const traces = L.layerGroup();
  const emphasis = L.layerGroup();
  const pane = map.createPane('winterTracks');
  pane.style.zIndex = '420';
  const style = {pane:'winterTracks', color:'#ff9d35', weight:4, opacity:1, className:'winter-track'};
  let viewRequest;
  let profileRequest;
  let visibleBounds;
  let revision = 0;

  function popup(feature) {
    const properties = feature.properties;
    const node = document.createElement('div');
    node.className = 'ski-outing-popup';
    const title = document.createElement('strong');
    title.textContent = properties.name || 'Trace hivernale';
    const details = document.createElement('p');
    details.textContent = [properties.departure, properties.arrival].filter(Boolean).join(' → ');
    const attribution = document.createElement('a');
    attribution.href = source;
    attribution.target = '_blank';
    attribution.rel = 'noopener';
    attribution.textContent = 'Source IGN / Fondation Petzl';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'ski-outing-cta';
    button.textContent = 'Afficher le profil';
    const message = document.createElement('p');
    message.setAttribute('role','status');
    if (properties.delicate) message.textContent = 'Passage délicat signalé par la source.';
    button.addEventListener('click', async () => {
      profileRequest?.abort();
      const request = new AbortController();
      profileRequest = request;
      button.disabled = true;
      try {
        const response = await fetch('/api/winter-tracks/' + encodeURIComponent(feature.id) + '/profile',
          {signal:request.signal});
        if (!response.ok) throw new Error('Profil indisponible');
        const {lines} = await response.json();
        if (request.signal.aborted || !toggle.checked) return;
        const segments = lines.map(line => line.map(([lon, lat]) => [lat, lon]));
        emphasis.clearLayers();
        L.polyline(segments, {...style, weight:6, interactive:false}).addTo(emphasis);
        map.closePopup();
        closeTools();
        window.setSkiOutingProfile({id:'winter-' + feature.id, title:title.textContent, color:style.color,
          segments, originalUrl:source});
      } catch {
        if (!request.signal.aborted) message.textContent = 'Profil indisponible.';
      } finally {
        button.disabled = false;
      }
    });
    node.append(title, details, attribution, button, message);
    return node;
  }

  async function load() {
    if (!toggle.checked) return;
    if (map.getZoom() < 11) {
      viewRequest?.abort();
      visibleBounds = null;
      traces.clearLayers();
      status.textContent = 'Zoomez pour afficher les traces.';
      return;
    }
    const bounds = map.getBounds();
    if (visibleBounds?.contains(bounds)) return;
    viewRequest?.abort();
    const request = new AbortController();
    viewRequest = request;
    const requestBounds = bounds.pad(0.15);
    const bbox = [Math.max(-180, requestBounds.getWest()), Math.max(-90, requestBounds.getSouth()),
      Math.min(180, requestBounds.getEast()), Math.min(90, requestBounds.getNorth())];
    const current = ++revision;
    try {
      const response = await fetch('/api/winter-tracks?' + new URLSearchParams({bbox}), {signal:request.signal});
      if (!response.ok) throw new Error('Archive indisponible');
      const data = await response.json();
      if (request.signal.aborted || current !== revision) return;
      traces.clearLayers();
      visibleBounds = data.zoom_required ? null : requestBounds;
      L.geoJSON(data, {
        style:feature => ({...style, dashArray:feature.properties.delicate ? '5 5' : null}),
        onEachFeature:(feature, line) => line.bindPopup(() => popup(feature)),
      }).addTo(traces);
      status.textContent = data.zoom_required ? 'Zoomez pour afficher les traces.'
        : data.features.length ? '' : 'Aucune trace sur cette vue.';
    } catch {
      if (!request.signal.aborted) status.textContent = 'Archive IGN indisponible pour le moment.';
    }
  }

  function update() {
    if (toggle.checked) {
      traces.addTo(map);
      emphasis.addTo(map);
      load();
    } else {
      viewRequest?.abort();
      profileRequest?.abort();
      map.removeLayer(traces);
      map.removeLayer(emphasis);
      traces.clearLayers();
      emphasis.clearLayers();
      visibleBounds = null;
    }
  }
  map.on('moveend', load);
  toggle.addEventListener('change', update);
  update();
})();
