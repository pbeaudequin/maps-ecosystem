const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {requestRadarPointHistory}=require('../static/radar-point-history.js');

test('requests point rainfall for the selected range and actual cursor coordinates', async () => {
  // Given a cursor location and the selected national seven-day window.
  const calls=[];
  const fetcher=(...args)=>{calls.push(args); return Promise.resolve({ok:true});};
  const window={source:'france',from:'2026-10-28T19:55:00Z',to:'2026-11-04T19:55:00Z',
    paca:{source:'paca',from:'2026-10-28T20:00:00Z',to:'2026-11-04T20:00:00Z'}};

  // When loading the point histogram.
  await requestRadarPointHistory({lat:45.764,lng:4.835},window,604800,fetcher);

  // Then the browser makes the request with those coordinates and period bounds.
  assert.equal(calls.length,1);
  const [url,options]=calls[0];
  const query=new URL(url,'https://maps.test').searchParams;
  assert.equal(new URL(url,'https://maps.test').pathname,'/radar/point-history');
  assert.equal(query.get('lat'),'45.764');
  assert.equal(query.get('lon'),'4.835');
  assert.equal(query.get('source'),'auto');
  assert.equal(query.get('from'),window.from);
  assert.equal(query.get('to'),window.to);
  assert.equal(query.get('period_seconds'),'604800');
  assert.equal(query.get('paca_from'),window.paca.from);
  assert.equal(query.get('paca_to'),window.paca.to);
  assert.deepEqual(options,{cache:'no-store'});
});

test('the map refresh path sends its cursor point through the rainfall request helper', () => {
  // Given the production map refresh implementation.
  const app=fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8');

  // Then refreshing the selected point invokes the request helper with the point and period.
  assert.match(app,/requestRadarPointHistory\(latlng,\s*rangeWindow,\s*periodSeconds\)/);
});

test('rain chart uses whole-hour bucket labels and omits the 20-hour option', () => {
  const app=fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8');
  const html=fs.readFileSync(path.join(__dirname,'../static/index.html'),'utf8');

  assert.match(app,/Math\.round\(binMinutes \/ 60\)/);
  assert.doesNotMatch(app,/maximumFractionDigits:1\}\)\.format\(binMinutes \/ 60\)/);
  assert.doesNotMatch(html,/data-radar-seconds="72000"/);
});
