"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const src=name=>fs.readFileSync(path.join(__dirname,"../dom6arena/desktop_web/"+name+".js"),"utf8");
const requests=[];
const {MapLayers:layers,MapFlags:flags}=vm.runInNewContext(
  src("map-layers")+src("map-flags")+"\n({MapLayers,MapFlags})",{
    TextDecoder,ImageData:class {constructor(data){this.data=data;}},
    document:{createElement:()=>({getContext(){return {putImageData:im=>{this.pixels=im.data;}};}})},
    api:async(name,args)=>{
      requests.push([name,args.id,args.index]);
      const entries=[6,12,64,88,107].map(id=>[id,2,2]);
      const header=Buffer.from(JSON.stringify(entries)), length=Buffer.alloc(4);
      length.writeUInt32LE(header.length);
      const frames=entries.map(([n])=>Buffer.from([0,0,0,0, 0,0,0,0, n,0,0,255, n,0,0,255]));
      return Uint8Array.from(Buffer.concat([length,header,...frames])).buffer;
    }
  });

test("one standard per known owner, with the field on the left regardless of observer",async()=>{
  const province=(owner,holder)=>({owner,fort:{owner:holder}});
  const siege=province(6,88);
  const provinces={1:siege,301:{...siege,besieged:true},302:province(64,12),
    303:province(88,88),304:province(null,107),305:province(6,null),
    306:province(0,65535),307:province(3,4),308:{...siege,hidden:true},
    309:siege,310:siege,311:{forces:[{nation:6}],army:{kind:"own"}}};
  const anchors=Array.from({length:11},(_,i)=>[0,0,[i===8?"wall":i===9?"unknown":"cave"]]);
  for (const nation of [88,6,14]) {
    const map={first:301,anchors};
    await flags.prepare(map,{id:"active",nation,provinces,reports:{311:[{nation:88}]}},1);
    assert.deepEqual([...map.flags].map(([k,v])=>[k,...v]),[
      [301,6,88],[302,64,12],[303,88],[304,107],[305,6]]);
    assert.equal(map.hasSiege,true);
    assert.equal(map.nativeFlags,5);
  }
  assert.deepEqual(requests,Array.from({length:3},()=>["map-flags","active",1]));
  const empty={first:309,anchors:anchors.slice(8)};
  await flags.prepare(empty,{id:"hidden",provinces},2);
  assert.equal(empty.flags.size,0);
  assert.equal(empty.hasSiege,false);
  assert.equal(requests.length,3);
});

test("both flag faces select the siege across borders, transparent pixels pass through",async()=>{
  const map={first:101,width:200,height:140,anchors:[[100,70,["plain"]],[80,44,["plain"]]],
    pixels:new Uint16Array(200*140).fill(2)};
  await flags.prepare(map,{id:"turn",provinces:{101:{owner:64,fort:{owner:12}}}},0);
  const projection=layers.project(map,{scale:1,x:0,y:0},200,140);
  const ctx={save(){},restore(){},drawImage(image){this.images.push(image.pixels[8]);},images:[]};
  const box=flags.bounds(map.flags.get(101),100,70,60,true,null,64);
  flags.draw(ctx,map,projection,101,box);
  assert.deepEqual(ctx.images,[64,12]);
  for (const x of box.poles) {
    assert.equal(projection.at(x,box.top+box.height*.7),101);
    assert.equal(projection.at(x,box.top+box.height*.2),102);
  }
  assert.equal(projection.at(100,box.top+box.height*.7),102);
  const tags=layers.placeLabels([{x:100,width:25,below:box.top+12,above:box.bottom+12}],
    [box],200,140);
  assert.equal(tags[0].y,Math.round(box.bottom+12));
});

test("flags remain in order with castles or troops hidden, including at overview scale",()=>{
  for (const scale of [.05,.24,.55,1,2,4]) {
    const size=layers.fortSize({minDistance:67},scale);
    const army={top:70-size*.42,width:size*1.5};
    for (const fort of [true,false]) for (const troops of [army,null]) {
      const b=flags.bounds([6,88],100,70,size,fort,troops,6);
      assert.ok(b.poles[0]<100 && b.poles[1]>100);
      assert.ok(b.poles[1]-b.poles[0]>=b.height*.6);
      assert.ok(b.height>=4 && b.height<=78);
      if (troops && !fort) assert.ok(b.bottom-b.height*.25<troops.top);
    }
    assert.ok(flags.bounds([6],100,70,size,true,null,6).poles[0]<100);
    assert.ok(flags.bounds([88],100,70,size,true,null,null).poles[0]>100);
  }
});
