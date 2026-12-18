(() => {
  const toggle = document.getElementById('nivo-toggle');
  const panel = document.getElementById('nivo');
  const hour = panel.querySelector('input');
  const scenario = panel.querySelector('select');
  const detail = panel.querySelector('article');
  const release = panel.querySelector('.release');
  const configuration = window.mapsConfig?.snowProfiles;
  const sites = configuration?.sites || ['Démo A', 'Démo B', 'Démo C'];
  if (configuration?.label) {
    panel.querySelector('.nivo-heading strong').textContent = configuration.label;
    document.querySelector('label[for="nivo-toggle"] strong').textContent = configuration.label;
    panel.querySelector('.nivo-heading + small').textContent = configuration.description || '';
    document.querySelector('label[for="nivo-toggle"] small').textContent = configuration.description || '';
  }
  const markers = L.layerGroup();
  const format = new Intl.DateTimeFormat('fr-FR', {
    timeZone:'Europe/Paris', dateStyle:'medium', timeStyle:'short'
  });
  const decimal = value => value.toFixed(1).replace('.', ',');
  let points, active, pinned = false;

  function render() {
    const h = Number(hour.value);
    panel.querySelector('time').textContent = format.format(Date.UTC(2026, 10, 24, h)) + (configuration ? ' · Paris' : ' · Paris · simulation fictive');
    release.hidden = !pinned;
    if (!active) {
      detail.textContent = 'Hors couverture · approchez un point à moins de 150 m.';
      return;
    }
    const layers = active.layers[scenario.value][h - 1];
    const total = layers.reduce((sum, layer) => sum + layer[0], 0);
    let depth = 0;
    const rows = layers.map(([thickness, density, temperature, water]) => {
      depth += thickness;
      return `<tr><td>${decimal(depth)}</td><td>${density}</td><td>${decimal(temperature)}</td><td>${water.toFixed(2).replace('.', ',')}</td></tr>`;
    });
    const bands = layers.map(([thickness, density]) =>
      `<div style="flex:${thickness};background:hsl(198 48% ${Math.max(25, 96 - density * .16)}%)"></div>`);
    detail.innerHTML = `<strong>${sites[active.site]} · ${Math.round(active.alt)} m · ${decimal(total)} cm</strong>
      <div>Pente ${Math.round(active.angle)}° · azimut ${Math.round(active.face)}° · <span></span></div>
      <div class="column-view"><div class="bands">${bands.join('')}</div>
      <table><thead><tr><th>Bas (cm)</th><th>kg/m³</th><th>°C</th><th>Eau % vol.</th></tr></thead>
      <tbody>${rows.join('')}</tbody></table></div>
      <small>Surface → sol · teinte plus foncée = neige plus dense</small>`;
    detail.querySelector('span').textContent = active.distance;
  }

  function select(location, lock = false) {
    if (!points || (pinned && !lock)) return;
    let nearest, distance = 150;
    for (const point of points) {
      const d = location.distanceTo(point.marker.getLatLng());
      if (d <= distance) {
        nearest = point;
        distance = d;
      }
    }
    if (lock && !nearest) return;
    pinned = lock;
    if (nearest) nearest.distance = Math.round(distance) + ' m du point';
    if (nearest === active && !lock && nearest && release.hidden) {
      detail.querySelector('span').textContent = nearest.distance;
      return;
    }
    active?.marker.setStyle({fillColor:'#166884'});
    active = nearest;
    active?.marker.setStyle({fillColor:'#ea641e'}).bringToFront();
    render();
  }

  function hover(event) { select(event.latlng); }
  function followCenter() {
    if (matchMedia('(pointer: coarse)').matches) select(map.getCenter());
  }
  function focusPoints() {
    pinned = false;
    const mobile = innerWidth <= 700;
    // Leaflet can set an inline position before the fixed map stylesheet loads.
    const container = map.getContainer();
    if (!container.clientHeight && container.style.position === "relative") container.style.removeProperty("position");
    map.invalidateSize();
    map.fitBounds(points.map(p => [p.lat, p.lon]), {
      paddingTopLeft:[32, 70], paddingBottomRight:mobile ? [32, innerHeight * .42] : [390, 50],
      animate:false
    });
    select(points[8].marker.getLatLng());
  }
  release.onclick = () => {
    pinned = false;
    release.hidden = true;
    select(map.getCenter());
  };
  panel.querySelector('.focus').onclick = focusPoints;
  panel.querySelector('.dismiss').onclick = () => toggle.click();
  hour.oninput = scenario.onchange = render;
  toggle.onchange = async () => {
    panel.hidden = !toggle.checked;
    if (!toggle.checked) {
      markers.remove();
      map.off('mousemove', hover).off('move', followCenter);
      return;
    }
    closeTools();
    if (!points) {
      panel.querySelector(".dismiss").disabled = true; toggle.disabled = true;
      panel.querySelector('.focus').disabled = true;
      try {
        const batches = await Promise.all(Array.from({length:8}, async (_, index) => {
          const response = await fetch(`${configuration?.path || "/assets/nivo-"}${index}.json`);
          if (!response.ok) throw Error(response.status);
          return response.json();
        }));
        points = batches.flat();
        for (const point of points) {
          point.marker = L.circleMarker([point.lat, point.lon], {
            radius:7, color:'white', weight:2, fillColor:'#166884', fillOpacity:1,
            bubblingMouseEvents:false
          }).addTo(markers);
          point.marker.on('click', () => select(point.marker.getLatLng(), true));
          point.marker.on('mousemove', hover);
        }
      } catch {
        detail.textContent = 'Chargement impossible. Fermez puis réactivez le calque.';
        return;
      } finally {
        panel.querySelector(".dismiss").disabled = false; toggle.disabled = false;
        panel.querySelector('.focus').disabled = !points;
      }
    }
    markers.addTo(map);
    map.on('mousemove', hover).on('move', followCenter);
    focusPoints();
  };
})();
