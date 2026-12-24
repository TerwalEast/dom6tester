"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function element(tag, text = "") {
  return {
    tag, textContent:text, children:[],
    addEventListener() {},
    append(...children) { this.children.push(...children); },
    prepend(...children) { this.children.unshift(...children); },
    child(kind) { const item = element(kind); this.append(item); return item; },
    createTHead() { return this.child("thead"); }, createTBody() { return this.child("tbody"); },
    insertRow() { return this.child("tr"); }, insertCell() { return this.child("td"); }
  };
}
const source = fs.readFileSync(path.join(__dirname, "../dom6arena/desktop_web/battle_costs.js"), "utf8");
const costs = vm.runInNewContext(source + "\nBattleCosts", {
  id:element, element, on() {}, flagNations:new Set(), number:new Intl.NumberFormat("en"),
  Codex:{miniature:element,unit:element,elements:{F:"火"}},
  cells:(tr,items)=>tr.append(...items)
});
function visible(el) {
  return typeof el === "object" ? [el.textContent,...el.children.map(visible)].join(" ") : String(el);
}
const roster = ["resolving","left","died","retreat_loss","standing","dead"].map((state,i)=>
  ({state,uid:i+1,nation:6,name:"Mage",commander:true}));
const trace = {roster:[...roster,{state:"standing",uid:10,nation:88}],
  events:[{nation:6,uid:4,status:"retreat_loss",amount:1,path:"F",temporary:false,name:"Mage",round:3,left:2},
          {nation:6,uid:5,status:"standing",amount:2,path:"F",temporary:false,name:"Mage",round:3,left:0}],
  totals:{6:{carried:{F:3},temporary:{}}}};
const row = {before:6, reported_after:5, lost:3, unit_gold:50, gold_loss:150, type:12,name:"Mage",
  verified:true,additional:2,retreat_ids:[4],lost_ids:[3,4,6],escaped_ids:[1],present_ids:[5],commander:true};
const ledger = {nation:6,commanders:[{name:"Mage",type:"Mage",uid:4,state:"retreat_loss",before:{F:3},after:null,loss:{F:3}}],
  items:[], spent:{F:2},fallen:{F:3},gems:{F:5},incomplete:[],gold:150,additional:2,retreat_ids:[4]};

test("a single departure is never counted again as an enemy death", () => {
  for (const own of [true,false]) {
    const people = costs.outcomes([row],trace,6,own);
    assert.deepEqual(Array.from(people.values()).sort((a,b)=>a.uid-b.uid).map(u=>u.label),
      ["逃跑","逃跑",own?"逃跑后阵亡":"逃跑",own?"逃跑后阵亡":"逃跑","存活","阵亡"]);
  }
});

test("a strategic destination alone is insufficient and missing data stays unresolved", () => {
  const people = costs.outcomes([row],null,6,false);
  assert.equal(people.has(1),false);
  assert.equal(people.has(3),false);
  assert.equal(people.get(4).label,"逃跑");
  assert.equal(people.get(5).label,"存活");
  assert.equal(costs.outcomes([],null,6,false).size,0);
});

test("confirmed own losses can be joined to a replay even with no explicit death cause", () => {
  const t = {roster:[{state:"left",uid:3,nation:6}]};
  assert.equal(costs.outcomes([row], t,6,true).get(3).label, "逃跑后阵亡");
  assert.equal(costs.outcomes([{...row,verified:false}], t,6,true).get(3).label, "逃跑");
  assert.equal(costs.outcomes([row], t,6,false).get(3).label, "逃跑");
});

test("enemy panel and foreign attacker panel suppress retreat fate, including caster rows", () => {
  for (const side of ["player","enemy"]) {
    const text = visible(costs.panel(ledger,[row],"进攻","Example",side,3,trace,false));
    assert.match(text,/逃跑 4 \/ 阵亡 1 \/ 存活 1/);
    assert.doesNotMatch(text,/全损|逃跑后阵亡|撤退死亡|离场后死亡/);
    assert.match(text,/其中战末在场存活\s+火 ×2/);
    assert.match(text,/逐次扣除 · 2 条/);
  }
  const text = visible(costs.panel(ledger,[row],"防守","Example","player",3,trace));
  assert.match(text,/逃跑 2 \/ 逃跑后阵亡 2 \/ 阵亡 1 \/ 存活 1/);
  assert.match(text,/全损/);
});

function windowMock(onRequest) {
  const fields = new Map();
  function id(key) {
    if (!fields.has(key)) fields.set(key,{...element(key),
      value:"",showModal(){}, replaceChildren(){this.children=[];},
      addEventListener(name,fn){this[name]=fn;},
      get selectedIndex(){return Number(this.value);}
    });
    return fields.get(key);
  }
  const ledgerView = {...ledger,rows:[row]};
  const battles = [6,6,88,6].map((n,i)=>({
    province:3,attacker:6,defender:88,seed:i+1,sides:{6:ledgerView},
    view_hash:"view"+n,view_nation:n
  }));
  const info={id:99,turn:4,nation:6,provinces:{},nations:{6:"A",88:"B"},battle_costs:battles};
  const calls=[];
  vm.runInNewContext(source, {
    id,element,info,province:3,number:new Intl.NumberFormat("en"),flagNations:new Set(),
    capabilities:{auto_replay:true,replay_capture:true},
    options:(sel,values)=>{sel.options=values.map(v=>({textContent:v[1]}));},
    on:(el,event,fn)=>el[event]=fn,
    Codex:{miniature:element,unit:element,elements:{F:"火"}},cells:(tr,data)=>tr.append(...data),
    api:async (url,_,body)=>{
      assert.equal(url,"turn-trace");
      calls.push(body);
      if (onRequest) onRequest(id,body);
      return {events:[],unassigned:[],unmatched:[],roster:[]};
    }
  });
  id("open-costs").click();
  return {calls,id};
}

test("batch starts from selected battle, skips completed entries and other perspectives", async () => {
  const {calls,id} = windowMock();
  const select = id("cost-report");
  select.value="1";
  select.change();
  id("trace-password").value="abc";
  await id("trace-batch").click();
  assert.deepEqual(calls.map(c=>c.index),[1,0,3]);
  assert.ok(calls.every(c=>c.auto && c.password==="abc" && c.view==="view6"));
  assert.match(select.options[3].textContent,/^✓/);
  assert.equal(id("trace-batch").disabled,true);
  await id("trace-manual").click();
  assert.equal(calls.at(-1).password,undefined);
  select.value="2";
  select.change();
  assert.equal(id("trace-password").value,"");
  await id("trace-turn").click();
  assert.equal(calls.at(-1).password,undefined);
  id("trace-password").value="test";
  id("cost-dialog").close();
  assert.equal(id("trace-password").value,"");
});

test("stop after current, or stop on error without a second password attempt", async () => {
  for (const error of [true,false]) {
    const {calls,id} = windowMock(nodes=>{
      if (error) throw new Error("回放未完成");
      nodes("trace-stop").click();
    });
    id("trace-password").value="one";
    await id("trace-batch").click();
    assert.equal(calls.length,1);
    if (error) {
      assert.equal(id("trace-password").value,"");
      assert.match(id("trace-status").textContent,/回放未完成/);
    }
  }
});
