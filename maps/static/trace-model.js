'use strict';

// Editable anchors are separate from the detailed geometry exported to GPX.
const TraceModel = {
  validPoint(point) {
    return Array.isArray(point) && point.length === 2 && point.every(Number.isFinite) && Math.abs(point[0]) <= 90 && Math.abs(point[1]) <= 180;
  },
  load(stored) {
    if (!stored) return {version:2, name:'Ma trace', points:[], pointNames:[], segments:[]};
    if (typeof stored.name !== 'string' || !Array.isArray(stored.points) || stored.points.length > 10000 || !stored.points.every(this.validPoint)) throw Error('Trace illisible.');
    const points = stored.points.map(point => [...point]);
    if (stored.pointNames !== undefined && (!Array.isArray(stored.pointNames) || stored.pointNames.length !== points.length || !stored.pointNames.every(name => typeof name === 'string'))) throw Error('Noms des points illisibles.');
    const pointNames = (stored.pointNames || points.map(() => '')).map(name => name.trim().slice(0,100));
    let segments = points.slice(1).map((point, index) => ({mode:'direct', points:[points[index], point]}));
    if (stored.version !== undefined && stored.version !== 2) throw Error('Version de trace inconnue.');
    if (stored.version === 2) {
      if (!Array.isArray(stored.segments) || stored.segments.length !== Math.max(0, points.length-1)) throw Error('Tronçons illisibles.');
      segments = stored.segments.map((segment, index) => {
        if (!['direct','routed'].includes(segment.mode) || !Array.isArray(segment.points) || segment.points.length < 2 || !segment.points.every(this.validPoint) ||
            !this.same(segment.points[0], points[index]) || !this.same(segment.points.at(-1), points[index+1]) ||
            (segment.mode === 'direct' && segment.points.length !== 2)) throw Error('Tronçon discontinu.');
        return {mode:segment.mode, points:segment.points.map(point => [...point])};
      });
    }
    if (segments.reduce((total, segment) => total + segment.points.length-1, 1) > 50000) throw Error('Trace trop longue.');
    return {version:2, name:stored.name.slice(0,100) || 'Ma trace', points, pointNames, segments};
  },
  same(a, b) { return a[0] === b[0] && a[1] === b[1]; },
  encodePolyline(points) {
    let previousLat=0,previousLon=0,result='';
    const encode=value=>{
      let encoded=value<0?~(value<<1):value<<1;
      while(encoded>=0x20){result+=String.fromCharCode((0x20|(encoded&0x1f))+63);encoded>>=5;}
      result+=String.fromCharCode(encoded+63);
    };
    for(const point of points){
      const lat=Math.round(point[0]*1e5),lon=Math.round(point[1]*1e5);
      encode(lat-previousLat);encode(lon-previousLon);previousLat=lat;previousLon=lon;
    }
    return result;
  },
  fromPolyline(encoded,name='Ma trace') {
    if(typeof encoded!=='string'||encoded.length>6000)throw Error('Trace partagée illisible.');
    let index=0,lat=0,lon=0;const points=[];
    const decode=()=>{
      let result=0,shift=0,byte;
      do{
        if(index>=encoded.length||shift>30)throw Error('Trace partagée illisible.');
        byte=encoded.charCodeAt(index++)-63;
        if(byte<0||byte>63)throw Error('Trace partagée illisible.');
        result|=(byte&0x1f)<<shift;shift+=5;
      }while(byte>=0x20);
      return result&1?~(result>>1):result>>1;
    };
    while(index<encoded.length){
      lat+=decode();lon+=decode();points.push([lat/1e5,lon/1e5]);
      if(points.length>200)throw Error('Trace partagée trop longue.');
    }
    if(points.length<2||!points.every(this.validPoint))throw Error('Trace partagée illisible.');
    return this.load({name,points});
  },
  distance(a, b) {
    const rad=Math.PI/180, dlat=(b[0]-a[0])*rad, dlon=(b[1]-a[1])*rad;
    const h=Math.sin(dlat/2)**2+Math.cos(a[0]*rad)*Math.cos(b[0]*rad)*Math.sin(dlon/2)**2;
    return 12742000*Math.asin(Math.sqrt(Math.min(1,h)));
  },
  geometry(trace) {
    return trace.segments.length ? [trace.points[0], ...trace.segments.flatMap(segment => segment.points.slice(1))] : trace.points;
  },
  async resolve(input, changed, route) {
    const trace=structuredClone(input), locked=new Set();
    trace.segments.forEach((segment,index) => {
      if (segment.mode === 'routed' && !changed.includes(index)) { locked.add(index); locked.add(index+1); }
    });
    for (const index of changed) {
      if (trace.segments[index]?.mode !== 'routed') continue;
      const result=await route(trace.points[index],trace.points[index+1]);
      const path=result.points.map(point => [...point]);
      if (path.length < 2 || !path.every(this.validPoint)) throw Error('Itinéraire invalide.');
      for (const [anchor,vertex] of [[index,0],[index+1,path.length-1]]) {
        if (locked.has(anchor)) {
          if (this.distance(trace.points[anchor],path[vertex]) > 2) throw Error('Jonction impossible. Rapprochez le point du chemin.');
          path[vertex]=[...trace.points[anchor]];
        } else {
          trace.points[anchor]=[...path[vertex]];
          locked.add(anchor);
        }
      }
      trace.segments[index]={mode:'routed',points:path};
    }
    trace.segments.forEach((segment,index) => {
      if (segment.mode === 'direct') segment.points=[trace.points[index],trace.points[index+1]];
    });
    return this.load(trace);
  },
};
if (typeof module !== 'undefined') module.exports = {TraceModel};
