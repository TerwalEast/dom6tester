"use strict";

// Both plots keep their numerical data in ordinary keyboard-accessible controls.
function drawing(canvas) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  return {ctx, width, height};
}

const chart = { rows: [], names: [] };
function showChart(rows, nations) {
  chart.rows = rows.filter(row => row.sides).slice().sort((a,b) => a.attempt - b.attempt);
  if (!chart.rows.length) return;
  chart.names = ["player","enemy"].map(side => nations[chart.rows[0][side]] ?? side);
  id("chart-legend").replaceChildren(...chart.names.map(name => element("span",name)));
  id("chart-trial").max = chart.rows.length;
  id("loss-chart").hidden = false;
  paintChart();
}

function chartGeometry(width, height) {
  return {left: 56, right: width - 28, top: 16, bottom: height - 30};
}
function paintChart() {
  if (!chart.rows.length || id("loss-chart").hidden) return;
  const metric = id("chart-metric").value;
  const values = ["player","enemy"].map(side => chart.rows.map(row => row.sides[row[side]][metric]));
  const index = Math.min(chart.rows.length-1,Number(id("chart-trial").value)-1);
  drawLossLines(id("chart-plot"),values,index);
  id("chart-values").textContent = '第 '+(index+1)+' 场　'+chart.names.map((name,s)=>name+' '+number.format(values[s][index])).join('　/　');
}

function drawLossLines(canvas, values, index, suffix="场") {
  const {ctx, width, height} = drawing(canvas);
  const {left, right, top, bottom} = chartGeometry(width, height);
  if (right<=left || bottom<=top) return;
  const all = values.flat(), min = Math.min(0, ...all), max = Math.max(0, ...all);
  const interval = Math.max(1,(max-min)/4);
  const magnitude = 10 ** Math.floor(Math.log10(interval));
  const step = [1,2,5,10].find(x => x*magnitude >= interval) * magnitude;
  const lo = Math.floor(min/step)*step, hi = Math.max(lo+step,Math.ceil(max/step)*step);
  const x = i => values[0].length === 1 ? (left+right)/2 : left + i*(right-left)/(values[0].length-1);
  const y = v => bottom - (bottom-top)*(v-lo)/(hi-lo);
  ctx.font = "12px system-ui"; ctx.textBaseline = "middle";
  for (let tick=lo; tick<=hi; tick+=step) {
    ctx.strokeStyle="#3e3930"; ctx.beginPath(); ctx.moveTo(left,y(tick)); ctx.lineTo(right,y(tick)); ctx.stroke();
    ctx.fillStyle="#cbbea6"; ctx.textAlign="right"; ctx.fillText(number.format(tick),left-7,y(tick));
  }
  const n = values[0].length;
  const ticks = Math.max(2, Math.min(n,10,Math.floor((right-left)/90)));
  ctx.textAlign="center";
  for (const i of new Set(Array.from({length:ticks},(_,k)=>Math.round((n-1)*k/(ticks-1))))) {
    ctx.fillText('第 '+(i+1)+' '+suffix,x(i),bottom+16);
  }
  ctx.strokeStyle="#967745"; ctx.beginPath(); ctx.moveTo(x(index),top); ctx.lineTo(x(index),bottom); ctx.stroke();
  values.forEach((series,side) => {
    const color = side ? "#ff947f" : "#76d8c4";
    const wash = ctx.createLinearGradient(0,top,0,bottom);
    wash.addColorStop(0,color+"31");
    wash.addColorStop(1,color+"00");
    ctx.fillStyle = wash;
    ctx.beginPath();
    ctx.moveTo(x(0),bottom);
    series.forEach((value,i)=>ctx.lineTo(x(i),y(value)));
    ctx.lineTo(x(series.length-1),bottom);
    ctx.closePath();
    ctx.fill();
    ctx.strokeStyle = ctx.fillStyle = color;
    ctx.lineJoin = "round";
    ctx.lineWidth=2.4; ctx.setLineDash(side ? [6,4] : []);
    ctx.beginPath(); series.forEach((v,i)=>i ? ctx.lineTo(x(i),y(v)) : ctx.moveTo(x(i),y(v))); ctx.stroke();
    ctx.setLineDash([]);
    if (series.length <= 55) series.forEach((v,i)=>{
      ctx.beginPath();
      ctx.arc(x(i),y(v),2.45,0,Math.PI*2);
      ctx.fill();
    });
    ctx.beginPath(); ctx.arc(x(index),y(series[index]),side?3:5,0,2*Math.PI); ctx.fill();
  });
}
on(id("chart-metric"),"change",paintChart);
on(id("chart-trial"),"input",paintChart);
function probeChart(event) {
  const rect = id("chart-plot").getBoundingClientRect();
  const {left,right} = chartGeometry(rect.width,rect.height);
  const fraction = Math.min(1,Math.max(0,(event.clientX-rect.left-left)/(right-left)));
  id("chart-trial").value = 1 + Math.round(fraction*(chart.rows.length-1)); paintChart();
}
on(id("chart-plot"),"pointerdown",probeChart);
on(id("chart-plot"),"pointermove",event => {
  if (event.buttons === 1) probeChart(event);
});
new ResizeObserver(paintChart).observe(id("chart-plot"));

let formationVersion = 0, locations = [], formation = null;
const armyColor = { player: "#80dbcd", enemy: "#efa78e" };

// Draft ids are local to a single source, even when two provinces have the
// same commander name, slot numbers or coordinates. Don't enlist reserves
// when a previously automatic source becomes a manual selection.
function formationSource(source, pick, side, label, right, auto) {
  const active = rosterSelection(source.units, auto && !right && !pick.formation, pick.selection);
  return {...source, pick, side, label, right, active, initial:active.size};
}

function formationRows(src, fieldOnly) {
  const changed = src.active.size !== src.initial;
  const placed = new Set(), marks = [];
  for (const mark of src.marks) {
    // Held leaders can be inspected in the unfiltered view, but are not
    // candidates for removal from an automatic attack.
    const held = mark.held && !changed;
    if (!held && !src.active.has(mark.leader)) continue;
    const ids = held ? mark.ids : mark.ids.filter(id => src.active.has(id));
    if (!ids.length) continue;
    for (const i of ids) placed.add(i);
    if (!held || !fieldOnly) marks.push({...mark, src, ids, count:ids.length, held});
  }
  // A commander can be removed independently of their squads. Those soldiers
  // are still selected, but no longer have a source formation to draw.
  const loose = src.units.filter(u => src.active.has(u.id) && !placed.has(u.id));
  return {marks, loose};
}

function formationSelection(src) {
  if (src.initial === src.active.size) return src.pick.selection;
  return src.active.size ? rosterSnapshot(src.key, src.units, src.active) : null;
}

function positionName(g) {
  if (g.loose) return g.label+" · 省 "+g.src.province+" · 未定位 "+g.loose.length+" 人";
  const first = g.marks[0];
  return g.label+" · ("+g.x+", "+g.y+") · "+(first.name || first.src.units[first.leader].unit)+
    (g.marks.length > 1 ? " 等 "+g.marks.length+" 支" : first.kind==="squad" ? " · "+squadLabel(first.src.pick,first.slot+1) : "");
}
async function openFormation() {
  if (!info) return;
  const version = ++formationVersion;
  const attacker = id("attacker").value, order = [attacker,attacker === "player" ? "enemy" : "player"];
  const auto = id("mode").value !== "prebattle";
  const payload = {...sourceIds(),attacker,player:[...selections.player],enemy:[...selections.enemy]};
  id("formation-view").hidden = true;
  id("close-formation").textContent = "关闭";
  id("formation-status").textContent = "正在读取编队命令…";
  id("formation-dialog").showModal();
  try {
    const data = await api("preview",null,payload);
    if (version !== formationVersion || !id("formation-dialog").open) return;
    const sources = [];
    for (const [i,side] of order.entries()) {
      const nation = payload[side][0]?.nation;
      const label = sideInfo(side)?.nations[nation] ?? armies[side].label;
      const heading = id(i ? "right-army" : "left-army");
      heading.textContent = i ? "← 防守 · "+label : label+" · 进攻 →";
      heading.style.color = armyColor[side];
      for (const [j,src] of data[side].entries()) {
        const pick = payload[side][j];
        if (pick?.province !== src.province || !src.units) throw new Error("名单已变化，请重新预览");
        sources.push(formationSource(src,pick,side,label,!!i,auto));
      }
    }
    formation = {sources, history:[], auto, stale:data.stale_orders};
    id("field-only").checked = auto;
    id("formation-status").textContent = "";
    id("formation-view").hidden = false;
    filterFormation();
  } catch (error) {
    if (version === formationVersion) id("formation-status").textContent = error.message;
  }
}

function withdraw(src, ids, name) {
  const removed = ids.filter(i => src.active.delete(i));
  if (!removed.length) return;
  const key = id("formation-choice").value;
  formation.history.push({src, removed, name, key});
  filterFormation(key, true);
}

function undoWithdrawal() {
  const step = formation.history.pop();
  if (!step) return;
  for (const i of step.removed) step.src.active.add(i);
  filterFormation(step.key);
}

function applyFormation() {
  if (!formation?.history.length) return;
  const edited = formation.sources.filter(s => s.active.size !== s.initial);
  if (edited.some(s=>!selections[s.side].includes(s.pick))) {
    id("formation-status").textContent = "来源已变化，请重新预览";
    return;
  }
  if (edited.some(s=>s.pick.formation && s.active.size && !s.units.some(u=>u.commander && s.active.has(u.id)))) {
    id("formation-status").textContent = "每支推演的独立军至少需要一名指挥官，请撤销移除或移除整支军队";
    return;
  }
  for (const src of edited) {
    const draft = formationSelection(src);
    OrderRefresh.save(src.pick, src);
    if (draft) src.pick.selection = draft;
    else selections[src.side] = selections[src.side].filter(p => p !== src.pick);
  }
  id("formation-dialog").close();
  refreshArmies();
}

function filterFormation(preferred, keepScroll = false) {
  if (!formation) return;
  const groups = new Map(), notes = [], unplaced = [];
  const fieldOnly = id("field-only").checked;
  const choice = id("formation-choice"), previous = choice.selectedIndex;
  const looseBox = id("formation-loose");
  looseBox.replaceChildren();
  if (formation.stale) notes.push("命令已过期，显示回合初站位");
  for (const src of formation.sources) {
    const {marks, loose} = formationRows(src,fieldOnly);
    const {side,label,right,province} = src;
    const prefix = label+" · 省 "+province;
    if (src.held && src.active.size === src.initial) notes.push(prefix+" 自动进攻时留守 "+src.held+" 人");
    if (!loose.length && !src.initial && src.scout) notes.push(prefix+" 侦察约 "+src.count+" 人，站位未知");
    if (loose.length) {
      const key = side+"/loose/"+province;
      unplaced.push({key,side,label,right,src,loose,marks:[]});
      const button = element("button",prefix+(src.scout ? " · 侦察估计 " : " · 未定位 ")+loose.length+" 人");
      button.onclick = () => selectFormation(key);
      looseBox.append(button);
    }
    for (const mark of marks) {
      const key = [side,mark.x,mark.y].join("/");
      if (!groups.has(key)) groups.set(key,{key,side,label,right,x:mark.x,y:mark.y,marks:[]});
      groups.get(key).marks.push(mark);
    }
  }
  locations = [...groups.values(), ...unplaced];
  for (const [index, heading] of ["left-army","right-army"].entries()) {
    const count = locations.filter(g => g.right === Boolean(index))
      .reduce((total,g) => total + g.marks.reduce((n,mark) => n+mark.count,0), 0);
    const node = id(heading);
    node.querySelector("small")?.remove();
    node.append(element("small", "已定位 " + number.format(count) + " 个单位"));
  }
  options(choice,locations.map(g=>[g.key,positionName(g)]),locations.length ? undefined : "无已知站位");
  choice.disabled = !locations.length;
  id("formation-prev").disabled = id("formation-next").disabled = locations.length < 2;
  const last = formation.history.at(-1);
  const changed = formation.sources.filter(src=>src.initial !== src.active.size);
  const total = changed.reduce((n,src)=>n + src.initial - src.active.size,0);
  const emptied = changed.filter(src=>!src.active.size).map(src=>src.label+" · 省 "+src.province);
  id("formation-undo").disabled = id("formation-apply").disabled = !last;
  id("close-formation").textContent = last ? "放弃修改" : "关闭";
  id("formation-count").textContent = last ? "已取消 "+total+" 人" : "";
  id("formation-change").textContent = emptied.length ? "应用后移除来源　"+emptied.join("、") :
    last ? last.src.label+" · 省 "+last.src.province+" · "+last.name : "";
  const attack = formation.sources.filter(src=>!src.right);
  if (formation.auto && attack.length && !attack.some(s=>s.units.some(u=>s.active.has(u.id) && u.commander))) {
    notes.push("自动进攻需要至少一名指挥官");
  }
  id("formation-notes").textContent = notes.join("。");
  const same = preferred && locations.some(g=>g.key===preferred);
  const fallback = preferred ? Math.max(0, Math.min(previous, locations.length-1)) : 0;
  selectFormation(same ? preferred : locations[fallback]?.key, same && keepScroll);
}
function removeButton(src, ids, title, name) {
  const button = element("button",title);
  button.className = "formation-remove";
  button.setAttribute("aria-label",title+" · "+name);
  button.onclick = () => withdraw(src,ids,name);
  return button;
}

function formationSquad(src, members, title, key, here) {
  const block = element("div"), head = element("div"), types = new Map();
  block.className = "formation-squad";
  head.className = "bar";
  const jump = element(key && !here ? "button" : "strong",title+" · "+members.length+" 人");
  if (key && !here) {
    jump.title = "在图上查看小队";
    jump.onclick = () => selectFormation(key);
  }
  if (here) block.classList.add("located");
  head.append(jump,removeButton(src,members.map(u=>u.id),key ? "取消小队" : "全部取消",title));
  const summary = element("div");
  for (const u of members) {
    if (!types.has(u.type)) types.set(u.type,{name:u.unit,n:0});
    types.get(u.type).n++;
  }
  for (const [kind,{name,n}] of types) {
    summary.append(Codex.unit(kind,name)," × "+n+"　");
  }
  const list = element("details"), people = element("div");
  list.dataset.group = [src.side,src.province,key || "loose",members[0].leader,title].join("/");
  list.append(element("summary","逐个查看"),people);
  function populateMembers() {
    if (people.childElementCount || !list.open) return;
    for (const u of members) {
      const row = element("div"), person = element("div");
      const name = (u.name || u.unit)+(u.uid == null ? " · 序 "+(u.id+1) : " #"+u.uid);
      person.append(Codex.unit(u.type,u.unit,name),stateBadge(u));
      row.append(person,removeButton(src,[u.id],"取消参战",name));
      people.append(row);
    }
  }
  list.ontoggle = populateMembers;
  block.append(head,summary,list);
  return block;
}

function formationCommander(group, mark) {
  const {src,leader} = mark, u = src.units[leader];
  const name = u.name && u.name !== u.unit ? u.name+" · "+u.unit : u.unit;
  const card = element("li"), meta = element("div"), actions = element("div");
  const command = src.marks.find(m=>m.kind==="commander" && m.leader===leader);
  const commandKey = [src.side,command.x,command.y].join("/");
  const squads = src.marks.filter(m=>m.leader===leader && m.kind==="squad");
  const troops = [];
  card.className = "formation-card";
  card.dataset.unit = leader;
  meta.className = "bar formation-meta";
  meta.append(element("small","省 "+src.province+" · "+(u.pretender ? "神祇" : "指挥官")+
    (u.uid == null ? "" : " #"+u.uid)));
  appendRoles(meta,u);
  if (commandKey !== group.key) {
    const jump = element("button","定位指挥官");
    jump.onclick = () => selectFormation(commandKey);
    meta.append(jump);
  }
  const title = element("strong");
  title.append(Codex.link("unit",u.type,u.unit,name));
  const orders = element("div");
  orders.className = "formation-orders";
  orders.append(element("small","脚本"),personalOrders(u));
  const portrait = Codex.unitPortrait(u.type,u.unit);
  if (portrait) card.append(portrait);
  card.append(meta,title,stateBadge(u),orders,loadoutStrip(u,src.itemNotes));
  actions.className = "bar formation-actions";
  card.append(actions);
  for (const squad of squads) {
    const members = squad.ids.filter(i=>src.active.has(i)).map(i=>src.units[i]);
    if (!members.length) continue;
    troops.push(...members.map(u=>u.id));
    const key = [src.side,squad.x,squad.y].join("/");
    card.append(formationSquad(src,members,squadLabel(src.pick,squad.slot+1),key,key===group.key));
  }
  if (src.active.has(leader)) {
    const remove = removeButton(src,[leader],troops.length ? "仅取消指挥官" : "取消参战",
      troops.length ? name+" · 保留 "+troops.length+" 名士兵" : name);
    actions.append(remove);
    if (troops.length) {
      remove.title = "保留 "+troops.length+" 名士兵，由游戏安排站位";
      actions.append(removeButton(src,[leader,...troops],"取消整队 · "+(troops.length+1)+" 人",name+" 整队"));
    }
  }
  if (mark.held) actions.append(element("small","自动进攻时留守"));
  return card;
}

function selectFormation(key, keepScroll = false) {
  const choice = id("formation-choice"), panel = id("formation-detail");
  const scroll = keepScroll ? panel.scrollTop : 0;
  const expanded = new Set(Array.from(panel.querySelectorAll("details[open]"),d=>d.dataset.group));
  if (key) choice.value = key;
  const group = locations[choice.selectedIndex];
  panel.replaceChildren();
  if (group) {
    panel.style.setProperty("--tint",armyColor[group.side]);
    if (group.loose) {
      const row = element("li");
      row.append(formationSquad(group.src,group.loose,group.src.scout ? "侦察估计" : "未定位单位"));
      panel.append(row);
    } else {
      // The leader and one or more of their squads can occupy the same spot.
      const shown = new Set();
      for (const mark of group.marks) {
        const ref = mark.src.province+"/"+mark.leader;
        if (shown.has(ref)) continue;
        shown.add(ref);
        panel.append(formationCommander(group,mark));
      }
    }
  } else panel.append(element("li","没有可显示的站位"));
  if (keepScroll) for (const el of panel.querySelectorAll("details")) {
    if (expanded.has(el.dataset.group)) {
      el.open = true;
      el.ontoggle();
    }
  }
  panel.scrollTop = scroll;
  paintFormation();
}

function paintFormation() {
  if (!id("formation-dialog").open || id("formation-view").hidden) return;
  const {ctx,width,height} = drawing(id("formation-plot"));
  // Both camps use the same scale; the defender's front points left.
  const points = locations.filter(g=>!g.loose);
  const extent = Math.max(15,...points.flatMap(g => [Math.abs(g.x),Math.abs(g.y)]));
  const scale = Math.min((width/4-15)/extent,(height/2-15)/extent);
  ctx.lineWidth = 1; ctx.strokeStyle = "#3e5149";
  for (const middle of [width/4,3*width/4]) {
    ctx.beginPath();
    for (let tick=-extent; tick<=extent; tick++) {
      if (tick%5 !== 0) continue;
      ctx.moveTo(middle+tick*scale,height/2-extent*scale); ctx.lineTo(middle+tick*scale,height/2+extent*scale);
      ctx.moveTo(middle-extent*scale,height/2+tick*scale); ctx.lineTo(middle+extent*scale,height/2+tick*scale);
    }
    ctx.stroke();
  }
  ctx.strokeStyle="#b8aa79"; ctx.setLineDash([5,5]); ctx.beginPath();
  ctx.moveTo(width/2,0); ctx.lineTo(width/2,height); ctx.stroke(); ctx.setLineDash([]);
  const selected = id("formation-choice").selectedIndex;
  const focus = locations[selected];
  for (const g of points) {
    const x = width*(g.right ? .75 : .25) + (g.right ? -g.x : g.x)*scale;
    const y = height/2 + g.y*scale;
    g.screen = [x,y];
  }
  const linked = g => focus?.marks.some(a => g.marks.some(b=>a.src===b.src && a.leader===b.leader));
  if (focus?.screen) {
    ctx.strokeStyle="#e5bc7580";
    for (const g of points) if (g !== focus && linked(g)) {
      ctx.beginPath(); ctx.moveTo(...focus.screen); ctx.lineTo(...g.screen); ctx.stroke();
    }
  }
  points.forEach(g => {
    const [x,y] = g.screen;
    ctx.fillStyle=armyColor[g.side]; ctx.strokeStyle=ctx.fillStyle;
    if (g.marks.every(m=>m.held)) ctx.globalAlpha=.45;
    if (g.marks.some(mark=>mark.kind==="squad")) ctx.fillRect(x-3.5,y-3.5,7,7);
    else { ctx.beginPath(); ctx.arc(x,y,4,0,2*Math.PI); ctx.fill(); }
    if (g.marks.length>1) { ctx.beginPath(); ctx.arc(x,y,6,0,2*Math.PI); ctx.stroke(); }
    ctx.globalAlpha=1;
    if (g===focus || linked(g)) {
      ctx.strokeStyle=g===focus ? "#fff4cc" : "#c8a55c";
      ctx.lineWidth=g===focus ? 2 : 1;
      ctx.beginPath(); ctx.arc(x,y,g===focus ? 10 : 7,0,2*Math.PI); ctx.stroke();
      ctx.lineWidth=1;
    }
  });
}
on(id("formation-plot"),"pointerdown",event => {
  const box = id("formation-plot").getBoundingClientRect();
  const x = event.clientX-box.left, y = event.clientY-box.top;
  let nearest = -1, distance = 15;
  locations.forEach((g,i)=>{
    if (!g.screen) return;
    const d = Math.hypot(g.screen[0]-x,g.screen[1]-y);
    if (d<distance) { distance=d; nearest=i; }
  });
  if (nearest>=0) selectFormation(locations[nearest].key);
});
on(id("preview"),"click",openFormation);
on(id("close-formation"),"click",()=>id("formation-dialog").close());
on(id("formation-dialog"),"close",()=>{
  if (id("formation-dialog").open) return;
  ++formationVersion;
  locations = [];
  formation = null;
  id("formation-detail").replaceChildren();
  id("formation-loose").replaceChildren();
  id("close-formation").textContent = "关闭";
});
on(id("field-only"),"change",()=>filterFormation(id("formation-choice").value));
on(id("formation-choice"),"change",()=>selectFormation(id("formation-choice").value));
for (const [button,delta] of [["formation-prev",-1],["formation-next",1]]) {
  on(id(button),"click",()=>{
    const next = (id("formation-choice").selectedIndex + delta + locations.length) % locations.length;
    selectFormation(locations[next].key);
  });
}
on(id("formation-undo"),"click",undoWithdrawal);
on(id("formation-apply"),"click",applyFormation);
new ResizeObserver(paintFormation).observe(id("formation-plot"));
