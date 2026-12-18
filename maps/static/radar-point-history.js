'use strict';

function requestRadarPointHistory(latlng, rangeWindow, periodSeconds, fetcher = fetch) {
  const query = new URLSearchParams({lat:String(latlng.lat), lon:String(latlng.lng)});
  if (rangeWindow) {
    query.set('source', rangeWindow.paca && rangeWindow.source === 'france' ? 'auto' : rangeWindow.source);
    query.set('from', rangeWindow.from);
    query.set('to', rangeWindow.to);
    query.set('period_seconds', String(periodSeconds));
    if (rangeWindow.paca) {
      query.set('paca_from', rangeWindow.paca.from);
      query.set('paca_to', rangeWindow.paca.to);
    }
  }
  return fetcher(`/radar/point-history?${query}`, {cache:'no-store'});
}

function radarPeriodSlider(onChange) {
  const input = document.getElementById('radar-period-slider');
  const output = document.getElementById('radar-period-value');
  const steps = [...input.list.options].map(option => ({seconds:Number(option.dataset.seconds), label:option.label}));
  const scale = document.getElementById('radar-period-scale');
  [0, 4, 6, 8, 10, 12].forEach(index => {
    const label = document.createElement('span');
    label.style.left = (index / (steps.length - 1) * 100) + '%';
    label.textContent = steps[index].seconds === 604800 ? '1w' : steps[index].label;
    scale.append(label);
  });
  const periods = new Map(steps.map(({seconds, label}) => [seconds, label]));
  function set(seconds, available = () => true) {
    const index = steps.findIndex(step => step.seconds >= seconds);
    const label = periods.get(seconds) || '2j';
    input.value = index;
    input.disabled = !steps.some(step => available(step.seconds));
    input.setAttribute('aria-valuetext', label);
    output.value = label;
  }
  input.addEventListener('input', () => {
    const step = steps[Number(input.value)];
    input.setAttribute('aria-valuetext', step.label);
    output.value = step.label;
  });
  input.addEventListener('change', () => {
    const {seconds, label} = steps[Number(input.value)];
    onChange(seconds, label);
  });
  return {periods, set};
}

if (typeof module !== 'undefined' && module.exports) module.exports = {requestRadarPointHistory};
