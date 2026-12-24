"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const client = fs.readFileSync(path.join(__dirname, "../dom6arena/desktop_web/api.js"), "utf8");

function transport(responses) {
  const sent = [];
  const context = vm.createContext({
    URL, URLSearchParams, location:{href:"http://127.0.0.1:1245/session/"},
    setTimeout(callback) {callback();},
    async fetch(url, options) {
      sent.push({url:new URL(url), body:options.body && JSON.parse(options.body)});
      const data = responses.shift();
      return {ok:!data.error, json:async()=>data};
    }
  });
  return {...vm.runInContext(client + "\n({api,TestTask,endpoint})",context), sent};
}

test("preserves native paths in URL parameters and JSON requests", async () => {
  const {api,endpoint,sent} = transport([{}, {}, {}]);
  for (const root of ["C:\\游戏 存档\\a #+&b", "\\\\server\\存档\\", "/Users/a/存档 +%?"]) {
    const url = new URL(endpoint("games", {root}));
    assert.equal(url.searchParams.get("root"), root);
    assert.equal(url.pathname, "/session/games");
    await api("paths",null,{root});
    assert.deepEqual(sent.at(-1).body, {root});
  }
});

test("job identity is kept across progress pages, archive entries and cancellation",async()=>{
  const {TestTask,sent} = transport([
    {started:true, task:"key"},
    {done:false, offset:1, events:[{entry:"Arena123456_abcdef12"}]},
    {done:true, offset:2, events:[{exit:0}]},
    {ok:true}
  ]);
  const task=await TestTask.start("series",{count:1});
  const events=[];
  for await (const page of task.updates()) events.push(...page);
  await task.cancel();
  assert.deepEqual(events,[{entry:"Arena123456_abcdef12"},{exit:0}]);
  assert.deepEqual(sent.slice(1,3).map(r=>r.url.searchParams.get("offset")), ["0","1"]);
  assert.ok(sent.slice(1,3).every(r=>r.url.searchParams.get("task")==="key"));
  assert.deepEqual(sent[3].body,{task:"key"});
});

test("an invalid task cannot cancel an unrelated job",async()=>{
  const {TestTask,sent} = transport([{}, {error:"任务已结束或已切换"}]);
  await assert.rejects(TestTask.start("run",{}), /缺少任务编号/);
  await assert.rejects(new TestTask("old").updates().next(), /任务已结束/);
  assert.equal(sent.length,2);
});

// The first checkpoint deliberately bisects the length word, the second
// bisects UTF-8, and a later one ends in the middle of a little-endian ID.
function planeFixture() {
  const header = Buffer.from(JSON.stringify({width:2,height:1,first:101,
    anchors:[[0,0,["sea"]],[1,0,["farm"]]],terrain:{sea:["海洋","#568fb4"]}}));
  const prefix = Buffer.alloc(4);
  prefix.writeUInt32LE(header.length);
  return {all:Buffer.concat([prefix,header,Buffer.from([1,0,2,0])]), headerEnd:4+header.length};
}
function planeClient() {
  return vm.runInNewContext(client + "\nreadPlanePayload",{TextDecoder});
}

test("province centres are available while plane pixels are still arriving",async()=>{
  const {all,headerEnd} = planeFixture();
  const cuts = [2,all.indexOf("海")+1,headerEnd,headerEnd+1,headerEnd+3,all.length];
  const body = new ReadableStream({start(controller) {
    let pos=0;
    for (const end of cuts) {
      controller.enqueue(all.subarray(pos,end));
      pos=end;
    }
    controller.close();
  }});
  const fractions = [];
  const response = new Response(body,{headers:{"Content-Length":String(all.length)}});
  const plane = await planeClient()(response,(meta,progress)=>{
    assert.equal(meta.anchors[0][2][0],"sea");
    assert.equal(meta.terrain.sea[0],"海洋");
    assert.equal(meta.pixels,undefined);
    fractions.push(progress);
  });
  assert.deepEqual(fractions,[0,.25,.75,1]);
  assert.deepEqual([...plane.pixels],[1,2]);
  assert.equal(body.locked,false);
});

test("a plane without a content length uses the buffered path",async()=>{
  const {all} = planeFixture();
  const fractions = [];
  const plane = await planeClient()(new Response(all),(_,f)=>fractions.push(f));
  assert.deepEqual(fractions,[1]);
  assert.equal(plane.first,101);
  assert.deepEqual([...plane.pixels],[1,2]);
});

test("a truncated header, invalid pixel count or broken stream never produces a plane",async()=>{
  const {all,headerEnd} = planeFixture();
  const parse = planeClient();
  for (const n of [2,headerEnd-1,headerEnd,all.length-1]) {
    await assert.rejects(parse(new Response(all.subarray(0,n))),/数据不完整/);
  }
  const advertised = n => ({headers:{"Content-Length":String(n)}});
  await assert.rejects(parse(new Response(all.subarray(0,-1),advertised(all.length)),()=>{}),/数据不完整/);
  await assert.rejects(parse(new Response(all,advertised(all.length-1)),()=>{}),/长度不符/);
});

test("height samples remain signed, aligned and separate from local province IDs",async()=>{
  const header=Buffer.from(JSON.stringify({width:2,height:1,first:271,heights:true,
    anchors:[[0,0,["cave"],"0x800000000001000",0],[1,0,["unknown"],"0x100000000",0]]}));
  const prefix=Buffer.alloc(4),layers=Buffer.alloc(8);
  prefix.writeUInt32LE(header.length);
  layers.writeUInt16LE(1);layers.writeUInt16LE(2,2);
  layers.writeInt16LE(-32000,4);layers.writeInt16LE(6208,6);
  const bytes=Buffer.concat([prefix,header,layers]);
  const parse=planeClient();
  const plane=await parse(new Response(bytes));
  assert.deepEqual([...plane.pixels],[1,2]);
  assert.deepEqual([...plane.heights],[-32000,6208]);
  assert.equal(plane.anchors[0][3],"0x800000000001000");
  await assert.rejects(parse(new Response(bytes.subarray(0,-2))),/像素数据不完整/);
});
