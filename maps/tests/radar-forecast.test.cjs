const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8');
const functions=source.slice(source.indexOf('function radarColorForAmount('),source.indexOf("radarCursorHistogram.addEventListener('pointermove'"));

function chart(hours,status='available') {
  const element=()=>({textContent:'',style:{},append(){},replaceChildren(){},setAttribute(){},classList:{toggle(){}},querySelector(){return this;}});
  const context=new Proxy({}, {get:(target,key)=>target[key] || (()=>{})});
  const canvas={...element(),getBoundingClientRect:()=>({width:600,height:100}),offsetLeft:0};
  const end=Date.parse('2026-11-09T12:00:00Z');
  const state={Intl,Date,Math,Number,URLSearchParams,document:{createElement:element},radarPointPeriodHours:hours,radarPointCoverageHours:hours,
    radarPointPeriodStart:'2026-11-08T12:00:00Z',radarPointPeriodEnd:new Date(end).toISOString(),
    radarPointData:[{time:new Date(end).toISOString(),period_minutes:60,mm:2}],
    radarModelData:{status,frames:[{time:new Date(end+3600000).toISOString(),period_minutes:60,mm:7,kind:'forecast'}]},
    radarChartNow:end+300000,radarCursorHistogram:canvas,radarCursorHistogramContext:context,
    window:{devicePixelRatio:1},radarMode:'range',radarInstantStops:[[0.1,'#112233'],[100,'#ffffff']],
    radarChartXAxis:element(),
    radarToggle:{checked:true},radarPointRequestKey:()=>{throw Error('forecast request must be skipped');}};
  for(const name of ['radarChartPeriod','radarChartScaleMax','radarChartScaleMid','radarChartCumulativeMax','radarChartCumulativeMid','radarChartTotal','radarHistogramStatus','radarChartCoverage'])state[name]=element();
  state.note=element();state.$=()=>state.note;
  vm.createContext(state);vm.runInContext(functions,state);
  state.drawRadarHistogram();
  return state;
}

for(const hours of [1,24,24.01,72,168])test(`rainfall chart forecast at ${hours} hours`,async()=>{
  const state=chart(hours);
  const visible=hours<=24;
  assert.equal(state.radarCursorHistogram.precipitationValues.some(item=>item.kind==='forecast'),visible);
  assert.equal(state.radarChartPeriod.textContent.includes('6 h prévues'),visible);
  assert.equal(state.radarChartTotal.textContent.includes('Prévu'),visible);
  const end=Date.parse(state.radarPointPeriodEnd);
  assert.equal(state.radarCursorHistogram.precipitationBounds.end,visible?state.radarChartNow+6*3600000:end);
  assert.match(state.radarChartTotal.textContent,/Observé 2 mm/);
  if(!visible)await state.loadRadarModel({lat:45,lng:6},'point');
});
for(const status of ['loading','unavailable','outside_domain'])test(`long rainfall periods hide forecast ${status} notice`,()=>{
  assert.equal(chart(72,status).note.hidden,true);
  assert.equal(chart(24,status).note.hidden,false);
});


test('a visible snowflake marks subpixel snow without changing bar quantities',()=>{
  const state=chart(6);
  const labels=[];
  state.radarCursorHistogramContext.fillText=text=>labels.push(text);
  state.radarPointData[0].snow_available=true;
  state.radarPointData[0].snow_mm=.04;
  state.drawRadarHistogram();
  assert.equal(labels.filter(text=>text==='❄').length,1);
  assert.equal(state.radarCursorHistogram.precipitationValues[0].mm,2);
  assert.equal(state.radarCursorHistogram.precipitationValues[0].snow_mm,.04);
  labels.length=0;
  state.radarPointData[0].snow_mm=0;
  state.drawRadarHistogram();
  assert.equal(labels.filter(text=>text==='❄').length,0);
});


test('14 days retain the requested axis and mark missing history instead of dry weather',()=>{
  const state=chart(336);
  const end=Date.parse('2026-11-12T00:00:00Z');
  const start=end-336*3600000;
  state.radarPointPeriodStart=new Date(start).toISOString();
  state.radarPointPeriodEnd=new Date(end).toISOString();
  state.radarPointCoverageHours=48;
  state.radarPointData=Array.from({length:21},(_,i)=>({time:new Date(start+(i+1)*16*3600000).toISOString(),
    period_minutes:960,mm:i>=18?2:0,available:i>=18,
    coverage_start:i>=18?new Date(start+i*16*3600000).toISOString():null,
    coverage_end:i>=18?new Date(start+(i+1)*16*3600000).toISOString():null}));
  const points=[];const texts=[];
  const context=state.radarCursorHistogramContext;
  context.moveTo=context.lineTo=(x,y)=>{if(context.strokeStyle==='#55d6e4')points.push({x,y});};
  context.fillText=text=>texts.push(text);
  state.drawRadarHistogram();
  assert.equal(state.radarChartPeriod.textContent,'14 j');
  assert.match(state.radarChartTotal.textContent,/Observé 6 mm \(partiel\)/);
  assert.equal(state.radarCursorHistogram.precipitationBounds.start,start);
  assert.equal(state.radarCursorHistogram.precipitationBounds.end,end);
  assert.ok(texts.includes('Sans données'));
  assert.ok(points.length>0 && points.every(point=>point.x>=600*12/14-1e-8));
  assert.equal(points.at(-1).x,600,'cumulative amount belongs at the interval end');
  state.radarPointCoverageHours=0;
  state.radarPointData.forEach(item=>item.available=false);
  points.length=0;
  state.drawRadarHistogram();
  assert.match(state.radarChartTotal.textContent,/Observé — mm/);
  assert.equal(points.length,0);
});
