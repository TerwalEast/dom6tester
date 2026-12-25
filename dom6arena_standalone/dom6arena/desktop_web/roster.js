"use strict";

// A draft belongs to one pick only. The main view and the builder keep using
// the previous selection until the user commits, even if this dialog is closed.
const rosterDialog = id("roster-dialog");
let rosterVersion = 0;
id("close-roster").onclick = () => rosterDialog.close();

const circles = {com:["共鸣","Communion"], sabbath:["巫宴","Sabbath"], chorus:["合唱","Chorus"]};
const circleRoles = {slave:["奴隶","Slave"], master:["主人","Master"]};
const roleSources = {trait:"天生", item:"装备", script:"脚本"};
const actionNames = {0:"施法", "-2":"变形", "-3":"等待", "-4":"射击", "-5":"攻击", "-6":"飞行攻击"};
const stances = {0:"None", 1:"攻击", 2:"射击", 3:"飞行攻击", 4:"护卫指挥官", 5:"持续施法", 6:"等待后攻击",
  7:"撤退", 9:"射击并保持距离", 10:"留在后方", 11:"等待后射击", 13:"前进施法"};
const targets = {1:"指挥官", 2:"弓箭手", 3:"骑兵", 4:"飞行单位", 5:"最近敌军", 7:"法师", 8:"巨兽", 9:"后排"};

// Strategic orders in 6.40 .2h files are independent of combat scripts.
// The same default order is displayed as Siege or Defend depending on the fort.
const turnOrderNames = {
  0:"防守 / 围城", 1:"移动", 2:"隐匿", 3:"巡逻", 4:"研究", 5:"提升魔法道系", 6:"传教", 7:"搜索魔法地点",
  8:"猎血", 9:"施放仪式", 10:"成为先知", 11:"锻造", 12:"招募", 14:"召回神祇", 15:"驱散", 16:"治疗",
  17:"召集盟友", 18:"建造实验室", 19:"建造神庙", 20:"建造堡垒", 21:"复生食尸鬼", 22:"复生行尸",
  23:"复生战士", 24:"复生骑兵", 25:"复生扈从", 26:"复生巨龙", 27:"复生亡灵", 28:"复生战车",
  29:"召唤苏帕亚", 30:"劫掠", 31:"强攻城堡", 32:"突围", 33:"献祭", 34:"煽动起义", 43:"传教",
  44:"拆除堡垒", 45:"拆除实验室", 46:"移动后巡逻", 47:"攻击", 48:"暗杀", 49:"死亡竞技",
  50:"进入地点", 51:"动员异教徒", 54:"召唤灵体", 55:"召唤暗影", 56:"召唤幽魂", 57:"召唤影兽",
  58:"腐化", 60:"每月施放仪式", 61:"引诱", 62:"异端布道", 63:"陵墓仪式", 64:"拆除神庙",
  65:"袭扰", 66:"放弃", 67:"渗透", 68:"潜行攻击", 69:"宣称王座", 70:"培育珍珠", 71:"每月锻造",
  72:"诱惑", 73:"等待", 74:"隐匿等待", 75:"召唤怨灵", 76:"训练怪物", 77:"统一", 80:"收集尸体",
  81:"制造瘟疫", 84:"补充坐骑", 85:"自动搜索", 86:"共鸣",
  100:"事件 · 调查", 101:"事件 · 继续", 102:"事件 · 接受", 103:"事件 · 拒绝", 104:"事件 · 撤退",
  105:"事件 · 攻击", 106:"事件 · 外交", 107:"事件 · 计谋", 108:"事件 · 魔法"
};

const turnOrderAliases = {
  0:"Defend / Siege", 1:"Move", 2:"Hide", 3:"Patrol", 4:"Research", 6:"Preach", 8:"Blood Hunt",
  11:"Forge", 30:"Pillage", 31:"Storm Castle", 32:"Break Siege", 46:"Move and Patrol", 47:"Attack",
  48:"Assassinate", 65:"Raid", 68:"Sneak and Attack", 73:"Wait", 74:"Hide and Wait"
};

function turnOrderGroups(units, provinces = {}) {
  const groups = new Map(), byLeader = new Map(), destinations = new Map();
  const commanders = units.filter(u => u.commander);
  if (!commanders.some(u => u.turn_order)) return {groups, byLeader};
  for (const u of commanders) {
    const {code, destination} = u.turn_order || {};
    const name = code == null ? "指令未知" : code === 2 && destination ? "潜行" :
      turnOrderNames[code] || "指令 #" + code;
    const short = name + (destination ? " → " + destination : "");
    const target = destination && provinces[destination]?.name;
    const alias = code === 2 && destination ? "Sneak" : turnOrderAliases[code];
    const key = (code ?? "unknown") + "/" + (destination || "");
    if (!groups.has(key)) groups.set(key, {
      key, short, alias, title:short + (target ? " " + target : ""), destination, leaders:new Set()
    });
    const group = groups.get(key);
    group.leaders.add(u.id);
    byLeader.set(u.id,group);
    if (destination) {
      if (!destinations.has(destination)) destinations.set(destination,new Set());
      destinations.get(destination).add(group);
    }
  }
  // Keep Move, Move and Patrol, and Sneak distinct, but allow one selection
  // for all arrivals when multiple orders point at the same province.
  for (const [destination,parts] of destinations) {
    if (parts.size < 2) continue;
    const key = "to/" + destination;
    const title = "全部前往 → " + destination + " " + (provinces[destination]?.name || "");
    groups.set(key, {key, title, destination, leaders:new Set([...parts].flatMap(g=>[...g.leaders]))});
  }
  return {groups, byLeader};
}

function turnOrderMatches(units, group, matches) {
  const leaders = new Set(units.filter(u => u.commander && group.leaders.has(u.id) && matches(u)).map(u=>u.id));
  // Secondary filters match commanders. Keep their complete .2h squads, even
  // when a soldier is listed before the commander or the leader's id is zero.
  return new Set(units.filter(u => leaders.has(u.commander ? u.id : u.leader)));
}

function rosterSelection(units, autoAttack, selection) {
  return new Set(selection ? selection.ids :
    units.filter(u => !autoAttack || u.formed || u.pretender).map(u => u.id));
}

function squadLabel(pick, slot) {
  // Roster slots are one-based. In a generated formation the first is
  // reserved for bodyguards, and the four line squads follow it.
  if (pick.formation && slot===1) return "护卫";
  return "小队 "+(pick.formation ? slot-1 : slot);
}

function rosterSnapshot(key, units, selected) {
  const rows = units.filter(u => selected.has(u.id));
  return {key, ids:rows.map(u => u.id), total:units.length, commanders:rows.filter(u => u.commander).length};
}

function circleCounts(units, selected) {
  const counts = {};
  for (const u of units) {
    if (!u.roles || !selected.has(u.id)) continue;
    for (const role of Object.keys(u.roles)) counts[role] = (counts[role] || 0) + 1;
  }
  return counts;
}

function reinforcementCounts(others, sources, autoAttack) {
  // Each province numbers its own roster from zero. Count before combining.
  const total = {};
  for (const [i, pick] of others.entries()) {
    const source = sources[i];
    if (!source?.units.length || source.province !== pick.province ||
        (pick.selection && source.key !== pick.selection.key)) return null;
    const selected = rosterSelection(source.units, autoAttack && !pick.formation, pick.selection);
    for (const [role,n] of Object.entries(circleCounts(source.units, selected))) total[role] = (total[role] || 0) + n;
  }
  return total;
}

async function openRoster(side, pick) {
  const version = ++rosterVersion;
  const status = id("roster-status"), editor = id("roster-editor");
  const attacker = id("attacker").value;
  const autoAttack = side === attacker && id("mode").value !== "prebattle";
  const scout = pick.kind === "scout";
  const origin = pick.formation?.base==="plan" ? "方案独立军" : pick.formation ? "独立军推演" : scout ? "侦察估计" : pick.kind === "own" ? "现有军队" :
    "战报 " + (pick.number ?? pick.seq + 1) + (pick.phase === "before" ? " · 战前" : " · 战后");
  rosterDialog.className = side;
  id("roster-side").textContent = [armies[side].label, side === attacker ? "进攻" : "防守", origin].join(" · ");
  const src = sideInfo(side);
  id("roster-title").textContent = (opponent || src.snapshot ? sourceLabel(src)+" · " : "") + "省 " + pick.province + " · " + src.nations[pick.nation] + " 参战名单";
  const flag = id("roster-flag");
  flag.hidden = !flagNations.has(pick.nation);
  if (!flag.hidden) flag.src = "flags/" + pick.nation + ".png";
  editor.hidden = true;
  id("roster-ledger").hidden = true;
  status.hidden = false;
  status.className = "hint";
  status.textContent = "正在读取部队和编队命令…";
  rosterDialog.showModal();
  try {
    const others = selections[side].filter(p => p !== pick);
    const read = picks => api("preview", null, {...sourceIds(), attacker, roster:true, player:[], enemy:[], [side]:picks});
    let data;
    try {
      data = await read([pick, ...others]);
    } catch (error) {
      // A stale report in another province must not lock this editor.
      if (!others.length || !rosterDialog.open || version !== rosterVersion) throw error;
      data = await read([pick]);
    }
    if (!rosterDialog.open || version !== rosterVersion) return;
    const source = data[side][0];
    if (!source.units.length) throw new Error("没有可选的单位记录，请核对来源和战报时间。");
    const stale = pick.selection && pick.selection.key !== source.key;
    const extra = reinforcementCounts(others, data[side].slice(1), autoAttack);
    const notices = [];
    if (stale) notices.push("部队记录已变化，请重新选择并应用名单。");
    if (data.stale_orders) notices.push("已忽略过期或校验失败的命令，使用回合初编队。");
    if (!extra) notices.push("其他省份的名单已变化或无法读取，法阵仅统计本省。");
    status.hidden = !notices.length;
    status.className = "error";
    status.textContent = notices.join(" ");
    editor.hidden = false;
    OrderRefresh.save(pick, source);
    editRoster(pick, source, autoAttack, !stale && pick.selection, extra, others.length, src.provinces);
  } catch (error) {
    if (!rosterDialog.open || version !== rosterVersion) return;
    status.hidden = false;
    status.className = "error";
    status.textContent = error.message;
  }
}

function stateParts(u) {
  const s = u.state;
  if (!s) return [["状态未知"]];
  const {stats,unit,wounds}=CodexIcons;
  const icons={"疾病":wounds.Diseased,"诅咒":unit.Cursed,"瘟疫":unit.Plague,"失明":wounds.Blind,
    "跛足":wounds.Limp,"虚弱":wounds.Weakened,"怯战":wounds["Battle fright"],"胸伤":wounds["Chest wound"],
    "残废":wounds.Crippled,"不愈之伤":wounds["Never healing wound"],"断臂":wounds["Lost an arm"],
    "断首":wounds["Lost head"],"食肉癖":unit["Flesh Eater"],"腐化气息":unit["Tainted Presence"]};
  const parts = [["经验 "+s.xp,stats.XP],["生命 "+s.hp,stats["Hit points"]]];
  for (const name of s.wounds) parts.push([name,icons[name]]);
  if (s.loss) parts.push(["病损 "+s.loss]);
  if (s.hero) parts.push(["英雄 · "+s.hero.name+" · 强度 "+s.hero.strength,unit["Heroic Ability"]]);
  return parts;
}

function stateText(u) {
  return stateParts(u).map(([name])=>name).join(" · ");
}

function stateBadge(u) {
  const note = element("small");
  note.className = "unit-state";
  for (const [name,icon] of stateParts(u)) {
    if (note.childNodes.length) note.append(" · ");
    if (icon>=0) note.append(Armory.emblem(icon));
    note.append(name);
  }
  note.classList.toggle("wounded", !!u.state?.wounds.length);
  note.classList.toggle("heroic", !!u.state?.hero);
  return note;
}

const itemSlots = Armory.slots;
const gemName = k => k === "B" ? "血奴" : Codex.elements[k] + "宝石";

function loadoutText(u, standard) {
  const kit = u.loadout;
  if (!kit) return standard[u.type]?.join(" ") || "";
  return [
    ...Object.entries(kit.paths).map(([k,v]) => k+v),
    ...kit.items.map(i => "装备 "+i.name+" #"+i.id+" "+(itemSlots[i.type] || "")),
    ...Object.keys(kit.gems).map(k => gemName(k)+" "+k+(k==="S"?" 星钻 珍珠":""))
  ].join(" ");
}

function loadoutStrip(u, itemNotes) {
  const kit = u.loadout, strip = element("div");
  strip.className = "roster-kit";
  if (!kit) {
    strip.append(element("small","装备与宝石未知"));
    return strip;
  }
  if (kit.source) strip.append(element("small",kit.source==="battle"?"开战时":"回合记录"));
  if (Object.keys(kit.paths).length) {
    const paths = Codex.paths(kit);
    paths.title = "存档中的魔法道";
    strip.append(paths);
  }
  for (const [k,n] of Object.entries(kit.gems)) {
    const name = k==="B" ? "血奴" : Codex.elements[k];
    const badge = element("span",name+" ×"+n);
    badge.className = "kit-gem";
    badge.title = gemName(k)+" · "+k+" ×"+n;
    badge.prepend(Codex.miniature("gem",k));
    strip.append(badge);
  }
  for (const item of kit.items) {
    const label = item.name+(item.count>1?" ×"+item.count:"");
    const badge = item.type ? Codex.link("relic",item.id,item.name,label) : element("span",label);
    badge.classList.add("kit-item");
    const slot = [itemSlots[item.type],"#"+item.id].filter(Boolean).join(" · ");
    if (item.type && itemNotes[item.id]) {
      badge.tabIndex = 0;
      badge.dataset.item = item.id;
      badge.dataset.name = item.name;
      badge.dataset.slot = slot;
      badge.setAttribute("aria-description",itemNotes[item.id]);
    } else badge.title = slot;
    if (item.type) {
      const text = element("span", label);
      text.className = "kit-name";
      badge.replaceChildren(Codex.miniature("item",item.id), text);
      if (item.count > 1) badge.append(element("b","×"+item.count));
      badge.setAttribute("aria-label",slot+" · "+label);
    }
    strip.append(badge);
  }
  if (!kit.items.length && !Object.keys(kit.gems).length) {
    const empty = element("small","无随身物品");
    empty.className = "kit-empty";
    strip.append(empty);
  }
  return strip;
}

function roleDetails(u) {
  const badges = [];
  for (const [circle, names] of Object.entries(circles)) {
    for (const [role, titles] of Object.entries(circleRoles)) {
      const sources = u.roles?.[circle+role];
      if (sources) badges.push({circle, label:names[0]+titles[0], en:names[1]+" "+titles[1],
        origin:sources.map(s => roleSources[s]).join("、")});
    }
  }
  return badges;
}

function appendRoles(parent, u) {
  if (u.mercenary) {
    const badge = element("small","雇佣兵");
    badge.className = "roster-role mercenary";
    parent.append(badge);
  }
  for (const {circle,label,en,origin} of roleDetails(u)) {
    const badge = element("small",label);
    badge.className = "roster-role "+circle;
    badge.title = en+" · "+origin;
    badge.prepend(Armory.emblem(CodexIcons.unit[en]));
    if (origin !== "脚本") badge.append(element("b",origin));
    parent.append(badge);
  }
}

function stanceText(u) {
  if (!u.orders) return "脚本未知";
  const name = stances[u.stance] ?? "姿态 #"+u.stance;
  return targets[u.target] && [1,2,3,6,9,11].includes(u.stance) ? name+" · "+targets[u.target] : name;
}

function personalOrders(u) {
  const el = element("small");
  el.className = "cx-script";
  if (!u.orders || u.idle) {
    el.textContent = u.idle ? "无脚本" : "脚本未知";
    if (u.idle) el.title = "前五回合均为空 · 姿态 None";
    return el;
  }
  const actions = u.orders.slice();
  while (actions.at(-1) === -1) actions.pop();
  for (let i = 0; i < actions.length;) {
    const action = actions[i];
    let next = i + 1;
    while (actions[next] === action) next++;
    if (i) el.append(" › ");
    el.append(action > 0 ? Codex.spell(action) : action === -1 ? "—" : actionNames[action] || "行动 #"+action);
    if (next-i > 1) el.append(" ×"+(next-i));
    i = next;
  }
  el.title = "姿态 · "+stanceText(u);
  if (u.stance) {
    const stance = element("b",stanceText(u));
    if (actions.length) stance.className = "after-actions";
    el.append(stance);
  }
  return el;
}

function editRoster(pick, {units, key, standard = {}, itemNotes = {}}, autoAttack, selection, extra, otherCount, provinces) {
  const list = id("roster-list"), search = id("roster-search"), tabs = id("roster-tabs");
  const inventory = id("roster-inventory");
  const order = id("roster-order"), orderActions = id("roster-order-actions");
  const {groups, byLeader:ordersByLeader} = turnOrderGroups(units, provinces);
  order.hidden = pick.kind !== "own";
  order.disabled = !groups.size;
  order.replaceChildren(new Option(groups.size ? "本回合指令" : "无本回合指令", ""));
  const orderedGroups = [...groups.values()].sort((a,b) =>
    (a.destination ?? Infinity) - (b.destination ?? Infinity) || b.leaders.size - a.leaders.size);
  for (const g of orderedGroups) order.add(new Option(g.title + " · " + g.leaders.size + " 将", g.key));
  function filterOrder(value) {
    order.value = value;
    renderList(true);
  }
  order.onchange = () => filterOrder(order.value);
  id("roster-order-clear").onclick = () => filterOrder("");
  const scout = pick.kind === "scout";
  const selected = rosterSelection(units, autoAttack && !pick.formation, selection);
  const idle = units.filter(u => u.idle);
  const scope = id("roster-scope"), ledger = id("roster-circles"), clearIdle = id("roster-idle");
  let fullArmy = !!extra && otherCount > 0, onlyCircle = "";
  scope.disabled = !fullArmy;
  scope.onclick = () => { fullArmy = !fullArmy; refresh(); };
  ledger.replaceChildren();
  id("roster-ledger").hidden = false;
  const counters = {};
  for (const [circle,[name,en]] of Object.entries(circles)) {
    const card = element("button");
    card.className = "roster-circle "+circle;
    card.title = en+" · 按入场特质、装备和脚本预计，点击筛选本省成员";
    card.append(Armory.emblem(CodexIcons.unit[en+" Master"]), element("strong",name));
    for (const [role,[label]] of Object.entries(circleRoles)) {
      const amount = element("b");
      amount.dataset.role = circle+role;
      counters[circle+role] = amount;
      const cell = element("span",label);
      cell.append(amount);
      card.append(cell);
    }
    card.onclick = () => {
      onlyCircle = onlyCircle === circle ? "" : circle;
      renderList(true);
    };
    card.dataset.circle = circle;
    ledger.append(card);
  }
  const pages = [
    {title:units.some(u => u.pretender) ? "神祇与编队" : "已编队",
      rows:units.filter(u => u.pretender || u.formed).sort((a,b) => Number(!!b.pretender) - Number(!!a.pretender))},
    {title:"未带兵指挥官", rows:units.filter(u => u.commander && !u.formed && !u.pretender)},
    {title:scout ? "估计兵力" : "未编队士兵", rows:units.filter(u => !u.commander && !u.formed)}
  ].filter(page => page.rows.length);
  let current = pages[0], updates = [];
  const results = {title:"全部匹配", rows:pages.flatMap(p => p.rows)};
  const views = [results,...pages];
  const has = u => selected.has(u.id);
  const count = rows => rows.filter(has).length;
  const label = u => (u.pretender ? "神祇 · " : "") + (u.uid == null ? "序 " + (u.id + 1) : "#" + u.uid);
  const index = new Map(units.map(u => [u, [
    u.name, u.unit, label(u), u.type, stateText(u), loadoutText(u, standard),
    u.mercenary ? "雇佣兵 mercenary mercenaries" : "",
    ordersByLeader.get(u.commander ? u.id : u.leader)?.title,
    ordersByLeader.get(u.commander ? u.id : u.leader)?.alias,
    ...(u.commander ? [stanceText(u), u.idle ? "无脚本" : "", ...(u.orders || []).map(a=>actionNames[a])] : []),
    ...roleDetails(u).map(r=>r.label+" "+r.en+" "+r.origin)
  ].join(" ").toLowerCase()]));
  function change(rows, include) {
    for (const u of rows) include ? selected.add(u.id) : selected.delete(u.id);
    refresh();
  }
  function refresh() {
    const local = circleCounts(units, selected);
    scope.textContent = fullArmy ? "全军" : "本省";
    if (fullArmy) scope.append(element("span","· "+(otherCount+1)+" 省"));
    scope.title = scope.disabled ? "本省预计入阵人数" : fullArmy ? "只统计本省" : "合计本方所有省份";
    for (const [key,amount] of Object.entries(counters)) {
      const n = local[key] || 0, more = fullArmy ? extra[key] || 0 : 0;
      amount.textContent = String(n+more);
      amount.title = fullArmy ? "本省 "+n+" · 援军 "+more : "本省 "+n;
    }
    for (const card of ledger.children) {
      const circle = card.dataset.circle;
      card.setAttribute("aria-pressed",String(onlyCircle === circle));
      card.classList.toggle("present",Object.keys(circleRoles).some(role =>
        local[circle+role] || (fullArmy && extra[circle+role])));
    }
    const blank = count(idle);
    clearIdle.disabled = !blank;
    clearIdle.textContent = "取消无脚本 · "+blank;
    const leaders = units.filter(u => has(u) && u.commander).length;
    const loose = units.filter(u => has(u) && !u.commander && !selected.has(u.leader)).length;
    id("roster-count").textContent = "已选 " + selected.size + " / " + units.length +
      "　指挥官 " + leaders + " · 士兵 " + (selected.size - leaders);
    id("roster-warning").textContent = !selected.size ? "请至少选择一个单位，或在主界面移除本省" :
      pick.formation && pick.formation.base!=="plan" && !leaders ? "推演的独立军至少需要一名指挥官" :
      autoAttack && !leaders ? "自动进攻需要至少一名指挥官，可从其他省份加入" :
      loose ? loose + " 名士兵没有随行指挥官，站位由游戏决定" : "";
    id("roster-apply").disabled = !selected.size || !!pick.formation && pick.formation.base!=="plan" && !leaders;
    for (const page of views) {
      page.button.setAttribute("aria-pressed", String(page === current));
      page.badge.textContent = count(page.matches) + " / " + page.matches.length;
    }
    for (const update of updates) update();
  }
  function checkbox(rows, title) {
    const input = element("input");
    input.type = "checkbox";
    input.setAttribute("aria-label", title);
    input.onchange = () => change(rows, input.checked);
    updates.push(() => {
      const n = count(rows);
      input.checked = n === rows.length;
      input.indeterminate = n > 0 && n < rows.length;
    });
    return input;
  }
  function toggleButton(rows, title) {
    const button = element("button");
    button.onclick = () => change(rows, count(rows) !== rows.length);
    updates.push(() => { button.textContent = (count(rows) === rows.length ? "取消" : "选中") + title; });
    return button;
  }
  function troopGroups(parent, rows) {
    const groups = new Map();
    for (const u of rows) {
      const k = u.slot + "/" + u.type + "/" + !!u.mercenary;
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(u);
    }
    for (const members of groups.values()) {
      const first = members[0], group = element("div"), row = element("div"), title = element("label");
      group.className = "roster-troops";
      row.className = "roster-line";
      const name = (first.slot ? squadLabel(pick,first.slot) + " · " : "") + first.unit;
      const troop = element("span");
      troop.append(Codex.unit(first.type, first.unit, name));
      appendRoles(troop, first);
      if (standard[first.type]?.length) {
        const arms = element("small","基础装备 · "+standard[first.type].join(" / "));
        arms.className = "roster-arms";
        troop.append(arms);
      }
      title.append(checkbox(members, name), troop);
      const hurt = members.filter(u=>u.state?.wounds.length).length;
      if (hurt) title.append(element("small", "伤病 "+hurt));
      else if (!members.some(u=>u.state)) title.append(element("small", "状态未知"));
      const quantity = element("input");
      quantity.type = "number";
      quantity.min = 0;
      quantity.max = members.length;
      quantity.setAttribute("aria-label", name + " 出战数量");
      quantity.onchange = () => {
        const n = Math.min(members.length, Math.max(0, Math.trunc(quantity.valueAsNumber || 0)));
        // Retain explicit choices first when increasing or reducing a count.
        const ordered = members.filter(has).concat(members.filter(u => !has(u)));
        ordered.forEach((u,i) => i < n ? selected.add(u.id) : selected.delete(u.id));
        refresh();
      };
      updates.push(() => { quantity.value = count(members); });
      row.append(title, quantity, element("small", "/ " + members.length));
      row.append(KeyUnits.star(pick, key, members));
      group.append(row);
      if (!scout || pick.formation || first.uid != null) {
        const button = element("button", "逐个选择"), people = element("div");
        button.setAttribute("aria-expanded", "false");
        people.className = "roster-members";
        people.hidden = true;
        function expand() {
          if (!people.childElementCount) {
            for (const u of members) {
              const person = element("span"), text = element("label");
              const detail = element("span");
              detail.append(Codex.unit(u.type, u.unit, label(u)), stateBadge(u));
              text.append(checkbox([u], name + " " + label(u)), detail);
              person.append(text, KeyUnits.star(pick, key, [u]));
              people.append(person);
            }
          }
          people.hidden = !people.hidden;
          button.setAttribute("aria-expanded", String(!people.hidden));
          button.textContent = people.hidden ? "逐个选择" : "收起名单";
        }
        button.onclick = () => { expand(); refresh(); };
        if (search.value.trim().startsWith("#")) expand();
        row.append(button);
        group.append(people);
      }
      parent.append(group);
    }
  }
  function renderList(findPage = false) {
    list.replaceChildren();
    list.scrollTop = 0;
    updates = [];
    const visible = [];
    const term = search.value.trim().toLowerCase();
    const filter = inventory.value;
    const matches = u => {
      if (onlyCircle && !u.roles?.[onlyCircle+"slave"] && !u.roles?.[onlyCircle+"master"]) return false;
      if (!index.get(u).includes(term) && !u.script?.some(n => Codex.spellName(n).toLowerCase().includes(term))) return false;
      if (!filter) return true;
      if (!u.loadout) return false;
      const items = u.loadout.items.length > 0, gems = Object.keys(u.loadout.gems).length > 0;
      return filter==="items" ? items : filter==="gems" ? gems : items || gems;
    };
    const selectedOrder = groups.get(order.value);
    const team = selectedOrder && turnOrderMatches(units, selectedOrder, matches);
    const filtering = !!(term || filter || onlyCircle || team);
    results.button.hidden = !filtering || pages.length === 1;
    if (findPage && !results.button.hidden) current = results;
    if (current === results && results.button.hidden) current = pages[0];
    const matchRow = team ? u => team.has(u) : matches;
    for (const page of pages) page.matches = filtering ? page.rows.filter(matchRow) : page.rows;
    results.matches = pages.flatMap(page => page.matches);
    orderActions.hidden = !team;
    if (team) {
      const rows = results.matches;
      const leaders = rows.filter(u => u.commander), troops = rows.filter(u => !u.commander);
      id("roster-order-title").textContent = selectedOrder.title;
      const add = id("roster-order-add"), remove = id("roster-order-remove"), only = id("roster-order-only");
      add.onclick = () => change(rows,true);
      remove.onclick = () => change(rows,false);
      only.onclick = () => { selected.clear(); change(rows,true); };
      updates.push(() => {
        const n = count(rows);
        id("roster-order-count").textContent = "已选 " + count(leaders) + " / " + leaders.length +
          " 将　" + count(troops) + " / " + troops.length + " 兵";
        add.disabled = n === rows.length;
        remove.disabled = !n;
        only.disabled = !rows.length || (n === rows.length && selected.size === n);
      });
    }
    const matched = new Set(current.matches);
    for (const page of views) {
      page.button.classList.toggle("no-matches", !page.matches.length);
    }
    if (current.rows.some(u => u.commander)) {
      const byLeader = new Map();
      for (const u of current.matches) {
        if (u.leader == null) continue;
        if (!byLeader.has(u.leader)) byLeader.set(u.leader, []);
        byLeader.get(u.leader).push(u);
      }
      for (const u of current.rows) {
        if (!u.commander) continue;
        const members = byLeader.get(u.id) || [];
        const includeLeader = matched.has(u);
        if (!includeLeader && !members.length) continue;
        if (includeLeader) visible.push(u);
        visible.push(...members);
        const group = element("div"), row = element("div"), title = element("label");
        group.className = "roster-team";
        group.dataset.uid = u.uid ?? "";
        row.className = "roster-line roster-leader";
        const name = u.name && u.name !== u.unit ? u.name + " · " + u.unit : u.unit;
        if (!includeLeader) {
          const leader=element("small","隶属 ");
          leader.append(Codex.unit(u.type,u.unit,name), " · " + label(u));
          row.append(leader);
          group.append(row);
          troopGroups(group, members);
          list.append(group);
          continue;
        }
        const link = Codex.unit(u.type, u.unit, "");
        const caption = element("span", u.unit);
        caption.className = "roster-caption";
        const identity = element("small");
        if (u.name && u.name !== u.unit) identity.append(element("span", u.name));
        identity.append(label(u));
        caption.append(identity);
        link.append(caption);
        title.append(checkbox([u], name + " " + label(u)), link);
        const head = element("div");
        head.className = "roster-person";
        head.append(title);
        const strategic = ordersByLeader.get(u.id);
        if (strategic) {
          const badge = element("button", strategic.short);
          badge.className = "roster-order-tag";
          badge.title = [strategic.title, strategic.alias].filter(Boolean).join(" · ");
          badge.setAttribute("aria-pressed", String(strategic === selectedOrder));
          badge.onclick = () => filterOrder(strategic === selectedOrder ? "" : strategic.key);
          head.append(badge);
        }
        head.append(stateBadge(u));
        appendRoles(head, u);
        head.append(KeyUnits.star(pick, key, [u]));
        if (members.length && (!filtering || team)) head.append(toggleButton([u, ...members], "整队"));
        row.append(head, personalOrders(u), loadoutStrip(u, itemNotes));
        group.append(row);
        troopGroups(group, members);
        list.append(group);
      }
      const loose = current.matches.filter(u => !u.commander && u.leader == null);
      visible.push(...loose);
      troopGroups(list, loose);
    } else {
      visible.push(...current.matches);
      troopGroups(list, visible);
    }
    const range = id("roster-range");
    range.replaceChildren();
    if (onlyCircle) {
      const cancel = element("button",circles[onlyCircle][0]+" ×");
      cancel.onclick = () => { onlyCircle = ""; renderList(true); };
      range.append(cancel);
    }
    if (visible.length) range.append(toggleButton(visible, "本页 · "+visible.length));
    else list.append(element("p", "本页没有匹配的单位"));
    refresh();
  }
  tabs.replaceChildren();
  search.value = "";
  search.oninput = () => renderList(true);
  inventory.hidden = !units.some(u => u.loadout);
  inventory.value = "";
  inventory.onchange = () => renderList(true);
  for (const page of views) {
    page.button = element("button", page.title);
    page.badge = element("span");
    page.button.append(page.badge);
    page.button.onclick = () => { current = page; renderList(); };
    tabs.append(page.button);
  }
  id("roster-all").onclick = () => change(units, true);
  id("roster-none").onclick = () => change(units, false);
  clearIdle.onclick = () => change(idle, false);
  const density = id("roster-density");
  density.onclick = () => {
    const top = Array.from(list.children).find(child => child.getBoundingClientRect().bottom > list.getBoundingClientRect().top);
    const compact = list.classList.toggle("compact");
    density.setAttribute("aria-pressed",String(compact));
    if (top) list.scrollTop += top.getBoundingClientRect().top-list.getBoundingClientRect().top;
  };
  id("roster-formed").disabled = !units.some(u => u.formed);
  id("roster-formed").onclick = () => {
    selected.clear();
    change(units.filter(u => u.formed), true);
  };
  id("roster-reset").onclick = () => {
    delete pick.selection;
    rosterDialog.close();
    refreshArmies();
  };
  id("roster-apply").onclick = () => {
    if (!selected.size) return;
    pick.selection = rosterSnapshot(key, units, selected);
    rosterDialog.close();
    refreshArmies();
  };
  renderList();
}
