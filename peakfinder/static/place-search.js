'use strict';

function initPlaceSearch(center, choose) {
  const dialog = document.getElementById('place-search');
  const input = document.getElementById('place-query');
  const list = document.getElementById('place-results');
  const status = document.getElementById('place-status');
  const toggle = document.getElementById('search-toggle');
  let timer;
  let request;
  let results = [];
  let active = -1;

  function resetResults() {
    clearTimeout(timer);
    request?.abort();
    request = null;
    results = [];
    active = -1;
    list.replaceChildren();
    list.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
    input.removeAttribute('aria-busy');
  }

  function select(index) {
    active = index;
    [...list.children].forEach((item, position) => item.setAttribute('aria-selected', String(position === index)));
    const item = list.children[index];
    input.setAttribute('aria-activedescendant', item.id);
    item.scrollIntoView({block: 'nearest'});
  }

  function useResult(index) {
    const place = results[index];
    if (!place) return;
    dialog.close();
    choose(place);
  }

  function search(delay = 260) {
    resetResults();
    const q = input.value.trim();
    if (q.length < 3) {
      status.textContent = 'Saisissez au moins 3 caractères.';
      return;
    }
    const {lat, lon} = center();
    const params = new URLSearchParams({q, lat: lat.toFixed(3), lon: lon.toFixed(3)});
    status.textContent = 'Recherche…';
    input.setAttribute('aria-busy', 'true');
    timer = setTimeout(async () => {
      const current = new AbortController();
      request = current;
      try {
        const response = await fetch('/search?' + params, {signal: current.signal});
        if (!response.ok) throw new Error('Recherche indisponible');
        const data = await response.json();
        if (request !== current || !dialog.open) return;
        results = data.results.filter(place => typeof place.name === 'string' &&
          Number.isFinite(place.lat) && Math.abs(place.lat) <= 85 &&
          Number.isFinite(place.lon) && Math.abs(place.lon) <= 180);
        list.replaceChildren(...results.map((place, index) => {
          const item = document.createElement('li');
          item.id = 'place-result-' + index;
          item.setAttribute('role', 'option');
          item.setAttribute('aria-selected', 'false');
          const name = document.createElement('strong');
          name.textContent = place.name;
          const detail = document.createElement('small');
          detail.textContent = place.detail || '';
          item.append(name, detail);
          item.addEventListener('pointerdown', event => event.preventDefault());
          item.addEventListener('click', () => useResult(index));
          return item;
        }));
        input.setAttribute('aria-expanded', String(results.length > 0));
        list.hidden = results.length === 0;
        status.textContent = results.length ? '' : 'Aucun lieu trouvé.';
      } catch (error) {
        if (request === current && dialog.open) status.textContent = 'Recherche indisponible. Réessayez avec Entrée.';
      } finally {
        if (request === current) input.removeAttribute('aria-busy');
      }
    }, delay);
  }

  function open() {
    if (!dialog.open) dialog.showModal();
    input.focus();
    input.select();
    search();
  }

  toggle.addEventListener('click', open);
  dialog.addEventListener('close', resetResults);
  document.getElementById('search-close').addEventListener('click', () => dialog.close());
  input.addEventListener('input', event => { if (!event.isComposing) search(); });
  input.addEventListener('compositionstart', resetResults);
  input.addEventListener('compositionend', () => search());
  input.addEventListener('keydown', event => {
    if (event.isComposing) return;
    if (event.key === 'Enter') {
      event.preventDefault();
      if (results.length) useResult(Math.max(0, active));
      else search(0);
    }
    if (!results.length || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
    event.preventDefault();
    const delta = event.key === 'ArrowDown' ? 1 : -1;
    select((active < 0 ? (delta > 0 ? 0 : results.length - 1) : active + delta + results.length) % results.length);
  });
  document.addEventListener('keydown', event => {
    if (event.key !== '/' || event.repeat || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.target.isContentEditable || event.target.closest?.('input, textarea, select')) return;
    event.preventDefault();
    open();
  });
}
