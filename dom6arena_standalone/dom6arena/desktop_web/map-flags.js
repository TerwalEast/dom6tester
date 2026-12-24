"use strict";

// Province control and the garrison are independent. A saved battle, a
// visiting scout or a sibling turn in the army picker cannot supply either.
const MapFlags = (() => {
  function owners(p) {
    if (!p || p.hidden) return [];
    return [...new Set([p.owner,p.fort?.owner].filter(n=>Number.isInteger(n) && n>=5 && n<65535))];
  }

  function sprite(width,height,rgba) {
    const canvas=MapLayers.surface({width,height},rgba);
    const contains=(u,v)=>rgba[4*(Math.floor(v*height)*width+Math.floor(u*width))+3]>=128;
    return {canvas,contains};
  }

  // A distinct, numbered standard keeps mod nations identifiable even
  // without an original crest. Never invent a banner for unknown control.
  function numbered(ctx,n,color) {
    ctx.fillStyle="#5b3820";
    ctx.fillRect(60,14,8,114);
    ctx.fillStyle="#edc87e";
    ctx.fillRect(62,10,4,116);
    ctx.fillRect(29,29,70,5);
    ctx.beginPath();
    ctx.moveTo(34,35); ctx.lineTo(94,35); ctx.lineTo(94,109);
    ctx.lineTo(64,94); ctx.lineTo(34,109); ctx.closePath();
    ctx.fillStyle=color || "hsl("+(n*137%360)+",48%,38%)";
    ctx.fill();
    ctx.strokeStyle="#edc87e"; ctx.lineWidth=4; ctx.stroke();
    ctx.font="bold 32px system-ui"; ctx.textAlign="center";
    ctx.strokeStyle="#211a12"; ctx.strokeText(n,64,78,53);
    ctx.fillStyle="#fff9d9"; ctx.fillText(n,64,78,53);
  }

  async function fallback(n,image,color) {
    const canvas=document.createElement("canvas");
    canvas.width=canvas.height=128;
    const ctx=canvas.getContext("2d");
    if (image) {
      try {
        await image.decode();
        ctx.drawImage(image,0,0,128,128);
      } catch { image=null; }
    }
    if (!image) numbered(ctx,n,color);
    return {...sprite(128,128,ctx.getImageData(0,0,128,128).data),numbered:!image};
  }

  async function prepare(map,info,index,colors,getFlag) {
    const groups=new Map(), nations=new Set();
    for (const [i,anchor] of map.anchors.entries()) {
      if (!MapLayers.selectable(anchor)) continue;
      const num=map.first+i, pair=owners(info.provinces[num]);
      if (!pair.length) continue;
      groups.set(num,pair);
      for (const n of pair) nations.add(n);
    }
    let art=new Map();
    if (nations.size) {
      try { art=MapLayers.frames(await api("map-flags",{id:info.id,index}),sprite); }
      catch (e) { console.warn("无法读取本机旗帜，改用备用旗帜",e.message); }
    }
    map.nativeFlags=art.size;
    await Promise.all([...nations].filter(n=>!art.has(n)).map(async n=>{
      art.set(n,await fallback(n,getFlag(n),colors.get(n)));
    }));
    map.flags=groups;
    map.hasSiege=[...groups.values()].some(pair=>pair.length===2);
    map.flagIcons=art;
  }

  // Keep a separate canvas for each occurrence in the legend, tooltip
  // and selection, so moving the pointer never steals another panel's flag.
  function icon(map,n) {
    const frame=map.flagIcons.get(n);
    if (!frame) return null;
    const el=document.createElement("canvas");
    el.width=el.height=64;
    el.className="map-flag";
    el.setAttribute("aria-hidden","true");
    el.getContext("2d").drawImage(frame.canvas,0,0,64,64);
    return el;
  }

  function bounds(pair,x,y,size,fort,army,field) {
    const height=Math.round(Math.min(78,size*.8));
    // On a siege the two poles flank the keep on the same baseline.
    // Keep the same left-to-right order with the fort layer switched off.
    const offset=fort ? size*.43 : army ? Math.min(size*.48,army.width/2+size*.19) : 0;
    const gap=pair.length===2 ? Math.max(offset,height*.33) : offset;
    const bottom=fort ? y+size*.06 : army ?
      Math.min(y+size*.14,army.top+size*(army.width>size*.55 ? .12 : .39)) : y+height*.31;
    const poles=pair.length===2 ? [x-gap,x+gap] : [pair[0]===field ? x-gap : x+gap];
    return {height,poles,left:poles[0]-height*.29,right:poles.at(-1)+height*.29,top:bottom-height,bottom};
  }

  function draw(ctx,map,projection,num,box) {
    const {poles,top,height}=box;
    ctx.save();
    ctx.imageSmoothingEnabled=true;
    ctx.imageSmoothingQuality="high";
    ctx.shadowColor="#130d07";
    ctx.shadowBlur=height<10 ? 1 : 2;
    ctx.shadowOffsetY=height<10 ? 0 : 1;
    for (const [i,n] of map.flags.get(num).entries()) {
      const {canvas,contains}=map.flagIcons.get(n);
      const left=poles[i]-height/2;
      ctx.drawImage(canvas,left,top,height,height);
      projection.overlay(num,left,top,height,height,contains);
    }
    ctx.restore();
  }
  return {prepare,owners,icon,bounds,draw};
})();
