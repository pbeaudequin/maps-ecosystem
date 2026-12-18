const {test} = require('node:test');
const assert = require('node:assert/strict');
const {TraceModel} = require('../static/trace-model.js');

test('an old draft keeps every vertex and becomes an editable direct trace', () => {
  // Given a saved draft in the original format.
  const old = {name:'Lacets', points:[[45,6],[45.001,6.002],[45.003,6.001]]};
  // When the new editor opens it.
  const trace = TraceModel.load(old);
  // Then both the export geometry and control points remain identical.
  assert.deepEqual(TraceModel.geometry(trace), old.points);
  assert.deepEqual(trace.points, old.points);
  assert.deepEqual(trace.segments.map(s => s.mode), ['direct','direct']);
});

test('a compact Maps link reopens the named route with its rounded geometry', () => {
  // Given an edited route represented by coordinates suitable for a QR link.
  const points=[[45.923741,6.869421],[45.924126,6.870237],[45.925031,6.871842]];
  const encoded=TraceModel.encodePolyline(points);
  // When a recipient opens the compact shared trace.
  const reopened=TraceModel.fromPolyline(encoded,'Antécime');
  // Then its name and route survive at the link's documented 1e-5 degree precision.
  assert.equal(reopened.name,'Antécime');
  assert.deepEqual(TraceModel.geometry(reopened),points.map(([lat,lon])=>[
    Number(lat.toFixed(5)),Number(lon.toFixed(5)),
  ]));
});

test('reopening a routed draft preserves its bends and its two editable anchors', () => {
  // Given a routed segment with an intermediate bend.
  const a=[45,6], bend=[45.001,6.002], b=[45.003,6.001];
  const saved={version:2,name:'Sentier',points:[a,b],segments:[{mode:'routed',points:[a,bend,b]}]};
  // When reopening the JSON saved by the editor.
  const reopened=TraceModel.load(JSON.parse(JSON.stringify(saved)));
  // Then the exact routed path survives without making its bend an editable anchor.
  assert.deepEqual(TraceModel.geometry(reopened), [a,bend,b]);
  assert.deepEqual(reopened.points, [a,b]);
});

test('routing a new leg snaps a free endpoint and keeps the preceding direct leg continuous', async () => {
  // Given one direct leg ending just beside a path.
  const a=[45,6], b=[45.001,6.001], snapped=[45.0011,6.001], c=[45.002,6.003];
  const trace=TraceModel.load({name:'Mixte',points:[a,b,c]});
  trace.segments[1].mode='routed';
  // When the route engine returns its actual endpoints and bends.
  const resolved=await TraceModel.resolve(trace,[1],async () => ({points:[snapped,[45.002,6.002],c]}));
  // Then the direct and routed legs share one endpoint; the input stays unchanged.
  assert.deepEqual(resolved.points,[a,snapped,c]);
  assert.deepEqual(TraceModel.geometry(resolved),[a,snapped,[45.002,6.002],c]);
  assert.deepEqual(trace.points,[a,b,c]);
});

test('a routed junction mismatch is rejected without altering the saved trace', async () => {
  // Given an already confirmed routed leg and a proposed extension.
  const a=[45,6], b=[45.001,6.001], c=[45.002,6.003];
  const trace=TraceModel.load({name:'Sentier',points:[a,b,c]});
  trace.segments.forEach(s=>s.mode='routed');
  const saved=JSON.stringify(trace);
  // When the engine attaches the extension to a different path 100 metres away.
  await assert.rejects(TraceModel.resolve(trace,[1],async()=>({points:[[45.002,6.001],c]})),/Jonction impossible/);
  // Then no hidden straight connector is accepted and the saved trace is intact.
  assert.equal(JSON.stringify(trace),saved);
});
