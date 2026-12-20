"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const ctx = vm.createContext({window:{}, id:()=>({}), on(){}, Armory:{slots:{}}});
for (const name of ["roster","orders"]) {
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../dom6arena/desktop_web",name+".js"),"utf8"),ctx);
}
const {reconcileOrders, circleCounts} = ctx;
const commander = (id, formed, role) => ({id,uid:100+id,commander:true,formed,roles:{[role]:["script"]}});
const soldier = (id,leader) => ({id,uid:200+id,commander:false,leader,formed:leader!=null});
const before = {province:188,key:"A",order_hash:"old",
  units:[commander(0,true,"commaster"),commander(1,true,"comslave"),soldier(2,0),soldier(3,0),soldier(4,1),soldier(5,null)]};
const pick = {province:188,kind:"own",trn:"foo.trn",selection:{key:"A",ids:[0,2,5]}};
const next = {...before,order_hash:"new",units:[commander(0,true,"comslave"),commander(1,true,"commaster"),
  soldier(2,1),soldier(3,0),soldier(4,0),soldier(5,null)]};

test("keep commander #0, manually excluded soldier, and unchanged unassigned pick, transfer only reassigned soldiers",()=>{
  const update=reconcileOrders(pick,before,next,true);
  assert.equal(update.changes,2);
  assert.deepEqual([...update.selection.ids],[0,4,5]);
  assert.equal(update.selection.commanders,1);
  assert.deepEqual(pick.selection.ids,[0,2,5]);
  assert.deepEqual({...circleCounts(next.units,new Set(update.selection.ids))},{comslave:1});
  assert.deepEqual([...reconcileOrders({...pick,selection:update.selection},next,next,true).selection.ids],[0,4,5]);
});
test("script-only changes keep every manual choice; uncommanded transfers never follow a commander",()=>{
  const unchanged={...next,units:next.units.slice(0,2).concat(before.units.slice(2))};
  assert.deepEqual([...reconcileOrders(pick,before,unchanged,false).selection.ids],[0,2,5]);
  const dropped={...next,units:next.units.map(u=>u.id===2?soldier(2,null):u)};
  assert.deepEqual([...reconcileOrders({...pick,selection:undefined},before,dropped,false).selection.ids],[0,1,3,4,5]);
});
test("keep automatic captain active when he loses his squad, even if an idle captain now leads it",()=>{
  const a={...before,units:[commander(0,true,"comslave"),commander(1,false,"commaster"),soldier(2,0)]};
  const b={...next,units:[commander(0,false,"commaster"),commander(1,true,"comslave"),soldier(2,1)]};
  const unfiltered={...pick,selection:undefined};
  assert.deepEqual([...reconcileOrders(unfiltered,a,b,true).selection.ids],[0]);
  assert.equal(reconcileOrders(unfiltered,a,b,false).selection,undefined);
});
test("report selection is immutable; new turn, missing file or changed commander abort refresh",()=>{
  assert.equal(reconcileOrders({...pick,kind:"battle"},before,next,true).selection,pick.selection);
  assert.throws(()=>reconcileOrders(pick,before,{...next,key:"Z"},true),/重读/);
  assert.throws(()=>reconcileOrders(pick,before,{...next,order_hash:null},true),/缺失/);
  assert.throws(()=>reconcileOrders(pick,before,{...next,units:[soldier(0,null),...next.units.slice(1)]},true),/身份/);
});

test("orders refresh skips archives even when the game, turn and filename match a live save",()=>{
  const live={game:"Example",turn:39,filename:pick.trn};
  const archived={...live,snapshot:"archive-39"};
  const picks=[pick,{...pick,kind:"battle"},{...pick,kind:"scout"}];
  assert.deepEqual([...ctx.refreshableOrders(live,picks)],[pick]);
  assert.equal(ctx.refreshableOrders(archived,picks).length,0);
  assert.equal(ctx.refreshableOrders(null,picks).length,0);
});
