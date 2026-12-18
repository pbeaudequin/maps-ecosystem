import React from 'react';
import {createRoot} from 'react-dom/client';
import {Excalidraw, CaptureUpdateAction, convertToExcalidrawElements, exportToCanvas, exportToSvg, getCommonBounds, newElementWith} from '@excalidraw/excalidraw';
import '@excalidraw/excalidraw/index.css';

const markerContents = {
  '⬆️': '<circle cx="32" cy="40" r="29" fill="#3478d4" stroke="white" stroke-width="4"/><path d="M32 17 15 37h10v26h14V37h10z" fill="white"/>',
  '➡️': '<circle cx="32" cy="40" r="29" fill="#3478d4" stroke="white" stroke-width="4"/><path d="M49 40 29 23v10H9v14h20v10z" fill="white"/>',
  '⬇️': '<circle cx="32" cy="40" r="29" fill="#3478d4" stroke="white" stroke-width="4"/><path d="m32 63 17-20H39V17H25v26H15z" fill="white"/>',
  '⬅️': '<circle cx="32" cy="40" r="29" fill="#3478d4" stroke="white" stroke-width="4"/><path d="M15 40 35 57V47h20V33H35V23z" fill="white"/>',
  '🏔️': '<path d="M3 68 25 28l9 15 8-13 20 38z" fill="#4c9b68" stroke="#26392b" stroke-width="3" stroke-linejoin="round"/><path d="m25 28 9 15 6-10-6-9-4 7-4-9zM42 30l8 13-9-4-7 4z" fill="white"/><path d="m3 68 21-14 12 8 11-11 15 17z" fill="#77b86f"/>',
  '⚠️': '<path d="M32 7 62 69H2z" fill="#ffd84a" stroke="#352b0a" stroke-width="4" stroke-linejoin="round"/><path d="M32 25v22" stroke="#352b0a" stroke-width="7" stroke-linecap="round"/><circle cx="32" cy="57" r="4" fill="#352b0a"/>',
  '📸': '<path d="M8 25h13l5-8h14l5 8h11a5 5 0 0 1 5 5v34a5 5 0 0 1-5 5H8a5 5 0 0 1-5-5V30a5 5 0 0 1 5-5" fill="#3b4745" stroke="#18251f" stroke-width="3"/><circle cx="33" cy="46" r="14" fill="#f5f6f1" stroke="#18251f" stroke-width="4"/><circle cx="33" cy="46" r="8" fill="#63a6df"/><path d="M47 32h8" stroke="#ffcf4a" stroke-width="5" stroke-linecap="round"/>',
  '🏕️': '<path d="M3 68 31 13l30 55z" fill="#4c9b68" stroke="#26392b" stroke-width="4" stroke-linejoin="round"/><path d="m31 13 8 15-8 8-8-8z" fill="white"/><path d="m25 68 8-22 9 22z" fill="#e36b45" stroke="#26392b" stroke-width="3"/><path d="M5 70h54" stroke="#26392b" stroke-width="4" stroke-linecap="round"/>',
  '💧': '<path d="M32 7C25 22 10 37 10 52a22 22 0 0 0 44 0C54 37 39 22 32 7" fill="#45a8e8" stroke="#176b9c" stroke-width="4"/><path d="M22 51c0-6 4-12 8-17" fill="none" stroke="white" stroke-width="5" stroke-linecap="round"/>',
  '🅿️': '<rect x="4" y="7" width="56" height="66" rx="13" fill="#3478d4" stroke="white" stroke-width="4"/><path d="M25 61V20h14c11 0 17 7 17 17S50 54 39 54h-5v7zm9-16h5c5 0 8-3 8-8s-3-8-8-8h-5z" fill="white"/>',
};
const isMapMarker = symbol => Object.hasOwn(markerContents, symbol);
const markerSvg = symbol => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 80">${markerContents[symbol] || ''}</svg>`;
const markerImage = async symbol => {
  const image = new Image();
  image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(markerSvg(symbol))}`;
  await image.decode();
  return image;
};

// Export the geographic scene independently of the editor's current camera.
export async function drawAnnotationsForPrint(ctx, map, document) {
  window.EXCALIDRAW_ASSET_PATH = new URL('./', import.meta.url).href;
  // The print window has no mounted editor to load its fonts/styles.
  if (!window.document.querySelector('link[data-annotation-editor]')) {
    await new Promise((resolve, reject) => {
      const link = window.document.createElement('link');
      link.rel = 'stylesheet'; link.href = new URL('editor.css', import.meta.url).href;
      link.dataset.annotationEditor = ''; link.onload = resolve;
      link.onerror = () => reject(Error('Styles des annotations indisponibles.'));
      window.document.head.append(link);
    });
  }
  const scale = 2 ** (map.getZoom() - document.referenceZoom);
  const visible = document.elements.filter(element => !element.isDeleted);
  const markers = visible.filter(element => isMapMarker(element.customData?.mapsMarker));
  // Geometry follows the fitted map; chosen stroke widths stay legible in the PDF.
  const elements = visible.filter(element => !isMapMarker(element.customData?.mapsMarker))
    .map(element => ({...element, strokeWidth: element.strokeWidth / scale}));
  const origin = map.latLngToContainerPoint(document.origin);
  if (elements.length) {
    const padding = Math.ceil(Math.max(10, ...elements.map(element => element.strokeWidth / 2 + 2)));
    const [minX, minY] = getCommonBounds(elements);
    let width, height;
    const canvas = await exportToCanvas({elements, files: {}, exportPadding: padding,
      appState: {exportBackground: false, exportWithDarkMode: false},
      getDimensions: (w, h) => {
        width = w; height = h;
        const canvasScale = Math.min(2, 4096 / Math.max(w, h));
        return {width: w * canvasScale, height: h * canvasScale, scale: canvasScale};
      }});
    ctx.drawImage(canvas, origin.x + (minX - padding) * scale,
      origin.y + (minY - padding) * scale, width * scale, height * scale);
  }
  for (const marker of markers) {
    const image = await markerImage(marker.customData.mapsMarker);
    ctx.drawImage(image, origin.x + marker.x * scale, origin.y + marker.y * scale,
      marker.width * scale, marker.height * scale);
  }
}

// Read-only geographic SVGs scale with Leaflet without mounting another editor.
export async function annotationOverlay(map, scene) {
  window.EXCALIDRAW_ASSET_PATH = new URL('./', import.meta.url).href;
  const elements = scene.elements.filter(element => !element.isDeleted);
  if (!elements.length) return null;
  const padding = 10, [minX, minY] = getCommonBounds(elements);
  const svg = await exportToSvg({elements, files: {}, exportPadding: padding,
    appState: {exportBackground: false, exportWithDarkMode: false}});
  const markers = elements.filter(element => isMapMarker(element.customData?.mapsMarker));
  for (const marker of markers) {
    const text = [...svg.querySelectorAll('text')].find(node => node.textContent === marker.customData.mapsMarker &&
      node.getAttribute('font-size') === `${marker.fontSize}px`);
    text?.closest('g')?.remove();
  }
  for (const marker of markers) {
    const icon = new DOMParser().parseFromString(markerSvg(marker.customData.mapsMarker), 'image/svg+xml').documentElement;
    icon.setAttribute('x', String(marker.x - minX + padding));
    icon.setAttribute('y', String(marker.y - minY + padding));
    icon.setAttribute('width', String(marker.width)); icon.setAttribute('height', String(marker.height));
    svg.append(icon);
  }
  const origin = map.project(scene.origin, scene.referenceZoom);
  const left = origin.x + minX - padding, top = origin.y + minY - padding;
  return {svg: svg.outerHTML, bounds: [map.unproject([left, top], scene.referenceZoom),
    map.unproject([left + Number(svg.getAttribute('width')), top + Number(svg.getAttribute('height'))], scene.referenceZoom)]};
}

// The host owns the map camera and persistence; Excalidraw owns drawing/history.
export function mountEditor(container, options) {
  window.EXCALIDRAW_ASSET_PATH = new URL('./', import.meta.url).href;
  if (!document.querySelector('link[data-annotation-editor]')) {
    const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = new URL('editor.css', import.meta.url).href; link.dataset.annotationEditor = ''; document.head.append(link);
  }
  let api, editing = false, destroyed = false, syncing = false, frame, pendingMarker = null;
  const root = createRoot(container);
  const camera = () => {
    const origin = options.map.project(options.document.origin, 15);
    const zoom = 2 ** (options.map.getZoom() - 15);
    const center = options.map.project(options.map.getCenter(), 15);
    const size = options.map.getSize();
    return {scrollX: origin.x - center.x + size.x / (2 * zoom),
      scrollY: origin.y - center.y + size.y / (2 * zoom), zoom: {value: zoom}};
  };
  const sync = () => {
    if (!api || destroyed) return;
    syncing = true;
    api.updateScene({appState: {...camera(), viewBackgroundColor: 'transparent'}, captureUpdate: CaptureUpdateAction.NEVER});
    syncing = false;
  };
  const setWidth = width => {
    if (!api) return;
    const selected = api.getAppState().selectedElementIds;
    api.updateScene({elements: api.getSceneElements().map(element => selected[element.id]
      ? newElementWith(element, {strokeWidth: width}) : element),
      appState: {currentItemStrokeWidth: width}, captureUpdate: CaptureUpdateAction.IMMEDIATELY});
  };
  const addMarker = symbol => {
    pendingMarker = symbol;
    container.querySelectorAll('[data-annotation-marker]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.annotationMarker === symbol));
    });
  };
  const placeMarker = event => {
    if (!editing || !pendingMarker || event.target.closest('.annotations-markers')) return;
    event.preventDefault(); event.stopImmediatePropagation();
    const symbol = pendingMarker; pendingMarker = null;
    const point = options.map.mouseEventToLatLng(event);
    const origin = options.map.project(options.document.origin, options.document.referenceZoom);
    const position = options.map.project(point, options.document.referenceZoom);
    const [element] = convertToExcalidrawElements([{type: 'text', text: symbol,
      x: position.x - origin.x, y: position.y - origin.y, fontSize: 64,
      fontFamily: 1, textAlign: 'center', verticalAlign: 'middle', strokeColor: '#18251f',
      customData: {mapsMarker: symbol}}]);
    const marker = newElementWith(element, {x: position.x - origin.x - element.width / 2,
      y: position.y - origin.y - element.height / 2});
    api.updateScene({elements: [...api.getSceneElements(), marker],
      appState: {selectedElementIds: {[marker.id]: true}}, captureUpdate: CaptureUpdateAction.IMMEDIATELY});
    container.querySelectorAll('[data-annotation-marker]').forEach(button => button.setAttribute('aria-pressed', 'false'));
  };
  const render = () => root.render(<><Excalidraw
    initialData={{elements: options.document.elements, appState: {...camera(), viewBackgroundColor: 'transparent', currentItemStrokeColor: '#c92a2a', currentItemStrokeWidth: 2}, scrollToContent: false}}
    excalidrawAPI={value => {api = value; sync(); options.onReady?.(api);}}
    onChange={(elements, state) => {
      if (syncing || destroyed) return;
      if (editing) options.onChange?.(elements.filter(e => !e.isDeleted).map(e => ({...e, link: null})));
      container.querySelectorAll('[data-annotation-width]').forEach(button => {
        const selected = elements.filter(element => state.selectedElementIds[element.id] && !element.isDeleted);
        button.setAttribute('aria-pressed', selected.length
          ? selected.every(element => element.strokeWidth === Number(button.dataset.annotationWidth))
          : state.currentItemStrokeWidth === Number(button.dataset.annotationWidth));
      });
      const target = camera();
      if (Math.abs(state.scrollX - target.scrollX) > .01 || Math.abs(state.scrollY - target.scrollY) > .01 || state.zoom.value !== target.zoom.value) {
        cancelAnimationFrame(frame); frame = requestAnimationFrame(sync);
      }
    }}
    langCode="fr-FR" viewModeEnabled={!editing} handleKeyboardGlobally={false}
    UIOptions={{canvasActions: {changeViewBackgroundColor: false, clearCanvas: true, export: false, loadScene: false, saveToActiveFile: false, saveAsImage: false, toggleTheme: false}, tools: {image: false}}}
    onPaste={data => !(Object.keys(data.files || {}).length || data.elements?.some(e => ['image', 'embeddable', 'iframe'].includes(e.type)) || data.mixedContent?.some(e => e.type === 'imageUrl'))}
    validateEmbeddable={false} onLinkOpen={(_, event) => event.preventDefault()}
  /><div className="annotations-widths" role="group" aria-label="Épaisseur du trait">
    <span>Épaisseur</span>{[2, 4, 8].map((width, index) => <button key={width} type="button"
      data-annotation-width={width} aria-label={['Trait fin', 'Trait moyen', 'Trait épais'][index]}
      aria-pressed={width === 2} onClick={() => setWidth(width)}>
      <svg width="28" height="16"><path d="M3 8h22" stroke="currentColor" strokeWidth={width}/></svg>
    </button>)}
  </div><div className="annotations-markers" role="group" aria-label="Repères à placer">
    <span>Repères</span>{[
      ['⬆️', 'Flèche vers le nord'], ['➡️', 'Flèche vers la droite'], ['⬇️', 'Flèche vers le sud'], ['⬅️', 'Flèche vers la gauche'],
      ['🏔️', 'Sommet'], ['⚠️', 'Danger'], ['📸', 'Point de vue'], ['🏕️', 'Bivouac'], ['💧', 'Point d’eau'], ['🅿️', 'Parking'],
    ].map(([symbol, label]) => <button key={symbol} type="button" title={`${label} · cliquer ensuite sur la carte`}
      aria-label={label} aria-pressed="false" data-annotation-marker={symbol}
      onClick={() => addMarker(symbol)}>{symbol}</button>)}
  </div></>);
  render();
  container.addEventListener('pointerdown', placeMarker, true);
  options.map.on('move zoom resize', sync);
  // Keep wheel zoom geographic rather than moving Excalidraw's independent camera.
  const wheel = event => {
    if (!editing || event.target.closest('.Island')) return;
    event.preventDefault(); event.stopPropagation();
    if (!event.deltaY) return;
    const point = options.map.mouseEventToContainerPoint(event);
    options.map.setZoomAround(point, Math.max(options.map.getMinZoom(), Math.min(options.map.getMaxZoom(), options.map.getZoom() + (event.deltaY < 0 ? 1 : -1))), {animate: false});
  };
  const drop = event => {event.preventDefault(); event.stopPropagation();};
  container.addEventListener('drop', drop, true);
  container.addEventListener('wheel', wheel, {capture: true, passive: false});
  return {
    setEditing(value) { editing = value; if (!value) {pendingMarker = null; container.querySelectorAll('[data-annotation-marker]').forEach(button => button.setAttribute('aria-pressed', 'false'));} container.classList.toggle('is-editing', value); render(); },
    getElements() {return api?.getSceneElements() || options.document.elements;},
    sync,
    destroy() {destroyed = true; cancelAnimationFrame(frame); options.map.off('move zoom resize', sync); container.removeEventListener('wheel', wheel, true); container.removeEventListener('drop', drop, true); container.removeEventListener('pointerdown', placeMarker, true); root.unmount();},
  };
}
