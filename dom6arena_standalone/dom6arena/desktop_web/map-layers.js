"use strict";

// Keep the costly geographic raster independent of the current UI selection.
// The worker owns its decoded local art. Only the active plane and the most
// recently used small outline paths are retained on the page.
const MapLayers = (() => {
  let painter=null, pending=null;

  function cancel() {
    if (!pending) return;
    painter.onmessage=painter.onerror=painter.onmessageerror=null;
    painter.terminate();
    painter=null;
    pending(null);
    pending=null;
  }

  function paint(map, url) {
    cancel();
    return new Promise((resolve,reject)=>{
      if (!map.heights || typeof Worker==="undefined") return reject(Error("浏览器不支持地图绘制线程"));
      painter ??= new Worker(endpoint("map-render.js"));
      const end=()=>{
        pending=null;
        painter.onmessage=painter.onerror=painter.onmessageerror=null;
      };
      const failed=message=>{
        end();
        painter.terminate();
        painter=null;
        reject(Error(message || "地图绘制线程不可用"));
      };
      painter.onmessage=({data})=>{
        if (data.error) return failed(data.error);
        end();
        resolve(data);
      };
      painter.onerror=e=>failed(e.message);
      painter.onmessageerror=()=>failed();
      pending=resolve;
      // Keep IDs usable for hit testing and fallback even if the worker fails.
      try { painter.postMessage({map,url},[map.heights.buffer]); }
      catch (error) { failed(error.message); }
    });
  }

  function surface(map, bytes) {
    const el=document.createElement("canvas");
    el.width=map.width;
    el.height=map.height;
    el.getContext("2d").putImageData(new ImageData(bytes,map.width,map.height),0,0);
    return el;
  }

  // Plane-local unit and flag packets share a directory followed by RGBA frames.
  function frames(buffer, build) {
    const start=4+new DataView(buffer).getUint32(0,true);
    const entries=JSON.parse(new TextDecoder().decode(new Uint8Array(buffer,4,start-4)));
    let offset=start;
    const art=new Map();
    for (const [id,w,h,...extra] of entries) {
      if (![id,w,h].every(n=>Number.isInteger(n) && n>0) || w>255 || h>255)
        throw Error("地图图标尺寸异常");
      art.set(id,build(w,h,new Uint8ClampedArray(buffer,offset,w*h*4),...extra));
      offset+=w*h*4;
    }
    if (offset!==buffer.byteLength) throw Error("地图图标数据不完整");
    return art;
  }

  function selectable(anchor) {
    return !!anchor && anchor[2][0]!=="wall" && anchor[2][0]!=="unknown";
  }

  // The observer's anchors remain authoritative for armies, flags, forts
  // and order selection. A relief anchor only enables geographic inspection.
  function displayed(map) {
    return map.relief && (map.fog==="soft" || map.fog==="off") ? map.relief : map;
  }

  function inspectable(map,num) {
    return selectable(displayed(map).anchors[num-map.first]);
  }

  // Leave room for markers at the wrapped seams. Where the viewport has
  // little horizontal space the zoom buttons sit in the lower gutter.
  function fitted(map,w,h) {
    const pad=Math.min(13,Math.floor(Math.min(w,h)/10));
    let scale=Math.min((w-2*pad)/map.width,(h-2*pad)/map.height);
    if ((h-map.height*scale)/2<43 && w>=180) {
      scale=Math.min(scale,(w-88)/map.width);
    }
    return {scale,x:(w-map.width*scale)/2,y:(h-map.height*scale)/2};
  }

  // At fit-to-window scale show the world once. When zoomed in, each
  // wrapping axis can show two neighbouring pieces of that same world.
  function project(map,view,width,height) {
    const {scale}=view;
    function axis(start,length,viewport,wrap) {
      const size=length*scale;
      if (!wrap || size<=viewport+.001) return {
        origins:[start], point:n=>start+(n+.5)*scale, index:x=>Math.floor((x-start)/scale)
      };
      const origin=start-Math.ceil(start/size)*size;
      return {
        origins:origin+size<viewport ? [origin,origin+size] : [origin],
        point(n) {
          const screen=origin+(n+.5)*scale;
          return screen-Math.round((screen-viewport/2)/size)*size;
        },
        index:x=>Math.floor((x-origin)/scale)%length
      };
    }
    const X=axis(view.x,map.width,width,map.wrap?.[0]);
    const Y=axis(view.y,map.height,height,map.wrap?.[1]);
    const tiles=[], overlays=[];
    for (const x of X.origins) for (const y of Y.origins) tiles.push({x,y,scale});
    return {
      tiles, x:X.point, y:Y.point,
      // Markers can extend over a border. Pick them in reverse paint order,
      // leaving transparent pixels and the space between units clickable.
      overlay(num,x,y,w,h,contains=null) {
        if (inspectable(map,num)) overlays.push({num,x,y,w,h,contains});
      },
      at(x,y) {
        for (let i=overlays.length-1;i>=0;--i) {
          const r=overlays[i], dx=x-r.x, dy=y-r.y;
          if (dx>=0 && dy>=0 && dx<r.w && dy<r.h &&
              (!r.contains || r.contains(dx/r.w,dy/r.h))) return r.num;
        }
        const px=X.index(x), py=Y.index(y);
        if (px<0 || py<0 || px>=map.width || py>=map.height) return null;
        const local=map.pixels[py*map.width+px];
        const num=map.first+local-1;
        return local && inspectable(map,num) ? num : null;
      }
    };
  }

  // The focused label gets first choice. On crowded maps try the other side
  // of a formation before leaving a secondary label for hover or closer zoom.
  function placeLabels(labels,blocked,w,h) {
    const placed=[];
    for (const tag of labels.sort((a,b)=>b.priority-a.priority)) {
      const {x,below,above,width,focus}=tag;
      let left=Math.round(Math.max(1,Math.min(x-width/2,w-width-1)));
      const positions=below===above ? [below,below-18,below+18] : [below,above];
      const fits=y=>y>=9 && y<=h-9 && !blocked.some(r=>
        left<r.right+2 && left+width>r.left-2 && y-8<r.bottom+1 && y+8>r.top-1);
      let y=positions.map(Math.round).find(fits);
      if (y===undefined && tag.badge && !focus) {
        // A capital can be right against a map edge, above a crowded
        // keep. Try a caption beside its crown before dropping the label.
        const {left:l,right:r,top,bottom}=tag.badge;
        const centre=Math.max(9,Math.min(h-9,Math.round((top+bottom)/2)));
        for (const start of [Math.ceil(r+3),Math.floor(l-width-3),Math.ceil(r+7),Math.floor(l-width-7)]) {
          if (start<1 || start+width>w-1) continue;
          left=start;
          if (fits(centre)) { y=centre; break; }
        }
      }
      if (y===undefined) {
        if (!focus) continue;
        y=Math.round(Math.max(9,Math.min(below>h-9 ? above : below,h-9)));
      }
      blocked.push({left,right:left+width,top:y-8,bottom:y+8});
      placed.push({...tag,left,y});
    }
    return placed;
  }

  function color(hex,alpha=255) {
    const v=parseInt(hex.slice(1),16);
    return [v>>>16, v>>>8 & 255, v & 255, alpha];
  }

  // Also provides a usable view without workers, when run on older desktops.
  function colorLayer(map, ownerColor=null) {
    const empty=ownerColor ? [0,0,0,0] : [22,24,28,255];
    const colors=[empty];
    const cavePlane=map.anchors.some(anchor=>anchor[2][0]==="wall");
    for (const [i,anchor] of map.anchors.entries()) {
      const kind=anchor[2][0];
      if (ownerColor) {
        const tint=selectable(anchor) && ownerColor(map.first+i);
        colors.push(!selectable(anchor) ? empty : tint ? color(tint,154) : color("#ad9875",52));
      } else {
        colors.push(color(map.terrain[cavePlane && kind==="unknown" ? "wall" : kind][1]));
      }
    }
    const {pixels,width:w}=map;
    const bytes=new Uint8ClampedArray(pixels.length*4);
    for (let i=0,j=0;i<pixels.length;++i,j+=4) {
      const id=pixels[i], c=colors[id];
      const edge=!ownerColor && id && selectable(map.anchors[id-1]) &&
        ((i%w && pixels[i-1]!==id) || (i>=w && pixels[i-w]!==id));
      bytes[j]=edge?41:c[0];bytes[j+1]=edge?34:c[1];
      bytes[j+2]=edge?27:c[2];bytes[j+3]=c[3];
    }
    return bytes;
  }

  async function raster(map, turn) {
    let result;
    try { result=await paint(map,endpoint("map-art",{id:turn})); }
    catch (e) {
      console.warn("地图切换为简图",e.message);
      result={rgba:colorLayer(map),textures:0,sprites:0,missing:[],fallback:true};
    }
    if (!result) return;
    delete map.heights;
    map.surface=surface(map,result.rgba);
    map.legend=result.legend || {};
    return result;
  }

  // Fetch a second terrain pass only on an explicit request. Never let an
  // old plane's in-flight download cancel the new plane's worker.
  async function loadRelief(map,turn,index,current) {
    const base=await api("plane",{id:turn,index,relief:1});
    if (!current()) return;
    if (base.first!==map.first || base.width!==map.width || base.height!==map.height ||
        base.anchors.length!==map.anchors.length ||
        base.anchors.some(([x,y],i)=>x!==map.anchors[i][0] || y!==map.anchors[i][1])) {
      throw Error("地图已变化，请重新读取回合");
    }
    if (!await raster(base,turn) || !current()) return;
    // Only the original plane owns the ID raster and hit areas.
    map.relief={surface:base.surface,anchors:base.anchors,legend:base.legend};
  }

  async function reveal(map,turn,index,current) {
    if (map.relief || map.known===map.total) return;
    map.loadingRelief ??= loadRelief(map,turn,index,current).finally(()=>{delete map.loadingRelief;});
    await map.loadingRelief;
  }

  async function prepare(map, turn, provinces={}) {
    const result=await raster(map,turn);
    if (!result) return;
    map.fog="full";
    map.contours=new Map();
    map.fortIcons=new Map();
    for (const [id,image] of Object.entries(result.forts || {})) {
      map.fortIcons.set(Number(id),{canvas:surface(image,image.rgba),rgba:image.rgba});
    }
    map.forts=new Map();
    for (const [index,anchor] of map.anchors.entries()) {
      const num=map.first+index;
      const province=provinces[num];
      if (province?.fort && !province.hidden && selectable(anchor)) map.forts.set(num,province.fort);
    }
    if ([...map.forts.values()].some(f=>!map.fortIcons.has(f.frame))) {
      result.missing.push("城堡图标");
    }
    map.known=map.anchors.filter(selectable).length;
    map.total=map.anchors.filter(a=>a[2][0]!=="wall").length;
    map.materials={textures:result.textures,sprites:result.sprites,missing:result.missing,
      fallback:result.fallback};
  }

  function draw(ctx,map,view,ownerColor) {
    const {x,y,scale}=view, w=map.width*scale, h=map.height*scale;
    const terrain=displayed(map);
    ctx.drawImage(terrain.surface,x,y,w,h);
    if (terrain!==map && map.fog==="soft") {
      ctx.save();
      ctx.globalAlpha=.48;
      ctx.drawImage(map.surface,x,y,w,h);
      ctx.restore();
    }
    if (ownerColor) {
      map.ownership ??= surface(map,colorLayer(map,ownerColor));
      ctx.drawImage(map.ownership,x,y,w,h);
    }
  }

  // The four frames have the same canvas size and a shared baseline.
  // Keep the original relative tower heights when zooming. A marker is
  // still useful at overview scale and when the local art is unavailable.
  function fortSize(map,scale) {
    const spacing=Math.max(48,Math.min(105,map.minDistance || 72))*scale;
    // At extreme zoom-out a fixed minimum would put neighbouring flags
    // on top of one another. Scale the whole province group together.
    return Math.max(4.5,Math.min(104,spacing*1.25,Math.round(8+spacing*.85)));
  }

  // Draw once and use the same silhouette for hit testing as for the game art.
  function simpleFort() {
    const canvas=document.createElement("canvas");
    canvas.width=canvas.height=120;
    const ctx=canvas.getContext("2d");
    ctx.translate(60,78);
    ctx.scale(5,5);
    ctx.fillStyle="#e7c891";
    ctx.strokeStyle="#332214";
    ctx.lineWidth=1.5;
    ctx.beginPath();
    ctx.moveTo(-9,8);
    for (const x of [-9,-2,5]) {
      ctx.lineTo(x,-7);ctx.lineTo(x+4,-7);ctx.lineTo(x+4,-3);
      if (x<5) ctx.lineTo(x+7,-3);
    }
    ctx.lineTo(9,8);ctx.lineTo(2,8);ctx.lineTo(2,1);ctx.lineTo(-2,1);ctx.lineTo(-2,8);
    ctx.closePath();ctx.fill();ctx.stroke();
    return {canvas,rgba:ctx.getImageData(0,0,canvas.width,canvas.height).data};
  }

  function drawFort(ctx,map,projection,num,x,y,size) {
    const frame=map.forts.get(num).frame;
    const {canvas,rgba}=map.fortIcons.get(frame) || (map.simpleFort ??= simpleFort());
    const left=x-size/2, top=y-size*.65;
    ctx.save();
    ctx.shadowBlur=2;
    ctx.shadowColor="#100d08de";
    ctx.shadowOffsetY=1;
    ctx.imageSmoothingEnabled=true;
    ctx.imageSmoothingQuality="high";
    ctx.drawImage(canvas,left,top,size,size);
    ctx.restore();
    const {width,height}=canvas;
    projection.overlay(num,left,top,size,size,(u,v)=>
      rgba[(Math.floor(v*height)*width+Math.floor(u*width))*4+3]>=128);
  }

  // Contours are computed only for a province the user has actually selected.
  // They follow the ID mask (including islands), never a tree's silhouette.
  function contour(map,num) {
    if (map.contours.has(num)) return map.contours.get(num);
    const local=num-map.first+1;
    const {width:w,pixels:p,wrap=[false,false]}=map, path=new Path2D();
    for (let i=0;i<p.length;++i) {
      if (p[i]!==local) continue;
      const x=i%w,y=(i/w)|0;
      const left=x ? p[i-1] : wrap[0] && p[i+w-1];
      const right=x+1<w ? p[i+1] : wrap[0] && p[i-w+1];
      const up=i>=w ? p[i-w] : wrap[1] && p[p.length-w+i];
      const down=i+w<p.length ? p[i+w] : wrap[1] && p[i+w-p.length];
      if (left!==local) { path.moveTo(x,y);path.lineTo(x,y+1); }
      if (right!==local) { path.moveTo(x+1,y);path.lineTo(x+1,y+1); }
      if (up!==local) { path.moveTo(x,y);path.lineTo(x+1,y); }
      if (down!==local) { path.moveTo(x,y+1);path.lineTo(x+1,y+1); }
    }
    if (map.contours.size>=64) map.contours.delete(map.contours.keys().next().value);
    map.contours.set(num,path);
    return path;
  }

  function mark(ctx,map,view,focus,selected,colors) {
    if (focus==null && !selected.size) return;
    ctx.save();
    ctx.translate(view.x,view.y);
    ctx.scale(view.scale,view.scale);
    ctx.lineCap="square";
    const draw=(num,inks)=>{
      if (!inspectable(map,num)) return;
      const path=contour(map,num);
      for (let i=0;i<inks.length;i++) {
        ctx.lineWidth=(1.5+2*(inks.length-i-1))/view.scale;
        ctx.strokeStyle=inks[i];
        ctx.stroke(path);
      }
    };
    if (focus!=null && !selected.has(focus)) draw(focus,["#2c2116b0","#ffe293"]);
    for (const [num,sides] of selected) draw(num,["#23190e",...sides.map(side=>colors[side])]);
    ctx.restore();
  }
  return {cancel,prepare,reveal,displayed,inspectable,draw,mark,selectable,fitted,project,placeLabels,fortSize,drawFort,frames,surface};
})();
