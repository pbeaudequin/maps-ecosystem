'use strict';

(() => {
  let editor, current, revision = 0, baseline = '', timer, flight, conflict = false;
  let session = 0, editing = false, loading = false, closing = false;
  const canvas = document.createElement('div'); canvas.id = 'annotations-canvas'; canvas.hidden = true; document.body.append(canvas);
  const panel = document.createElement('aside'); panel.id = 'annotations-panel'; panel.hidden = true;
  panel.setAttribute('aria-label', 'Annotations de la trace');
  panel.innerHTML = '<strong id="annotations-title"></strong><span id="annotations-status" role="status"></span><div class="annotations-actions"><button id="annotations-mode" type="button">Naviguer</button><button id="annotations-save" type="button">Enregistrer</button><button id="annotations-export" type="button">Exporter le brouillon</button><button id="annotations-share" type="button">Partager</button><button id="annotations-revoke" type="button" hidden>Révoquer le lien</button><button id="annotations-reload" type="button" hidden>Charger la version serveur</button><button id="annotations-close" type="button" aria-label="Fermer les annotations">×</button></div><div id="annotations-link" hidden><input readonly aria-label="Lien de partage en lecture seule"><button type="button">Copier</button></div><small>Annotations liées au terrain · Naviguer pour déplacer la carte</small>';
  document.body.append(panel);
  const status = text => {document.getElementById('annotations-status').textContent = text; document.getElementById('annotations-reload').hidden = !conflict;};
  const fingerprint = value => JSON.stringify(value, (_, item) => item && typeof item === 'object' && !Array.isArray(item) ? Object.fromEntries(Object.keys(item).sort().map(key => [key, item[key]])) : item);
  const endpoint = () => `/api/traces/${current.id}/annotations`;
  const key = () => `b8n-annotations-${current.id}`;
  function documentValue() {return {...current.document, elements: editor.getElements().map(e => ({...e, link: null}))};}
  function backup() {
    const value = documentValue();
    try {localStorage.setItem(key(), JSON.stringify({revision, document: value}));}
    catch {status('Sauvegarde locale impossible · enregistrez sur le serveur.');}
    return value;
  }
  function mode(value) {
    editing = value; canvas.hidden = !value; editor?.setEditing(value);
    syncLayers();
    document.body.classList.toggle('annotations-editing', value);
    document.getElementById('annotations-mode').textContent = value ? 'Naviguer' : 'Annoter';
    // Leaflet's global keyboard handler must not receive drawing shortcuts.
    if (value) map.keyboard.disable(); else map.keyboard.enable();
  }
  async function save() {
    clearTimeout(timer);
    if (flight) {await flight; if (fingerprint(documentValue()) !== baseline) return save(); return;}
    if (conflict) throw Error('Conflit : votre brouillon reste local. Chargez la version serveur ou exportez votre brouillon.');
    const value = backup(), serialized = fingerprint(value);
    if (serialized === baseline) return;
    const target = endpoint(), localKey = key(), activeSession = session;
    status('Enregistrement…');
    flight = (async () => {
      const response = await fetch(target, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({revision, document: value})});
      const data = await response.json();
      if (response.status === 409) {conflict = true; throw Error('Conflit avec un autre onglet. Brouillon local conservé ; exportez-le avant de recharger.');}
      if (!response.ok) throw Error('Enregistrement impossible. Brouillon local conservé.');
      if (activeSession !== session) return;
      revision = data.revision; baseline = serialized;
      setLayerDocument(current.id, documentValue());
      try {localStorage.setItem(localKey, JSON.stringify({revision, document: documentValue()}));} catch {}
      status('Enregistré');
    })().finally(() => {flight = null;});
    await flight;
    if (fingerprint(documentValue()) !== baseline) return save();
  }
  function showLink(url) {
    document.getElementById('annotations-revoke').hidden = !url;
    const box = document.getElementById('annotations-link'); box.hidden = !url;
    box.querySelector('input').value = url ? new URL(url, location.origin).href : '';
  }
  async function open(record) {
    if (loading) return;
    loading = true;
    try {
      if (editor) {await save(); mode(false); editor.destroy(); editor = null;}
      clearTimeout(timer); session++; conflict = false;
      closeTools();
      const response = await fetch(`/api/traces/${record.id}/annotations`);
      if (!response.ok) throw Error('Annotations indisponibles.');
      const data = await response.json();
      revision = data.revision;
      let doc = data.document || {schema: 1, projection: 'EPSG:3857', referenceZoom: 15, origin: [map.getCenter().lat, map.getCenter().lng], elements: []};
      baseline = data.document ? fingerprint(doc) : '';
      let restored = false;
      try {
        const local = JSON.parse(localStorage.getItem(`b8n-annotations-${record.id}`));
        if (local?.document && fingerprint(local.document) !== baseline) {
          if (local.revision === revision) {doc = local.document; restored = true;}
          else {conflict = true; doc = local.document; restored = true;}
        }
      } catch {}
      if (!traceRecords().some(item => item.id === record.id)) return;
      current = {id: record.id, name: record.name, document: doc};
      setLayerDocument(record.id, doc);
      panel.hidden = false; canvas.hidden = false;
      document.getElementById('annotations-title').textContent = record.name || 'Annotations';
      status('Chargement de l’éditeur…');
      const {mountEditor} = await import('/assets/annotations/editor.js');
      editor = mountEditor(canvas, {map, document: doc, onReady() {
        status(conflict ? 'Conflit · brouillon local conservé' : restored ? 'Brouillon local restauré' : 'Prêt');
      }, onChange(elements) {
        if (!editor || loading) return;
        current.document = {...current.document, elements};
        setLayerDocument(current.id, current.document);
        backup(); clearTimeout(timer);
        if (fingerprint(documentValue()) !== baseline && !conflict) timer = setTimeout(() => save().catch(error => status(error.message)), 1000);
      }});
      showLink(data.shareUrl); mode(!conflict);
    } catch (error) {
      if (!editor) {panel.hidden = true; canvas.hidden = true; current = null;}
      throw error;
    } finally {loading = false;}
  }
  const layers = new Map();
  const pane = map.createPane('traceAnnotations'); pane.style.zIndex = '450'; pane.style.pointerEvents = 'none';
  function traceRecords() {
    const currentTrace = window.currentMapTrace();
    const traces = [currentTrace, ...window.getSavedMapTraces(), ...(window.getImportedProfiles?.() || [])];
    return [...new Map(traces.filter(trace => trace.points.length >= 2 && trace.cloud?.id)
      .map(trace => [trace.cloud.id, {id: trace.cloud.id, name: trace.title || trace.name}])).values()];
  }
  function removeLayer(entry) {
    entry.layer?.remove();
  }
  function layerVisible(entry) {return layers.get(entry.id) === entry && !(editing && current?.id === entry.id);}
  async function renderLayer(entry) {
    if (!layerVisible(entry)) {removeLayer(entry); return;}
    const doc = entry.document;
    if (!doc?.elements.length) {removeLayer(entry); return;}
    const key = fingerprint(doc);
    if (entry.rendered === key && entry.layer) {entry.layer.addTo(map); return;}
    if (entry.rendering === key) return;
    entry.rendering = key;
    try {
      const {annotationOverlay} = await import('/assets/annotations/editor.js');
      const rendered = await annotationOverlay(map, doc);
      if (entry.rendering !== key || !layerVisible(entry)) return;
      removeLayer(entry); if (entry.url) URL.revokeObjectURL(entry.url);
      entry.layer = null; entry.url = null; entry.rendered = key;
      if (!rendered) return;
      entry.url = URL.createObjectURL(new Blob([rendered.svg], {type: 'image/svg+xml'}));
      entry.layer = L.imageOverlay(entry.url, rendered.bounds, {pane: 'traceAnnotations', interactive: false,
        className: 'trace-annotation-image', alt: ''}).addTo(map);
      entry.layer.getElement().dataset.traceId = entry.id;
    } catch {notice('Affichage des annotations impossible. Réessayez avec Annoter.');}
    finally {if (entry.rendering === key) entry.rendering = null;}
  }
  function setLayerDocument(id, doc) {
    const entry = layers.get(id);
    if (entry) {entry.document = doc; renderLayer(entry);}
  }
  async function loadLayer(entry) {
    try {
      const response = await fetch(`/api/traces/${entry.id}/annotations`, {signal: entry.request.signal});
      if (!response.ok) throw Error('Annotations indisponibles.');
      const data = await response.json();
      if (layers.get(entry.id) !== entry) return;
      let doc = data.document;
      try {
        const local = JSON.parse(localStorage.getItem(`b8n-annotations-${entry.id}`));
        if (local?.document && fingerprint(local.document) !== fingerprint(doc)) doc = local.document;
      } catch {}
      // An editor may have changed the scene while the initial fetch was running.
      if (current?.id === entry.id && editor) doc = documentValue();
      entry.document = doc; renderLayer(entry);
    } catch (error) {if (error.name !== 'AbortError') notice(error.message);}
  }
  function syncLayers() {
    const records = traceRecords(), ids = new Set(records.map(record => record.id));
    for (const [id, entry] of layers) if (!ids.has(id)) {
      layers.delete(id); entry.request.abort(); removeLayer(entry);
      if (entry.url) URL.revokeObjectURL(entry.url);
    }
    for (const record of records) {
      if (!layers.has(record.id)) {
        const entry = {...record, request: new AbortController()}; layers.set(record.id, entry); loadLayer(entry);
      } else renderLayer(layers.get(record.id));
    }
    if (editor && current && !closing && !ids.has(current.id)) closeEditor(true);
  }
  window.addEventListener('tracechange', syncLayers);
  window.addEventListener('importedprofileschange', syncLayers);
  syncLayers();

  // Read the live scene first, including edits still waiting for autosave.
  window.getTraceAnnotationsForPrint = async traceId => {
    if (editor && current?.id === traceId) return documentValue();
    const response = await fetch(`/api/traces/${encodeURIComponent(traceId)}/annotations`);
    if (!response.ok) throw Error('Annotations indisponibles pour le PDF.');
    return (await response.json()).document;
  };
  window.openTraceAnnotations = async input => {
    try {
      const saved = input.save ? await input.save() : input.cloud || input;
      await open({id: saved.id, name: input.title || input.name});
    } catch (error) {notice(error.message); status(error.message);}
  };
  document.getElementById('annotations-mode').onclick = () => mode(!editing);
  document.getElementById('annotations-save').onclick = () => save().catch(error => status(error.message));
  async function closeEditor(sourceRemoved = false) {
    if (!editor || closing) return;
    closing = true;
    try {if (!conflict) await save();}
    catch (error) {
      if (!sourceRemoved) {closing = false; status(error.message); return;}
      backup(); notice(error.message);
    }
    mode(false); editor.destroy(); editor = null; current = null;
    canvas.hidden = true; panel.hidden = true; session++; closing = false; syncLayers();
  }
  document.getElementById('annotations-close').onclick = () => closeEditor();
  document.getElementById('annotations-reload').onclick = async () => {
    if (!confirm('Remplacer le brouillon local par la version serveur ? Exportez-le d’abord si vous souhaitez le conserver.')) return;
    const record = {id: current.id, name: current.name};
    clearTimeout(timer);
    try {
      localStorage.removeItem(key()); mode(false); editor.destroy(); editor = null;
      await open(record);
    } catch (error) {status(error.message);}
  };
  document.getElementById('annotations-export').onclick = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(documentValue(), null, 2)], {type: 'application/json'}));
    const link = document.createElement('a'); link.href = url; link.download = 'annotations.maps.json'; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  document.getElementById('annotations-share').onclick = async event => {
    event.currentTarget.disabled = true;
    try {
      await save();
      const response = await fetch(endpoint() + '/share', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({revision})});
      if (!response.ok) throw Error('Partage impossible.');
      showLink((await response.json()).url); status('Lien en lecture seule · instantané publié');
    } catch (error) {status(error.message);}
    finally {document.getElementById('annotations-share').disabled = false;}
  };
  document.getElementById('annotations-revoke').onclick = async () => {
    try {
      const response = await fetch(endpoint() + '/share', {method: 'DELETE'});
      if (response.ok) {showLink(null); status('Lien révoqué');} else status('Révocation impossible.');
    } catch {status('Révocation impossible.');}
  };
  document.querySelector('#annotations-link button').onclick = async () => {
    const input = document.querySelector('#annotations-link input');
    try {await navigator.clipboard.writeText(input.value); status('Lien copié');}
    catch {input.select(); status('Copiez le lien sélectionné.');}
  };
  // Preserve the last edits locally without depending on an unload network request.
  window.addEventListener('beforeunload', event => {
    if (editor && fingerprint(backup()) !== baseline) {event.preventDefault(); event.returnValue = '';}
  });
  document.addEventListener('keydown', event => {
    if (editing && !canvas.contains(event.target) && !event.target.closest('#annotations-panel input')) {
      if (event.key === 'Escape') mode(false);
      event.stopPropagation();
    }
  }, true);
  canvas.addEventListener('keydown', event => {
    if (!editing || !editor || event.target.closest('#annotations-panel')) return;
    if (event.key === 'Escape') {mode(false); event.preventDefault();}
    event.stopPropagation();
  });
})();
