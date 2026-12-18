import test from 'node:test';
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { histogramReady } from './report-support.mjs';

test('browser histogram distinguishes no coverage, zero rain, loading and failures', async () => {
    const browser = await chromium.launch({ headless: true });
    try {
        const page = await browser.newPage();
        await page.setContent(`<canvas id="radar-cursor-histogram" width="372" height="56"></canvas>
            <div id="radar-chart-loading" hidden></div><div id="radar-model-note" hidden></div>
            <div id="radar-chart-x-axis"><span>15 nov.</span></div><div id="radar-chart-coverage"></div>`);
        await page.evaluate(() => {
            document.querySelector('canvas').precipitationValues = [{ available: false, mm: 0 }];
            document.querySelector('#radar-chart-coverage').textContent = 'aucune observation disponible';
        });
        // The previous probe rejects this valid no-coverage response.
        assert.equal(await page.evaluate(() => document.querySelector('canvas').precipitationValues.some(
            value => value.available !== false && Number.isFinite(Number(value.mm)))), false);
        assert.equal(await page.evaluate(histogramReady), true);
        await page.evaluate(() => { document.querySelector('#radar-chart-coverage').textContent = ''; });
        assert.equal(await page.evaluate(histogramReady), false);
        await page.evaluate(() => { document.querySelector('canvas').precipitationValues = [{ available: true, mm: 0 }]; });
        assert.equal(await page.evaluate(histogramReady), true);
        await page.evaluate(() => { document.querySelector('#radar-chart-loading').hidden = false; });
        assert.equal(await page.evaluate(histogramReady), false);
        await page.evaluate(() => {
            document.querySelector('#radar-chart-loading').hidden = true;
            document.querySelector('canvas').precipitationValues = [];
        });
        assert.equal(await page.evaluate(histogramReady), false);
        await page.evaluate(() => { document.querySelector('canvas').precipitationValues = [{ mm: 'invalid' }]; });
        assert.equal(await page.evaluate(histogramReady), false);
    } finally { await browser.close(); }
});

if (process.env.MAPS_ORIGIN) {
    test('live Maps: both reported gaps, covered view, HTTP 503 and slow history', { timeout: 120000 }, async () => {
        const browser = await chromium.launch({ headless: true });
        try {
            for (const scenario of [
                { lat: 45.6761, lon: 6.90755, coverage: false },
                { lat: 45.82856, lon: 7.50979, coverage: false },
                { lat: 45.27193, lon: 6.75485, coverage: true },
                { lat: 45.27193, lon: 6.75485, fault: 503 },
                { lat: 45.27193, lon: 6.75485, delay: 5500 },
            ]) {
                const context = await browser.newContext({ viewport: { width: 1365, height: 900 } });
                const page = await context.newPage();
                await page.route('**/prefetch', route => route.abort());
                if (scenario.fault || scenario.delay) await page.route('**/radar/point-history?*', async route => {
                    if (scenario.fault) await route.fulfill({ status: 503, body: 'unavailable' });
                    else { await new Promise(resolve => setTimeout(resolve, scenario.delay)); await route.continue(); }
                });
                await page.goto(`${process.env.MAPS_ORIGIN}/?lat=${scenario.lat}&lon=${scenario.lon}&z=14`, { waitUntil: 'domcontentloaded' });
                await page.locator('#menu-toggle').click();
                await page.locator('[data-tab="layers"]').click();
                await page.evaluate(() => updateRadarStatus());
                await page.waitForFunction(() => radarRangePeriodWindows[259200]);
                await page.locator('#radar-period-slider').evaluate(slider => {
                    slider.value = slider.list.querySelector('[data-seconds="259200"]').value;
                    slider.dispatchEvent(new Event('change', {bubbles:true}));
                });
                await page.evaluate(() => { radarPeriodAppliedKey = 'shared'; });
                const responsePromise = page.waitForResponse(response => new URL(response.url()).pathname === '/radar/point-history');
                const start = Date.now();
                await page.locator('#radar-toggle').check();
                const response = await responsePromise;
                if (scenario.fault) {
                    assert.equal(response.status(), 503);
                    await assert.rejects(page.waitForFunction(histogramReady, null, { timeout: 1500 }));
                    console.log('HTTP 503 remains a failed histogram');
                } else {
                    assert.equal(response.status(), 200);
                    const data = await response.json();
                    await page.waitForFunction(histogramReady, null, { timeout: 15000 });
                    const elapsed = Date.now() - start;
                    if (scenario.delay) assert.ok(elapsed >= 5000, `slow history must exceed the unchanged budget: ${elapsed}`);
                    else assert.equal(data.frames.some(frame => frame.available !== false), scenario.coverage);
                    console.log(JSON.stringify({ ...scenario, elapsed, availableBins: data.frames.filter(frame => frame.available !== false).length }));
                }
                await context.close();
            }
        } finally { await browser.close(); }
    });
}
