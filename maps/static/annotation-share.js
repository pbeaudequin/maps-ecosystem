'use strict';
(async () => {
  const base = location.pathname.replace(/\/$/, '');
  try {
    const response = await fetch(base + '/data');
    if (!response.ok) throw Error('Partage indisponible');
    const data = await response.json();
    document.getElementById('share-name').textContent = data.name;
    document.getElementById('share-gpx').href = base + '/gpx';
    const map = L.map('map', {maxZoom: 18, minZoom: 3, zoomAnimation: false, fadeAnimation: false});
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 18, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'}).addTo(map);
    const xml = new DOMParser().parseFromString(data.gpx, 'application/xml');
    const layers = L.featureGroup().addTo(map);
    for (const segment of [...xml.getElementsByTagNameNS('*', 'trkseg'), ...xml.getElementsByTagNameNS('*', 'rte')]) {
      const nodes = [...segment.getElementsByTagNameNS('*', 'trkpt'), ...segment.getElementsByTagNameNS('*', 'rtept')];
      const points = nodes.map(node => [Number(node.getAttribute('lat')), Number(node.getAttribute('lon'))]);
      if (points.length) L.polyline(points, {color: '#205e41', weight: 4}).addTo(layers);
    }
    const bounds = layers.getBounds();
    const origin = map.project(data.document.origin, 15);
    for (const element of data.document.elements) {
      if (element.isDeleted) continue;
      const cx = element.x + element.width / 2, cy = element.y + element.height / 2;
      const cos = Math.cos(element.angle), sin = Math.sin(element.angle);
      for (const dx of [-element.width / 2, element.width / 2]) for (const dy of [-element.height / 2, element.height / 2]) {
        bounds.extend(map.unproject([origin.x + cx + dx * cos - dy * sin, origin.y + cy + dx * sin + dy * cos], 15));
      }
    }
    if (bounds.isValid()) map.fitBounds(bounds, {paddingTopLeft: [30, 130], paddingBottomRight: [30, 30], maxZoom: 15});
    else map.setView(data.document.origin, 14);
    const {mountEditor} = await import('/s/assets/annotations/editor.js');
    mountEditor(document.getElementById('annotations-canvas'), {map, document: data.document});
    document.getElementById('share-visible').onchange = event => {document.getElementById('annotations-canvas').hidden = !event.target.checked;};
  } catch {document.getElementById('share-error').hidden = false; document.getElementById('share-name').textContent = 'Partage indisponible';}
})();
