"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const src=name=>fs.readFileSync(path.join(__dirname,"../dom6arena/desktop_web/"+name+".js"),"utf8");
const calls=[];
const {MapArmies:army,ScoutPanel:scout,MapLayers:layers}=vm.runInNewContext(
  src("map-layers")+src("map-armies")+"\n({MapArmies,ScoutPanel,MapLayers})",{
    TextDecoder,ImageData:class { constructor(data){this.data=data;} },
    document:{createElement:()=>({getContext(){return {putImageData:im=>{this.pixels=im.data;}};}})},
    api:async(action,args)=>{calls.push([action,args.id,args.index]);return fixture();}
  });

function fixture() {
  const h=Buffer.from(JSON.stringify([[221,3,2,100],[218,3,2,142]]));
  const prefix=Buffer.alloc(4);
  prefix.writeUInt32LE(h.length);
  const frame=Buffer.from([100,160,220,255, 0,0,0,0, 0,0,0,95,
                           0,0,0,0, 0,0,0,0, 100,160,220,255]);
  return Uint8Array.from(Buffer.concat([prefix,h,frame,frame])).buffer;
}

test("Dom6 uses the reported total, whole rear ranks and the single-model exception",()=>{
  function rows(count,a,b) {
    const types=b ? [[1,a],[2,b]] : [[1,a]];
    return Array.from(army.ranks({count,types}),r=>[r.type,r.count]);
  }
  assert.deepEqual(rows(0,0,0),[]);
  assert.deepEqual(rows(1,1,0),[[1,1]]);
  assert.deepEqual(rows(10,9,1),[[2,1]]);
  assert.deepEqual(rows(15,8,7),[[2,1]]);
  assert.deepEqual(rows(16,8,8),[[1,2]]);
  assert.deepEqual(rows(40,44,34),[[1,5]]);
  assert.deepEqual(rows(55,30,25),[[1,6]]);
  assert.deepEqual(rows(56,49,7),[[1,2],[1,5]]);
  assert.deepEqual(rows(56,48,8),[[2,2],[1,5]]);
  assert.deepEqual(rows(63,55,8),[[1,2],[1,5]]);
  assert.deepEqual(rows(80,18,17),[[2,4],[1,6]]);
  assert.deepEqual(rows(80,44,34),[[2,4],[1,6]]);
  assert.deepEqual(rows(245,129,33),[[2,6],[1,8],[1,8],[1,8]]);
  for (let n=1; n<=1200; n++) {
    const list=rows(n,n-1,1);
    assert.ok(list.length<=12 && list.every(r=>r[1]>=1 && r[1]<=10));
    assert.equal(list.reduce((sum,r)=>sum+r[1],0),Math.min(120,Math.max(1,Math.floor(n/8))));
  }
});

test("plane and fog filtering never use sibling forces or battle picks as an army",async()=>{
  const visible={army:{count:38,kind:"own",types:[[221,20],[218,15]]}};
  const map={first:301,anchors:["cave","wall","unknown","cave","cave","cave"].map(t=>[0,0,[t]])};
  const info={id:"active",provinces:{
    1:visible,301:visible,302:visible,303:visible,304:{...visible,hidden:true},
    305:{forces:[{count:420}]},306:{army:{count:null,kind:"scout",types:[]}}
  },reports:{305:[{counts:[30,20]}]}};
  await army.prepare(map,info,1);
  assert.deepEqual(calls,[["map-units","active",1]]);
  assert.deepEqual([...map.armies.keys()],[301,306]);
  assert.equal(map.armies.get(301).layout.pieces.length,4);
  assert.equal(map.armies.get(306).layout,null);
  assert.equal(map.missingArmies,0);
  await army.prepare(map,{...info,provinces:{301:{army:{count:2,types:[[9999,2]]}}}},1);
  assert.equal(map.missingArmies,1);
  assert.equal(map.armies.get(301).count,2);
  assert.equal(map.armies.get(301).layout,null);
});

test("frame origin, shadows, row brightness, stagger and alpha hits survive zoom",()=>{
  const bytes=fixture(), art=army.decode(bytes);
  assert.throws(()=>army.decode(bytes.slice(0,-1)),/length|bounds|范围/i);
  const frame=art.get(221);
  assert.deepEqual([...frame.shade(1).pixels.slice(0,4)],[90,144,198,255]);
  assert.deepEqual([...frame.shade(11).pixels.slice(0,4)],[55,88,121,255]);
  assert.equal(frame.shade(11),frame.shade(5));
  const one=army.formation({count:1,types:[[221,1]]},art);
  assert.ok(one.contains(.1,.2));
  assert.ok(!one.contains(.5,.5));
  assert.ok(!one.contains(.85,.25)); // shadow
  const group=army.formation({count:80,types:[[221,44],[218,34]]},art);
  const draws=[],ctx={save(){},restore(){},drawImage(...args){draws.push(args);}};
  let hit;
  const box=army.bounds(group,100,100,92,{frame:14});
  army.draw(ctx,{overlay(...args){hit=args;}},167,group,box);
  assert.equal(draws.length,10);
  assert.equal(draws[0][0],art.get(218).shade(1));
  assert.equal(draws[4][0],frame.shade(0));
  assert.ok(Math.abs(draws[0][3]-300/142)<1e-6);
  assert.ok(Math.abs(draws[1][1]-draws[0][1]-12.5)<1e-6);
  assert.ok(Math.abs((draws[4][2]+draws[4][4])-(draws[0][2]+draws[0][4])-10)<1e-6);
  assert.equal(hit[0],167);
  assert.equal(hit[5],group.contains);
  assert.ok(box.bottom>box.top);
  for (const frame of [14,15,16,17]) {
    const large=army.bounds({top:-1,width:2,height:2},100,100,80,{frame});
    assert.ok(large.top>=100 && large.top<128);
    assert.ok(large.height<=82);
  }
});

test("label placement reserves selected provinces and avoids nearby towers",()=>{
  const tags=[{num:2,x:56,below:50,above:22,width:30,priority:1},
    {num:1,x:50,below:50,above:32,width:30,focus:true,priority:6},
    {num:3,x:93,below:60,above:30,width:16,priority:4}];
  const labels=layers.placeLabels(tags,[{left:80,right:95,top:55,bottom:72}],100,100);
  assert.deepEqual(Array.from(labels,t=>[t.num,t.y]),[[1,50],[3,30],[2,22]]);
  assert.ok(labels.every(t=>t.left>=0 && t.left+t.width<=100));
});

test("estimates keep the original headline, gaps and conflicting amounts",()=>{
  const units=[{count:44},{count:34}];
  const extra=scout.breakdown({total:80,units});
  assert.equal(extra.sum,78);
  assert.equal(extra.units[2].count,2);
  assert.ok(extra.units[2].remainder);
  assert.equal(extra.units[0].ratio,.55);
  for (const total of [40,null]) {
    const mixed=scout.breakdown({total,units});
    assert.equal(mixed.units.length,2);
    assert.equal(mixed.units[0].ratio,44/78);
    assert.equal(mixed.units[1].ratio,34/78);
  }
  assert.equal(scout.breakdown({total:40,units:[]}).units.length,0);
  assert.deepEqual(units,[{count:44},{count:34}]);
});
