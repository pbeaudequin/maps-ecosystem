const {test}=require('node:test');
const assert=require('node:assert/strict');
const {RoutePreview}=require('../static/route-preview.js');
const deferred=()=>{let resolve; const promise=new Promise(r=>resolve=r);return {promise,resolve};};

test('a late route never replaces the preview for the latest cursor position', async () => {
  // Given a first route still being calculated and a cursor moved to another target.
  const first=deferred(), second=deferred(), seen=[];
  const preview=new RoutePreview((_a,b)=>b[1]===6.1?first.promise:second.promise,result=>seen.push(result));
  const old=preview.update([45,6],[45,6.1],0);
  const current=preview.update([45,6],[45,6.2],0);
  // When the obsolete route finishes before the new route.
  first.resolve({points:[[45,6],[45,6.1]]});
  await old;
  assert.equal(seen.filter(s=>s.state==='ready').length,0);
  second.resolve({points:[[45,6],[45,6.2]]});
  await current;
  // Then the only visible ready preview belongs to the current target.
  assert.deepEqual(seen.filter(s=>s.state==='ready').map(s=>s.target),[[45,6.2]]);
});

test('clearing a preview during a calculation prevents it from returning after undo', async () => {
  // Given a preview still calculating.
  const work=deferred(), seen=[];
  const preview=new RoutePreview(()=>work.promise,result=>seen.push(result));
  const pending=preview.update([45,6],[45,6.1],0);
  // When the user cancels and the route then arrives.
  preview.clear();
  work.resolve({points:[[45,6],[45,6.1]]});
  await pending;
  // Then the preview stays empty.
  assert.deepEqual(seen.at(-1),{state:'idle'});
  assert.equal(preview.result,null);
});

test('confirming the visible target reuses exactly its calculated path', async () => {
  // Given a ready preview.
  const path={points:[[45,6],[45.05,6.08],[45,6.1]]};
  const preview=new RoutePreview(async()=>path,()=>{});
  await preview.update([45,6],[45,6.1],0);
  // When requesting that same target for confirmation.
  await preview.update([45,6],[45,6.1],0);
  // Then the displayed geometry is still the confirmation result.
  assert.equal(preview.result.data,path);
});
