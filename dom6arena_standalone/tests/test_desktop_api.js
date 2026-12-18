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
