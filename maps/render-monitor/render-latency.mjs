// Run inside the monitor image/network; every sample uses a fresh browser context.
import { chromium } from 'playwright';
import fs from 'node:fs/promises';

const origin = process.env.MAPS_ORIGIN || 'http://maps:8000';
const output = process.env.OUTPUT || '/tmp/render-latency.json';
const candidate = process.env.APP_SCRIPT ? await fs.readFile(process.env.APP_SCRIPT, 'utf8') : null;
const views = process.env.VIEWS ? JSON.parse(process.env.VIEWS) : [
    { lat: 45.06083, lon: 6.43202, z: 11 },
    { lat: 44.86253, lon: 6.44769, z: 12 },
    { lat: 45.36579, lon: 7.057, z: 14 },
    { lat: 45.28609, lon: 6.51903, z: 15 },
    { lat: 45.27193, lon: 6.75485, z: 16 },
    { lat: 44.96726, lon: 6.21994, z: 16 },
];
const rounds = Number(process.env.ROUNDS || 3);
const rows = [];
const browser = await chromium.launch({ headless: true, ...(process.env.CHROME_CHANNEL ? {channel:process.env.CHROME_CHANNEL} : {}) });
try {
    for (let round = 0; round < rounds; round++) for (const view of views) {
        for (const variant of candidate ? (round % 2 ? ['after', 'before'] : ['before', 'after']) : [process.env.LABEL || 'live']) {
            const context = await browser.newContext({ viewport: { width: 1365, height: 900 } });
            const page = await context.newPage();
            const errors = [];
            const topoResponses = [];
            page.on('response', response => {
                if (new URL(response.url()).pathname.startsWith('/tiles/topo/')) topoResponses.push({status:response.status(), cache:response.headers()['x-tile-cache'] || 'unknown'});
            });
            page.on('pageerror', error => errors.push(error.message));
            await page.route('**/prefetch', route => route.abort());
            if (variant === 'after') await page.route('**/assets/app.js*', route => route.fulfill({
                status: 200, contentType: 'text/javascript', body: candidate,
            }));
            await page.addInitScript(() => {
                const p = window.__renderLatency = { details: {}, longTasks: [] };
                new PerformanceObserver(list => list.getEntries().forEach(e => p.longTasks.push(e.duration)))
                    .observe({ type: 'longtask', buffered: true });
                document.addEventListener('change', event => {
                    if (event.target.id === 'avalanches-toggle' && event.target.checked) p.avalancheStart = performance.now();
                }, true);
                const fetchOriginal = window.fetch;
                window.fetch = async function (...args) {
                    const avalanche = String(args[0]).includes('/api/avalanches');
                    const response = await fetchOriginal.apply(this, args);
                    if (avalanche) {
                        p.avalancheHeaders = performance.now();
                        const json = response.json.bind(response);
                        response.json = async () => {
                            const data = await json();
                            p.avalancheJson = performance.now();
                            p.expectedMarkers = data.features.length;
                            return data;
                        };
                    }
                    return response;
                };
                let leaflet;
                Object.defineProperty(window, 'L', { configurable: true, get() { return leaflet; }, set(value) {
                    leaflet = value;
                    const fire = value.Evented.prototype.fire;
                    value.Evented.prototype.fire = function (type, data, ...args) {
                        if (type === 'detailready' && this._url?.startsWith('/tiles/topo/')) {
                            const { x, y, z } = data.coords;
                            p.details[`${x}:${y}:${z}`] = performance.now();
                            if (!p.firstDetail) {
                                p.firstDetail = performance.now();
                                requestAnimationFrame(() => requestAnimationFrame(() => { p.firstPaint = performance.now(); }));
                            }
                            const bounds = this._map.getPixelBounds();
                            const min = bounds.min.divideBy(256).floor();
                            const max = bounds.max.divideBy(256).ceil().subtract([1, 1]);
                            let complete = true, expected = 0;
                            for (let ty = min.y; ty <= max.y; ty++) for (let tx = min.x; tx <= max.x; tx++) {
                                expected++;
                                if (!p.details[`${tx}:${ty}:${z}`]) complete = false;
                            }
                            p.expectedTiles = expected;
                            if (complete && !p.fullDetail) {
                                p.fullDetail = performance.now();
                                requestAnimationFrame(() => requestAnimationFrame(() => { p.fullPaint = performance.now(); }));
                            }
                        }
                        return fire.call(this, type, data, ...args);
                    };
                    const addData = value.GeoJSON.prototype.addData;
                    value.GeoJSON.prototype.addData = function (data) {
                        const start = performance.now();
                        const result = addData.call(this, data);
                        if (Array.isArray(data) && data.length > 100) {
                            p.markerBuildMs = performance.now() - start;
                            requestAnimationFrame(() => requestAnimationFrame(() => { p.avalanchePaint = performance.now(); }));
                        }
                        return result;
                    };
                } });
            });
            let row = { variant, round, view };
            try {
                await page.goto(`${origin}/?lat=${view.lat}&lon=${view.lon}&z=${view.z}`, { waitUntil: 'domcontentloaded' });
                await page.waitForFunction(() => window.__renderLatency.fullPaint, null, { timeout: 30000 });
                await page.locator('#menu-toggle').click();
                await page.locator('[data-tab="layers"]').click();
                await page.locator('#avalanches-toggle').check();
                await page.waitForFunction(() => window.__renderLatency.avalanchePaint, null, { timeout: 15000 });
                const measured = await page.evaluate(() => {
                    const p = window.__renderLatency;
                    const resources = performance.getEntriesByType('resource');
                    const summary = prefix => resources.filter(e => new URL(e.name).pathname.startsWith(prefix));
                    return {
                        topoFirstMs: p.firstPaint, topoFullMs: p.fullPaint,
                        visibleTiles: p.expectedTiles, completedTiles: Object.keys(p.details).length,
                        avalancheMs: p.avalanchePaint - p.avalancheStart,
                        avalancheFetchMs: p.avalancheHeaders - p.avalancheStart,
                        avalancheBodyMs: p.avalancheJson - p.avalancheHeaders,
                        avalancheDrawMs: p.avalanchePaint - p.avalancheJson,
                        markerBuildMs: p.markerBuildMs, expectedMarkers: p.expectedMarkers,
                        renderedMarkers: document.querySelectorAll('.avalanche-observation').length,
                        readyRequests: summary('/ready/').length,
                        parentRequests: summary('/tiles/topo/').filter(e => !new URL(e.name).pathname.includes(`/${map.getZoom()}/`)).length,
                        topoRequests: summary('/tiles/topo/').length,
                        topoBytes: summary('/tiles/topo/').reduce((total, e) => total + e.transferSize, 0),
                        longTaskMs: p.longTasks.reduce((total, ms) => total + ms, 0),
                    };
                });
                if (measured.expectedMarkers !== measured.renderedMarkers) throw new Error('Missing observation markers');
                row = { ...row, ...measured, topoResponses, errors };
            } catch (error) { row.errors = [...errors, error.message]; }
            rows.push(row);
            await context.close();
            await fs.writeFile(output, JSON.stringify(rows, null, 2));
            console.log(JSON.stringify({...row, topoResponses:undefined}));
        }
    }
} finally { await browser.close(); }
