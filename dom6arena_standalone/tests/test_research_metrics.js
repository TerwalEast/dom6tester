"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {compare,queueGroups}=require("../dom6arena/desktop_web/research_metrics.js");
const standard=[50,100,200,400,700,1300,2400,4400,8100];
const subject=(enc,points)=>({levels:{enc},points:{enc:points}});
test("accumulated points include completed levels and elapsed turns",()=>{
  const c=compare(subject(5,888),subject(5,106),["enc"],standard,1);
  assert.equal(c.speed,782);assert.equal(c.details.enc.remaining,412);
  const next=compare(subject(7,0),subject(6,2202),["enc"],standard,2);
  assert.equal(next.gain,198);assert.equal(next.speed,99);
  assert.equal(compare(subject(2,4),subject(0,13),["enc"],standard,3).speed,47);
});
test("zero, missing, regressed and legendary research are distinct",()=>{
  const old=subject(2,5);
  assert.equal(compare(old,old,["enc"],standard,1).speed,0);
  for(const now of [subject(2,4),subject(2,200),subject(9,0),subject(2,null),undefined]){
    assert.equal(compare(now,old,["enc"],standard,1).speed,null);
  }
  assert.equal(compare(old,null,["enc"],standard,0).gain,null);
  assert.equal(compare(old,old,["enc"],null,1).total,null);
  assert.equal(compare(old,old,["enc","alt"],standard,1).speed,null);
});
test("queues split the next level and advance interleaved schools independently",()=>{
  const levels={enc:3,conj:5};
  assert.deepEqual(queueGroups(levels,["enc","enc","enc","conj","conj","enc"],true),[
    {key:"enc",start:4,end:4},{key:"enc",start:5,end:6},
    {key:"conj",start:6,end:7},{key:"enc",start:7,end:7}
  ]);
  assert.deepEqual(queueGroups(levels,["enc","enc"]),[{key:"enc",start:4,end:5}]);
  assert.deepEqual(levels,{enc:3,conj:5});
  assert.deepEqual(queueGroups(levels,[]),[]);
  assert.equal(queueGroups(levels,null),null);
});
