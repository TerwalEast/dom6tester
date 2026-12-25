"use strict";

async function inspectTurn(sourceKey,turn,retain="") {
  const backup=archivedGames.get(sourceKey);
  if (!backup && sourceKey.startsWith("/")) throw new Error("回合备份已移走，请刷新目录");
  const output=paths.output;
  const source=backup?.kind==="plan" ? {plan:backup.id,output:backup.output} :
    backup?.kind==="backup" ? {snapshot:backup.id,output:backup.output} : {root:paths.root, game:backup?.game ?? sourceKey};
  const loaded=await api("inspect",{...source,engine:paths.engine,turn,retain});
  try {
    Object.assign(loaded,await api("turn-history",null,{id:loaded.id,output}));
  } catch (error) {
    loaded.backup_error=error.message;
  }
  if (loaded.backup_error) status("自动备份或历史读取失败 · "+loaded.backup_error);
  const src={...loaded,sourceKey,filename:turn};
  if (!src.plan) SiteHistory.start(src,output);
  return src;
}
let researchMode="levels", researchBase=null;
const rp=n=>n==null?"—":n.toLocaleString("zh-CN",{maximumFractionDigits:1});
const plusRP=n=>n>0?"+"+rp(n):rp(n);
const researchDialog = id("research-dialog");
const schoolKeys = Object.keys(schools);
const researchOrder = {key: "nation", descending: false};
let researchRows = [], schoolStats = {};
const queueOrder = {key:"nation",descending:false};
const currentResearchOrder = () => researchMode==="queue" ? queueOrder : researchOrder;

function queueRecord(profile, details) {
  const groups=ResearchMetrics.queueGroups(profile?.levels,profile?.queue,true);
  const key=groups?.[0]?.key;
  const source=({turn:"回合存档",replay:"战报快照",orders:"本地 .2h"})[profile?.queue_source];
  const status=profile?.queue_conflict?"快照不一致":!groups?"未记录":!key?"队列为空":"";
  return {groups,status,source:groups?source:"—",
    original:ResearchMetrics.queueGroups(profile?.levels,profile?.turn_queue),
    next:key?schoolKeys.indexOf(key)*10+groups[0].start:null,
    needed:key?details[key].remaining:null};
}

function queueLabel({key,start,end}) {
  return schools[key]+" "+start+(start===end?"":"–"+end);
}

function queuePath(groups, fallback, highlight=false) {
  const path=element("div");
  path.className="queue-path";
  if (!groups?.length) path.append(element("small",fallback));
  else for (const [i,group] of groups.entries()) {
    const step=element("b",queueLabel(group));
    if (highlight && !i) step.className="queue-next";
    step.prepend(researchIcon(group.key));
    path.append(step);
  }
  return path;
}

function showQueue(row) {
  const {groups,status,source,original}=row.plan, panel=id("research-queue");
  const header=element("div");
  header.append(element("strong","研究队列"),element("small",source));
  panel.replaceChildren(header,queuePath(groups,status,true));
  if (original) {
    const prior=element("details");
    prior.append(element("summary","查看回合初队列"),queuePath(original,"队列为空"));
    panel.append(prior);
  }
}

function appendQueueCells(tr, row) {
  const {groups,status,source,needed}=row.plan;
  const next=element("td"), later=element("td"), origin=element("td",source);
  next.append(queuePath(groups?.slice(0,1),status,true));
  later.append(queuePath(groups?.slice(1),"—"));
  origin.title=source==="本地 .2h"?row.file.replace(/\.trn$/i,".2h"):row.file??"";
  tr.append(next,element("td",rp(needed)),later,origin);
}

function researchIcon(key) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  svg.classList.add("icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#school-" + key);
  svg.append(use);
  return svg;
}

function researchRecord(nation) {
  const profile = info.research[nation];
  const name = info.nations[nation] ?? "国家 " + nation;
  const source = profile ? (profile.source === "turn" ? "国家存档" : "战斗回放") :
    info.research_conflicts.includes(nation) ? "回放记录不一致" : "暂无科研记录";
  const levels = profile?.levels;
  const sum = levels ? schoolKeys.reduce((n, k) => n + levels[k], 0) : null;
  const choice=id("research-cost").value;
  const costs=choice===""?null:info.research_costs.slice(+choice,+choice+9);
  const incompatible=researchBase?.difficulty!=null && info.difficulty!=null && researchBase.difficulty!==info.difficulty;
  const comparison=ResearchMetrics.compare(profile,incompatible?null:researchBase?.research[nation],schoolKeys,costs,info.turn-researchBase?.turn);
  return {nation,name,source,file:profile?.file,sum,plan:queueRecord(profile,comparison.details),...levels,...comparison};
}

function researchStats(rows, key) {
  const levels = rows.map(row => row[key]).filter(Number.isInteger);
  return {
    mean: levels.length ? levels.reduce((a,b) => a + b, 0) / levels.length : null,
    best: levels.length ? Math.max(...levels) : null,
    rank: value => 1 + levels.filter(n => n > value).length,
    tied: value => levels.filter(n => n === value).length > 1
  };
}

function openResearch(nation) {
  if (!info || researchDialog.open) return;
  const base=id("research-base"),history=info.history||[];
  options(base,history.length?history.map(h=>[h.turn,"第 "+h.turn+" 回合"+(h.source==="job"?" · 测试快照":"")]):[["","尚无往期记录"]]);
  base.disabled=!history.length;
  researchBase=history[0]||null;
  researchMode="levels";
  options(id("research-cost"),[...(info.difficulty==null?[["","请选择"]]:[]),
    ...["极易","容易","标准","困难","极难"].map((n,i)=>[i,n+(i===info.difficulty?" · 存档":"")])]);
  id("research-cost").value=info.difficulty??"";
  const backup=id("turn-backup");
  backup.open=false;
  backup.hidden=!info.backup && !info.backup_error && !info.turn_copy;
  backup.querySelector("summary").textContent=info.turn_copy?"回合副本":info.backup_error?"备份异常":info.backup?.created?"已自动备份":"本回合已备份";
  backup.querySelector("div").textContent=info.turn_copy?"此副本不自动备份":info.backup_error||info.backup?.path||"";
  researchDialog.style.setProperty("--nation-count", Math.min(18, info.participants.length));
  researchFocus = info.participants.includes(nation) ? nation : info.nation;
  const known = info.participants.filter(n=>info.research[n]?.levels).length;
  id("research-turn").textContent = info.game + " · 第 " + info.turn + " 回合";
  id("research-coverage").textContent = known + " / " + info.participants.length + " 国有记录";
  id("research-search").value = "";
  const shortcuts = id("research-shortcuts");
  shortcuts.replaceChildren();
  for (const [side, panel] of Object.entries(armies)) {
    if (sideInfo(side) !== info) continue;
    const n = Number(panel.nation.value);
    if (!info.participants.includes(n)) continue;
    const button = element("button", panel.label + " · " + (info.nations[n] ?? n));
    button.className = side;
    button.dataset.nation = n;
    button.title = "定位 " + nationLabel(n);
    button.onclick = () => {
      id("research-search").value = "";
      chooseResearch(n);
      drawResearchRows(true);
    };
    shortcuts.append(button);
  }
  researchDialog.showModal();
  refreshResearch();
}

function refreshResearch() {
  researchBase=info.history?.find(h=>h.turn===+id("research-base").value);
  for (const b of id("research-view").children) {
    b.disabled=b.value==="delta"&&!researchBase;
    b.setAttribute("aria-pressed",String(b.value===researchMode));
  }
  researchRows=info.participants.map(researchRecord);
  schoolStats=Object.fromEntries(schoolKeys.map(k=>[k,researchStats(researchRows,k)]));
  id("research-table").dataset.mode=researchMode;
  id("research-key").textContent=({levels:"金色标记该系最高等级　·　细线表示本级进度",
    queue:"金色为下一目标　·　尚需点数按该学派当前进度计算",
    remaining:"距下一级尚需的科研点数　·　横线表示未知",
    delta:"各学派列为区间增量　·　末列为七系合计的每回合均值"})[researchMode];
  makeResearchColumns();
  drawResearchRows(true);
  chooseResearch(researchFocus);
}
function researchValue(row,key) {
  if (researchMode==="queue" && key!=="nation") return row.plan[key];
  if (key==="nation" || researchMode==="levels" && key!=="speed") return row[key];
  if (key==="sum") return row.total;
  if (key==="speed") return row.speed;
  return row.details[key][researchMode];
}
function makeResearchColumns() {
  id("research-columns").replaceChildren();
  const order=currentResearchOrder();
  const columns=researchMode==="queue" ? {nation:"国家",next:"下一目标",needed:"尚需点数",later:"后续研究",origin:"队列来源"} :
    {nation:"国家", ...schools, sum:researchMode==="levels"?"等级和":"总投入", speed:"点 / 回合"};
  for (const [key, text] of Object.entries(columns)) {
    const th = element("th"), button = element("button");
    th.scope = "col";
    th.dataset.key = key;
    if (key==="later" || key==="origin") {
      th.textContent=text;
      id("research-columns").append(th);
      continue;
    }
    if (schools[key]) button.append(researchIcon(key));
    button.append(text, element("i"));
    button.title = key==="speed"?"对比期间平均科研点数":text;
    button.onclick = () => {
      order.descending = order.key === key ? !order.descending : !["nation","next","needed"].includes(key);
      order.key = key;
      drawResearchRows(false);
    };
    th.append(button);
    id("research-columns").append(th);
  }
}

function drawResearchRows(locate) {
  const {key, descending} = currentResearchOrder();
  for (const th of id("research-columns").children) {
    if (th.dataset.key === key) th.setAttribute("aria-sort", descending ? "descending" : "ascending");
    else th.removeAttribute("aria-sort");
  }
  const filter = id("research-search").value.trim().toLowerCase();
  const visible = researchRows.filter(row => (row.name + " #" + row.nation).toLowerCase().includes(filter));
  visible.sort((a,b) => {
    const x=researchValue(a,key),y=researchValue(b,key);
    const missing=Number(x==null)-Number(y==null);
    return missing || (descending ? y-x : x-y) || a.nation-b.nation;
  });
  const rows = id("research-rows");
  rows.replaceChildren();
  id("research-empty").hidden = visible.length > 0;
  for (const row of visible) {
    const tr = element("tr"), th = element("th"), button = element("button");
    th.scope = "row";
    tr.dataset.nation = row.nation;
    tr.onclick = () => chooseResearch(row.nation);
    const flag = nationFlag(row.nation);
    button.append(flag ? flag.cloneNode() : element("i"), element("span", row.name), element("small", row.nation));
    button.setAttribute("aria-label", "查看 " + row.name + " " + row.nation + " 的科研");
    button.title = row.name + " · " + row.source + "\n研究队列 · " +
      (row.plan.status || row.plan.groups.map(queueLabel).join(" → "));
    th.append(button);
    tr.append(th);
    if (researchMode==="queue") {
      appendQueueCells(tr,row);
      rows.append(tr);
      continue;
    }
    for (const k of schoolKeys) {
      const level=row[k], p=row.details[k], value=researchValue(row,k),td=element("td");
      const cell=element("span",researchMode==="remaining"&&level===9?"满":rp(value));
      if (researchMode==="levels" && level != null) {
        cell.dataset.level = level;
        if (level > 0 && level === schoolStats[k].best) cell.className = "highest";
      }
      if (p.remaining!=null) cell.style.setProperty("--progress",100*p.points/p.cost+"%");
      if (researchMode==="delta" && value>0) cell.classList.add("growth");
      td.title=[row.name,schools[k],level==null?row.source:level+" 级", "进度 "+rp(p.points)+" / "+rp(p.cost),
        "尚需 "+rp(p.remaining),"区间 "+plusRP(p.delta)].join(" · ");
      td.append(cell);
      tr.append(td);
    }
    tr.append(element("td",rp(researchValue(row,"sum"))),element("td",rp(row.speed)));
    rows.append(tr);
  }
  markResearchFocus();
  const frame = id("research-scroll");
  const selected = rows.querySelector(".focused");
  frame.scrollTop = 0;
  if (locate && selected && selected.getBoundingClientRect().bottom > frame.getBoundingClientRect().bottom) {
    frame.scrollTop = selected.getBoundingClientRect().top - frame.getBoundingClientRect().top - frame.clientHeight / 2;
  }
}

function markResearchFocus() {
  for (const row of id("research-rows").rows) {
    const active = Number(row.dataset.nation) === researchFocus;
    row.classList.toggle("focused", active);
    row.querySelector("button").setAttribute("aria-pressed", String(active));
  }
  for (const button of id("research-shortcuts").children) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.nation) === researchFocus));
  }
}

function chooseResearch(nation) {
  researchFocus = nation;
  markResearchFocus();
  const row = researchRows.find(r => r.nation === nation);
  const flag = id("research-flag");
  flag.hidden = !flagNations.has(nation);
  if (!flag.hidden) flag.src = "flags/" + nation + ".png";
  id("research-number").textContent = "国家 " + nation + (nation === info.nation ? "　·　当前视角" : "");
  id("research-country").textContent = row.name;
  id("research-source").textContent = row.source;
  id("research-source").title = row.file ?? row.source;
  showQueue(row);
  const bars = id("research-bars");
  const figures=id("research-figures");
  figures.replaceChildren();
  for(const [title,value] of [["七系投入",rp(row.total)],["期间新增",plusRP(row.gain)],["推定点数 / 回合",rp(row.speed)]]) {
    const block=element("div");
    block.append(element("small",title),element("strong",value));figures.append(block);
  }
  id("research-note").textContent=schoolKeys.some(k=>row[k]===9)?"存在九级学派，传奇研究未折算。":
    !researchBase?"暂无可比较的往期记录":row.gain==null?"两期进度不足或出现回退，无法推算总速度。":
    "第 "+researchBase.turn+" 至 "+info.turn+" 回合 · "+(info.turn-researchBase.turn)+" 回合均值";
  bars.replaceChildren();
  for (const key of schoolKeys) {
    const stat = schoolStats[key], value = row[key];
    const line = element("div"), label = element("span", schools[key]);
    const track = element("div"), fill = element("i");
    label.prepend(researchIcon(key));
    line.className = "school-line";
    track.className = "school-track";
    track.setAttribute("aria-hidden", "true");
    const p=row.details[key];
    fill.style.width=(value===9?100:p.remaining==null?0:100*p.points/p.cost)+"%";
    track.append(fill);
    const rank = value == null ? null : stat.rank(value);
    const place = rank === null ? "—" : (stat.tied(value) ? "并列 " : "") + rank;
    if (rank === 1 && value > 0) line.classList.add("leading");
    const note=element("small","均值 "+(stat.mean?.toFixed(1)??"—")+"　·　排名 "+place);
    line.title=researchBase?"第 "+researchBase.turn+" 回合 · "+rp(p.then.level)+" 级 · "+rp(p.then.points)+" 点":row.source;
    line.append(label,element("strong",value??"—"),element("span",value===9?"已满级":rp(p.points)+" / "+rp(p.cost)),
      element("span",rp(p.remaining)),element("span",plusRP(p.delta)),note,track);
    bars.append(line);
  }
}

for(const b of id("research-view").children) b.onclick=()=>{researchMode=b.value;refreshResearch();};
id("research-base").onchange=id("research-cost").onchange=refreshResearch;
id("open-research").onclick = () => openResearch(researchFocus);
id("close-research").onclick = () => researchDialog.close();
id("research-search").oninput = () => drawResearchRows(false);
id("clear-research-search").onclick = () => {
  id("research-search").value = "";
  drawResearchRows(true);
  id("research-search").focus();
};
id("research-search").onkeydown = event => {
  if (event.key === "Enter") id("research-rows").querySelector("button")?.click();
};
