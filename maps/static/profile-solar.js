'use strict';

const profileSolar = (() => {
  const checkbox = $('profile-solar');
  const dialog = $('profile-solar-dialog');
  const status = $('profile-solar-status');
  const edit = $('profile-solar-edit');
  const paris = new Intl.DateTimeFormat('sv-SE', {
    timeZone:'Europe/Paris', year:'numeric', month:'2-digit', day:'2-digit',
    hour:'2-digit', minute:'2-digit',
  });
  const clock = new Intl.DateTimeFormat('fr-FR', {
    timeZone:'Europe/Paris', hour:'2-digit', minute:'2-digit',
  });
  const departureFormat = new Intl.DateTimeFormat('fr-FR', {
    timeZone:'Europe/Paris', day:'numeric', month:'short', year:'numeric', hour:'2-digit', minute:'2-digit',
  });
  const appearance = {
    sun: ['#f5be5d', 'Soleil direct'],
    shade: ['#9aaac4', 'Ombre du relief'],
    night: ['#485874', 'Nuit'],
    unknown: ['#829087', 'Indisponible'],
  };
  const minute = 60000;
  let start, current, previousItem;

  function open() {
    const [day, time] = paris.format(start ?? Date.now()).split(' ');
    $('profile-solar-date').value = day;
    $('profile-solar-time').value = time;
    $('profile-solar-error').textContent = '';
    dialog.showModal();
  }
  checkbox.onchange = () => {
    if (checkbox.checked && start === undefined) open();
    profileZoom = null;
    renderProfileGraph();
  };
  edit.onclick = open;
  $('profile-solar-close').onclick = () => dialog.close();
  dialog.onclose = () => {
    if (start === undefined) {
      checkbox.checked = false;
      renderProfileGraph();
    }
  };
  $('profile-solar-form').onsubmit = event => {
    event.preventDefault();
    const day = $('profile-solar-date').value, time = $('profile-solar-time').value;
    const candidate = Date.parse(day + 'T' + time + 'Z');
    const chosen = [2, 1].map(offset => candidate - offset * 60 * minute)
      .find(value => paris.format(value) === day + ' ' + time);
    if (chosen === undefined) {
      $('profile-solar-error').textContent = 'Cette heure locale est indisponible.';
      return;
    }
    start = chosen;
    current?.controller.abort();
    current = null;
    dialog.close();
    renderProfileGraph();
  };

  function elapsed(item) {
    const times = [0];
    const km = item.input.total / (item.points.length - 1) / 1000;
    for (let i = 1; i < item.points.length; i++) {
      const a = item.points[i-1].elevation_m, b = item.points[i].elevation_m;
      const gain = Number.isFinite(a) && Number.isFinite(b) ? b-a : 0;
      times.push(times[i-1] + 60 * (km/4 + Math.max(0,gain)/350 + Math.max(0,-gain)/1400));
    }
    return times;
  }

  async function fetchExposure(schedule) {
    try {
      const response = await fetch('/solar/route-exposure', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify(schedule.samples), signal:schedule.controller.signal,
      });
      if (!response.ok) throw new Error('Exposition indisponible');
      const {exposure} = await response.json();
      if (!Array.isArray(exposure) || exposure.length !== schedule.samples.length ||
          exposure.some(state => !Object.hasOwn(appearance,state))) throw new Error('Exposition invalide');
      schedule.runs = exposureRuns(exposure,schedule.timeBounds);
    } catch (error) {
      if (error.name === 'AbortError') return;
      schedule.error = true;
    }
    if (current === schedule) renderProfileGraph();
  }

  function sync(item) {
    if (checkbox.checked && item !== previousItem) profileZoom = null;
    previousItem = item;
    const enabled = checkbox.checked && start !== undefined;
    edit.hidden = status.hidden = !enabled;
    if (enabled) edit.textContent = `Départ · ${departureFormat.format(start)} · Modifier`;
    if (!enabled || !item || item.state !== 'ready' || item.points.length < 2 || !(item.input.total > 0) ||
        !item.points.some(point => Number.isFinite(point.elevation_m))) {
      current?.controller.abort();
      current = null;
      status.textContent = item?.state === 'loading' ? 'En attente du profil d’altitude…' : 'Exposition indisponible sur ce profil';
      return null;
    }
    if (current?.item !== item) {
      current?.controller.abort();
      const times = elapsed(item), duration = times.at(-1), segments = item.points.length-1;
      const count = Math.min(segments,200);
      const samples = [], timeBounds = [0];
      for (let i = 0; i < count; i++) {
        const first = Math.round(i*segments/count), last = Math.round((i+1)*segments/count);
        const mid = (first+last)/2, a = item.points[Math.floor(mid)], b = item.points[Math.ceil(mid)];
        const deltaLon = (b.lon-a.lon+540)%360-180;
        samples.push({lat:(a.lat+b.lat)/2,lon:(a.lon+deltaLon/2+540)%360-180,
          at:new Date(start+(times[first]+times[last])/2*minute).toISOString()});
        timeBounds.push(times[last]);
      }
      current = {item, times, duration, samples, timeBounds, controller:new AbortController()};
      fetchExposure(current);
    }
    status.textContent = 'Estimation · ciel dégagé · sans pause';
    if (current.error) status.textContent += ' · Exposition indisponible';
    else if (!current.runs) status.textContent += ' · Calcul de l’exposition…';
    else {
      let sun = 0, unknown = 0;
      for (const {from,to,state} of current.runs) {
        const span = to-from;
        if (state === 'sun') sun += span;
        if (state === 'unknown') unknown += span;
      }
      status.textContent = unknown > 0 ? 'Couverture partielle · ciel dégagé · sans pause' :
        `${Math.round(sun/current.duration*100)} % au soleil · ${Math.round(sun)} min · ciel dégagé · sans pause`;
      status.append(' · pas de 5 min',document.createElement('br'));
      for (const state of new Set(current.runs.map(run => run.state))) {
        const entry = document.createElement('span'), swatch = document.createElement('i');
        swatch.style.backgroundColor = appearance[state][0];
        entry.append(swatch, appearance[state][1]);
        status.append(entry);
      }
    }
    return current;
  }

  function timeAt(distance) {
    if (!current) return distance;
    const times = current.times, last = times.length - 1;
    const index = Math.max(0,Math.min(last,distance/current.item.input.total*last));
    const i = Math.floor(index);
    return times[i]+((times[i+1] ?? times[i])-times[i])*(index-i);
  }

  function distanceAt(time) {
    if (!current) return time;
    const times = current.times;
    if (time >= times.at(-1)) return current.item.input.total;
    const i = times.findIndex(value => value > time);
    if (i < 1) return 0;
    const fraction = (time-times[i-1])/(times[i]-times[i-1]);
    return (i-1+fraction)/(times.length-1)*current.item.input.total;
  }

  function label(time) {
    const date = start + time*minute;
    const value = clock.format(date);
    return paris.format(date).slice(0,10) === paris.format(start).slice(0,10) ? value :
      `${paris.format(date).slice(8,10)}/${paris.format(date).slice(5,7)} ${value}`;
  }

  function detail(distance) {
    if (!current) return '';
    const time = timeAt(distance);
    const state = current.runs?.find(run => time < run.to)?.state ?? current.runs?.at(-1)?.state;
    return ` · ${label(time)}${state ? ' · '+appearance[state][1] : ''}`;
  }

  function followShadows(distance) {
    if (!current) return;
    const [day, time] = paris.format(start + timeAt(distance)*minute).split(' ');
    const [hour, minutes] = time.split(':').map(Number);
    solarOverlay.followProfile(day, hour*60 + minutes);
  }

  function drawBands({left,right,bottom}) {
    for (const {from,to,state} of current?.runs ?? []) {
      const x1 = Math.max(left,profileX(distanceAt(from)));
      const x2 = Math.min(right,profileX(distanceAt(to)));
      if (x2 <= x1) continue;
      profileGraph.append(svgNode('rect',{class:'profile-solar-band',x:x1,y:bottom+1,width:x2-x1,height:6,
        fill:appearance[state][0],'pointer-events':'none'}));
    }
  }

  function exposureRuns(exposure, times) {
    const runs = [];
    const daylight = state => state === 'sun' || state === 'shade';
    const append = (from,to,state) => {
      if (runs.at(-1)?.state === state) runs.at(-1).to = to;
      else runs.push({from,to,state});
    };
    for (let first = 0; first < exposure.length;) {
      const state = exposure[first];
      if (!daylight(state)) {
        append(times[first],times[first+1],state);
        first++;
        continue;
      }

      // Each five-minute block shows the dominant exposure by walking time.
      // Keep dawn, dusk and gaps in coverage at their original boundaries.
      let end = first+1;
      while (daylight(exposure[end])) end++;
      let position = times[first], sample = first;
      while (position < times[end]) {
        const from = position;
        const boundary = (Math.floor(position/5)+1)*5;
        const wholeBlocks = Math.floor(times[sample+1]/5)*5;
        const next = Math.min(times[end],Math.max(boundary,wholeBlocks));
        let balance = 0;
        const initial = exposure[sample];
        while (position < next) {
          const until = Math.min(next,times[sample+1]);
          balance += (until-position)*(exposure[sample] === 'sun' ? 1 : -1);
          position = until;
          if (position === times[sample+1]) sample++;
        }
        append(from,next,balance > 0 ? 'sun' : balance < 0 ? 'shade' : initial);
      }
      first = end;
    }
    return runs;
  }

  return {sync,timeAt,distanceAt,label,detail,followShadows,drawBands};
})();
