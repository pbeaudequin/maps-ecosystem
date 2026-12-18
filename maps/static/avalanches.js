'use strict';

// No startup fetch and no timer: each explicit load asks the durable server cache.
(() => {
  const toggle = $('avalanches-toggle');
  const legend = $('avalanches-legend');
  const status = $('avalanches-status');
  const period = $('avalanches-period');
  const reload = $('avalanches-reload');
  let snapshot = null;
  let pending = false;
  map.createPane('avalancheObservationsPane');
  map.getPane('avalancheObservationsPane').style.zIndex = 460;
  const dateText = value => value ? new Date(value).toLocaleString('fr-FR', {timeZone:'Europe/Paris'}) : 'inconnue';
  function popup(properties) {
    const node = document.createElement('div');
    node.className = 'avalanche-popup';
    const title = document.createElement('strong');
    title.textContent = properties.title;
    const details = document.createElement('p');
    const info = [`Événement : ${dateText(properties.occurred_at)}`];
    if (Number.isFinite(properties.altitude_m)) info.push(`Départ : ${properties.altitude_m} m`);
    if (properties.orientation) info.push(`Orientation : ${properties.orientation}`);
    details.textContent = info.join(' · ');
    const description = document.createElement('p');
    description.textContent = properties.description;
    const link = document.createElement('a');
    link.textContent = 'Voir la fiche sur Data-Avalanche.org';
    link.href = properties.url;
    link.target = '_blank';
    link.rel = 'noopener';
    node.append(title, details, description, link);
    return node;
  }
  const layer = L.geoJSON(null, {
    pointToLayer: (feature, latlng) => L.circleMarker(latlng, {
      pane:'avalancheObservationsPane', className:'avalanche-observation',
      radius:8, weight:2, color:'#fff', fillColor:'#b83b24', fillOpacity:0.95,
      bubblingMouseEvents:false,
    }),
    onEachFeature(feature, marker) {
      const title = document.createElement('span');
      title.textContent = feature.properties.title;
      marker.bindTooltip(title);
      marker.bindPopup(() => popup(feature.properties), {maxWidth:320});
    },
  });
  function render() {
    layer.clearLayers();
    if (!snapshot) return;
    const days = Number(period.value);
    const cutoff = Date.now() - days * 86400000;
    const features = snapshot.features.filter(feature => !days ||
      Date.parse(feature.properties.occurred_at) >= cutoff);
    layer.addData(features);
    if (toggle.checked && !map.hasLayer(layer)) layer.addTo(map);
    const count = features.length;
    status.textContent = `${count} signalement${count === 1 ? '' : 's'} affiché${count === 1 ? '' : 's'} sur ${snapshot.features.length} dans l’historique sur 5 ans. ` +
      `Dernière récupération : ${dateText(snapshot.fetched_at)}. ` +
      (snapshot.stale ? 'Source indisponible : ancien cache conservé. ' : '') +
      `Prochaine actualisation possible : ${dateText(snapshot.next_refresh_at)}.`;
  }
  async function load() {
    if (pending) return;
    pending = true;
    performance.clearMarks('maps:avalanches:load-start');
    performance.clearMarks('maps:avalanches:paint');
    performance.clearMeasures('maps:avalanches:render');
    performance.mark('maps:avalanches:load-start');
    reload.disabled = true;
    status.textContent = 'Chargement des observations…';
    try {
      const response = await fetch('/api/avalanches', {headers:{Accept:'application/json'}, cache:'no-store'});
      if (response.status === 401) location.reload();
      if (!response.ok) throw new Error('Observations indisponibles');
      const data = await response.json();
      if (data.type !== 'FeatureCollection' || !Array.isArray(data.features)) throw new Error('Historique invalide');
      snapshot = data;
      render();
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      if (toggle.checked) {
        performance.mark('maps:avalanches:paint');
        performance.measure('maps:avalanches:render', 'maps:avalanches:load-start', 'maps:avalanches:paint');
      }
    } catch (error) {
      if (snapshot) render();
      status.textContent = 'Observations indisponibles. ' + (snapshot ? 'Affichage précédent conservé. ' : '') +
        'Réessayez avec « Recharger » ; les tentatives auprès de la source sont espacées de 24 h.';
    } finally {
      pending = false;
      reload.disabled = false;
    }
  }
  toggle.addEventListener('change', () => {
    legend.hidden = !toggle.checked;
    if (toggle.checked) load();
    else map.removeLayer(layer);
  });
  period.addEventListener('change', render);
  reload.addEventListener('click', load);
})();
