'use strict';

const $ = id => document.getElementById(id);
const weatherPlaces = window.mapsConfig?.weatherPlaces || {
  chamonix: {name:'Chamonix', lat:45.9237, lon:6.8694},
  isola: {name:'Isola 2000', lat:44.18692, lon:7.14544},
};
const hour = 3600000;
const number = new Intl.NumberFormat('fr-FR', {maximumFractionDigits:1});
const timeLabel = new Intl.DateTimeFormat('fr-FR', {
  timeZone:'Europe/Paris', day:'numeric', month:'short', hour:'2-digit', minute:'2-digit',
});
const maximumLocations = 3;
const weatherCharts = $('weather-charts');
const compareStatus = $('weather-compare-status');
const addButton = $('weather-add');
let weatherPlace;
let comparisons = [];
let addingLocation = false;
const radarPeriods = radarPeriodSlider(seconds => {
  periodSeconds = seconds;
  applyWeather(true);
});
const {periods} = radarPeriods;
const defaultPeriod = 86400;
let periodSeconds;
let request;
let chartViews = [];

async function weatherJson(url, signal) {
  const response = await fetch(url, {signal});
  if (!response.ok) throw new Error('HTTP ' + response.status);
  return response.json();
}

async function readWeatherHistory(point, period, signal, statusRequest) {
  let range = null;
  if (period !== defaultPeriod) {
    const status = await statusRequest;
    range = status.range_periods?.[period === 172800 ? 259200 : period];
    if (!range) throw new Error('Historique radar indisponible');
  }
  return requestRadarPointHistory({lat:point.lat, lng:point.lon}, range, period === 172800 ? 259200 : period,
    (url) => weatherJson(url, signal));
}

function weatherFrames(payload, forecast, end) {
  return (payload?.frames || []).map(frame => {
    const duration = frame.period_minutes * 60000;
    const stamp = Date.parse(frame.time);
    const nominalEnd = forecast || payload.period_start ? stamp : stamp + duration;
    const start = frame.coverage_start ? Date.parse(frame.coverage_start) : nominalEnd - duration;
    const coveredEnd = frame.coverage_end ? Date.parse(frame.coverage_end) : nominalEnd;
    const stop = Math.min(end, coveredEnd);
    const fraction = (stop - start) / (coveredEnd - start);
    return {
      start, end:stop, mm:frame.mm * fraction, snow:(frame.snow_mm || 0) * fraction,
      available:frame.available !== false && Number.isFinite(frame.mm),
      forecast, partialDay:frame.partial_day,
    };
  }).filter(frame => frame.start < frame.end);
}

function setComparisonStatus(message) {
  compareStatus.textContent = message;
  compareStatus.hidden = !message;
}

function createWeatherChart(point, index) {
  const card = $('weather-chart-template').content.firstElementChild.cloneNode(true);
  const part = key => card.querySelector('[data-weather-' + key + ']');
  const title = part('title');
  title.id = 'weather-title-' + index;
  title.textContent = 'Précipitations · ' + point.name;
  card.setAttribute('aria-labelledby', title.id);
  const remove = part('remove');
  remove.hidden = index === 0;
  remove.setAttribute('aria-label', 'Retirer ' + point.name);
  remove.onclick = () => {
    comparisons = comparisons.filter(place => place !== point);
    applyWeather(true);
    addButton.focus();
  };
  const view = {card, point, canvas:part('plot'), summary:part('summary'),
    retention:part('retention'), detail:part('detail'), snowNote:part('snow-note'), rainDays:part('rain-days'), selected:-1};
  bindWeatherChart(view);
  weatherCharts.append(card);
  return view;
}

async function loadWeather() {
  request?.abort();
  request = new AbortController();
  const {signal} = request;
  chartViews.forEach(view => view.observer.disconnect());
  weatherCharts.replaceChildren();
  const views = [weatherPlace, ...comparisons].map(createWeatherChart);
  chartViews = views;
  const period = periodSeconds;
  const now = Date.now();
  const statusRequest = period !== defaultPeriod ? weatherJson('/radar/status', signal) : null;
  let forecastQueue = Promise.resolve();
  function queueForecast(url) {
    const result = forecastQueue.then(() => weatherJson(url, signal));
    forecastQueue = result.catch(() => {});
    return result;
  }
  await Promise.all(views.map(async view => {
    await loadWeatherChart(view, period, now, signal, statusRequest, queueForecast);
    if (signal.aborted) return;
    const ready = views.filter(item => item.chart);
    const start = Math.min(...ready.map(item => item.chart.start));
    const end = Math.max(...ready.map(item => item.chart.end));
    const maxRate = Math.max(...ready.map(item => item.chart.maxRate));
    const maxTotal = Math.max(...ready.map(item => item.chart.maxTotal));
    for (const item of ready) {
      Object.assign(item.chart, {start, end, maxRate, maxTotal});
      drawWeather(item);
    }
  }));
}

const weatherRate = frame => frame.mm * hour / (frame.end - frame.start);
const weatherScale = maximum => Math.max(1, Math.ceil(maximum / 5) * 5);

// Paris midnight always falls on a UTC hour. Split each radar bucket at any
// midnight it crosses and allocate its amount proportionally to the overlap.
const parisDate = new Intl.DateTimeFormat('sv-SE', {timeZone:'Europe/Paris', dateStyle:'short'});

function rainyDays(frames) {
  const days = new Map();
  for (const frame of frames) {
    if (!frame.available) continue;
    const rate = Math.max(0, frame.mm - frame.snow) / (frame.end - frame.start);
    for (let start = frame.start; start < frame.end;) {
      const end = Math.min(frame.end, (Math.floor(start / hour) + 1) * hour);
      const date = parisDate.format(start);
      const day = days.get(date) || {start, end, duration:0, rain:0};
      day.end = end;
      day.duration += end - start;
      day.rain += rate * (end - start);
      days.set(date, day);
      start = end;
    }
  }
  const complete = [...days].filter(([date, day]) =>
    parisDate.format(day.start - 1) !== date &&
    parisDate.format(day.end) !== date &&
    day.duration === day.end - day.start);
  const wet = complete.filter(([, day]) => day.rain >= 1 - 1e-9).length;
  return {wet, total:complete.length};
}

async function loadWeatherChart(view, period, now, signal, statusRequest, queueForecast) {
  const forecastHours = period <= 259200 ? 6 : 0;
  const forecastEnd = now + forecastHours * hour;
  const {lat, lon} = view.point;
  const query = new URLSearchParams({lat, lon});
  const [historyResult, forecastResult] = await Promise.allSettled([
    readWeatherHistory(view.point, period, signal, statusRequest),
    forecastHours ? queueForecast('/precipitation/point?' + query) : null,
  ]);
  if (signal.aborted) return;
  const history = historyResult.value;
  view.retention.hidden = period <= 7 * 86400 || history?.source !== 'france' ||
    !(history.history_hours_available > 0);
  const historyFrames = weatherFrames(history, false, now);
  const historyEnd = Date.parse(history?.period_end) || historyFrames.at(-1)?.end || now;
  const calendarDays = period > 7 * 86400 && Number.isFinite(Date.parse(history?.period_start));
  const from = calendarDays ? Date.parse(history.period_start)
    : Math.max(now - 3 * hour, Math.min(now, historyEnd)) - period * 1000;
  const end = calendarDays ? historyEnd : forecastEnd;
  const observed = historyFrames.filter(frame => frame.start >= from);
  const {wet, total} = rainyDays(observed);
  view.rainDays.textContent = total
    ? `${number.format(100 * wet / total)} % de journées pluvieuses (${wet}/${total}, seuil de 1 mm)`
    : 'Journées pluvieuses · aucune journée complète dans les observations.';
  const predicted = weatherFrames(forecastResult.value, true, end);
  const covered = observed.reduce((sum, frame) => sum + (frame.available ? frame.end - frame.start : 0), 0);
  const totals = frames => {
    const usable = frames.filter(frame => frame.available);
    return usable.length ? number.format(usable.reduce((sum, frame) => sum + frame.mm, 0)) + ' mm' : 'indisponible';
  };
  const predictedCoverage = predicted.reduce((sum, frame) => sum + (frame.available ? frame.end - frame.start : 0), 0);
  const forecastPartial = predictedCoverage && predictedCoverage < 5.5 * hour;
  view.summary.textContent = (periods.get(period) || '2j') + (forecastHours ? ' + 6 h prévues' : '') + ' · Observé ' + totals(observed)
    + (covered && (covered < (calendarDays ? end - from : period * 1000) - 60000 || (!calendarDays && now - historyEnd > 15 * 60000)) ? ' (partiel)' : '')
    + (observed.some(frame => frame.partialDay && frame.available) ? ' · journée en cours incluse' : '')
    + (forecastHours ? ' · Prévu ' + totals(predicted) + (forecastPartial ? ' (partiel)' : '') : '');
  const frames = [...observed, ...predicted];
  const available = frames.filter(frame => frame.available);
  view.snowNote.hidden = !available.some(frame => frame.snow > 0);
  view.chart = {start:from, now, end, frames,
    maxRate:weatherScale(Math.max(0, ...available.map(weatherRate))),
    maxTotal:weatherScale(available.reduce((sum, frame) => sum + frame.mm, 0))};
}

function drawWeather(view) {
  const {canvas, chart, selected} = view;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  if (!chart || !width) return;
  const context = canvas.getContext('2d');
  context.scale(ratio, ratio);
  const left = 34, right = width - 34, top = 25, bottom = height - 30;
  const {start, now, end, frames, maxRate, maxTotal} = chart;
  const x = time => left + (time - start) / (end - start) * (right - left);
  const y = (value, max) => bottom - value / max * (bottom - top);

  context.font = '10px system-ui';
  context.fillStyle = '#dce6df';
  context.fillText('mm/h', 0, 13);
  context.fillStyle = '#55d6e4';
  context.fillText('mm', right + 4, 13);
  for (const fraction of [0, 0.5, 1]) {
    const lineY = y(fraction, 1);
    context.fillStyle = '#ffffff26';
    context.fillRect(left, lineY, right - left, 1);
    context.fillStyle = '#dce6df';
    context.fillText(number.format(maxRate * fraction), 0, lineY + 3);
    context.fillStyle = '#55d6e4';
    context.fillText(number.format(maxTotal * fraction), right + 4, lineY + 3);
  }
  const day = 24 * hour;
  const step = [hour, 3 * hour, 6 * hour, 12 * hour, day, 7 * day, 30 * day, 90 * day]
    .find(value => (end - start) / value <= (width < 480 ? 5 : 9)) || 90 * day;
  const tickLabel = new Intl.DateTimeFormat('fr-FR', step < day
    ? {timeZone:'Europe/Paris', hour:'2-digit'}
    : {timeZone:'Europe/Paris', day:'numeric', month:'short'});
  for (let tick = Math.ceil(start / step) * step; tick < end; tick += step) {
    const tickX = x(tick);
    context.fillStyle = '#ffffff26';
    context.fillRect(tickX, top, 1, bottom - top);
    const label = tickLabel.format(tick);
    const halfLabel = context.measureText(label).width / 2;
    if (tickX > left + halfLabel && tickX < right - halfLabel) {
      context.fillStyle = '#a7b5ab';
      context.fillText(label, tickX - halfLabel, bottom + 12);
    }
  }
  const nowX = x(now);
  context.fillStyle = '#ffffff14';
  if (now < end) context.fillRect(nowX, top, right - nowX, bottom - top);
  let cumulative = 0;
  for (const [index, frame] of frames.entries()) {
    const barX = x(frame.start);
    const barWidth = Math.max(1, x(frame.end) - barX - 1);
    if (!frame.available) continue;
    const amount = weatherRate(frame);
    const barY = y(amount, maxRate);
    context.fillStyle = frame.forecast ? '#77b6d5' :
      amount >= 10 ? '#ce3d91' : amount >= 5 ? '#fa674e' : amount >= 2 ? '#ffba49' : '#78c68b';
    context.fillRect(barX, barY, barWidth, bottom - barY);
    if (frame.snow > 0 && frame.mm > 0) {
      context.fillStyle = '#eaf5ff';
      context.fillRect(barX, barY, barWidth, (bottom - barY) * Math.min(1, frame.snow / frame.mm));
    }
    if (index === selected) {
      context.fillStyle = '#ffffff30';
      context.fillRect(barX, top, barWidth, bottom - top);
    }
    context.strokeStyle = '#55d6e4';
    context.lineWidth = 1.5;
    context.setLineDash(frame.forecast ? [4, 3] : []);
    context.beginPath();
    context.moveTo(barX, y(cumulative, maxTotal));
    cumulative += frame.mm;
    context.lineTo(x(frame.end), y(cumulative, maxTotal));
    context.stroke();
  }
  context.setLineDash([]);
  context.fillStyle = '#edf4ef';
  if (now <= end) {
    context.fillRect(nowX, top, 1, bottom - top);
    context.fillText('Maintenant', Math.min(right - 53, nowX - 24), top - 5);
  }
  context.fillText(timeLabel.format(start), left, height - 10);
  const endLabel = timeLabel.format(end);
  context.fillText(endLabel, right - context.measureText(endLabel).width, height - 10);
}

function showWeatherFrame(view, index) {
  view.selected = index;
  const frame = view.chart.frames[index];
  view.detail.textContent = !frame?.available ? 'Données indisponibles sur cet intervalle.' :
    timeLabel.format(frame.start) + ' → ' + timeLabel.format(frame.end) + ' · '
    + (frame.forecast ? 'Prévu' : 'Observé') + ' ' + number.format(frame.mm) + ' mm'
    + (frame.partialDay ? ' · journée en cours' : '')
    + (frame.snow > 0 ? ' · Neige estimée ' + number.format(frame.snow) + ' mm équiv. eau' : '');
  drawWeather(view);
}

function bindWeatherChart(view) {
  const {canvas} = view;
  function inspectPointer(event) {
    const {chart} = view;
    if (!chart) return;
    const fraction = (event.clientX - canvas.getBoundingClientRect().left - 34) / (canvas.clientWidth - 68);
    const time = chart.start + fraction * (chart.end - chart.start);
    showWeatherFrame(view, chart.frames.findIndex(frame => frame.start <= time && time < frame.end));
  }
  canvas.addEventListener('pointermove', event => {
    if (event.pointerType !== 'touch') inspectPointer(event);
  });
  canvas.addEventListener('click', inspectPointer);
  canvas.addEventListener('keydown', event => {
    if (!view.chart?.frames.length || !['ArrowLeft','ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    const next = view.selected + (event.key === 'ArrowRight' ? 1 : -1);
    showWeatherFrame(view, Math.max(0, Math.min(view.chart.frames.length - 1, next)));
  });
  view.observer = new ResizeObserver(() => drawWeather(view));
  view.observer.observe(canvas);
}

function sameWeatherPlace(a, b) {
  return Math.abs(a.lat - b.lat) < 0.00001 && Math.abs(a.lon - b.lon) < 0.00001;
}

function comparisonFromUrl(value) {
  try {
    const [lat, lon, name] = JSON.parse(value);
    if (Number.isFinite(lat) && Math.abs(lat) <= 90 && Number.isFinite(lon) && Math.abs(lon) <= 180 &&
        typeof name === 'string' && name.trim()) return {lat, lon, name:name.trim().slice(0, 120)};
  } catch {
    return null;
  }
  return null;
}

function returnMapZoom() {
  const zoom = Number(new URLSearchParams(location.search).get('z'));
  return Number.isInteger(zoom) && zoom >= 3 && zoom <= 18 ? zoom : 12;
}

function weatherUrl() {
  const url = new URL('/meteo', location.origin);
  for (const key of ['lat','lon','name']) url.searchParams.set(key, weatherPlace[key]);
  url.searchParams.set('z', returnMapZoom());
  url.searchParams.set('period', periodSeconds);
  comparisons.forEach(({lat, lon, name}) => url.searchParams.append('compare', JSON.stringify([lat, lon, name])));
  return url;
}

function applyWeather(updateUrl = false) {
  addingLocation = false;
  addButton.disabled = comparisons.length + 1 >= maximumLocations;
  addButton.setAttribute('aria-pressed', 'false');
  setComparisonStatus('');
  $('place-query').value = weatherPlace.name;
  const mapParams = new URLSearchParams({
    lat: weatherPlace.lat, lon: weatherPlace.lon, z: returnMapZoom(),
  });
  $('map-return').href = '/?' + mapParams;
  document.querySelectorAll('[data-place]').forEach(button => {
    button.setAttribute('aria-pressed', String(!button.hidden && [weatherPlace, ...comparisons].some(place => sameWeatherPlace(place, weatherPlaces[button.dataset.place]))));
  });
  radarPeriods.set(periodSeconds);
  const url = weatherUrl();
  if (updateUrl && url.href !== location.href) history.pushState(null, '', url);
  loadWeather();
}

function readWeatherUrl() {
  const params = new URLSearchParams(location.search);
  const lat = Number(params.get('lat'));
  const lon = Number(params.get('lon'));
  const name = params.get('name')?.trim().slice(0, 120);
  const hasPoint = params.get('lat')?.trim() && params.get('lon')?.trim() &&
    Math.abs(lat) <= 90 && Math.abs(lon) <= 180;
  weatherPlace = hasPoint ? Object.values(weatherPlaces).find(point => point.lat === lat && point.lon === lon)
    || {lat, lon, name:name || lat.toFixed(4) + ', ' + lon.toFixed(4)} : Object.values(weatherPlaces)[0];
  comparisons = [];
  for (const value of params.getAll('compare')) {
    const point = comparisonFromUrl(value);
    if (point && ![weatherPlace, ...comparisons].some(place => sameWeatherPlace(place, point))) {
      comparisons.push(point);
      if (comparisons.length + 1 === maximumLocations) break;
    }
  }
  const period = Number(params.get('period') ?? Number(params.get('days')) * 86400);
  periodSeconds = periods.has(period) || period === 172800 ? period : defaultPeriod;
  const url = weatherUrl();
  if (url.href !== location.href) history.replaceState(null, '', url);
  applyWeather();
}

function selectWeatherPlace(point) {
  if (addingLocation) {
    if ([weatherPlace, ...comparisons].some(place => sameWeatherPlace(place, point))) {
      setComparisonStatus('Ce lieu est déjà affiché. Choisissez un autre lieu.');
      return;
    }
    comparisons.push(point);
    applyWeather(true);
    return;
  }
  comparisons = comparisons.filter(place => !sameWeatherPlace(place, point));
  weatherPlace = point;
  applyWeather(true);
  window.dispatchEvent(new Event('weatherplacechange'));
}

addButton.onclick = () => {
  closePlaceSearch();
  addingLocation = !addingLocation;
  addButton.setAttribute('aria-pressed', String(addingLocation));
  setComparisonStatus(addingLocation ? 'Recherchez un lieu à comparer ou choisissez un favori.' : '');
  $('place-query').value = addingLocation ? '' : weatherPlace.name;
  if (addingLocation) $('place-query').focus();
};
document.querySelectorAll('[data-place]').forEach((button,index) => {
  const place = Object.keys(weatherPlaces)[index];
  if (!place) {button.hidden = true; return;}
  button.dataset.place = place; button.textContent = weatherPlaces[place].name;
  button.onclick = () => selectWeatherPlace(weatherPlaces[button.dataset.place]);
});
window.addEventListener('popstate', () => {
  closePlaceSearch();
  readWeatherUrl();
  window.dispatchEvent(new Event('weatherplacechange'));
});
readWeatherUrl();
