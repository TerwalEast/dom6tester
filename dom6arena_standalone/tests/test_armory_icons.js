"use strict";

const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");

const ctx=vm.createContext({Codex:{elements:{N:"自然",B:"血",F:"火"}}});
for (const file of ["codex-icons.js","codex-help.js","armory.js"]) {
  const src=fs.readFileSync(path.join(__dirname,"../dom6arena/desktop_web",file),"utf8");
  vm.runInContext(src,ctx,{filename:file});
}
const {Armory,CodexIcons}=vm.runInContext("({Armory,CodexIcons})",ctx);
function frames(raw,kind="unit",id=441) {
  const tags=Armory.traits({raw,kind,id});
  return Object.fromEntries(tags.map(t=>[t.key,t.index]));
}

function descriptions(raw,kind="unit") {
  const u={raw,kind,id:2159,name:"Gelatinous Cube"};
  return Object.fromEntries(Armory.traits(u).map(t=>[t.key,Armory.traitHelp(u,t.key,t.name)]));
}

test("the detailed panel pairs each ability with its own game help, independent of frame",()=>{
  const d=descriptions({trampswallow:1,stunimmunity:1,mor:50,magicleader:10,aciddigest:4});
  assert.match(d.trampswallow,/swallowed whole/);
  assert.match(d.stunimmunity,/short time stun effects/);
  assert.match(d.mindless,/Mindless beings/);
  assert.equal(d.magicleader,"Gelatinous Cube can lead up to 10 magic beings");
  assert.equal(d.aciddigest,"");
  assert.match(descriptions({patrolbonus:-1}).patrolbonus,/inefficient at patrolling/);
  assert.match(descriptions({patrolbonus:1}).patrolbonus,/very efficient at patrolling/);
});

test("fill in variable text and keep item-only and unit-only interpretations separate",()=>{
  const d=descriptions({fireres:"15",coldres:-3,corpseeater:10,deadhp:2,immortal:1,reformtime:-2});
  assert.match(d.fireres,/15 points plus a 30% reduction/);
  assert.match(d.coldres,/not exceed 3 points/);
  assert.match(d.corpseeater,/10 corpses.*2 extra hit points.*5000 points/);
  assert.match(d.immortal,/about 1 month\b/);
  assert.match(descriptions({corpseeater:2,deadhp:1,maxdeadhp:6}).corpseeater,/at most 6 points/);
  const gear=descriptions({fireres:5,cursed:1,"ldr-n":30},"relic");
  assert.match(gear.fireres,/5 points plus a 10% reduction/);
  assert.match(gear.cursed,/cannot be removed/);
  assert.equal(gear["ldr-n"],"");
});

test("use the correct source for base stats, unit abilities and item modifiers",()=>{
  assert.deepEqual(frames({holy:1,amphibian:1,darkvision:50,poisonarmor:5,leader:100}),
    {holy:17,amphibian:15,darkvision:96,poisonarmor:116,leader:398});
  assert.deepEqual(frames({pooramphibian:1,spiritform:1,spiritsight:1,awe:1,waterbreathing:120}),
    {pooramphibian:16,spiritform:433,spiritsight:300,awe:40,waterbreathing:156});
  assert.deepEqual(frames({hpbonus:5,att:3,def:-1,mr:2,awe:1,waterbreathing:1},"relic"),
    {hpbonus:381,att:387,def:388,mr:450,awe:24,waterbreathing:171});
  assert.equal(CodexIcons.stats["Magic Resistance"],384);
  assert.equal(CodexIcons.stats["Hit points"],381);
  assert.equal(CodexIcons.wounds.Blind,0);
  assert.equal(CodexIcons.unit.Blind,97);
  assert.equal(CodexIcons.unit["Heroic Ability"],22);
});

test("all magic paths and priest levels share the game's item modifier icons",()=>{
  const keys=[..."FAWESDNGBH"];
  const boosts=frames(Object.fromEntries(keys.map(k=>[k,1])),"relic");
  assert.deepEqual(keys.map(Armory.pathFrame),[401,402,403,404,405,406,407,408,409,410]);
  for (const key of keys) assert.equal(Armory.pathFrame(key),boosts[key]);
  assert.equal(Armory.pathFrame("?"),undefined);
});

test("distinguish penalties and costly sacred troops",()=>{
  assert.equal(frames({holy:1,holycost:2}).holy,360);
  assert.equal(frames({holy:1,holycost:3}).holy,361);
  assert.deepEqual(frames({fireres:5,patrolbonus:1,researchbonus:2,mastersmith:1}),
    {fireres:1,patrolbonus:90,researchbonus:157,mastersmith:151});
  assert.deepEqual(frames({fireres:-5,patrolbonus:-1,researchbonus:-2,mastersmith:-1}),
    {fireres:75,patrolbonus:206,researchbonus:176,mastersmith:364});
});

test("swallow, stun immunity and mindless share the correct detail and hover traits",()=>{
  const raw={trample:1,trampswallow:1,stunimmunity:1,mor:"50",eyes:"0",acidshield:12,aciddigest:4};
  const expected={trample:25,trampswallow:160,stunimmunity:318,mindless:27,eyes:null,acidshield:235,aciddigest:null};
  assert.deepEqual(frames(raw),expected);
  assert.deepEqual(frames({mor:30}),{});
  const short=Armory.traits({raw:{...raw,amphibian:1,magicbeing:1,blind:1},kind:"unit"},true);
  assert.deepEqual(Array.from(short.slice(0,2),t=>t.index),[160,318]);
  const find=Armory.traitSearch(Object.keys(expected)).toLowerCase();
  for (const q of ["践踏吞噬","眩晕免疫","tramp swallow","stun immunity","swallow on trample","mindless"])
    assert.ok(q.split(" ").every(word=>find.includes(word)));
});

test("derived trait values retain their units and signs",()=>{
  const raw={summon:123,n_summon:3,reformtime:-2,moreorder:-1,moreheat:2,gemprod:"1N2F",batstartsum1d6:12};
  const tags=Armory.traits({kind:"unit",raw});
  const labels=Object.fromEntries(tags.map(t=>[t.key,t.label]));
  assert.deepEqual(labels,{summon:"召唤盟友 ×3",reformtime:"重塑需 1 个月",moreorder:"混乱上限 +1",
    moreheat:"炎热上限 +2",gemprod:"每月自然宝石 ×1、火宝石 ×2",batstartsum1d6:"开战召唤 ×1d6"});
});

test("keep unsupported labels as text and preserve separate curse effects",()=>{
  assert.deepEqual(frames({curse:1,cursed:1,heavy:1,strrequired:20,nomount:1},"relic"),
    {curse:42,cursed:379,heavy:null,strrequired:null,nomount:null});
  assert.deepEqual(frames({immobile:1,unique:1,mountmnr:7}),{immobile:null,unique:null,mountmnr:null});
  assert.deepEqual(frames({N:1,B:1,gf:1,tmpfiregems:1},"relic"),{N:407,B:409,gf:210,tmpfiregems:414});
});
