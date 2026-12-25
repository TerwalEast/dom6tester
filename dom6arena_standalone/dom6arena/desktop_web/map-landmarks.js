"use strict";

// A starting seat is a location. Its banner and garrison can belong to
// someone else, so neither is consulted to identify or draw a capital.
const MapLandmarks = (() => {
  const icons = new Map();
  const rank = ["", "Ⅰ", "Ⅱ", "Ⅲ"];
  let loading;

  async function loadSeats() {
    const image=new Image();
    image.src="map-thrones.png";
    await image.decode();
    if (image.naturalWidth!==128 || image.naturalHeight!==64) throw Error("王座快照尺寸不符");
    for (const claimed of [false,true]) {
      const frame=document.createElement("canvas");
      // Trim only the empty margins of the two original 64 px map frames.
      frame.width=30;
      frame.height=48;
      frame.getContext("2d").drawImage(image,(claimed ? 64 : 0)+16,16,30,48,0,0,30,48);
      icons.set("throne"+claimed,frame);
    }
  }

  function prepare() {
    loading ??= loadSeats().catch(()=>console.warn("无法读取王座快照，改用简图"));
    return loading;
  }

  function title(throne) {
    const level = rank[throne.level];
    return (level ? level+" 级王座" : "王座") + " · " + (throne.name || "地点 #"+throne.id);
  }

  function claim(throne,nations) {
    if (throne.claimant===0) return "尚未宣称";
    return throne.claimant ? (nations?.[throne.claimant] || "国家 #"+throne.claimant)+" 已宣称" : "宣称情况未知";
  }

  function catalogue(info, reveal) {
    const capitals = [], thrones = [];
    for (const [key,p] of Object.entries(info.provinces)) {
      if ((!p.capital && !p.throne) || (p.hidden && !reveal)) continue;
      const num = Number(key);
      const plane = info.planes.find(item=>num>=item.first && num<=item.last);
      if (!plane) continue;
      const position = (plane.first===1 ? "地表" : "地下")+" #"+num+(p.hidden ? " · 未探索" : "");
      if (p.capital) capitals.push({num, name:p.capital.name, nation:p.capital.nation, position});
      if (p.throne) thrones.push({num, name:title(p.throne), level:p.throne.level || 0, position});
    }
    capitals.sort((a,b)=>Number(b.nation===info.nation)-Number(a.nation===info.nation) ||
      a.name.localeCompare(b.name));
    thrones.sort((a,b)=>b.level-a.level || a.num-b.num);
    return {capitals,thrones};
  }

  function populate(info, reveal, select) {
    const {capitals,thrones}=catalogue(info,reveal);
    select.replaceChildren(new Option("定位首都或王座",""));
    for (const [title,rows] of [["开局首都",capitals],["王座",thrones]]) {
      if (!rows.length) continue;
      const group=document.createElement("optgroup");
      group.label=title;
      for (const entry of rows) group.append(new Option(entry.name+"　"+entry.position,entry.num));
      select.append(group);
    }
    select.disabled=!capitals.length && !thrones.length;
    return {capitals:capitals.length,thrones:thrones.length};
  }

  // Use distinct silhouettes even at fit-to-window scale. The same
  // high-resolution artwork supplies the layer keys and the map badges.
  function icon(kind, claimed=false) {
    const key=kind+claimed;
    if (icons.has(key)) return icons.get(key);
    const canvas=document.createElement("canvas");
    canvas.width=canvas.height=128;
    const ctx=canvas.getContext("2d");
    ctx.scale(2,2);
    ctx.lineJoin="round";
    const crown=kind==="capital";
    function gradient(...stops) {
      const g=ctx.createLinearGradient(0,5,0,59);
      stops.forEach((color,i)=>g.addColorStop(i/(stops.length-1),color));
      return g;
    }
    function shape(path,fill,stroke,width) {
      const outline=new Path2D(path);
      if (fill) {ctx.fillStyle=fill;ctx.fill(outline);}
      if (stroke) {ctx.strokeStyle=stroke;ctx.lineWidth=width;ctx.stroke(outline);}
    }
    const dark=crown?"#281207":"#061720";
    const rim=gradient("#fff6b8","#ebaa44","#fce298");
    const body=crown?"M32 4a28 28 0 1 1 0 56a28 28 0 1 1 0-56":
      "M32 4 55 15 58 39 45 54 32 61 19 54 6 39 9 15Z";
    shape(body,null,dark,7);
    shape(body,crown?gradient("#823517","#411409","#260c08"):
      gradient("#57311c","#332014","#221409"),rim,3.8);
    if (crown) {
      shape("M11 21 24 30 32 13 40 30 53 21 47 40H17Z M18 43H46V48H18Z",
        gradient("#fffdda","#ffdf75","#ea8a21"),"#fff0a3",1.3);
      shape("M32 28 36 33 32 38 28 33Z","#9e360d");
    } else {
      shape("M21 33V20L32 12 43 20V33H38V23L32 19 26 23V33Z M15 30H22V36H42V30H49V36H46V44H18V36H15Z",
        rim,"#fff0a3",1.6);
      shape("M32 22 37 28 32 34 27 28Z",claimed ? "#ffe175" : "#5b2118");
    }
    icons.set(key,canvas);
    return canvas;
  }

  function bounds(x,y,size,fort,army,flag,count,nativeSeat) {
    const occupied=!!(fort || army || flag);
    const d=nativeSeat ? Math.min(52,Math.max(Math.min(15,size*1.35),size*(occupied ? .66 : .98))) :
      Math.min(34,Math.max(Math.min(12,size),size*(occupied ? .51 : .76)));
    const bottom=Math.min(fort ? y-size*.43 : Infinity,army ? army.top+size*.05 : Infinity,
      flag && flag.poles.some(px=>Math.abs(px-x)<flag.height*.25+d*count/2) ? flag.top+2 : Infinity);
    const top=Number.isFinite(bottom) ? bottom-d : y-d/2;
    return {left:x-d*count/2,right:x+d*count/2,top,bottom:top+d,size:d};
  }

  function draw(ctx,projection,num,x,y,size,fort,army,flag,capital,throne) {
    const marks=[];
    if (capital) marks.push(icon("capital"));
    if (throne) marks.push(icon("throne",!!throne.claimant));
    const box=bounds(x,y,size,fort,army,flag,marks.length,throne && !capital && marks[0].height===48);
    ctx.save();
    ctx.imageSmoothingEnabled=true;
    ctx.imageSmoothingQuality="high";
    ctx.shadowColor="#0a0908e6";
    ctx.shadowOffsetY=1;
    ctx.shadowBlur=2;
    for (const [i,image] of marks.entries()) {
      const width=box.size*image.width/image.height;
      const left=box.left+box.size*i+(box.size-width)/2;
      ctx.drawImage(image,left,box.top,width,box.size);
      projection.overlay(num,left,box.top,width,box.size,
        image.width===image.height ? (u,v)=>(u-.5)**2+(v-.5)**2<=.25 : null);
    }
    ctx.restore();
    return box;
  }

  return {prepare,catalogue,populate,title,claim,icon,bounds,draw,rank};
})();
