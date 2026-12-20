"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const ctx = vm.createContext({id:()=>({}), Armory:{slots:{}}});
const src = fs.readFileSync(path.join(__dirname,"../dom6arena/desktop_web/roster.js"),"utf8");
vm.runInContext(src,ctx,{filename:"roster.js"});
const {rosterSelection,circleCounts,reinforcementCounts,roleDetails} = ctx;
ctx.on = () => {};
ctx.ResizeObserver = class { observe() {} };
vm.runInContext(fs.readFileSync(path.join(__dirname,"../dom6arena/desktop_web/views.js"),"utf8"),ctx,{filename:"views.js"});
const {formationSource,formationRows,formationSelection} = ctx;
const units = [
  {id:0,formed:true,roles:{comslave:["trait","item","script"]}},
  {id:1,formed:true,roles:{chorusslave:["trait"]}},
  {id:2,formed:true,roles:{chorusslave:["trait"]}},
  {id:3,formed:false,roles:{sabbathmaster:["script"]}},
  {id:4,formed:false,pretender:true,roles:{commaster:["item"]}},
  {id:5,formed:false}
];

test("count selected individuals once per role across sources and troop quantities",()=>{
  const draft = rosterSelection(units,false,null);
  assert.deepEqual({...circleCounts(units,draft)}, {comslave:1,chorusslave:2,sabbathmaster:1,commaster:1});
  draft.delete(1);
  draft.delete(3);
  assert.deepEqual({...circleCounts(units,draft)}, {comslave:1,chorusslave:1,commaster:1});
  assert.equal(roleDetails(units[0])[0].origin, "天生、装备、脚本");
  assert.equal(roleDetails(units[3])[0].en, "Sabbath Master");
  assert.equal(roleDetails(units[3])[0].label, "巫宴主人");
});

test("manual choices override automatic attack defaults, without mutating the saved draft",()=>{
  assert.deepEqual([...rosterSelection(units,true,null)],[0,1,2,4]);
  const selection = {ids:[3]};
  const next = rosterSelection(units,true,selection);
  assert.deepEqual({...circleCounts(units,next)}, {sabbathmaster:1});
  next.clear();
  assert.deepEqual(selection.ids,[3]);
});

function deployment(pick = {}, auto = true) {
  return formationSource({units:units.map(u=>({...u,commander:[0,3,4].includes(u.id)})),
    key:"identity",marks:[
      {kind:"commander",leader:0,ids:[0]}, {kind:"squad",leader:0,ids:[1,2]},
      {kind:"commander",leader:3,ids:[3],held:!pick.selection}, {kind:"commander",leader:4,ids:[4]}
    ]},pick,"player","Atlantis",false,auto);
}

test("editing a formation does not enlist reserves or affect a second source",()=>{
  const src = deployment(), other = deployment();
  assert.equal(formationRows(src,true).marks.length,3);
  assert.equal(formationRows(src,false).marks.length,4);
  src.active.delete(1);
  assert.deepEqual([...formationRows(src,false).marks[1].ids],[2]);
  const draft = formationSelection(src);
  assert.deepEqual([...draft.ids],[0,2,4]);
  assert.equal(draft.commanders,2);
  assert.equal(draft.total,6);
  assert.equal(draft.key,"identity");
  assert.equal(formationSelection(other),undefined);
  src.active.add(1);
  assert.equal(formationSelection(src),undefined);
});

test("removing a leader leaves soldiers unplaced and preserves existing manual choices",()=>{
  const pick = {selection:{key:"identity",ids:[0,2,3]}};
  const src = deployment(pick);
  src.active.delete(0);
  const {marks, loose} = formationRows(src,true);
  assert.equal(marks.length,1);
  assert.equal(marks[0].leader,3);
  assert.equal(loose[0].id,2);
  assert.deepEqual([...formationSelection(src).ids],[2,3]);
  assert.deepEqual(pick.selection.ids,[0,2,3]);
  src.active.clear();
  assert.equal(formationSelection(src),null);
});

test("prebattle editing keeps unformed units and unplaced troops",()=>{
  const src = deployment({},false);
  src.active.delete(2);
  assert.deepEqual([...formationSelection(src).ids],[0,1,3,4,5]);
  assert.equal(formationRows(src,false).loose[0].id,5);
});

test("changing squads keeps explicit leaders, even after the final soldier is removed",()=>{
  const src = deployment();
  src.active.delete(1);
  src.active.delete(2);
  const {marks,loose} = formationRows(src,true);
  assert.deepEqual([...marks].map(m=>m.leader),[0,4]);
  assert.ok(marks.every(m=>!m.held && m.kind==="commander"));
  assert.equal(loose.length,0);
  assert.deepEqual([...formationSelection(src).ids],[0,4]);
});

test("reinforcements use province-local ids and reject stale or missing sources",()=>{
  const picks = [{province:188}, {province:189,selection:{ids:[0,3],key:"b"}}];
  const sources = [{province:188,units,key:"a"}, {province:189,units,key:"b"}];
  assert.deepEqual({...reinforcementCounts(picks,sources,true)},
    {comslave:2,chorusslave:2,commaster:1,sabbathmaster:1});
  assert.equal(reinforcementCounts(picks,sources.slice(0,1),false),null);
  sources[1].key = "stale";
  assert.equal(reinforcementCounts(picks,sources,false),null);
});

test("turn order filters retain all squads, unformed commanders and distinct destinations",()=>{
  const leader = (id,code,destination) => ({id,commander:true,turn_order:{code,destination}});
  const rows = [leader(0,1,203),{id:1,leader:0},{id:2,leader:4},leader(3,1,189),leader(4,46,203),
    leader(5,1,203),{id:6,leader:null},leader(7,32),leader(8,3),{id:9,leader:7},{id:10,leader:0},
    {id:11,commander:true}];
  const {groups,byLeader} = ctx.turnOrderGroups(rows,{203:{name:"Andoria"}});
  const ids = (key,match=()=>true) => [...ctx.turnOrderMatches(rows,groups.get(key),match)].map(u=>u.id);
  assert.equal(byLeader.get(0).title,"移动 → 203 Andoria");
  assert.equal(byLeader.get(7).alias,"Break Siege");
  assert.deepEqual(ids("1/203"),[0,1,5,10]);
  assert.deepEqual(ids("46/203"),[2,4]);
  assert.deepEqual(ids("to/203"),[0,1,2,4,5,10]);
  assert.deepEqual(ids("to/203", u=>u.id===0),[0,1,10]);
  assert.deepEqual(ids("1/189"),[3]);
  assert.deepEqual(ids("32/"),[7,9]);
  assert.deepEqual(ids("3/"),[8]);
  assert.deepEqual(ids("unknown/"),[11]);
});

test("no guessed orders for reports, inactive commanders or absent orders files",()=>{
  assert.equal(ctx.turnOrderGroups([{commander:true,orders:[1,2,3,4,5]}]).groups.size,0);
  const rows = [0,2,2,255].map((code,id)=>({commander:true,id,turn_order:{code,destination:id===2?189:null}}));
  const {byLeader,groups}=ctx.turnOrderGroups(rows);
  assert.ok(groups.has("0/"));
  assert.equal(byLeader.get(1).short,"隐匿");
  assert.equal(byLeader.get(2).short,"潜行 → 189");
  assert.equal(byLeader.get(3).short,"指令 #255");
});
