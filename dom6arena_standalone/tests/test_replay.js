"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "../dom6arena/desktop_web/replay.js"), "utf8");
const scope = {entry:"Arena1",output:"local"};
function row(n, extras={}) {
  return {game:"Arena1_"+n, mode:"auto", battle:n, seed:120+n, province:3, winner:6, ...extras};
}
function element(tag, text) {
  return {
    tag, textContent:text, children:[], dataset:{}, classList:{toggle(){}},
    setAttribute(){}, append(...children){ this.children.push(...children); },
    replaceChildren(...children){ this.children = children; }
  };
}
function setup() {
  const panel=element("div"), ids={}, calls=[];
  const ctx=vm.createContext({
    element, id:name => ids[name] ??= element("div"), on(){}, capabilities:{auto_replay:true},
    document:{querySelectorAll:selector => selector === ".replay-batch" ? [panel] : []},
    activeBattle:null, status(){}, paths:{engine:"test"},
    TestTask:{async start(action,body) {
      calls.push({action,body});
      return {async *updates() {
        for (const [i,game] of body.games.entries()) {
          yield [{game,position:i+1}];
          if (game==="Arena1_2") yield [{game,failed:"损坏"}];
          else yield [{game,combat:{...row(1),count:10}}];
        }
        yield [{exit:0}];
      }};
    }}
  });
  const queue=vm.runInContext(source+"\nReplayQueue",ctx);
  function draw(all, visible=all, group=scope) {
    const rows=visible.map(r=>({cells:[{...element("td",r.battle),parentElement:element("tr")}]}));
    queue.mount(panel,group,all,visible,{rows},0);
    const [label, start, clear, info, stop, errors]=panel.children;
    return {boxes:rows.map(r=>r.cells[0].children[0]?.children[0]), toggle:label?.children[0],
      start, clear, info, stop, errors};
  }
  return {draw,calls,ctx,panel};
}
function check(box) {
  box.checked=true;
  box.onchange();
}

test("filtered picks survive sorting and submit the right game IDs, without replaying existing journals",async()=>{
  const {draw,calls}=setup();
  const rows=[row(1),row(2),row(3,{combat:{count:15}}),row(4,{save:false}),row(5,{log:false}),row(6,{detail:false})];
  check(draw(rows,[rows[1]]).toggle);
  const sorted=draw(rows,[rows[1],rows[0]]);
  assert.ok(sorted.boxes[0].checked);
  assert.equal(sorted.boxes[1].checked,false);
  assert.ok(sorted.toggle.indeterminate);
  check(sorted.boxes[1]);
  const ui=draw(rows);
  assert.ok(ui.boxes.slice(2).every(box=>box.disabled));
  await ui.start.onclick();
  assert.equal(calls[0].action,"recapture");
  assert.deepEqual([...calls[0].body.games],["Arena1_1","Arena1_2"]);
  assert.equal(rows[0].combat.count,10);
  assert.equal(ui.boxes[0].hidden,true);
  assert.ok(ui.boxes[1].checked);
  assert.equal(ui.errors.hidden,false);
  assert.match(ui.info.textContent,/已保存 1 场.*失败 1 场/);
  const reopened=draw([row(1),row(2)]);
  assert.equal(reopened.boxes[0].hidden,true);
  assert.equal(reopened.boxes[1].checked,true);
  reopened.clear.onclick();
  assert.ok(reopened.start.disabled);
});

test("selection belongs to one archive and unsupported viewers have no automatic controls",()=>{
  const {draw,panel,ctx}=setup();
  const rows=[row(1),row(2)];
  check(draw(rows).toggle);
  assert.ok(draw(rows,rows,{...scope,output:"other"}).start.disabled);
  draw([row(1,{mode:"prebattle"})]);
  assert.equal(panel.hidden,true);
  ctx.capabilities.auto_replay=false;
  draw(rows);
  assert.equal(panel.hidden,true);
});

test("a mismatched seed keeps the row selectable and never enables analysis",async()=>{
  const {draw}=setup();
  const rows=[row(3)];
  const ui=draw(rows);
  check(ui.boxes[0]);
  await ui.start.onclick();
  assert.ok(ui.boxes[0].checked);
  assert.equal(rows[0].combat,undefined);
  assert.equal(ui.errors.hidden,false);
});
