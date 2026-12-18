import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { publishReport } from './report-support.mjs';

test('archives JSON and screenshot, preserves seven-day boundary and unrelated files', async () => {
    const root = await fs.mkdtemp(path.join(os.tmpdir(), 'maps-reports-'));
    try {
        const now = Date.parse('2026-11-15T17:00:00.000Z');
        const history = path.join(root, 'history');
        await fs.mkdir(history);
        for (const name of ['2026-11-08T16-59-59.999Z.json', '2026-11-08T16-59-59.999Z.png',
            '2026-11-08T17-00-00.000Z.json', 'keep.txt']) await fs.writeFile(path.join(history, name), 'old');
        const report = { startedAt: '2026-11-15T16:59:00.000Z', status: 'up' };
        await publishReport(root, report, Buffer.from('screenshot'), now);
        assert.deepEqual((await fs.readdir(history)).sort(), ['2026-11-08T17-00-00.000Z.json',
            '2026-11-15T16-59-00.000Z.json', '2026-11-15T16-59-00.000Z.png', 'keep.txt']);
        report.kumaHeartbeat = 'sent';
        await publishReport(root, report, Buffer.from('screenshot'), now);
        assert.deepEqual(JSON.parse(await fs.readFile(path.join(history, '2026-11-15T16-59-00.000Z.json'))), report);
        assert.deepEqual(JSON.parse(await fs.readFile(path.join(root, 'latest.json'))), report);
        assert.equal(await fs.readFile(path.join(history, '2026-11-15T16-59-00.000Z.png'), 'utf8'), 'screenshot');
    } finally {
        await fs.rm(root, { recursive: true, force: true });
    }
});
