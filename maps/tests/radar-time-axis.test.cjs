const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(`${__dirname}/../static/app.js`,'utf8');
const code=source.slice(source.indexOf('function radarTimeAxis('),source.indexOf('function renderRadarTimeAxis('));
const state={Intl,Date,Math,Number};
vm.createContext(state);
vm.runInContext(code,state);
const axis=(start,end,width=400)=>state.radarTimeAxis(Date.parse(start),Date.parse(end),width);

test('30-hour window uses six-hour civil ticks, with separate weekday dates',()=>{
  const result=axis('2026-11-11T09:50:00Z','2026-11-12T15:50:00Z');
  assert.deepEqual(Array.from(result.ticks,t=>t.label),['12h','18h','00h','06h','12h']);
  assert.deepEqual(Array.from(result.days,d=>d.label),['MER. 11 NOV.','JEU. 12 NOV.']);
  assert.equal(result.days[1].start,Date.parse('2026-11-11T23:00:00Z'));
});
test('only full hours inside the data window, with more ticks when space permits',()=>{
  const narrow=axis('2026-11-11T09:55:00Z','2026-11-11T16:55:00Z',220);
  const wide=axis('2026-11-11T09:55:00Z','2026-11-11T16:55:00Z',900);
  assert.ok(wide.ticks.length>narrow.ticks.length);
  assert.ok(wide.ticks.every(t=>new Date(t.time).getUTCMinutes()===0));
  assert.equal(wide.ticks[0].label,'11h');
});
test('Paris midnight remains correct through daylight saving transitions',()=>{
  for(const [start,end,midnights] of [
    ['2026-03-28T12:00:00Z','2026-03-30T12:00:00Z',['2026-03-28T23:00:00Z','2026-03-29T22:00:00Z']],
    ['2026-10-24T12:00:00Z','2026-10-26T12:00:00Z',['2026-10-24T22:00:00Z','2026-10-25T23:00:00Z']],
  ]) {
    const result=axis(start,end);
    assert.deepEqual(Array.from(result.days.slice(1),d=>new Date(d.start).toISOString()),midnights.map(t=>new Date(t).toISOString()));
    assert.ok(result.ticks.every(t=>Number(new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/Paris',hour:'2-digit'}).format(t.time))%6===0));
  }
});
test('long periods keep sparse midnight ticks and bounded date labels',()=>{
  for(const days of [3,7,14,30,90,365]) {
    const start=Date.parse('2026-01-01T10:55:00Z');
    const result=state.radarTimeAxis(start,start+days*86400000,260);
    assert.ok(result.ticks.length<=5);
    if(days>=7)assert.ok(result.ticks.every(t=>t.label==='00h'));
    assert.equal(result.days.length,days+1);
  }
});
