"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

const script = fs.readFileSync(path.join(__dirname,"../dom6arena/desktop_web/run-log.js"),"utf8");

function fixture() {
  const link = {click(){this.clicked = true;}};
  const document = {createElement:()=>link, createTextNode:s=>s};
  const output = {textContent:"", append(s){this.textContent += s;}};
  const parts = { "#run-stage":{}, "#run-log":output, time:{},
    "#toggle-run-log":{setAttribute(k,v){this[k]=v;}} };
  const panel = {dataset:{}, querySelector:k=>parts[k], scrollIntoView(){}};
  let blob;
  const RunLog = vm.runInNewContext(script+"\nRunLog",{
    Blob, document, URL:{createObjectURL(b){blob=b;return "blob:test";}},
    setInterval(){},clearInterval(){},setTimeout(){}
  });
  const button = {hidden:true};
  const log = new RunLog(button,panel);
  return {log,button,panel,parts,output,link,download:async()=>{button.onclick();return blob.text();}};
}

test("failure before publishing a result expands a downloadable text log", async () => {
  const {log,button,panel,output,link,download} = fixture();
  log.record({message:"正在固定存档快照",entry:"Arena261223_abcdefgh"});
  log.record({message:"已停止",failed:true,error:"test",log:"试跑 1 · <error> · attempt-001.log"});
  log.record({exit:1,cancelled:false});
  log.stop();
  assert.equal(button.hidden,false);
  assert.equal(output.hidden,false);
  assert.equal(panel.dataset.state,"failed");
  const text = await download();
  assert.match(text,/正在固定存档快照/);
  assert.match(text,/<error> · attempt-001.log/);
  assert.equal(link.download,"Arena261223_abcdefgh-batch.log");
  assert.equal(link.clicked,true);
  assert.equal(text,output.textContent);
});

test("the transcript is exportable in progress, after cancellation and before an archive ID exists", async () => {
  const {log,parts,panel,download} = fixture();
  log.record({message:"正在启动"});
  assert.match(await download(),/正在启动/);
  parts["#toggle-run-log"].onclick();
  assert.equal(parts["#toggle-run-log"]["aria-expanded"],"true");
  log.record({exit:-15,cancelled:true});
  assert.equal(panel.dataset.state,"cancelled");
  assert.match(await download(),/已取消/);
});

test("retries stay visible in a successful run", async () => {
  const {log,panel,download} = fixture();
  log.record({message:"试跑 1 失败，准备补跑",retry:true});
  log.record({message:"已完成 1 场 · 补跑 1 次",done:true});
  log.record({exit:0,cancelled:false});
  assert.equal(panel.dataset.state,"done");
  assert.match(await download(),/准备补跑\n.*已完成 1 场/);
});
