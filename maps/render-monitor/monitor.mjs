import { chromium } from 'playwright';
import fs from 'node:fs/promises';
import http from 'node:http';
import { fork } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { performance } from 'node:perf_hooks';
import { histogramReady, publishReport as saveReport } from './report-support.mjs';

const mapsOrigin = process.env.MAPS_ORIGIN || 'http://maps:8000';
const mapsPublicOrigin = process.env.MAPS_PUBLIC_ORIGIN || 'http://localhost:18080';
const reportPublicOrigin = process.env.REPORT_PUBLIC_ORIGIN || 'http://localhost:18083';
const kumaStatusUrl = process.env.KUMA_STATUS_URL || '';
const htmlValue = value => String(value).replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;');
const pushUrlFile = process.env.KUMA_PUSH_URL_FILE || '/run/secrets/maps_render_kuma_push_url';
const reportDir = process.env.REPORT_DIR || '/data/reports';
const reportPort = Number(process.env.REPORT_PORT || 8080);
const intervalMs = Number(process.env.PROBE_INTERVAL_MS || 600000);
const budgetMs = Number(process.env.RENDER_BUDGET_MS || 5000);
const workerMode = process.argv[2];
const referenceView = { lat: 45.23509, lon: 6.02135, zoom: 14, source: 'Vue de référence dans les Alpes' };
const france = { minLat: 41.2, maxLat: 51.3, minLon: -5.5, maxLon: 10.0 };
const athm = { minLat: 43.487, maxLat: 46.506, minLon: 4.972, maxLon: 9.007 };
const endpointByLayer = {
    'Fond topo': '/tiles/topo/',
    'Pentes IGN': '/tiles/topo-slopes-full/',
    ATHM: '/tiles/athm/',
    'Pluie radar': '/tiles/radar-range/',
    'Radar instantané': '/tiles/radar/',
    'Neige estimée': '/tiles/snow-range/',
};
const pathByLayer = Object.fromEntries(Object.entries(endpointByLayer).map(([name, url]) => [url, name]));

function seededRandom(seed) {
    let value = seed >>> 0;
    return () => {
        value += 0x6D2B79F5;
        let t = value;
        t = Math.imul(t ^ (t >>> 15), t | 1);
        t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

function fail(message) {
    throw new Error(message);
}

async function publishReport(report, screenshot) {
    await saveReport(reportDir, report, screenshot);
}

function reportPage() {
    return `<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Maps · rapport Playwright</title>
<style>*{box-sizing:border-box}body{margin:0;background:#101916;color:#e8f0ec;font:16px system-ui,sans-serif}main{max-width:1120px;margin:auto;padding:32px 20px}header,.actions{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}h1{font-size:28px;margin:8px 0}h2{font-size:19px;margin-top:0}.muted,small{color:#a9bdb3}a{color:#9ddcc3}button{background:#afe7ce;color:#10281e;border:0;border-radius:8px;padding:12px 18px;font:inherit;font-weight:650;cursor:pointer}.panel{background:#1b2923;border:1px solid #33483c;border-radius:14px;padding:22px;margin-top:20px}.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:20px}.value{display:block;font-size:24px;font-weight:650;margin-top:5px}.badge{display:inline-block;padding:6px 12px;border-radius:24px;font-weight:650}.ok{color:#a6eac6;background:#203f30}.ko{color:#ffb7af;background:#4b2927}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;text-align:left}th{color:#a9bdb3;font-size:13px;font-weight:500}td,th{padding:14px 8px;border-bottom:1px solid #33483c}td:last-child{text-align:right;font-variant-numeric:tabular-nums}.bar{height:4px;background:#33483c;border-radius:4px;margin-top:7px;min-width:90px}.bar span{display:block;height:100%;background:#91d6b6;border-radius:4px}li{margin:10px 0;overflow-wrap:anywhere}img{display:block;width:100%;border-radius:10px}details{margin-top:20px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;max-height:400px;overflow:auto}footer{margin-top:24px;font-size:13px}#notice{margin-top:12px}</style>
<main><header><div><small>MAPS · MONITORING</small><h1>Rapport Playwright</h1><p class="muted" id="date">Chargement du dernier contrôle…</p></div><form method="post" action="/render-report/run"><button>Relancer le test</button></form></header>
<div id="notice" role="status"></div><section class="panel summary" aria-label="Résumé"><div>Rendu de référence<span class="value" id="state">—</span></div><div>Calques sous le seuil<span class="value" id="passed">—</span></div><div>Seuil par contrôle<span class="value" id="budget">—</span></div><div>Durée du scénario<span class="value" id="duration">—</span></div></section>
<section class="panel" id="reference-panel" hidden><h2>Vue de référence</h2><p id="reference"></p></section>
<section class="panel"><h2>Vue du diagnostic de couverture</h2><p id="location">—</p><p><a id="live-view" hidden target="_blank" rel="noopener">Ouvrir cette vue dans Maps ↗</a></p><p class="muted" id="histogram"></p></section>
<section class="panel"><h2>Résultats par calque</h2><div class="scroll"><table><thead><tr><th>Contrôle</th><th>Résultat</th><th>Temps de rendu</th></tr></thead><tbody id="layers"></tbody></table></div></section>
<section class="panel" id="issues"><h2>Points à examiner</h2><ul id="errors"></ul></section>
<section class="panel"><h2>Capture du contrôle</h2><a href="/render-report/latest.png" target="_blank" rel="noopener"><img id="screenshot" alt="Carte affichée à la fin du contrôle Playwright"></a></section>
<details class="panel"><summary>Détails techniques</summary><p><a href="/render-report/latest.json" download> Télécharger le JSON</a></p><pre id="raw"></pre></details><footer>${kumaStatusUrl ? `<a href="${htmlValue(kumaStatusUrl)}">Retour au statut Kuma</a> · ` : ""}Un contrôle automatique toutes les 10 minutes.</footer></main>
<script>
const el=id=>document.getElementById(id);const seconds=ms=>Number.isFinite(ms)?new Intl.NumberFormat('fr-FR',{maximumFractionDigits:3}).format(ms/1000)+' s':'—';
fetch('/render-report/latest.json',{cache:'no-store'}).then(r=>{if(!r.ok)throw Error('Le rapport est indisponible. Réessayez dans quelques instants.');return r.json()}).then(d=>{
el('date').textContent='Dernier contrôle : '+new Date(d.finishedAt).toLocaleString('fr-FR');el('state').textContent=d.status==='up'?'Réussi':'En échec';el('state').classList.add(d.status==='up'?'ok':'ko');
if(d.reference){const r=d.reference;el('reference-panel').hidden=false;el('reference').textContent=r.view.lat+'°, '+r.view.lon+'° · Zoom '+r.view.zoom+' · '+r.attempts.length+' essai(s) · '+r.layers.map(l=>l.name+' '+(l.visible?seconds(l.elapsedMs):'en échec')).join(' · ');}
const layers=d.layers||[];el('passed').textContent=layers.filter(l=>l.visible&&l.withinBudget).length+' / '+layers.length;el('budget').textContent=seconds(d.budgetMs);el('duration').textContent=seconds(d.elapsedMs);
el('location').textContent=d.view?d.view.lat+'°, '+d.view.lon+'° · Zoom '+d.view.zoom:'Vue indisponible';
if(d.view){const url=new URL(${JSON.stringify(mapsPublicOrigin).replaceAll('<','\\u003c')});url.searchParams.set('lat',String(d.view.lat));url.searchParams.set('lon',String(d.view.lon));url.searchParams.set('z',String(d.view.zoom));el('live-view').href=url.href;el('live-view').hidden=false;}
if(d.histogram)el('histogram').textContent=(d.histogram.coverage==='unavailable'?'Aucune observation disponible à cet endroit. ':'')+'Histogramme : '+d.histogram.bins+' intervalles, dont '+d.histogram.nonzeroBins+' avec précipitations. Les valeurs nulles sont normales par temps sec.';
for(const l of layers){const tr=document.createElement('tr');const name=document.createElement('td');name.textContent=l.name;const result=document.createElement('td');const badge=document.createElement('span');const ok=l.visible&&l.withinBudget;badge.className='badge '+(ok?'ok':'ko');badge.textContent=ok?'Réussi':l.visible?'Trop lent':'Erreur';result.append(badge);if(l.error){const detail=document.createElement('small');detail.style.display='block';detail.textContent=l.error;result.append(detail)}const timing=document.createElement('td');timing.textContent=seconds(l.elapsedMs);const bar=document.createElement('div');bar.className='bar';const fill=document.createElement('span');fill.style.width=Math.min(100,Math.max(0,l.elapsedMs/d.budgetMs*100))+'%';bar.append(fill);timing.append(bar);tr.append(name,result,timing);el('layers').append(tr)}
const errors=[...(d.reference?.errors||[]),...(d.errors||[])];if(d.kumaHeartbeat!=='sent')errors.push('Transmission à Kuma non confirmée.');el('issues').hidden=!errors.length;for(const error of errors){const li=document.createElement('li');li.textContent=error;el('errors').append(li)}el('raw').textContent=JSON.stringify(d,null,2);if(d.hasScreenshot===false){el('screenshot').closest('section').hidden=true;}else{el('screenshot').src='/render-report/latest.png?t='+encodeURIComponent(d.finishedAt);}
}).catch(e=>{el('notice').textContent=e.message;el('state').textContent='Indisponible';el('screenshot').hidden=true});
</script></html>`;
}

let probeRunning = false;
let wakeProbe;

const server = http.createServer(async (request, response) => {
    const pathname = new URL(request.url, 'http://localhost').pathname;
    if (pathname === '/render-report/run') {
        if (request.method !== 'POST') { response.writeHead(405).end('POST required'); return; }
        if (request.headers.origin !== reportPublicOrigin || !request.headers['remote-user']) { response.writeHead(403).end('Authentication required'); return; }
        if (probeRunning || !wakeProbe) { response.writeHead(409).end('Un contrôle est déjà en cours'); return; }
        wakeProbe();
        response.writeHead(202).end('Contrôle lancé. Actualisez le rapport dans quelques instants.');
        return;
    }
    if (pathname === '/render-report/healthz') {
        const finishedAt = await fs.readFile(path.join(reportDir, 'latest.json'), 'utf8')
            .then(data => Date.parse(JSON.parse(data).finishedAt)).catch(() => NaN);
        const fresh = Date.now() - finishedAt < 2 * intervalMs;
        response.writeHead(fresh ? 200 : 503, { 'content-type': 'text/plain; charset=utf-8' })
            .end(fresh ? 'ok' : 'Rapport absent ou périmé');
        return;
    }
    if (pathname === '/render-report/latest.json') {
        try {
            const data = await fs.readFile(path.join(reportDir, 'latest.json'));
            response.writeHead(200, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' }).end(data);
        } catch {
            response.writeHead(503).end('No report yet');
        }
        return;
    }
    if (pathname === '/render-report/latest.png') {
        try {
            const data = await fs.readFile(path.join(reportDir, 'latest.png'));
            response.writeHead(200, { 'content-type': 'image/png', 'cache-control': 'no-store' }).end(data);
        } catch {
            response.writeHead(404).end('No screenshot yet');
        }
        return;
    }
    if (pathname === '/render-report' || pathname === '/render-report/') {
        response.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' }).end(reportPage());
        return;
    }
    response.writeHead(404).end('Not found');
});



function chooseLocation(snapshot, random) {
    const candidates = (snapshot.features || []).filter((feature) => {
        const coords = feature?.geometry?.coordinates;
        if (feature?.geometry?.type !== 'Point' || !Array.isArray(coords) || coords.length < 2) return false;
        const [lon, lat] = coords;
        return Number.isFinite(lat) && Number.isFinite(lon) &&
            lat >= Math.max(france.minLat, athm.minLat) && lat <= Math.min(france.maxLat, athm.maxLat) &&
            lon >= Math.max(france.minLon, athm.minLon) && lon <= Math.min(france.maxLon, athm.maxLon);
    });
    if (!candidates.length) fail('Aucun point avalanche français dans la couverture ATHM');
    const feature = candidates[Math.floor(random() * candidates.length)];
    const [lon, lat] = feature.geometry.coordinates;
    return { lat: Number(lat.toFixed(5)), lon: Number(lon.toFixed(5)), candidates: candidates.length };
}

async function loadPushUrl() {
    const value = (await fs.readFile(pushUrlFile, 'utf8')).trim();
    const url = new URL(value);
    if (url.protocol !== 'https:' || !url.pathname.startsWith('/api/push/')) fail('URL Push Kuma invalide');
    return url;
}

async function sendHeartbeat(status, message, elapsedMs) {
    const url = await loadPushUrl();
    url.searchParams.set('status', status);
    url.searchParams.set('msg', message.slice(0, 245));
    url.searchParams.set('ping', String(Math.round(elapsedMs)));
    const response = await fetch(url, { method: 'POST', signal: AbortSignal.timeout(8000) });
    if (!response.ok) fail(`Push Kuma HTTP ${response.status}`);
    const result = await response.json();
    if (!result.ok) fail('Push Kuma a refusé le heartbeat');
}

async function sampleCoverage(slot) {
    const random = seededRandom(slot ^ 0xB8F4A1);
    const report = {
        version: '1.0.5',
        expectations: 'Tuiles transparentes valides sans précipitations ; absence de BERA hors couverture normale ; aucune alerte météo exigée.',
        slot,
        seed: (slot ^ 0xB8F4A1) >>> 0,
        startedAt: new Date().toISOString(),
        target: new URL(mapsPublicOrigin).hostname,
        budgetMs,
        status: 'down',
        view: null,
        layers: [],
        errors: [],
        browserErrors: [],
        resourceErrors: [],
    };
    const requestRows = [];
    const requestStarted = new Map();
    let browser;
    let page;
    const overallStart = performance.now();
    let screenshot;

    let deadline;
    async function measureCoverage() {
        const snapshotResponse = await fetch(`${mapsOrigin}/api/avalanches`, { signal: AbortSignal.timeout(15000) });
        if (!snapshotResponse.ok) fail(`Historique avalanche HTTP ${snapshotResponse.status}`);
        const snapshot = await snapshotResponse.json();
        if (snapshot.type !== 'FeatureCollection' || !Array.isArray(snapshot.features)) fail('Historique avalanche invalide');
        const point = chooseLocation(snapshot, random);
        const zoom = 11 + Math.floor(random() * 6);
        report.view = { ...point, zoom, source: 'point Data-Avalanche dans l’emprise ATHM France' };

        browser = await chromium.launch({ headless: true, ignoreDefaultArgs: ['--disable-dev-shm-usage'] });
        const context = await browser.newContext({ viewport: { width: 1365, height: 900 }, deviceScaleFactor: 1 });
        page = await context.newPage();
        page.setDefaultTimeout(15000);
        await page.route('**/prefetch', (route) => route.abort());
        page.on('pageerror', (error) => report.browserErrors.push(error.message.slice(0, 140)));
        page.on('console', (message) => {
            if (message.type() === 'error' && !message.text().startsWith('Failed to load resource:') && report.browserErrors.length < 8) report.browserErrors.push(message.text().slice(0, 140));
        });
        report.forecastRequests = 0;
        page.on('request', (request) => {
            if (new URL(request.url()).pathname === '/precipitation/point') report.forecastRequests++;
            requestStarted.set(request, performance.now());
        });
        page.on('requestfinished', async (request) => {
            const pathname = new URL(request.url()).pathname;
            const layer = Object.entries(pathByLayer).find(([prefix]) => pathname.startsWith(prefix))?.[1] ||
                ({ '/api/avalanches': 'Avalanches observées', '/vigilance': 'Vigilance météo', '/assets/bra-massifs.geojson': 'Massifs BRA', '/radar/point-history': 'Histogramme pluviométrie' }[pathname]);
            if (!layer) return;
            const response = await request.response();
            requestRows.push({
                layer,
                pathname,
                status: response?.status() ?? 0,
                contentType: response?.headers()['content-type'] || '',
                startOffsetMs: Math.round((requestStarted.get(request) || overallStart) - overallStart),
                elapsedMs: Math.round(performance.now() - (requestStarted.get(request) || overallStart)),
            });
        });
        page.on('response', response => {
            if (response.status() >= 400) report.resourceErrors.push({ pathname: new URL(response.url()).pathname, status: response.status() });
        });
        page.on('requestfailed', (request) => {
            const pathname = new URL(request.url()).pathname;
            const layer = Object.entries(pathByLayer).find(([prefix]) => pathname.startsWith(prefix))?.[1] ||
                (pathname === '/radar/point-history' ? 'Histogramme pluviométrie' : null);
            if (layer && request.failure()?.errorText !== 'net::ERR_ABORTED') requestRows.push({ layer, pathname, status: 0, contentType: '', error: request.failure()?.errorText || 'request failed' });
        });

        const target = new URL('/', mapsOrigin);
        target.searchParams.set('lat', String(point.lat));
        target.searchParams.set('lon', String(point.lon));
        target.searchParams.set('z', String(zoom));
        const navigation = await page.goto(target.href, { waitUntil: 'domcontentloaded', timeout: 30000 });
        if (!navigation || navigation.status() < 200 || navigation.status() >= 400) fail(`Maps HTML HTTP ${navigation?.status() ?? 0}`);
        await page.locator('#map').waitFor({ state: 'visible' });
        await page.waitForFunction(() => performance.getEntriesByName('maps:topo:first-detail').length > 0, null, { timeout: 12000 });
        const topoMs = Math.round(await page.evaluate(() => performance.getEntriesByName('maps:topo:first-detail').at(-1).startTime));
        report.layers.push({ name: 'Fond topo', elapsedMs: topoMs, visible: true, withinBudget: topoMs < budgetMs });
        await page.waitForFunction((targetZoom) => performance.getEntriesByType('resource').some((entry) => {
            try { return new URL(entry.name).pathname.startsWith(`/tiles/topo-slopes-full/${targetZoom}/`); } catch { return false; }
        }), zoom, { timeout: 12000 });
        let slopeRequest = requestRows.find((row) => row.layer === 'Pentes IGN' && row.status >= 200 && row.status < 300);
        for (let attempt = 0; !slopeRequest && attempt < 20; attempt++) {
            await page.waitForTimeout(25);
            slopeRequest = requestRows.find((row) => row.layer === 'Pentes IGN' && row.status >= 200 && row.status < 300);
        }
        if (!slopeRequest) fail('Aucune tuile détaillée de pente reçue');
        const slopeMs = Math.round(performance.now() - overallStart - slopeRequest.startOffsetMs);
        report.layers.push({ name: 'Pentes IGN', elapsedMs: slopeMs, visible: true, withinBudget: slopeMs < budgetMs });

        if (await page.locator('#panel').evaluate(panel => panel.hidden)) await page.locator('#menu-toggle').click();
        await page.locator('[data-tab="layers"]').click();

        async function measureLayer(name, selector, activate, readiness = null, started = performance.now()) {
            try {
                await activate();
                if (readiness) await readiness();
                else await page.waitForFunction((css) => document.querySelector(css), selector, { timeout: 12000 });
                const elapsedMs = Math.round(performance.now() - started);
                const measuredMs = name === 'Avalanches observées'
                    ? Math.round(await page.evaluate(() => performance.getEntriesByName('maps:avalanches:render').at(-1).duration))
                    : elapsedMs;
                const entry = { name, elapsedMs: measuredMs, visible: true, withinBudget: measuredMs < budgetMs };
                report.layers.push(entry);
                if (!entry.withinBudget) report.errors.push(`${name} > ${budgetMs} ms (${entry.elapsedMs} ms)`);
            } catch (error) {
                report.layers.push({ name, elapsedMs: Math.round(performance.now() - started), visible: false, error: error.message.slice(0, 140) });
                report.errors.push(`${name}: ${error.message.slice(0, 100)}`);
            }
        }

        await measureLayer('ATHM', '#map .leaflet-athm-pane .leaflet-tile-loaded', () => page.locator('#athm-toggle').check());
        await measureLayer('Avalanches observées', '#avalanches-status', () => page.locator('#avalanches-toggle').check(), async () => {
            await page.waitForFunction(() => /\d+ signalement/.test(document.querySelector('#avalanches-status')?.textContent || '') && performance.getEntriesByName('maps:avalanches:render').length > 0, null, { timeout: 12000 });
            const status = await page.locator('#avalanches-status').innerText();
            const count = Number(status.match(/(\d+) signalement/)?.[1] || 0);
            if (!count) return;
            await page.waitForFunction(() => Object.values(map._layers).some(layer => layer.options?.pane === 'avalancheObservationsPane'), null, { timeout: 12000 });
        });
        await measureLayer('Vigilance météo', '#map .leaflet-vigilance-pane path', () => page.locator('#vigilance-toggle').check(), async () => { await page.waitForFunction(() => Object.values(map._layers).some(layer => layer.options?.pane === 'vigilancePane'), null, { timeout: 12000 }); });
        await measureLayer('Massifs BRA', '#map .leaflet-reference-layers-pane path', () => page.locator('#bra-massifs-toggle').check(), async () => { await page.waitForFunction(() => Object.values(map._layers).some(layer => layer.options?.pane === 'referenceLayersPane'), null, { timeout: 12000 }); });
        await page.evaluate(() => updateRadarStatus());
        await page.waitForFunction(() => radarRangePeriodWindows[259200]);
        await page.locator('#radar-period-slider').evaluate(slider => {
            slider.value = slider.list.querySelector('[data-seconds="259200"]').value;
            slider.dispatchEvent(new Event('change', {bubbles:true}));
        });
        await page.evaluate(() => { radarPeriodAppliedKey = 'shared'; });
        const precipitationStart = performance.now();
        await page.locator('#radar-toggle').check();
        report.precipitationPeriodHours = 72;
        if (await page.evaluate(() => radarPeriodSeconds) !== 259200) fail('Période pluviométrie différente de 3 jours');
        for (const [name, selector] of [
            ['Pluie radar', '#map .leaflet-radar-pane .leaflet-tile-loaded'],
            ['Neige estimée', '#map .leaflet-snow-pane .leaflet-tile-loaded'],
        ]) {
            try {
                await page.waitForFunction((css) => document.querySelector(css), selector, { timeout: 12000 });
                const elapsedMs = Math.round(performance.now() - precipitationStart);
                const entry = { name, elapsedMs, visible: true, withinBudget: elapsedMs < budgetMs };
                report.layers.push(entry);
                if (!entry.withinBudget) report.errors.push(`${name} > ${budgetMs} ms (${elapsedMs} ms)`);
            } catch (error) {
                report.layers.push({ name, elapsedMs: Math.round(performance.now() - precipitationStart), visible: false, error: error.message.slice(0, 140) });
                report.errors.push(`${name}: ${error.message.slice(0, 100)}`);
            }
        }

        await measureLayer('Histogramme pluviométrie', '#radar-cursor-histogram', async () => {
            // Keep the map center selected: moving the pointer starts a second history request.
            await page.locator('#radar-cursor-overlay').waitFor({ state: 'visible' });
        }, async () => {
            await page.waitForFunction(histogramReady, null, { timeout: 15000 });
            const evidence = await page.locator('#radar-cursor-histogram').evaluate(canvas => ({
                bins: canvas.precipitationValues.length,
                coverage: canvas.precipitationValues.every(value => value.available === false) ? 'unavailable' : 'available',
                nonzeroBins: canvas.precipitationValues.filter(value => Number(value.mm) > 0).length,
                width: canvas.width, height: canvas.height,
            }));
            report.histogram = evidence;
        }, precipitationStart);

        await page.waitForFunction((expectedZoom) => {
            const paths = [...document.querySelectorAll('#map img.leaflet-tile, #map canvas.leaflet-tile')];
            return paths.some((tile) => tile.classList.contains('leaflet-tile-loaded')) && Number.isInteger(expectedZoom);
        }, zoom, { timeout: 10000 });
        const tileLayerNames = new Set(Object.values(pathByLayer));
        const tileRows = requestRows.filter((row) => tileLayerNames.has(row.layer));
        const expectedNoCoverage = row => {
            if (row.status !== 404) return false;
            if (row.layer === 'ATHM') return true;
            // Low zoom viewports extend into countries outside the topo archive.
            // Keep the selected French center tile mandatory; expose edge gaps.
            const match = row.pathname.match(/\/tiles\/(?:topo|topo-slopes-full)\/(\d+)\/(\d+)\/(\d+)\.png$/);
            if (!match) return false;
            const [, z, x, y] = match.map(Number);
            const n = 2 ** z;
            const centerX = Math.floor((point.lon + 180) / 360 * n);
            const latRadians = point.lat * Math.PI / 180;
            const centerY = Math.floor((1 - Math.asinh(Math.tan(latRadians)) / Math.PI) / 2 * n);
            return Number(x) !== centerX || Number(y) !== centerY;
        };
        report.noCoverageTiles = tileRows.filter(expectedNoCoverage).map(row => row.pathname);
        const invalidTiles = tileRows.filter(row => !expectedNoCoverage(row)).filter((row) => row.status < 200 || row.status >= 300 || !row.contentType.startsWith('image/png'));
        if (invalidTiles.length) report.errors.push(`${invalidTiles.length} requête(s) de tuile invalide(s)`);
        for (const name of ['Fond topo', 'Pentes IGN', 'ATHM', 'Pluie radar', 'Neige estimée']) {
            if (!requestRows.some((row) => row.layer === name && row.contentType.startsWith('image/png') && row.status >= 200 && row.status < 300)) {
                report.errors.push(`${name}: aucune tuile PNG valide reçue`);
            }
        }
        for (const [name, endpoint] of Object.entries({
            'Avalanches observées': '/api/avalanches',
            'Vigilance météo': '/vigilance',
            'Massifs BRA': '/assets/bra-massifs.geojson',
            'Histogramme pluviométrie': '/radar/point-history',
        })) {
            if (!requestRows.some((row) => row.layer === name && row.pathname === endpoint && row.status >= 200 && row.status < 300)) {
                report.errors.push(`${name}: données absentes ou en erreur`);
            }
        }
        for (const layer of report.layers) {
            const matching = requestRows.filter((row) => row.layer === layer.name || (layer.name === 'Massifs BRA' && row.pathname.endsWith('/assets/bra-massifs.geojson')));
            if (matching.some((row) => !expectedNoCoverage(row) && (row.status >= 400 || row.status === 0))) report.errors.push(`${layer.name}: HTTP ${matching.find((row) => row.status >= 400 || row.status === 0)?.status || 0}`);
        }
        const unexpectedBrowserErrors = report.browserErrors.filter(message => !message.includes('404 (NOT FOUND)') || !report.noCoverageTiles.length);
        if (unexpectedBrowserErrors.length) report.errors.push(`${report.browserErrors.length} erreur(s) JavaScript navigateur`);
        for (const layer of report.layers) {
            if (layer.visible && layer.elapsedMs >= budgetMs && !report.errors.some((message) => message.startsWith(`${layer.name} >`))) {
                report.errors.push(`${layer.name} > ${budgetMs} ms (${layer.elapsedMs} ms)`);
            }
        }
        if (report.forecastRequests) report.errors.push('Appel prévisions inattendu pour une période de 3 jours');
        report.status = report.errors.length ? 'down' : 'up';
        await page.screenshot({ fullPage: false, animations: 'disabled', timeout: 1500 }).then((value) => { screenshot = value; });

    }
    try {
        await Promise.race([
            measureCoverage(),
            new Promise((_, reject) => {
                deadline = setTimeout(() => reject(new Error('Diagnostic de couverture interrompu après 21 s')), 21000);
            }),
        ]);
    } catch (error) {
        report.status = 'down';
        report.errors.push(error.message.slice(0, 180));
        if (page && !page.isClosed()) await page.screenshot({ fullPage: false, animations: 'disabled', timeout: 1500 }).then((value) => { screenshot = value; }).catch(() => {});
    } finally {
        clearTimeout(deadline);
        await browser?.close().catch(() => {});
    }

    report.finishedAt = new Date().toISOString();
    report.elapsedMs = Math.round(performance.now() - overallStart);
    report.tiles = [...requestRows.filter(row => row.status >= 400 || row.status === 0), ...requestRows.filter(row => row.status > 0 && row.status < 400).slice(-80)];
    return { report, screenshot };
}

async function checkReference() {
    const layers = [];
    const startedAt = new Date().toISOString();
    let browser;
    try {
        browser = await chromium.launch({ timeout: 5000, ignoreDefaultArgs: ['--disable-dev-shm-usage'] });
        const page = await browser.newPage({ viewport: { width: 1365, height: 900 } });
        await page.route('**/prefetch', route => route.abort());
        const url = new URL('/', mapsOrigin);
        url.search = new URLSearchParams({ lat: referenceView.lat, lon: referenceView.lon, z: referenceView.zoom });
        const started = performance.now();
        const response = await page.goto(url.href, { waitUntil: 'commit', timeout: 20000 });
        if (!response?.ok()) fail(`Maps HTML HTTP ${response?.status() ?? 0}`);
        const remaining = 20000 - (performance.now() - started);
        if (remaining <= 0) fail('Délai de rendu dépassé');
        const topo = page.waitForFunction(
            () => performance.getEntriesByName('maps:topo:first-detail').at(-1)?.startTime,
            null, { timeout: remaining },
        ).then(async mark => Math.round(await mark.jsonValue()));
        const slopes = page.waitForFunction(() => {
            const tiles = document.querySelectorAll('#map .leaflet-topoProduct-pane img.leaflet-tile-loaded');
            return Array.from(tiles)
                .some(tile => tile.complete && tile.naturalWidth > 0 && tile.getBoundingClientRect().width > 0);
        }, null, { timeout: remaining }).then(() => Math.round(performance.now() - started));
        const results = await Promise.allSettled([topo, slopes]);
        for (const [index, name] of ['Fond topo', 'Pentes IGN'].entries()) {
            const result = results[index];
            layers.push(result.status === 'fulfilled'
                ? { name, elapsedMs: result.value, visible: true, withinBudget: result.value < budgetMs }
                : { name, visible: false, error: result.reason.message.slice(0, 180) });
        }
        const errors = layers.filter(layer => !layer.visible).map(layer => `${layer.name} : ${layer.error}`);
        return { startedAt, layers, errors, status: errors.length ? 'down' : 'up' };
    } catch (error) {
        return { startedAt, layers, errors: [error.message.slice(0, 180)], status: 'down' };
    } finally {
        await browser?.close().catch(() => {});
    }
}

function runWorker(mode, slot, timeoutMs) {
    return new Promise(resolve => {
        const child = fork(fileURLToPath(import.meta.url), [mode, String(slot)], { serialization: 'advanced' });
        let result;
        const timer = setTimeout(() => {
            console.error(`Sonde Maps bloquée (${mode}). Redémarrage du conteneur pour arrêter Chromium.`);
            process.exit(1);
        }, timeoutMs);
        child.on('message', message => { result = message; });
        child.on('error', error => {
            console.error(`Impossible de lancer la sonde Maps : ${error.message}`);
            process.exit(1);
        });
        child.on('exit', code => {
            clearTimeout(timer);
            if (code !== 0 || !result) {
                console.error(`Processus de sonde Maps interrompu (${mode}, code ${code})`);
                process.exit(1);
            }
            resolve(result);
        });
    });
}

async function executeProbe(slot) {
    const overallStart = performance.now();
    const attempts = [await runWorker('reference', slot, 28000)];
    if (attempts[0].status === 'down') attempts.push(await runWorker('reference', slot, 28000));
    const reference = { ...attempts.at(-1), view: referenceView, attempts };
    const { report, screenshot } = await runWorker('coverage', slot, 24000);
    report.coverageStatus = report.status;
    report.hasScreenshot = Boolean(screenshot);
    report.reference = reference;
    report.status = reference.status;
    report.elapsedMs = Math.round(performance.now() - overallStart);
    report.finishedAt = new Date().toISOString();
    await publishReport(report, screenshot);
    const shortNames = { 'Fond topo': 'topo', 'Pentes IGN': 'pentes', ATHM: 'ATHM', 'Avalanches observées': 'aval', 'Vigilance météo': 'vigil', 'Massifs BRA': 'BRA', 'Pluie radar': 'pluie', 'Neige estimée': 'neige' };
    const layerSummary = reference.layers.map((layer) => `${shortNames[layer.name] || layer.name}:${layer.visible ? `${layer.elapsedMs}ms` : 'ERR'}`).join(' ');
    const viewSummary = `${referenceView.lat},${referenceView.lon} z${referenceView.zoom}`;
    const failure = reference.errors.length ? ` · ${reference.errors[0]}` : '';
    const message = `Rendu ${report.status === 'up' ? 'OK' : 'KO'} · ${viewSummary} · ${layerSummary}${failure}`;
    try {
        report.maxRenderMs = Math.max(0, ...reference.layers.map(layer => layer.elapsedMs || 0));
        await sendHeartbeat(report.status, message, report.maxRenderMs);
        report.kumaHeartbeat = 'sent';
        await publishReport(report, screenshot);
    } catch (error) {
        report.kumaHeartbeat = 'failed';
        report.errors.push('Transmission à Kuma échouée');
        await publishReport(report, screenshot);
        console.error('Maps render probe could not send its Kuma heartbeat');
    }
    console.log(JSON.stringify({ status: report.status, view: report.view, layers: report.layers, elapsedMs: report.elapsedMs, report: '/render-report/latest' }));
    return report;
}

async function main() {
    for (;;) {
        const started = Date.now();
        const watchdog = setTimeout(() => {
            console.error('Cycle de rendu Maps bloqué après 90 s. Redémarrage du conteneur.');
            process.exit(1);
        }, 90000);
        try {
            probeRunning = true;
            await executeProbe(Math.floor(started / intervalMs));
        } catch (error) {
            console.error(`Unexpected Maps render probe failure: ${error.message}`);
        } finally {
            clearTimeout(watchdog);
            probeRunning = false;
        }
        await new Promise((resolve) => {
            const timer = setTimeout(() => { wakeProbe = null; resolve(); }, Math.max(1000, intervalMs - (Date.now() - started)));
            wakeProbe = () => { clearTimeout(timer); wakeProbe = null; resolve(); };
        });
    }
}

if (workerMode) {
    const result = workerMode === 'reference' ? await checkReference() : await sampleCoverage(Number(process.argv[3]));
    process.send(result, error => process.exit(error ? 1 : 0));
} else {
    server.listen(reportPort, '0.0.0.0');
    await main();
}
