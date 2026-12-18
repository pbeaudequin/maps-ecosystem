(() => {
  function solarEvents(day, point) {
    const [year, month, date] = day.split('-').map(Number);
    const latitude = point.lat * Math.PI / 180;
    const longitude = point.lng;
    const dateUtc = Date.UTC(year, month - 1, date);
    const dayOfYear = Math.floor((dateUtc - Date.UTC(year, 0, 1)) / 86400000) + 1;
    const daysInYear = Math.round((Date.UTC(year + 1, 0, 1) - Date.UTC(year, 0, 1)) / 86400000);
    const gamma = 2 * Math.PI / daysInYear * (dayOfYear - 1 + (12 - 12) / 24);
    const equationOfTime = 229.18 * (0.000075 + 0.001868 * Math.cos(gamma)
      - 0.032077 * Math.sin(gamma) - 0.014615 * Math.cos(2 * gamma)
      - 0.040849 * Math.sin(2 * gamma));
    const declination = 0.006918 - 0.399912 * Math.cos(gamma)
      + 0.070257 * Math.sin(gamma) - 0.006758 * Math.cos(2 * gamma)
      + 0.000907 * Math.sin(2 * gamma) - 0.002697 * Math.cos(3 * gamma)
      + 0.00148 * Math.sin(3 * gamma);
    const utcNoon = Date.UTC(year, month - 1, date, 12);
    const paris = Object.fromEntries(new Intl.DateTimeFormat('en-CA', {
      timeZone:'Europe/Paris', year:'numeric', month:'2-digit', day:'2-digit',
      hour:'2-digit', minute:'2-digit', hourCycle:'h23'
    }).formatToParts(new Date(utcNoon)).map(part => [part.type, part.value]));
    const parisOffset = (Date.UTC(Number(paris.year), Number(paris.month) - 1,
      Number(paris.day), Number(paris.hour), Number(paris.minute)) - utcNoon) / 60000;
    const solarNoon = 720 - 4 * longitude - equationOfTime + parisOffset;
    const latitudeFactor = Math.cos(latitude) * Math.cos(declination);
    const hourAngleCosine = (Math.cos(90.833 * Math.PI / 180)
      - Math.sin(latitude) * Math.sin(declination)) / latitudeFactor;
    if (hourAngleCosine < -1) return {state:'day'};
    if (hourAngleCosine > 1) return {state:'night'};
    const hourAngle = Math.acos(hourAngleCosine) * 180 / Math.PI * 4;
    return {rise:solarNoon - hourAngle, set:solarNoon + hourAngle};
  }
  const formatEventTime = minute => [Math.floor(minute / 60), Math.floor(minute % 60)]
    .map(value => String(value).padStart(2, '0')).join(':');
  window.createSolarTimeline = control => {
    control.innerHTML = `
<div class="solar-date-row"><label for="solar-day">Date</label><input id="solar-day" type="date" min="2000-01-01" max="2099-12-31"><output id="solar-date-label" for="solar-day-range"></output></div>
<div class="solar-date-track"><input id="solar-day-range" aria-label="Jour de l’année" type="range" min="0" max="365" step="1"><div class="solar-month-labels" aria-hidden="true"><span>Jan</span><span>Fév</span><span>Mar</span><span>Avr</span><span>Mai</span><span>Jun</span><span>Jul</span><span>Aoû</span><span>Sep</span><span>Oct</span><span>Nov</span><span>Déc</span></div></div>
<div class="solar-time-row"><button type="button" id="solar-play" aria-label="Animer">▶</button><div class="solar-time-track"><div class="solar-time-readout"><span>Heure de Paris</span><output id="solar-status" for="solar-time"></output></div><div id="solar-sun-times" class="solar-sun-times" aria-label="Heures du lever et du coucher du soleil"><span id="solar-sunrise"></span><span id="solar-sunset"></span></div><input id="solar-time" aria-label="Heure de Paris" type="range" min="0" max="1435" step="5"><div class="solar-hour-labels" aria-hidden="true"><span>00 h</span><span>06 h</span><span>12 h</span><span>18 h</span><span>24 h</span></div></div></div>
<small class="solar-attribution">Ombres du terrain · ciel dégagé · <a href="https://registry.opendata.aws/terrain-tiles/">Terrain Tiles / Mapzen</a></small>`;
    const get = id => control.querySelector('#' + id);
    const day = get('solar-day');
    const dateRange = get('solar-day-range');
    const dateLabel = get('solar-date-label');
    const monthLabels = control.querySelector('.solar-month-labels');
    const sunTimes = get('solar-sun-times');
    const sunrise = get('solar-sunrise');
    const sunset = get('solar-sunset');
    const time = get('solar-time');
    const status = get('solar-status');
    const play = get('solar-play');

    const parisParts = () => Object.fromEntries(new Intl.DateTimeFormat('en-CA', {
      timeZone:'Europe/Paris', year:'numeric', month:'2-digit', day:'2-digit',
      hour:'2-digit', minute:'2-digit', hourCycle:'h23'
    }).formatToParts(new Date()).map(part => [part.type, part.value]));
    const now = parisParts();
    if (!day.value) day.value = `${now.year}-${now.month}-${now.day}`;
    const minute = Number(now.hour) * 60 + Number(now.minute);
    time.value = String(Math.floor(minute / 5) * 5);

    function syncDateRange() {
      if (!day.validity.valid || !day.value) return;
      const [year, month, date] = day.value.split('-').map(Number);
      const selected = new Date(Date.UTC(year, month - 1, date, 12));
      const first = Date.UTC(year, 0, 1, 12);
      const last = Date.UTC(year + 1, 0, 1, 12);
      const yearLength = Math.round((last - first) / 86400000);
      dateRange.max = String(yearLength - 1);
      monthLabels.style.gridTemplateColumns = Array.from({length:12}, (_, index) =>
        `${Math.round((Date.UTC(year, index + 1, 1, 12) - Date.UTC(year, index, 1, 12)) / 86400000)}fr`
      ).join(' ');
      dateRange.value = String(Math.round((selected - first) / 86400000));
      dateLabel.textContent = new Intl.DateTimeFormat('fr-FR', {
        day:'2-digit', month:'short', year:'numeric', timeZone:'Europe/Paris'
      }).format(selected);
    }
    function syncDateFromRange() {
      const [year] = day.value.split('-').map(Number);
      const selected = new Date(Date.UTC(year, 0, 1 + Number(dateRange.value), 12));
      day.value = [selected.getUTCFullYear(), String(selected.getUTCMonth() + 1).padStart(2, '0'),
        String(selected.getUTCDate()).padStart(2, '0')].join('-');
      syncDateRange();
    }
    syncDateRange();

    function showEvents(point) {
      const events = day.value && day.validity.valid ? solarEvents(day.value, point) : {};
      sunTimes.classList.toggle('solar-sun-times--tight', events.set - events.rise < 150);
      sunTimes.classList.toggle('solar-sun-times--polar', Boolean(events.state));
      sunrise.textContent = events.state
        ? (events.state === 'day' ? '☀ Soleil de minuit' : '☾ Nuit polaire')
        : Number.isFinite(events.rise) ? '↗ Lever ' + formatEventTime(events.rise) : '';
      sunset.textContent = Number.isFinite(events.set) ? '↘ Coucher ' + formatEventTime(events.set) : '';
      sunrise.style.left = Math.max(0, Math.min(100, events.rise / 1435 * 100)) + '%';
      sunset.style.left = Math.max(0, Math.min(100, events.set / 1435 * 100)) + '%';
      return events;
    }

    const timestamp = () => formatEventTime(Number(time.value));
    let timer;
    function stop() {
      clearInterval(timer);
      timer = null;
      play.textContent = '▶';
      play.setAttribute('aria-label', 'Animer');
    }
    function bind(onChange, canAdvance = () => true) {
      time.addEventListener('input', () => onChange('time-input'));
      time.addEventListener('change', () => onChange('time-change'));
      day.addEventListener('change', () => {
        syncDateRange();
        onChange('date-change');
      });
      dateRange.addEventListener('input', () => {
        syncDateFromRange();
        onChange('date-input');
      });
      play.addEventListener('click', () => {
        if (timer) return stop();
        if (!day.value || !day.validity.valid) return;
        play.textContent = 'Ⅱ';
        play.setAttribute('aria-label', 'Pause');
        timer = setInterval(() => {
          if (!canAdvance()) return;
          time.value = (Number(time.value) + 15) % 1440;
          onChange('animation');
        }, 800);
      });
    }
    function setSelection(date, minute) {
      const dateChanged = day.value !== date;
      if (dateChanged) {
        day.value = date;
        syncDateRange();
      }
      time.value = String(minute);
    }

    status.textContent = timestamp();
    return {day, time, status, timestamp, stop, bind, showEvents, setSelection};
  };
})();
