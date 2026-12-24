"use strict";

// This worker paints one immutable map. Panning, armies, flags and political
// colours live in the UI. No game data is written to browser or disk storage.

// Keep texture rows in the game's coordinate system (y=0 at the bottom).
// Uncompressed and RLE true-colour TGA, including packets crossing a row.
function decodeTga(bytes) {
  const width = bytes[12] | bytes[13] << 8, height = bytes[14] | bytes[15] << 8;
  const depth = bytes[16] / 8, flags = bytes[17], rle = bytes[2] === 10;
  const size = width * height;
  if (!size || size > 2048 * 2048 || bytes[1] || (!rle && bytes[2] !== 2) ||
      (depth !== 3 && depth !== 4) || (flags & 192)) throw Error("不支持的地图纹理");
  const rgb = new Uint8Array(size * 3);
  let pos = 18 + bytes[0], i = 0;
  while (i < size) {
    const packet = rle ? bytes[pos++] : 0;
    const count = rle ? (packet & 127) + 1 : size;
    const run = packet & 128;
    if (i + count > size || pos + (run ? 1 : count) * depth > bytes.length)
      throw Error("地图纹理数据不完整");
    for (let left = count; left; --left, ++i) {
      let x = i % width, y = (i / width) | 0;
      if (flags & 16) x = width - 1 - x;
      if (flags & 32) y = height - 1 - y;
      const k = (y * width + x) * 3;
      rgb[k] = bytes[pos + 2]; rgb[k + 1] = bytes[pos + 1]; rgb[k + 2] = bytes[pos];
      if (!run) pos += depth;
    }
    if (run) pos += depth;
  }
  return {width, height, rgb};
}

function decodeArt(buffer) {
  const n = new DataView(buffer).getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 4, n)));
  const textures = Object.create(null), sprites = new Map();
  let start = 4 + n;
  for (const [name, length] of header.textures) {
    const bytes = new Uint8Array(buffer, start, length);
    start += length;
    try { textures[name] = decodeTga(bytes); }
    catch (e) { console.warn("跳过损坏的地图纹理", name, e.message); }
  }
  for (const [id, width, height] of header.sprites) {
    const bytes = width * height * 4;
    sprites.set(id, {width, height, rgba:new Uint8Array(buffer, start, bytes).slice()});
    start += bytes;
  }
  // Castles are interactive overlays. Their frame numbers belong to a
  // different archive than terrain decorations, even when IDs coincide.
  const forts = {};
  for (const [id, width, height] of header.forts || []) {
    const bytes = width * height * 4;
    forts[id] = {width,height,rgba:new Uint8ClampedArray(buffer,start,bytes).slice()};
    start += bytes;
  }
  if (start !== buffer.byteLength) throw Error("地图素材长度不符");
  return {textures, sprites, forts};
}

const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const mod = (n, size) => (n % size + size) % size;
function randomAt(x, y, salt = 0) {
  let v = Math.imul(x, 1597334677) ^ Math.imul(y, 3812015801) ^ Math.imul(salt, 2798796415);
  v = Math.imul(v ^ (v >>> 16), 0x7feb352d);
  v = Math.imul(v ^ (v >>> 15), 0x846ca68b);
  return ((v ^ (v >>> 16)) >>> 0) / 4294967296;
}

// Used only when a particular game texture is missing.
function swatch(color) {
  const n = parseInt(color.slice(1), 16);
  return {width:1, height:1, rgb:new Uint8Array([n >>> 16, n >>> 8, n])};
}

function mapMaterials(map, textures) {
  const cavePlane = map.anchors.some(a => a[2][0] === "wall");
  const missing = new Set();
  function tile(name, fallback, color) {
    if (textures[name]) return textures[name];
    missing.add(name);
    return textures[fallback] || swatch(color);
  }
  // In the underworld, even the outline of a passage is undiscovered.
  const rock = cavePlane ? tile("cave","cave","#302f31") : textures.cave || swatch("#302f31");
  const fog = cavePlane ? rock : tile("unknown","unknown","#130c14");
  const outside = {hidden:true, solid:true, kind:"outside", ground:swatch("#16181c")};
  const provinces = [outside];
  for (const [x,y,types,mask="0",cold=0] of map.anchors) {
    const kind = types[0], wall = kind === "wall", hidden = kind === "unknown";
    if (wall || hidden) {
      provinces.push({x, y, kind, hidden, solid:true, ground:fog});
      continue;
    }
    // Do not narrow the mask to a JS 32-bit number. In particular, bit 32
    // is the unexplored flag. It has already been resolved by the server.
    const bits = BigInt(mask);
    const flag = n => Boolean(bits & (1n << BigInt(n)));
    const cave = types.includes("cave") || flag(59);
    const sea = types.includes("sea") || types.includes("deep");
    const forest = types.includes("forest"), farm = types.includes("farm");
    const high = types.includes("highland"), swamp = types.includes("swamp");
    const waste = types.includes("waste"), mountain = types.includes("mountains");
    const winter = cold >= 1, flood = flag(38);
    let name = "plain";
    if (winter) name = farm ? "winterfarm" : forest ? "winterwood" :
      cave && swamp ? "frozendrip" : "winter";
    else if (flood) name = waste ? "floodedwaste" : swamp ? "floodedswamp" : "floodedplain";
    else if (cave) name = sea ? (high ? "floodcrys" : "floodcave") :
      swamp ? "dripcave" : forest ? "caveforest" : high ? "waste" : "cavefloor";
    else if (forest) name = "forest";
    else if (waste) name = flag(61) ? "desert" : "waste";
    else if (swamp) name = "swamp";
    else if (farm) name = "farm";
    else if (high) name = "highland";
    else if (flag(34)) name = "ash";
    const color = map.terrain[kind]?.[1] || "#817954";
    const ground = tile(name, cave ? "cavefloor" : "plain", color);
    provinces.push({x,y,kind,ground,cave,sea,forest,farm,high,swamp,waste,mountain,
      winter,flood,submerged:flag(60),dense:flag(62)});
  }
  const sea = tile("water","deepsea","#366991");
  return {provinces, fog, missing, sea,
    shallow:textures.shallowsea || sea, deep:textures.deepsea || sea,
    kelp:textures.kelpforest || sea, frozen:textures.frozen || sea,
    rock};
}

// Distances from fog or unwalkable rock, measured on the visible side only.
// This prevents the shape, height and biome of a hidden province leaking out.
function margins(map, provinces) {
  const {pixels, width:w, height:h, wrap=[false,false]} = map;
  const D = 18, d = new Uint8Array(pixels.length);
  for (let i=0; i<d.length; ++i) d[i] = provinces[pixels[i]].solid ? 0 : D;
  // A short repeated strip at a wrapping edge is enough for the feather.
  const dx = wrap[0] ? Math.min(D,w) : 0, dy = wrap[1] ? Math.min(D,h) : 0;
  for (let y=0; y<h; ++y) {
    const row = y*w;
    for (let x=-dx+1; x<w; ++x) {
      const i=row+(x<0 ? x+w : x);
      d[i]=Math.min(d[i],1+d[x===0 ? row+w-1 : i-1]);
    }
    for (let x=w+dx-2; x>=0; --x) {
      const i=row+(x>=w ? x-w : x);
      d[i]=Math.min(d[i],1+d[x===w-1 ? row : i+1]);
    }
  }
  for (const dir of [1,-1]) {
    for (let y=1-dy; y<h; ++y) {
      const row=(dir>0 ? mod(y,h) : mod(h-1-y,h))*w;
      const prev=mod(row-dir*w,d.length);
      for (let x=0; x<w; ++x) d[row+x]=Math.min(d[row+x],d[prev+x]+1);
    }
  }
  return d;
}

function textureOffset(tex,x,y) {
  return ((y % tex.height)*tex.width + x % tex.width)*3;
}

// Fixed-point heights, row ordering and the river sentinel come from D6M.
// Shading, shore gradients and decoration spacing are visual approximations.
function paintGround(map, materials, dist, rgba, water) {
  const {width:w,height:h,pixels,heights:z} = map;
  const {provinces,shallow,deep,sea,kelp,frozen,rock,fog} = materials;
  for (let y=0; y<h; ++y) {
    const gy = h-1-y;
    for (let x=0,i=y*w; x<w; ++x,++i) {
      const land = provinces[pixels[i]], elevation = z[i];
      let base=land.ground, over=null, blend=0, shade=0;
      if (!land.solid) {
        const river = elevation === -32000;
        const wet = river || land.submerged || (!land.cave && (elevation<0 || (land.sea && !elevation)));
        if (wet) {
          water[i]=river ? 2 : 1;
          const depth = Math.max(0,-elevation/16);
          if (land.winter && (river || depth < 10)) base=frozen;
          else if (river) base=shallow;
          else if (land.sea && land.forest) base=kelp;
          else if (depth<10 && !land.submerged) {
            base=shallow; over=sea; blend=depth/10;
          } else if (depth>30) {
            base=sea; over=deep; blend=Math.min(1,(depth-30)/6);
          } else base=sea;
          shade=river ? 2 : Math.max(0, 14 - depth*2);
        } else if (land.cave && !land.flood && elevation<0) {
          over=rock; blend=Math.min(.92,-elevation/220);
        } else {
          const west=x && dist[i-1] ? z[i-1] : elevation;
          const north=y && dist[i-w] ? z[i-w] : elevation;
          if (west>=0 && north>=0) shade=clamp((west+north-elevation*2)*.065,-7,7);
          if (!land.cave && elevation<75) shade+=10-elevation*.13;
        }
        shade+=(randomAt(x,gy,7)-.5)*11;
      }
      const k=textureOffset(base,x,gy);
      let r=base.rgb[k],g=base.rgb[k+1],b=base.rgb[k+2];
      if (over) {
        const j=textureOffset(over,x,gy);
        r+=(over.rgb[j]-r)*blend;g+=(over.rgb[j+1]-g)*blend;b+=(over.rgb[j+2]-b)*blend;
      }
      if (dist[i]>0 && dist[i]<18) {
        const f=clamp(1-dist[i]/17 + (randomAt(x>>2,gy>>2,8)-.5)*.18,0,1);
        const edge=land.cave ? rock : fog;
        const j=textureOffset(edge,x,gy);
        r+=(edge.rgb[j]-r)*f;g+=(edge.rgb[j+1]-g)*f;b+=(edge.rgb[j+2]-b)*f;
      }
      const j=i*4;
      rgba[j]=r+shade;rgba[j+1]=g+shade;rgba[j+2]=b+shade;rgba[j+3]=255;
    }
  }
}

function tint(rgba, i, r, g, b, amount) {
  const j=i*4;
  rgba[j]+=(r-rgba[j])*amount;
  rgba[j+1]+=(g-rgba[j+1])*amount;
  rgba[j+2]+=(b-rgba[j+2])*amount;
}

const pairKey = (a,b) => Math.min(a,b)*65536 + Math.max(a,b);
function offset(n, size, wrap) {
  return wrap && Math.abs(n)>size/2 ? n-Math.sign(n)*size : n;
}

// Special connections belong to pairs of provinces. Find their actual shared
// pixels, including seams in wrapping worlds. Freshwater alone has no path.
function paintEdges(map, provinces, dist, rgba, water) {
  const {width:w,height:h,pixels,wrap=[false,false]}=map;
  const pairs=new Map(), top=[], channels=[];
  for (const [a,b,flags] of map.connections || []) {
    if (provinces[a] && provinces[b] && !provinces[a].solid && !provinces[b].solid)
      pairs.set(pairKey(a,b),{a,b,flags,samples:[]});
  }
  function compare(i,j) {
    if (dist[j]<2) return;
    const a=pixels[i], b=pixels[j];
    const link=a===b ? null : pairs.get(pairKey(a,b));
    if (link) link.samples.push(i);
    if (link && (link.flags & 18)) {
      if (!water[i] && !water[j]) channels.push(i);
      return;
    }
    if (Boolean(water[i]) !== Boolean(water[j])) {
      const land=water[i]?j:i, sea=water[i]?i:j;
      tint(rgba, land, 198,171,111,.48);
      tint(rgba, sea, 20,38,50,.61);
    } else if (a!==b && water[i]!==2 && water[j]!==2) {
      if (water[i]) {
        tint(rgba,i,21,36,50,.76);
        tint(rgba,j,24,47,62,.43);
      } else {
        tint(rgba,i,34,27,20,.82);
        tint(rgba,j,45,35,23,.52);
      }
      top.push(i);
    }
  }
  for (let y=0; y<h; ++y) {
    for (let x=0,i=y*w; x<w; ++x,++i) {
      if (dist[i]<2) continue;
      if (x+1<w) compare(i,i+1);
      else if (wrap[0]) compare(i,i-x);
      if (y+1<h) compare(i,i+w);
      else if (wrap[1]) compare(i,x);
    }
  }
  // A connection can have been added in the editor after the D6M was made.
  for (const i of channels) {
    const cx=i%w, cy=(i/w)|0;
    for (let dy=-3;dy<=3;dy++) for (let dx=-3;dx<=3;dx++) {
      const r=dx*dx+dy*dy;
      if (r>10) continue;
      const x=wrap[0]?mod(cx+dx,w):cx+dx, y=wrap[1]?mod(cy+dy,h):cy+dy;
      const j=y*w+x;
      if (x<0 || x>=w || y<0 || y>=h || dist[j]<2) continue;
      const ice=provinces[pixels[j]].winter;
      if (ice) tint(rgba,j,150,164,176,.6);
      else tint(rgba,j,57,100,140,r<7 ? .82 : .39);
      water[j]=2;
    }
  }
  return {pairs,top};
}

function connectionArt(map, provinces, pairs, dist, water, rgba, objects, unit) {
  const {width:w,height:h,wrap=[false,false]}=map;
  const dx=n=>offset(n,w,wrap[0]),dy=n=>offset(n,h,wrap[1]);
  for (const {a,b,flags,samples} of pairs.values()) {
    if (!samples.length) continue;
    const u=provinces[a],v=provinces[b];
    const vx=dx(v.x-u.x),vy=dy(v.y-u.y);
    const mx=u.x+vx/2,my=u.y+vy/2;
    let centre, best=Infinity;
    for (const i of samples) {
      const d=dx(i%w-mx)**2+dy(((i/w)|0)-my)**2;
      if (d<best) { best=d;centre=i; }
    }
    const x=centre%w,y=(centre/w)|0;
    if (flags & 8) {
      // Road branches meet on the shared boundary, including across a seam.
      for (const [id,land] of [[a,u],[b,v]]) {
        const sx=dx(x-land.x),sy=dy(y-land.y),len=Math.hypot(sx,sy);
        for(let n=10;n<len;n++) {
          const px=mod(Math.round(land.x+sx*n/len),w),py=mod(Math.round(land.y+sy*n/len),h);
          const i=py*w+px;
          if (map.pixels[i]===id && !water[i] && dist[i]>4) {
            tint(rgba,i,204,168,113,.77);
            if (px+1<w && dist[i+1]>4) tint(rgba,i+1,168,129,89,.65);
          }
        }
      }
    }
    if (flags & 16) {
      const sprite=Math.abs(vy)<Math.abs(vx)*.6 ? 4029 : vx*vy>=0 ? 4030 : 4031;
      objects.push({x,y,sprite,bridge:true});
    }
    if (!(flags & 32) && !(u.mountain && v.mountain && (flags & 5))) continue;
    // Use the boundary itself as a ridge. Leave a gap at a mountain pass.
    const peaks=[];
    for (const i of samples) {
      const px=i%w,py=(i/w)|0;
      if (water[i] || dist[i]<9 || ((flags&1) && dx(px-x)**2+dy(py-y)**2<(unit*.48)**2)) continue;
      if (peaks.some(p=>dx(p.x-px)**2+dy(p.y-py)**2<(unit*.52)**2)) continue;
      const sprite=3+Math.floor(randomAt(px,py,a)*8)+(provinces[map.pixels[i]].winter?1000:0);
      peaks.push({x:px,y:py,sprite,ridge:true});
    }
    objects.push(...peaks);
  }
}

// TCSF groups in mapstuff.trs: mountains, snowy mountains, summer trees,
// winter trees, miscellaneous scenery. Scatter depends on world coordinates
// rather than frame timing or the player's selected armies.
function plant(map, provinces, dist, water, objects, unit) {
  const {width:w,height:h,pixels,wrap=[false,false]}=map;
  const farms=new Map();
  const step=Math.round(unit*.16);
  // Look along the extent of the crown. Testing the trunk alone makes a
  // continuous stand of trees hide the river on its northern boundary.
  function coversWater(x,y) {
    const radius=Math.round(unit*.07);
    for (let d=3;d<unit*.40;d+=3) {
      if (y<d && !wrap[1]) break;
      const row=mod(y-d,h)*w;
      if (water[row+x] ||
          ((x>=radius || wrap[0]) && water[row+mod(x-radius,w)]) ||
          ((x+radius<w || wrap[0]) && water[row+mod(x+radius,w)])) return true;
    }
    return false;
  }
  for (let row=0;row<h;row+=step) for (let col=0;col<w;col+=step) {
    const x=col+Math.floor(randomAt(col,row,1)*step), y=row+Math.floor(randomAt(col,row,2)*step);
    if (x>=w || y>=h) continue;
    const i=y*w+x,id=pixels[i],p=provinces[id];
    if (dist[i]<8 || water[i] || p.sea || p.flood) continue;
    const r=randomAt(x,y,id), choice=randomAt(x,y,37);
    const pick=n=>Math.floor(choice*n);
    const patch=randomAt(x>>6,y>>6,id);
    const snow=p.winter ? 1000 : 0;
    let sprite=-1;
    if (p.cave) {
      if (map.heights[i]<-80) continue;
      if (p.forest && r<.19) sprite=4039+pick(4);
      else if (p.high && r<.095) sprite=4046+pick(3);
      else if (r<.024) sprite=4043+pick(3);
      else if (r<.044) sprite=4049+pick(3);
      else if (r<.073) sprite=4021+pick(2);
      else if (p.swamp && r<.11) sprite=4008;
    } else if (p.forest && r<(.42+patch*.39)) {
      const conifer=p.high || p.dense || randomAt(x>>7,y>>7,53)>.83;
      sprite=2000+snow+(conifer ? 6 : 0)+pick(6);
    } else if (p.mountain && r<.010) {
      sprite=snow+2+pick(7);
    } else if (p.high && r<.057) {
      sprite=(p.winter?4036:4033)+pick(3);
    } else if (p.waste) {
      if (r<.005 && !p.winter) sprite=[4000,4001,4004][pick(3)];
      else if (r<.03) sprite=4049+pick(3);
      else if (r<.067 && !p.winter) sprite=4017;
    } else if (p.swamp) {
      if (r<.032) sprite=3000+pick(6);
      else if (r<.054 && !p.winter) sprite=4008;
      else if (r<.21 && !p.winter) sprite=4024+pick(2);
    } else if (!p.forest && !p.farm && r<.009+patch*.012) {
      sprite=2000+snow+pick(12);
    } else if (!p.winter && r<(p.farm ? .26 : .17)) {
      sprite=[4017,4018,4019,4026,4027,4028][pick(6)];
    }
    if (p.farm && !p.winter && !p.cave && dist[i]===18) {
      const score=Math.abs(x-p.x-unit*.24)+Math.abs(y-p.y+unit*.16);
      if (score < (farms.get(id)?.score ?? Infinity)) farms.set(id,{x,y,sprite:4005,score});
    }
    if (sprite>=2000 && sprite<4000 && coversWater(x,y)) continue;
    if (sprite>=0 && Math.hypot(x-p.x,y-p.y)>unit*.18) objects.push({x,y,sprite});
  }
  objects.push(...farms.values());
}

// Frames have different native dimensions and transparent margins. Scale
// relative to minimum centre spacing, not to screen zoom or the cropped ink.
function spriteScale(id) {
  if (id<2000) return id%1000<4 ? .60 : 1.15;
  if (id<4000) return .5;
  if (id===4005) return 1.12;
  if (id>=4029 && id<=4031) return .6;
  if (id===4008 || id===4012 || (id>=4033 && id<=4038)) return .48;
  if (id>=4043 && id<=4048) return .46;
  if (id>=4039 || id<4005) return .33;
  if (id===4021 || id===4022) return .2;
  return .18;
}

// Area resampling in premultiplied alpha avoids dark fringes around branches.
// Each size is generated only once per plane, including on non-canvas workers.
function resizeSprite(src,size) {
  const scale=Math.max(src.width,src.height)/size;
  const width=Math.max(1,Math.round(src.width/scale));
  const height=Math.max(1,Math.round(src.height/scale));
  if (width===src.width && height===src.height) return src;
  const rgba=new Uint8ClampedArray(width*height*4);
  const sx=src.width/width,sy=src.height/height;
  for (let y=0;y<height;++y) for (let x=0;x<width;++x) {
    const left=x*sx,top=y*sy,right=Math.min(src.width,left+sx),bottom=Math.min(src.height,top+sy);
    let r=0,g=0,b=0,a=0;
    for (let v=Math.floor(top);v<bottom;++v) for (let u=Math.floor(left);u<right;++u) {
      const k=(v*src.width+u)*4;
      const alpha=src.rgba[k+3]*(Math.min(u+1,right)-Math.max(left,u))*
        (Math.min(v+1,bottom)-Math.max(top,v));
      r+=alpha*src.rgba[k];g+=alpha*src.rgba[k+1];b+=alpha*src.rgba[k+2];a+=alpha;
    }
    if (!a) continue;
    const j=(y*width+x)*4;
    rgba[j]=r/a;rgba[j+1]=g/a;rgba[j+2]=b/a;rgba[j+3]=a/(sx*sy);
  }
  return {width,height,rgba};
}

function stamp(map, sprites, objects, dist, rgba, unit) {
  const {width:w,height:h,wrap=[false,false]}=map;
  const scaled=new Map();
  objects.sort((a,b)=>Boolean(a.bridge)-Boolean(b.bridge) || a.y-b.y || a.x-b.x);
  for (const item of objects) {
    let sprite=scaled.get(item.sprite);
    if (!sprite) {
      const source=sprites.get(item.sprite);
      if (!source) continue;
      sprite=resizeSprite(source,Math.max(4,Math.floor(unit*spriteScale(item.sprite))));
      scaled.set(item.sprite,sprite);
    }
    const {width,height,rgba:src}=sprite;
    const left=item.x-(width>>1);
    const top=item.y-Math.round(height*(item.sprite===4029 ? .86 : item.bridge ? .5 : item.ridge ? .84 : 1));
    for (let sy=0;sy<height;sy++) {
      let y=top+sy;
      if (y<0 || y>=h) {
        if (!wrap[1]) continue;
        y=mod(y,h);
      }
      for (let sx=0,j=sy*width*4;sx<width;sx++,j+=4) {
        if (!src[j+3]) continue;
        let x=left+sx;
        if (x<0 || x>=w) {
          if (!wrap[0]) continue;
          x=mod(x,w);
        }
        const i=y*w+x;
        if (dist[i]) tint(rgba,i,src[j],src[j+1],src[j+2],src[j+3]/255*Math.min(1,dist[i]/15));
      }
    }
  }
}

// The old solid swatches do not describe the installed game's artwork.
// Show a small piece of matching terrain, with a representative sprite.
function legendSamples(provinces,art) {
  const result={};
  const width=56,height=40;
  for (const p of provinces.slice(1)) {
    if (result[p.kind]) continue;
    const {kind}=p;
    const base=(kind==="deep" ? art.textures.deepsea :
      kind==="sea" ? art.textures.water : null) || p.ground;
    const icons={mountains:p.winter?1006:6,forest:p.cave?4039:p.winter?3007:2001,
      cave:4046, swamp:4008, highland:p.cave?4046:p.winter?4036:4033,
      waste:4001, farm:4005, plains:p.winter?null:4027};
    const src=art.sprites.get(icons[kind]);
    const sprite=src && resizeSprite(src,kind==="farm" || kind==="mountains" ? 54 : 39);
    const rgba=new Uint8ClampedArray(width*height*4);
    for (let y=0;y<height;++y) for (let x=0;x<width;++x) {
      const i=y*width+x,k=textureOffset(base,x+20,height-y+40);
      rgba[i*4]=base.rgb[k];rgba[i*4+1]=base.rgb[k+1];rgba[i*4+2]=base.rgb[k+2];rgba[i*4+3]=255;
      if (!sprite) continue;
      const sx=x-((width-sprite.width)>>1), sy=y+sprite.height-height+2;
      if (sx<0 || sx>=sprite.width || sy<0 || sy>=sprite.height) continue;
      const j=(sy*sprite.width+sx)*4, data=sprite.rgba;
      tint(rgba,i,data[j],data[j+1],data[j+2],data[j+3]/255);
    }
    result[kind]={width,height,rgba};
  }
  return result;
}

function renderTerrain(map, art) {
  const size=map.width*map.height;
  if (map.heights.length!==size || map.pixels.length!==size) throw Error("地图像素数据不完整");
  const materials=mapMaterials(map,art.textures);
  const {provinces,missing}=materials;
  const dist=margins(map,provinces),water=new Uint8Array(size),rgba=new Uint8ClampedArray(size*4);
  paintGround(map,materials,dist,rgba,water);
  const {pairs,top}=paintEdges(map,provinces,dist,rgba,water);
  const objects=[];
  const unit=clamp(map.minDistance || .42*Math.sqrt(size/map.anchors.length),30,160);
  connectionArt(map,provinces,pairs,dist,water,rgba,objects,unit);
  if (art.sprites.size) {
    plant(map,provinces,dist,water,objects,unit);
    stamp(map,art.sprites,objects,dist,rgba,unit);
    for (const i of top) tint(rgba,i,35,28,23,.24);
  }
  return {rgba, forts:art.forts, legend:legendSamples(provinces,art), missing:[...missing], textures:Object.keys(art.textures).length,
    sprites:art.sprites.size, placed:objects.length};
}

let cachedArt=null, cachedVersion=null;
async function getArt(version,url) {
  if (version && version===cachedVersion && cachedArt) return cachedArt;
  if (version) {
    try {
      const response=await fetch(url);
      if (!response.ok) throw Error("本机地图素材不可用");
      const art=decodeArt(await response.arrayBuffer());
      cachedArt=art;cachedVersion=version;
      return art;
    } catch (e) { console.warn("地图使用简化材质",e.message); }
  }
  return {textures:{},sprites:new Map()};
}

if (typeof WorkerGlobalScope!=="undefined") {
  self.onmessage=async ({data:{map,url}})=>{
    try {
      const result=renderTerrain(map,await getArt(map.art,url));
      self.postMessage(result,[result.rgba.buffer]);
    } catch (e) {
      self.postMessage({error:e.message});
    }
  };
}
