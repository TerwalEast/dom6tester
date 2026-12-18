"use strict";

const {test}=require("node:test");
const assert=require("node:assert/strict");
const {observe,stats,test:matches}=require("../dom6arena/desktop_web/tracking_metrics.js");

function sample(units, group={}, metadata={}) {
  const entries=units.map((u,i)=>["player:188:"+i,{uid:42+i,name:"Shan",...u}]);
  const tracking={units:Object.fromEntries(entries),log:true,spells:{1264:"Communion Slave",661:"Rain"},...metadata};
  const row={tracking,player:88,enemy:6,winner:88,sides:{88:{gold_loss:200},6:{gold_loss:300}}};
  return observe(row,{side:"player",role:"all",sources:[{province:188,ids:[0,1,2]}],...group});
}

test("deaths and survivors use appearances, wipes and gold use battles",()=>{
  const a=sample([{state:"dead",death:{round:0,cause:"fatigue"},gold:90},{state:"retreated"}]);
  const b=sample([{state:"dead",death:{round:5},gold:50},{state:"dead",death:{round:15,after:true},gold:null}]);
  const c=sample([]);
  const s=stats([a,b,c]);
  assert.deepEqual(s.rounds,[0,5]);
  assert.equal(s.median,2.5);
  assert.equal(s.saved,1);
  assert.equal(s.known,4);
  assert.equal(s.wiped.length,1);
  assert.equal(s.complete.length,2);
  assert.equal(s.meanLoss,1.5);
  assert.equal(s.priceMissing,1);
  assert.equal(s.gold,70);
  assert.equal(matches(c,"loss"),null);
  assert.equal(matches(b,"early",3),false);
  assert.equal(matches(a,"early",0),true);
  assert.equal(matches(a,"fraction",50),true);
  assert.equal(matches(b,"wipe"),true);
});

test("absence of a usable log is not evidence of no casting or a cause",()=>{
  const d=sample([{state:"lost",orders:[661]}],{},{log:false});
  for (const op of ["script","cast","slave","early","fatigue"]) assert.equal(matches(d,op,"Rain"),null);
  assert.equal(matches(d,"loss"),true);
  assert.equal(matches(d,"won"),true);
  assert.equal(matches(d,"net"),true);
  assert.equal(matches(sample([{state:"unknown"}]),"alive"),null);
  assert.equal(matches(sample([{state:"unmatched"}]),"present"),null);
  assert.equal(matches(sample([{state:"alive"}],{},{unlinked:1}),"cast","Rain"),null);
});

test("separate designated slaves from actual casters, including unscripted casts",()=>{
  const units=[{state:"alive",orders:[1264],casts:[[661,0]]},
    {state:"alive",orders:[1264,1264,1264],casts:[[1264,1]]},
    {state:"dead",orders:[],casts:[[1264,2]],death:{round:4,cause:"fatigue"}}];
  const d=sample(units,{role:"slave"});
  assert.equal(d.units.length,3);
  assert.equal(d.members.length,2);
  assert.equal(d.members[0].execution,"已施放共鸣");
  assert.equal(stats([d]).scripts.length,0);
  assert.equal(matches(d,"fatigue"),true);
  const named=sample(units,{role:"cast",spell:"rAiN"});
  assert.equal(named.members.length,1);
  assert.equal(named.members[0].execution,"偏离");
  assert.equal(matches(named,"cast","#661"),true);
  assert.equal(matches(named,"cast","Acid Rain"),false);
  const noCast=sample([{state:"alive",orders:[661]}],{role:"cast",spell:"Rain"});
  assert.equal(matches(noCast,"cast","Rain"),false);
  assert.equal(matches(noCast,"wipe"),null);
});

test("exact script prefix, interruption and conditional victory splits",()=>{
  const units=[{state:"alive",orders:[661],casts:[[661,1],[661,2]]},
    {state:"dead",orders:[661,661],casts:[[661,3]],death:{round:4,cause:"unknown"}}];
  const d=sample(units);
  assert.deepEqual(d.members.map(u=>u.execution),["吻合","阵亡前未完成"]);
  assert.equal(matches(d,"fatigue"),null);
  assert.equal(matches(d,"script"),true);
  const rows=[d,sample([{state:"alive"}]),sample([])];
  const subset=rows.filter(d=>matches(d,"cast","Rain")===true && matches(d,"early",10)===true);
  assert.deepEqual(subset,[d]);
  assert.equal(rows.filter(d=>matches(d,"cast","Rain")===false).length,1);
});

