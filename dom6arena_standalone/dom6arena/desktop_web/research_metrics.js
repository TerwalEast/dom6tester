"use strict";

const ResearchMetrics = (() => {
  function progress(profile, key, costs) {
    const level=profile?.levels?.[key], points=profile?.points?.[key];
    const cost=costs?.[level] ?? null;
    const valid=Number.isInteger(level) && level>=0 && level<9 && Number.isInteger(points) &&
      points>=0 && cost!=null && points<cost;
    return {level,points,cost,remaining:valid?cost-points:null,
      invested:valid?costs.slice(0,level).reduce((a,b)=>a+b,points):null};
  }
  function compare(profile, prior, keys, costs, interval) {
    let total=0, gain=0;
    const details={};
    for (const key of keys) {
      const now=progress(profile,key,costs), then=progress(prior,key,costs);
      const delta=now.invested!=null && then.invested!=null && interval>0 &&
        now.level>=then.level && now.invested>=then.invested ? now.invested-then.invested : null;
      details[key]={...now,delta,then};
      if (total!=null) total=now.invested==null?null:total+now.invested;
      if (gain!=null) gain=delta==null?null:gain+delta;
    }
    return {details,total,gain,speed:gain==null?null:gain/interval};
  }
  // Each occurrence advances its school, even after intervening schools.
  function queueGroups(levels, queue, splitFirst=false) {
    if (!Array.isArray(queue)) return null;
    const targets={...levels}, groups=[];
    for (const [index,key] of queue.entries()) {
      const level=++targets[key], last=groups[groups.length-1];
      if (last?.key===key && !(splitFirst && index===1)) last.end=level;
      else groups.push({key,start:level,end:level});
    }
    return groups;
  }
  return {compare,queueGroups};
})();
if (typeof module!=="undefined") module.exports=ResearchMetrics;
