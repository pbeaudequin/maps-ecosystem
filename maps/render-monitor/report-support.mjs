import fs from 'node:fs/promises';
import path from 'node:path';

// Executed in the browser: keep this function self-contained.
export function histogramReady() {
    const canvas = document.querySelector('#radar-cursor-histogram');
    const rect = canvas?.getBoundingClientRect();
    const values = canvas?.precipitationValues;
    const hasData = Array.isArray(values) && values.some(value => value.available !== false && Number.isFinite(Number(value.mm)));
    const noCoverage = Array.isArray(values) && values.length > 0 && values.every(value => value.available === false) &&
        document.querySelector('#radar-chart-coverage')?.textContent.includes('aucune observation disponible');
    return Boolean(rect?.width > 0 && rect?.height > 0 && canvas.width > 0 &&
        (hasData || noCoverage) && document.querySelector('#radar-chart-loading')?.hidden &&
        (document.querySelector('#radar-model-note')?.hidden || !document.querySelector('#radar-model-note')?.classList.contains('is-loading')) &&
        document.querySelector('#radar-chart-x-axis')?.children.length > 0);
}

export async function atomicWrite(filename, data) {
    const temporary = `${filename}.${process.pid}.tmp`;
    await fs.writeFile(temporary, data, { mode: 0o640 });
    await fs.rename(temporary, filename);
}

export async function publishReport(reportDir, report, screenshot, now = Date.now()) {
    await fs.mkdir(reportDir, { recursive: true, mode: 0o750 });
    const historyDir = path.join(reportDir, 'history');
    await fs.mkdir(historyDir, { recursive: true, mode: 0o750 });
    const name = new Date(report.startedAt).toISOString().replaceAll(':', '-');
    const json = JSON.stringify(report, null, 2);
    await atomicWrite(path.join(historyDir, `${name}.json`), json);
    if (screenshot) await atomicWrite(path.join(historyDir, `${name}.png`), screenshot);
    await atomicWrite(path.join(reportDir, 'latest.json'), json);
    if (screenshot) await atomicWrite(path.join(reportDir, 'latest.png'), screenshot);
    const cutoff = now - 7 * 24 * 60 * 60 * 1000;
    for (const filename of await fs.readdir(historyDir)) {
        if (!/^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}\.\d{3}Z\.(json|png)$/.test(filename)) continue;
        const stamp = filename.slice(0, 23).replace(/T(\d{2})-(\d{2})-(\d{2})/, 'T$1:$2:$3') + 'Z';
        if (Date.parse(stamp) < cutoff) await fs.unlink(path.join(historyDir, filename));
    }
}
