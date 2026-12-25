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

function workerHarness(api) {
  const threads=[];
  class Worker {
    constructor() { threads.push(this); }
    postMessage({map}) { this.map=map; }
    terminate() { this.cancelled=true; }
  }
  const app=vm.runInNewContext(source("map-layers")+"\nMapLayers",{
    Worker, api, endpoint:x=>x,
    ImageData:class { constructor(bytes){this.data=bytes;} },
    document:{createElement:()=>({getContext(){return {putImageData:img=>{this.data=img.data;}};}})}
  });
  return {app,threads};
}

test("only a requested relief pass exposes geography and it reuses the active plane",async()=>{
  let calls=0;
  const {app,threads}=workerHarness(async (action,params)=>{
    calls++;
    assert.equal(action,"plane");
    assert.equal(params.relief,1);
    return {...world(),first:153};
  });
  const map=world();
  map.first=153;
  map.anchors[0][2]=["unknown"];
  const result=()=>({rgba:new Uint8ClampedArray(128*80*4),missing:[],forts:{}});
  const prepared=app.prepare(map,"active");
  threads[0].onmessage({data:result()});
  await prepared;
  const view={scale:1,x:0,y:0};
  const at=()=>app.project(map,view,128,80).at(32,40);
  assert.equal(at(),null);
  assert.equal(calls,0);
  const current=()=>true;
  const tasks=[app.reveal(map,"active",0,current),app.reveal(map,"active",0,current)];
  await new Promise(resolve=>setImmediate(resolve));
  threads[0].onmessage({data:result()});
  await Promise.all(tasks);
  assert.equal(at(),null);
  const values=[];
  const ctx={globalAlpha:1,drawImage(surface){values.push([surface,this.globalAlpha]);},
    save(){},restore(){this.globalAlpha=1;}};
  map.fog="soft";
  assert.equal(at(),153);
  assert.equal(app.selectable(map.anchors[0]),false);
  assert.equal(map.known,1);
  app.draw(ctx,map,view);
  assert.equal(values.length,2);
  assert.equal(values[0][0],map.relief.surface);
  assert.equal(values[1][0],map.surface);
  assert.ok(values[1][1]>0 && values[1][1]<1);
  map.fog="off";
  await app.reveal(map,"active",0,current);
  assert.equal(calls,1);
  app.draw(ctx,map,view);
  assert.equal(values.length,3);
  assert.equal(values[2][0],map.relief.surface);
  map.fog="full";
  assert.equal(at(),null);
  assert.equal(app.displayed(map),map);
});

test("a superseded or mismatched relief download never starts a worker",async()=>{
  const {app,threads}=workerHarness(async()=>({...world(),first:89}));
  const map={...world(),first:42,known:0,total:2};
  await app.reveal(map,"old",0,()=>false);
  await assert.rejects(app.reveal(map,"mismatch",0,()=>true),/地图已变化/);
  assert.equal(threads.length,0);
  assert.equal(map.relief,undefined);
  assert.equal(map.loadingRelief,undefined);
});

test("live site slots win over reports and only the latest battle supplies hidden sites",()=>{
  const history=vm.runInNewContext(source("site-history")+"\nSiteHistory");
  const src={provinces:{2:{sites:[513]}},site_history:{provinces:{
    2:{reports:[[2,[513,513,685]],[3,[513,513,1092]]]},3:{reports:[[2,[438]],[3,[]]]}
  }}};
  const groups=history.merge(src), p=groups.get(2);
  assert.deepEqual(Array.from(p.known,s=>s.id),[513]);
  assert.deepEqual(Array.from(p.known[0].turns),[2,3]);
  assert.deepEqual(Array.from(p.hidden,s=>s.id),[513,1092]);
  assert.deepEqual(Array.from(p.past,s=>s.id),[685]);
  assert.equal(groups.get(3).hidden.length,0);
  assert.equal(groups.get(3).past[0].id,438);
});

test("one map atlas draws live site slots in order and groups only hidden sites under True Sight",async()=>{
  const loads=[],pictures=[],tags=[],hits=[];
  class Image {
    async decode() {this.naturalWidth=1024;this.naturalHeight=448;loads.push(this.src);}
  }
  const ctx={save(){},restore(){},fillRect(){},drawImage(img,x,y,w,h){pictures.push([x,y,w,h]);},
    fillText(value){tags.push(value);}};
  const id=()=>({width:64,height:64,getContext:()=>ctx});
  const history=vm.runInNewContext(source("site-history")+"\nSiteHistory",{Image,id});
  await Promise.all([history.prepare(),history.prepare()]);
  assert.deepEqual(loads,["map-sites.png"]);
  pictures.length=0;
  const group=history.merge({provinces:{143:{sites:[13,192]}},site_history:{
    sites:{13:{map_tile:2},192:{map_tile:36}},
    provinces:{143:{reports:[[2,[192,13,13,685]]]}}
  }}).get(143);
  const box=history.draw(ctx,{overlay:(...args)=>hits.push(args)},143,190,60,50,
    [...group.known,...group.hidden],{left:175,right:205},210,120);
  assert.deepEqual(pictures,[[0,0,32,32],[128,0,64,64],[0,0,32,32],[256,128,64,64],[66,19,58,26]]);
  assert.deepEqual(tags,[2]);
  assert.ok(box.right<=175 && hits.length===4 && hits.every(([n])=>n===143));
});

test("landmark picker respects fog on every plane, captures and throne levels",()=>{
  const marks=vm.runInNewContext(source("map-landmarks")+"\nMapLandmarks");
  const throne={id:1332,level:1,name:"Oak Throne"};
  const info={nation:61,planes:[{first:1,last:122},{first:123,last:174}],provinces:{
    3:{owner:75,capital:{name:"MA Phaeacia",nation:77}}, 11:{throne},
    24:{capital:{name:"MA Marignon",nation:61}}, 88:{owner:77,fort:{owner:61}},
    154:{hidden:true,capital:{name:"LA Agartha",nation:102}},
    155:{hidden:true,throne:{id:1383,level:3,name:"Star Throne"}}, 999:{throne}
  }};
  const initial=marks.catalogue(info,false),all=marks.catalogue(info,true);
  assert.deepEqual(Array.from(initial.capitals,r=>r.nation),[61,77]);
  assert.deepEqual(Array.from(initial.thrones,r=>r.num),[11]);
  assert.deepEqual(Array.from(all.thrones,r=>r.num),[155,11]);
  assert.match(all.thrones[0].position,/地下 #155.*未探索/);
  assert.match(all.thrones[0].name,/Ⅲ.*Star Throne/);
  assert.equal(all.capitals.length,3);
  assert.match(marks.title({id:1343}),/#1343/);
  assert.equal(marks.claim({claimant:0}),"尚未宣称");
  assert.equal(marks.claim({claimant:88},{88:"Atlantis"}),"Atlantis 已宣称");
  assert.equal(marks.claim({}),"宣称情况未知");
  const farBanner={poles:[180],height:24,top:27};
  const bounds=marks.bounds(80,40,20,null,null,farBanner,1,true);
  assert.equal((bounds.top+bounds.bottom)/2,40);
});

test("two throne states share a single request for the portable map strip",async()=>{
  const loaded=[],frames=[];
  class Image {
    async decode() {this.naturalWidth=128;this.naturalHeight=64;loaded.push(this.src);}
  }
  const document={createElement:()=>({getContext:()=>({drawImage:(_,x)=>frames.push(x)})})};
  const marks=vm.runInNewContext(source("map-landmarks")+"\nMapLandmarks",{Image,document});
  await Promise.all([marks.prepare(),marks.prepare()]);
  await marks.prepare();
  assert.deepEqual(loaded,["map-thrones.png"]);
  assert.deepEqual(frames,[16,80]);
  assert.notEqual(marks.icon("throne",true),marks.icon("throne",false));
});

test("fit keeps seam markers clear of the compass and zoom controls",()=>{
  const map={width:3072,height:2048};
  for (const [w,h] of [[300,290],[395,430],[604,365],[975,520],[1100,674]]) {
    const {x,y,scale}=layers.fitted(map,w,h);
    assert.ok(x>=12 && y>=12 && (x>=43 || y>=43));
    assert.ok(scale>0 && map.width*scale<w && map.height*scale<h);
  }
  const badge={left:44,right:56,top:1,bottom:15};
  const tags=[{x:50,width:32,above:-9,below:26,badge}];
  const labels=layers.placeLabels(tags,[badge,{left:40,right:60,top:17,bottom:45}],100,100);
  assert.equal(labels.length,1);
  assert.ok(labels[0].left>badge.right);
});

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
