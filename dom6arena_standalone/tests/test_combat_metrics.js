"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const metrics = require("../dom6arena/desktop_web/combat_metrics.js");

function battle() {
  const shares = [{uid:0,gain:3,after:50}, {uid:2,gain:9,after:106,method:"order"},
                  {uid:3,gain:0,after:17}, {uid:null,gain:12,after:11}];
  const units = new Map([0,1,2,3,4].map(uid=>[uid,{label:"#"+uid,nation:uid===4?6:88,type:"Guard"}]));
  const events = ["Sabbath Master","Communion Master","Communion Slave","Chorus Slave"].map((name,i)=>
    ({i,a:i,name,side:88,cast:true,kind:"spell"}));
  events.push({i:7,a:0,name:"Fire",side:88,cast:true,kind:"spell"},
              {i:8,a:0,name:"Fire",side:88,kind:"spell",hp:16,enemy:16,mr:"fail"},
              {i:9,a:1,name:"Ice",side:88,kind:"spell",cast:true},
              {i:10,a:4,name:"Fire",side:6,cast:true,kind:"spell"});
  const magic = {
    backlash:[{uid:2,i:13}],
    attempts:[{a:0,name:"Ice",result:"changed"},{a:1,name:"Ice",result:"completed"},
              {a:1,name:"Cold",result:"interrupted"},{a:4,name:"Fire",result:"pending"}],
    drains:[{master:0,i:7,name:"Fire",shares},
            {master:1,i:9,name:"Ice",shares:[{uid:1,gain:1,after:101},{uid:2,gain:3,after:97}]}]
  };
  return {units,data:{magic,events}};
}

test("network counts transfers once and keeps self, passive, and unidentified fatigue separate",()=>{
  const s=battle(), net=metrics.network(s);
  assert.deepEqual(metrics.networkTotals(net.edges,"matrix"),[2,2,2,12]);
  assert.deepEqual(metrics.networkTotals(net.nodes,"members"),[2,2,2,12]);
  const [m,,slave,chorus]=net.nodes;
  assert.equal(m.system,"巫宴");
  assert.equal(chorus.system,"合唱");
  assert.equal(chorus.times,1);
  assert.equal(m.given,9); assert.equal(m.own,3);
  assert.equal(slave.received,12);assert.equal(slave.peak,106);assert.equal(slave.hot,1);
  assert.equal(slave.estimated,1); assert.equal(slave.partners,2); assert.equal(slave.backlash,1);
  assert.equal(net.byPair.get("0/2").average,9);
  assert.deepEqual(metrics.networkTotals([m,slave],"members"),[1,1,2,12]);
  s.data.events=s.data.events.filter(e=>e.a!==3);
  const passive=metrics.network(s).nodes.find(n=>n.member===3);
  assert.ok(passive.slaveRole);assert.equal(passive.joins.length,0);
});

test("plan outcome, actual spell counts, checks, and cost have distinct denominators",()=>{
  const s=battle();
  const rows=metrics.efficiency(s,"spell","88"), ice=rows.find(x=>x.label==="Ice");
  assert.equal(ice.prepared,2); assert.equal(ice.casts,1); assert.equal(ice.changed,1);
  assert.equal(ice.rate,50); assert.equal(ice.drains,1); assert.equal(ice.given,3);
  const fire=rows.find(x=>x.label==="Fire");
  assert.equal(fire.rate,null); assert.equal(fire.casts,1); assert.equal(fire.passed,1);
  assert.equal(fire.average,16); assert.equal(fire.own,3);assert.equal(fire.given,9);
  const mage=metrics.efficiency(s,"caster","").find(x=>x.caster===0);
  assert.equal(mage.casts,2);assert.equal(mage.average,8);
  assert.equal(metrics.efficiency(s,"spell","").find(x=>x.label==="Fire").average,8);
  const unknown=metrics.castStats([{result:"unmatched"},{result:"replaced"},{result:"pending"}],[],false);
  assert.equal(unknown.prepared,2);assert.equal(unknown.uncertain,2);assert.equal(unknown.interrupted,1);
  s.data.truncated=true;
  assert.ok(metrics.efficiency(s,"caster","").every(x=>x.rate==null && x.average==null));
});

test("summon output never inflates direct spell damage, even with attribution enabled",()=>{
  const s=battle();
  Object.assign(s.units.get(3),{hp:17,taken:4,kills:1,enemy:14,friendly:3});
  s.data.magic.summons=[{spell:"Ice",kind:"Guard",ids:[3],nation:88,first:9}];
  const ice=()=>metrics.efficiency(s,"spell","").find(x=>x.label==="Ice");
  assert.equal(ice().summonHp,undefined);
  s.estimate=true;
  assert.equal(ice().summonHp,17);assert.equal(ice().hp,0);assert.equal(ice().average,0);
  assert.equal(ice().indirect[0].friendly,3);
  assert.ok(!metrics.efficiency(s,"spell","6").some(x=>x.summonHp));
});

test("direction and grouping handle zero, unknown units and shared weapon/spell names",()=>{
  const s=battle(),a=s.units.get(0),b=s.units.get(4),e={a:0,b:4,name:"Fire",kind:"spell"};
  assert.equal(metrics.direction(e,a,b),"enemy");
  assert.equal(metrics.direction(e,a,{nation:"?"}),"unknown");
  assert.equal(metrics.direction(e,a,s.units.get(3)),"ally");
  assert.equal(metrics.direction({a:0,b:0},a,a),"self");
  assert.equal(metrics.direction({a:-1,b:-1},null,null),"unknown");
  assert.equal(metrics.damageGroup(s,e,"actor")[0],"0");
  assert.equal(metrics.damageGroup(s,e,"victimType")[0],"Guard");
  assert.notEqual(metrics.damageGroup(s,e,"source")[0],metrics.damageGroup(s,{...e,kind:"weapon"},"source")[0]);
});

test("the same area cast may have several saves and multiple independent impact coordinates",()=>{
  const s=battle();
  s.data.magic.scripts=[{uid:0,orders:[{spell:2,name:"Fire",slot:1,hit:0},{spell:3,name:"Ice",slot:2}]}];
  Object.assign(s.data.events[4],{aim:[10,4],impacts:[[11,4,90],[10,4,91]],mr:"fail",
    resists:[{result:"fail"},{result:"resist"},{result:"reduce"}]});
  const g=metrics.efficiency(s,"caster","88").find(g=>g.caster===0);
  assert.equal(g.scriptRate,50);assert.equal(g.done,1);assert.equal(g.planned,2);
  assert.equal(g.checks,4);assert.equal(g.reduced,1);assert.equal(g.penetration,50);
  assert.equal(g.off,1);assert.equal(g.scatter,50);assert.equal(g.checkedCasts,1);
  const ice=metrics.efficiency(s,"spell","88").find(g=>g.label==="Ice");
  assert.equal(ice.scriptRate,0);assert.equal(ice.penetration,null);assert.equal(ice.scatter,null);
});
