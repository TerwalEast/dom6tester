"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = name => fs.readFileSync(path.join(__dirname, "../dom6arena/desktop_web", name+".js"), "utf8");
const worker = vm.runInNewContext(source("map-render") +
  "\n({decodeArt,decodeTga,renderTerrain,mapMaterials,margins,resizeSprite,swatch})",{TextDecoder});
const {decodeTga,renderTerrain,mapMaterials,margins,resizeSprite,swatch} = worker;
const layers = vm.runInNewContext(source("map-layers")+"\nMapLayers");

function tga(type,depth,flags,data) {
  const header = Buffer.alloc(18);
  header[2]=type;header[12]=header[14]=2;header[16]=depth;header[17]=flags;
  return Buffer.concat([header,Buffer.from(data)]);
}

test("true-colour TGA respects origin, channel order and RLE runs across rows",()=>{
  const pixels = [1,2,3,1,2,3,1,2,3,4,5,6];
  const raw = tga(2,24,0,[3,2,1,3,2,1,3,2,1,6,5,4]);
  const rle = tga(10,32,0x30,[0,6,5,4,150,0x82,3,2,1,255]);
  assert.deepEqual([...decodeTga(raw).rgb],pixels);
  assert.deepEqual([...decodeTga(rle).rgb],pixels);
  assert.throws(()=>decodeTga(raw.subarray(0,-1)),/不完整/);
  assert.throws(()=>decodeTga(tga(10,24,0,[0x84,0,0,0])),/不完整/);
  assert.throws(()=>decodeTga(tga(2,16,0,[])),/不支持/);
});

test("a broken texture does not shift the next texture or a sprite",()=>{
  const t = tga(10,24,0,[0x83,8,7,6]);
  const header=Buffer.from(JSON.stringify({textures:[["bad",1],["plain",t.length]],sprites:[[4029,1,1]]}));
  const prefix=Buffer.alloc(4);
  prefix.writeUInt32LE(header.length);
  const data=Uint8Array.from(Buffer.concat([prefix,header,Buffer.of(0),t,Buffer.of(9,8,7,128)]));
  const art=worker.decodeArt(data.buffer);
  assert.deepEqual(Object.keys(art.textures),["plain"]);
  assert.deepEqual([...art.textures.plain.rgb.slice(0,3)],[6,7,8]);
  assert.deepEqual([...art.sprites.get(4029).rgba],[9,8,7,128]);
  assert.throws(()=>worker.decodeArt(data.slice(0,-1).buffer));
  const downsized=resizeSprite({width:2,height:1,rgba:[200,100,25,255,0,0,0,0]},1);
  assert.deepEqual([...downsized.rgba],[200,100,25,128]);
});

test("fort and terrain packs can reuse a frame number without painting castles into terrain",()=>{
  const header=Buffer.from(JSON.stringify({textures:[],sprites:[[14,1,1]],forts:[[14,1,1],[17,1,1]]}));
  const prefix=Buffer.alloc(4);
  prefix.writeUInt32LE(header.length);
  const source=Uint8Array.from(Buffer.concat([prefix,header,Buffer.of(1,2,3,4,5,6,7,8,9,10,11,12)]));
  const art=worker.decodeArt(source.buffer);
  assert.deepEqual([...art.sprites.get(14).rgba],[1,2,3,4]);
  assert.deepEqual([...art.forts[14].rgba],[5,6,7,8]);
  assert.deepEqual([...art.forts[17].rgba],[9,10,11,12]);
  const result=renderTerrain(world(),{...art,textures});
  assert.equal(result.forts,art.forts);
  assert.deepEqual(result.rgba,renderTerrain(world(),{textures,sprites:art.sprites}).rgba);
  assert.throws(()=>worker.decodeArt(source.slice(0,-1).buffer));
});

const solid = (r,g,b) => ({width:1,height:1,rgba:Uint8Array.of(r,g,b,255)});
const textures = {plain:swatch("#92864a"),forest:swatch("#106621"),unknown:swatch("#120f19"),
  water:swatch("#14449c"),shallowsea:swatch("#217cb1"),deepsea:swatch("#132065"),
  cavefloor:swatch("#72301a"),winterwood:swatch("#ffffec"),floodedplain:swatch("#447776")};
const noSprites = {textures,sprites:new Map()};
function world() {
  const width=128,height=80, size=width*height;
  return {width,height,first:1,minDistance:40,terrain:{},
    anchors:[[32,40,["plains"]],[96,40,["plains"]]],connections:[],
    pixels:Uint16Array.from({length:size},(_,i)=>i%width<64 ? 1 : 2),
    heights:new Int16Array(size).fill(250)};
}
function pixel(image,x,y) {
  const i=(y*128+x)*4;
  return [...image.rgba.slice(i,i+4)];
}

test("current climate and high terrain flags choose local materials without 32-bit truncation",()=>{
  const map=world();
  map.anchors=[[0,0,["forest"],"0x88",2],[1,0,["plains"],"0x4000000000"],
    [2,0,["cave"],"0x800000000001000"],[3,0,["forest"],"0x4000000000000080"],
    [4,0,["unknown"],"0x100000004"]];
  const p=mapMaterials(map,textures).provinces;
  assert.equal(p[1].ground,textures.winterwood);
  assert.equal(p[2].ground,textures.floodedplain);
  assert.equal(p[3].ground,textures.cavefloor);
  assert.equal(p[4].dense,true);
  assert.equal(p[5].ground,textures.unknown);
  assert.equal(layers.selectable(map.anchors[4]),false);
  assert.equal(layers.selectable(map.anchors[1]),true);
  assert.equal(layers.selectable(undefined),false);
});

test("depth and river sentinel use different water textures, and legends use local artwork",()=>{
  const map=world();
  for (let y=0;y<80;y++) {
    map.heights.fill(-650,y*128+5,y*128+19);
    map.heights.fill(-300,y*128+24,y*128+36);
    map.heights.fill(-32000,y*128+41,y*128+49);
  }
  const image=renderTerrain(map,noSprites);
  assert.ok(pixel(image,10,20)[2]<pixel(image,30,20)[2]);
  assert.ok(pixel(image,30,20)[1]<pixel(image,45,20)[1]);
  assert.ok(pixel(image,53,20)[0]>120);
  assert.deepEqual([...image.legend.plains.rgba.slice(0,4)],[146,134,74,255]);
  assert.throws(()=>renderTerrain({...map,heights:[]},noSprites),/不完整/);
});

test("fog has no inner borders, height shading, vegetation or connections",()=>{
  const map=world();
  map.anchors=[[30,30,["unknown"]],[95,40,["forest"]],[20,50,["unknown"]]];
  const trees = new Map(Array.from({length:12},(_,i)=>[2000+i,solid(241,24,3)]));
  trees.set(4029,solid(250,11,0));
  const art={textures,sprites:trees};
  const before=renderTerrain(map,art);
  map.connections=[[1,2,16],[3,1,32]];
  for (let i=0;i<map.pixels.length;i++) if (map.pixels[i]===1) {
    if (i%3) map.pixels[i]=3;
    map.heights[i]=i%2 ? -32000 : 2600;
  }
  const after=renderTerrain(map,art);
  assert.deepEqual(after.rgba,before.rgba);
  assert.deepEqual(pixel(after,63,40),[18,15,25,255]);
  assert.ok(after.placed>0);
});

test("an unvisited cave is indistinguishable from solid rock even if cave art is missing",()=>{
  const map=world();
  map.anchors=[[32,40,["unknown"]],[96,40,["wall"]]];
  assert.equal(layers.selectable(map.anchors[1]),false);
  for (const art of [textures,{...textures,cave:swatch("#2a2926")}]) {
    const image=renderTerrain(map,{textures:art,sprites:new Map()});
    assert.deepEqual(pixel(image,32,40),pixel(image,96,40));
    assert.deepEqual(pixel(image,63,40),pixel(image,64,40));
  }
});

test("fog feathering wraps only at declared horizontal and vertical seams",()=>{
  const map=world();
  map.anchors[1][2]=["unknown"];
  map.pixels.fill(1);map.pixels[0]=2;
  const p=mapMaterials(map,textures).provinces;
  for (const x of [false,true]) for (const y of [false,true]) {
    map.wrap=[x,y];
    const d=margins(map,p);
    assert.equal(d[0],0);assert.equal(d[127],x?1:18);
    assert.equal(d[128*79],y?1:18);assert.equal(d.at(-1),x&&y?2:18);
  }
});

test("a bridge is drawn on the shared river with stable placement",()=>{
  const map=world();
  map.connections=[[1,2,16]];
  const art={textures,sprites:new Map([[4029,solid(240,20,10)]])};
  const image=renderTerrain(map,art);
  assert.deepEqual(pixel(image,63,40),[240,20,10,255]);
  assert.deepEqual(renderTerrain(map,art).rgba,image.rgba);
  map.connections=[[1,2,2]];
  const river=pixel(renderTerrain(map,art),63,40);
  assert.ok(river[2]>river[0]);
});

test("world edges wrap on declared axes only, with consistent labels and picking",()=>{
  const map=world();
  map.first=271;
  map.anchors.push([32,79,["unknown"]],[96,79,["wall"]]);
  for (let i=128*40;i<map.pixels.length;i++) map.pixels[i]+=2;
  const view={x:16,y:12,scale:2};
  for (const wrapX of [false,true]) for (const wrapY of [false,true]) {
    map.wrap=[wrapX,wrapY];
    const screen=layers.project(map,view,120,120);
    assert.equal(screen.tiles.length,(wrapX?2:1)*(wrapY?2:1));
    assert.equal(screen.at(0,13),wrapX?272:null);
    assert.equal(screen.at(20,6),null);
    assert.equal(screen.at(20,18),271);
    assert.equal(screen.at(5,6),null);
    if (wrapX) assert.equal(screen.at(screen.x(127),screen.y(0)),272);
    if (wrapY) assert.equal(screen.y(79),11);
    const fit=layers.project(map,{x:12,y:12,scale:.5},120,120);
    assert.equal(fit.tiles.length,1);
    assert.equal(fit.at(0,13),null);
  }
  map.anchors[3][2]=["cave"];
  for (const turns of [-8,-1,0,1,11]) {
    const pan={x:16+256*turns,y:12-160*turns,scale:2};
    const screen=layers.project(map,pan,120,120);
    assert.equal(screen.at(15,11),274);
    assert.equal(screen.at(16,12),271);
    assert.equal(screen.x(127),15);
    assert.equal(screen.y(79),11);
    assert.equal(screen.at(screen.x(127),screen.y(79)),274);
  }
});

test("decoded local art is reused per revision, not across game directories or failed loads",async()=>{
  const header=Buffer.from(JSON.stringify({textures:[],sprites:[]}));
  const length=Buffer.alloc(4);
  length.writeUInt32LE(header.length);
  const bytes=Uint8Array.from(Buffer.concat([length,header]));
  const calls=[];
  const load=vm.runInNewContext(source("map-render")+"\ngetArt",{
    TextDecoder, fetch:async url=>{
      calls.push(url);
      return {ok:url!=="absent",arrayBuffer:async()=>bytes.buffer};
    }
  });
  const original=await load("a","first");
  assert.equal(await load("a","another turn"),original);
  assert.notEqual(await load(null,"no art"),original);
  const replacement=await load("b","other directory");
  assert.notEqual(replacement,original);
  assert.notEqual(await load("c","absent"),replacement);
  await load("c","retried");
  assert.deepEqual(calls,["first","other directory","absent","retried"]);
});

function workerHarness() {
  const threads=[];
  class Worker {
    constructor() { threads.push(this); }
    postMessage({map}) { this.map=map; }
    terminate() { this.cancelled=true; }
  }
  const app=vm.runInNewContext(source("map-layers")+"\nMapLayers",{
    Worker, endpoint:x=>x,
    ImageData:class { constructor(bytes){this.data=bytes;} },
    document:{createElement:()=>({getContext(){return {putImageData:img=>{this.data=img.data;}};}})}
  });
  return {app,threads};
}

test("fort overlays only use visible global province IDs on this plane",async()=>{
  const {app,threads}=workerHarness(),map=world();
  map.first=271;
  map.anchors=[[32,40,["cave"]],[96,40,["unknown"]],[20,12,["wall"]],[20,14,["plains"]]];
  const fort={frame:15},provinces={1:{fort},271:{fort},272:{fort},273:{fort},274:{fort,hidden:true}};
  const task=app.prepare(map,"view",provinces);
  const pixels={width:2,height:1,rgba:Uint8ClampedArray.of(103,124,240,255,0,0,0,0)};
  threads[0].onmessage({data:{rgba:new Uint8ClampedArray(128*80*4),missing:[],forts:{15:pixels}}});
  await task;
  assert.deepEqual([...map.forts.keys()],[271]);
  assert.equal(map.forts.get(271),fort);
  const icon=map.fortIcons.get(15).canvas;
  assert.equal(icon.data,pixels.rgba);
  assert.equal(map.materials.missing.length,0);
  assert.ok(app.fortSize(map,.05) < app.fortSize(map,1));
  assert.ok(app.fortSize(map,4) <= 128);
  const drawn=[];
  const ctx={save(){},restore(){},drawImage(...args){drawn.push(args);}};
  const screen=app.project(map,{x:0,y:0,scale:1},128,80);
  app.drawFort(ctx,map,screen,271,80,60,80);
  assert.deepEqual(drawn,[[icon,40,8,80,80]]);
  assert.equal(screen.at(72,52),271); // visible tower over the neighbouring province
  assert.equal(screen.at(90,52),null); // transparent half over fog
  screen.overlay(272,63,40,20,20);
  assert.equal(screen.at(72,52),271); // hidden provinces cannot register hits
  screen.overlay(274,63,40,20,20);
  assert.equal(screen.at(72,52),274); // foreground label wins
  const next=world();
  next.first=271;
  const pending=app.prepare(next,"other",{272:{fort}});
  threads[0].onmessage({data:{rgba:new Uint8ClampedArray(128*80*4),missing:[],forts:{}}});
  await pending;
  assert.deepEqual([...next.forts.keys()],[272]);
  assert.equal(next.fortIcons.size,0);
  assert.deepEqual([...next.materials.missing],["城堡图标"]);
});

test("changing planes cancels stale worker results and keeps an interactive fallback",async()=>{
  const {app,threads}=workerHarness();
  const stale=world(), current=world();
  current.anchors[0][2]=["unknown"];current.anchors[1][2]=["wall"];
  current.terrain={unknown:["?","#111111"],wall:["rock","#222222"]};
  const task=app.prepare(stale,"one");
  const next=app.prepare(current,"two");
  await task;
  assert.ok(threads[0].cancelled);
  assert.equal(threads[0].onmessage,null);
  assert.equal(stale.surface,undefined);
  threads[1].onerror({message:"no worker"});
  await next;
  assert.ok(current.materials.fallback);
  assert.equal(current.known,0);
  assert.equal(current.total,1);
  assert.equal(current.pixels[0],1);
  assert.deepEqual([...current.surface.data.slice(0,4)],[34,34,34,255]);
  assert.deepEqual([...current.surface.data.slice(-4)],[34,34,34,255]);
});
