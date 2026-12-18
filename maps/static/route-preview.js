'use strict';

// One request in flight; pointer updates replace the queued target, never the visible route.
class RoutePreview {
  constructor(route, render) {
    this.route=route;
    this.render=render;
    this.version=0;
    this.running=null;
    this.result=null;
    this.key=null;
  }
  clear() {
    this.version++;
    clearTimeout(this.timer);
    this.wake?.();
    this.key=null;
    this.result=null;
    this.render({state:'idle'});
  }
  update(start, target, delay=300) {
    const key=JSON.stringify([start,target]);
    if (key===this.key) {
      if (delay===0) { clearTimeout(this.timer); this.wake?.(); }
      return this.pending;
    }
    this.clear();
    this.key=key;
    const version=this.version;
    this.render({state:'loading',target});
    this.pending=(async()=>{
      if (delay) await new Promise(resolve=>{this.wake=resolve;this.timer=setTimeout(resolve,delay);});
      // Wait for stale work to finish instead of flooding the route server with aborts.
      while (this.running) {
        await this.running;
        if (version!==this.version) return;
      }
      if (version!==this.version) return;
      const work=this.route(start,target).then(data=>({state:'ready',target,data}),error=>({state:'error',target,error}));
      this.running=work;
      const result=await work;
      if (this.running===work) this.running=null;
      if (version!==this.version) return;
      this.result=result;
      this.render(result);
    })();
    return this.pending;
  }
}
if (typeof module !== 'undefined') module.exports={RoutePreview};
