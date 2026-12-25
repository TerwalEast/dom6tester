"use strict";

// Strategic map formations use the current observer's province.army only.
// Keep the order and battle-report picker completely outside this layer.
const MapArmies = (() => {
  // Each row has one type. The front is full, the short rank is at the
  // back. Paint back to front, using the original half-row rounding rule.
  function ranks({count, types}) {
    if (!(count > 0) || !types.length) return [];
    const [[first,a],[second,b]=[null,0]] = types;
    const models = Math.max(1, Math.min(120, Math.floor(count / 8)));
    let columns = 5 + Math.floor(models / 10);
    if (models % columns === 1) columns++;
    columns = Math.min(models, columns, 10);
    const depth = Math.ceil(models / columns);
    let quota = depth > 1 && b >= 8 ? Math.min(models-columns, Math.floor(models*b/(a+b))) : 0;
    let shift = 0;
    const rows = [];
    for (let j=depth-1; j>=0; j--) {
      const n = j === depth-1 ? models-j*columns : columns;
      // At one column this threshold is zero. Dom6 then draws the second
      // type if present, even if there is only one such unit.
      const other = b > 0 && ((j === depth-1 && quota > 0) || quota >= Math.floor(columns/2));
      rows.push({type:other ? second : first, count:n, shift, depth:j,
        foot:.35 + .06*(depth-1) - .10*j});
      if (other) quota -= n;
      shift += j % 2 ? .1 : -.1;
    }
    return rows;
  }

  // Measure the opaque pixels once. Keep the full frame, including the
  // transparent margins which locate the feet of riders and large units.
  function sprite(w,h,divisor,rgba) {
    let left=w, right=0, top=h, bottom=0;
    for (let y=0; y<h; y++) for (let x=0; x<w; x++) {
      if (!rgba[4*(y*w+x)+3]) continue;
      left=Math.min(left,x); right=Math.max(right,x+1);
      top=Math.min(top,y); bottom=Math.max(bottom,y+1);
    }
    const shades = [];
    function shade(depth) {
      const level = Math.min(5,depth);
      if (shades[level]) return shades[level];
      const image = document.createElement("canvas");
      image.width=w; image.height=h;
      const data=rgba.slice(), light=Math.max(.55,1-.1*level);
      if (level) for (let i=0; i<data.length; i+=4) {
        data[i]*=light; data[i+1]*=light; data[i+2]*=light;
      }
      image.getContext("2d").putImageData(new ImageData(data,w,h),0,0);
      return shades[level]=image;
    }
    return {w,h,divisor,rgba,left,right,top,bottom,shade};
  }

  function decode(buffer) {
    return MapLayers.frames(buffer,(w,h,rgba,divisor)=>{
      if (!Number.isInteger(divisor) || divisor<=0) throw Error("兵模比例异常");
      return sprite(w,h,divisor,rgba);
    });
  }

  // Positions are in units of the game's formation scale. A pan or zoom
  // only changes their projection, never the troops, shading or rank order.
  function formation(army,art) {
    const pieces=[];
    let left=Infinity, top=Infinity, right=-Infinity, bottom=-Infinity;
    for (const row of ranks(army)) {
      const frame=art.get(row.type);
      if (!frame) return null;
      const {w,h,divisor}=frame;
      const image=frame.shade(row.depth);
      const y=row.foot-h/divisor;
      for (let i=0; i<row.count; i++) {
        const x=row.shift + (i-(row.count-1)/2)/8 - w/(2*divisor);
        left=Math.min(left,x+frame.left/divisor);
        top=Math.min(top,y+frame.top/divisor);
        right=Math.max(right,x+frame.right/divisor);
        bottom=Math.max(bottom,y+frame.bottom/divisor);
        pieces.push({image,frame,x,y});
      }
    }
    if (!pieces.length || right<=left || bottom<=top) return null;
    function contains(u,v) {
      const x=left+u*(right-left), y=top+v*(bottom-top);
      return pieces.some(p=>{
        const {rgba,divisor,w,h}=p.frame;
        const a=Math.floor((x-p.x)*divisor), b=Math.floor((y-p.y)*divisor);
        return a>=0 && b>=0 && a<w && b<h && rgba[4*(b*w+a)+3]>=128;
      });
    }
    return {pieces,left,top,width:right-left,height:bottom-top,contains};
  }

  async function prepare(map,info,index) {
    const groups=new Map();
    for (const [i,anchor] of map.anchors.entries()) {
      const num=map.first+i, p=info.provinces[num];
      if (!p?.army || p.hidden || !MapLayers.selectable(anchor)) continue;
      groups.set(num,p.army);
    }
    let art = new Map();
    if ([...groups.values()].some(army=>army.types.length && army.count)) {
      try { art=decode(await api("map-units",{id:info.id,index})); }
      catch (e) { console.warn("缺少兵模，保留兵力数字",e.message); }
    }
    map.armies=new Map();
    map.missingArmies=0;
    for (const [num,army] of groups) {
      const layout=formation(army,art);
      if (!layout && army.count && army.types.length) map.missingArmies++;
      map.armies.set(num,{...army,layout});
    }
    map.unitFrames=art.size;
  }

  function bounds(layout,x,y,size,fort) {
    // A regular fort is .92 formation scales wide. Let the back rank
    // cover its gate, protecting the towers even for a legion of giants.
    const s=size*Math.min(1/.92,1.53/layout.width,(fort ? 1.02 : 1.32)/layout.height);
    const width=layout.width*s, height=layout.height*s;
    const left=x-width/2;
    const gate=y+size*.35;
    const overlap=size*({14:.16,15:.22,16:.28,17:.32}[fort?.frame] || .22);
    const top=fort ? Math.max(gate-overlap,gate+layout.top*s) : y-height/2;
    return {left,top,width,height,s,bottom:top+height};
  }

  function draw(ctx,projection,num,layout,box) {
    const {left,top,width,height,s}=box;
    ctx.save();
    ctx.imageSmoothingEnabled=s<100;
    ctx.imageSmoothingQuality="medium";
    for (const p of layout.pieces) {
      const factor=s/p.frame.divisor;
      ctx.drawImage(p.image,left+(p.x-layout.left)*s,top+(p.y-layout.top)*s,
        p.frame.w*factor,p.frame.h*factor);
    }
    ctx.restore();
    projection.overlay(num,left,top,width,height,layout.contains);
  }

  return {prepare,draw,ranks,decode,formation,bounds};
})();

const ScoutPanel = (() => {
  // A scout's headline estimate can be smaller than even a single
  // recorded type. Never shrink a recorded count to make the totals agree.
  function breakdown(report) {
    const units=report.units.slice();
    const sum=units.reduce((n,row)=>n+row.count,0);
    const base=Math.max(sum,report.total || 0);
    if (sum && base>sum) units.push({name:"未辨明差额",count:base-sum,remainder:true});
    return {sum,units:units.map(row=>({...row,ratio:base ? row.count/base : 0}))};
  }

  function quantity(p) {
    const who=p.besieged ? "围城敌军" : "敌军";
    const total=p.scout_report?.total;
    return who+(total ? "约 "+number.format(total)+" 人" : "人数未知");
  }

  function render(host,p,nation) {
    host.replaceChildren();
    const report=p?.scout_report;
    host.hidden=!p || !!p.hidden || (!report && !p.besieged && (!p.owner || p.owner===nation));
    if (host.hidden) return;
    const dispatch=element("div");
    dispatch.className="scout-dispatch";
    const heading=element("h3","侦察报告");
    if (report || p.besieged) heading.append(element("strong",quantity(p)));
    dispatch.append(heading);
    if (p.besieged) {
      const garrison=element("span","城内我军 "+number.format(p.own_units || 0)+" 人");
      garrison.className="scout-garrison";
      dispatch.append(garrison);
    }
    const text=element("p",report?.text || (report ? "未记录报告正文" : "本回合没有敌军侦察报告，无法估算兵种配比。"));
    if (report?.text) text.lang="en";
    dispatch.append(text);
    host.append(dispatch);
    if (!report) return;
    const mix=element("div"), title=element("h3","兵种配比估计");
    mix.className="scout-mix";
    const {units,sum}=breakdown(report);
    if (units.some(r=>r.estimated)) title.append(element("small","≈ 为推算人数"));
    mix.append(title);
    const list=element("ul");
    for (const row of units) {
      const item=element("li");
      // The regular scout builder may have provisionally resolved a name.
      // Keep the original dispatch open to all homonyms until a formation
      // supplies a specific type, e.g. Heavy Infantry #38 vs #39.
      const nameOnly=!row.remainder && report.confirmed && (row.estimated || !report.confirmed.includes(row.id));
      const label=row.remainder ? element("span",row.name) : Codex.unit(nameOnly ? null : row.id,row.name);
      if (nameOnly) {
        label.classList.add("scout-name-only");
        label.setAttribute("aria-description","报告仅提供兵种名称，推演时可比对具体编号");
      }
      const line=element("span"), fill=element("i");
      line.className="scout-track";
      line.setAttribute("aria-hidden","true");
      fill.style.width=(row.ratio*100)+"%";
      line.append(fill);
      const amount=element("b",(row.estimated ? "≈ " : "")+number.format(row.count));
      const share=element("span",row.ratio && row.ratio<.001 ? "<0.1%" : (Math.round(1000*row.ratio)/10)+"%");
      if (row.remainder) item.className="remainder";
      else if (row.estimated) item.className="estimated";
      amount.title=row.remainder ? "侦察总数与已分配人数之差" : row.estimated ? "依据报告顺序及剩余人数估算" : "侦察记录中的人数";
      item.append(label,line,amount,share);
      list.append(item);
    }
    mix.append(list);
    if (!sum) mix.append(element("small","报告缺少可辨认的兵种数量。"));
    else if (!report.total) mix.append(element("small","总数未知，占比按已辨认兵种计算。"));
    else if (sum>report.total) mix.append(element("small","分项合计 "+number.format(sum)+" 人，超过侦察总数。占比按分项合计计算。"));
    else if (sum<report.total) mix.append(element("small","差额可能来自未辨明的部队或侦察误差。"));
    if (report.unmatched.length) mix.append(element("small","未识别兵种 · "+report.unmatched.join("、")));
    host.append(mix);
  }

  return {render,breakdown,quantity};
})();
