"use strict";

const id = name => document.getElementById(name);
const canvas = id("map");
const context = canvas.getContext("2d");
const image = document.createElement("canvas");
const imageContext = image.getContext("2d");
const schools = { conj: "召唤", alt: "变化", evo: "塑能", cons: "构造", enc: "附魔", thau: "奇术", blood: "血系" };
const countryPalette = ["#bb5843","#54799d","#cc9849","#3a8982","#896593","#b76e39",
  "#8c994a","#b07a94","#5768a3","#a6486a","#83723b","#6babb9","#996350","#aa679f",
  "#54794e","#ab872e","#624d85","#8fc3a1"];
const styles = getComputedStyle(document.documentElement);
const selectionColors = Object.fromEntries(["player", "enemy"].map(side =>
  [side, styles.getPropertyValue(`--${side}-mark`).trim()]));
const unknownOwner = ["归属未确认", "#ad9875"];
const armies = {};
const selections = { player: [], enemy: [] };
let games = {}, info, plane, province, running = false;
let primary, opponent, opponentLoad = 0, changingSource = false;
const sideInfo = side => side === "enemy" && opponent ? opponent : primary;
function sourceIds() {
  return opponent ? {id:primary.id, enemy_id:opponent.id} : {id:primary.id};
}
let researchFocus = null;
let ownerColors = new Map();
let flagNations = new Set();
const flagImages = new Map();
let turnLoad = 0, planeLoad = 0;
let view = { x: 0, y: 0, scale: 1 };
let pointer = null;
let activeBattle = null, eventOffset = 0, timelineLoad = 0;
const pathKeys = ["root", "engine", "output"];
const pathButtons = [...document.querySelectorAll("[data-pick]")];
let capabilities = {}, activeTask = null;
let paths, defaultRoot, pickedGame = "", pathBusy = false;
const number = new Intl.NumberFormat("zh-CN");
const percent = new Intl.NumberFormat("zh-CN", {style: "percent", maximumFractionDigits: 2});

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function status(text) {
  id("status").textContent = text;
}

function showEmpty(text) {
  id("empty").textContent = text;
  id("empty").hidden = false;
}

function options(select, values, placeholder) {
  select.replaceChildren();
  if (placeholder !== undefined) select.add(new Option(placeholder, ""));
  for (const [value, title] of values) select.add(new Option(title, value));
}

function on(node, name, callback) {
  node.addEventListener(name, event => {
    Promise.resolve().then(() => callback(event)).catch(error => status(error.message));
  });
}

// All view controls forward to the same state used by request() and readTurn().
const motion = matchMedia("(prefers-reduced-motion: reduce)");
function animateIn(node, frames, duration = 360) {
  if (!motion.matches && node?.animate) node.animate(frames, {duration, easing:"cubic-bezier(.2,.72,.26,1)"});
}
function drawLibrary() {
  const list = id("campaigns");
  list.replaceChildren();
  const filter = id("filter-games").value.trim().toLowerCase();
  for (const [name, files] of Object.entries(games)) {
    if (!name.toLowerCase().includes(filter)) continue;
    const button = element("button");
    button.title = name;
    const banner = element("span");
    banner.className = "sigil";
    const icon = document.createElementNS("http://www.w3.org/2000/svg","svg");
    const glyph = document.createElementNS(icon.namespaceURI,"use");
    glyph.setAttribute("href", "#banner");
    icon.append(glyph);
    icon.classList.add("icon");
    banner.append(icon);
    const title = element("span");
    title.append(element("strong", name), element("small", files.length > 1 ? files.length + " 个回合文件" : files[0]));
    if (name.length >= 17) title.firstElementChild.className = "long-name";
    button.append(banner, title, element("span","›"));
    on(button, "click", () => {
      id("game").value = name;
      window.scrollTo({top:0,behavior:"instant"});
      return chooseGame();
    });
    list.append(button);
  }
  if (archivedGames.size && !filter) {
    const entry = element("button");
    const icon = id("open-archive").querySelector("svg").cloneNode(true);
    const title = element("span");
    title.append(element("strong","回合备份"), element("small", archivedGames.size + " 份历史回合"));
    entry.append(icon,title,element("span","›"));
    on(entry, "click", async () => {
      await openArchive();
      if (id("archive-dialog").open) id("view-turns").click();
    });
    list.append(entry);
  }
  if (!list.children.length) list.append(element("p",Object.keys(games).length ?
    "没有匹配的存档" : "未找到存档，请检查「路径设置」"));
}
function showLibrary(show) {
  document.body.classList.toggle("welcome", show);
  document.title = show ? "选择战役" : id("game").selectedOptions[0].text + " · 战场";
  id("chapter").textContent = "";
  if (show) {
    if (!running) status("共 " + Object.keys(games).length + " 局战役");
    id("filter-games").value = "";
    drawLibrary();
  }
}
on(id("filter-games"),"input",drawLibrary);

// The six positive poles are on the right, in the same order as the game.
const scalePoles = {
  turmoil:["秩序","动乱"], sloth:["生产","懒惰"], cold:["炎热","严寒"],
  death:["生长","死亡"], misfortune:["幸运","厄运"], drain:["魔法","枯竭"]
};
function scaleText(key, value) {
  return value === 0 ? "中性" : scalePoles[key][Number(value > 0)] + " " + Math.abs(value);
}
function dominionText(settings, names = info?.nations) {
  const value = settings?.dominion, nation = settings?.dominion_nation;
  if (value === undefined) return "默认";
  if (nation) return (names?.[nation] ?? "国家 "+nation) + " 神域 " + value;
  return value === 0 ? "无神域" : (value > 0 ? "我方" : "敌方") + "神域 " + Math.abs(value);
}
// Dominions 6 Modding Manual, Poptypes (p. 62). These identify local
// populations, not fixed army lists. Mods can change the actual defenders.
const populationTypes = {
  25:"蛮族",26:"骑马部族",27:"民兵、弓手、重步兵",28:"民兵、弓手、重步兵",29:"民兵、弓手、重步兵",
  30:"民兵、长弓手、骑士",31:"特里同人",32:"轻步兵、重步兵、弩手",33:"轻步兵、重步兵、弩手",
  34:"猛禽人",35:"投石手",36:"蜥蜴人",37:"林民",38:"霍伯格人",39:"民兵、弓手、轻步兵",
  40:"水晶亚马逊",41:"石榴石亚马逊",42:"翡翠亚马逊",43:"缟玛瑙亚马逊",44:"穴居巨人",
  45:"特里同人、鲨鱼骑士",46:"琥珀氏族特里同人",47:"弩手、重骑兵",
  48:"民兵、轻步兵、重步兵",49:"民兵、轻步兵、重步兵",50:"民兵、轻步兵、重步兵",
  51:"民兵、轻骑兵、重骑兵",52:"民兵、轻骑兵、重骑兵",53:"民兵、轻骑兵、重骑兵",
  54:"重步兵、重骑兵",55:"重步兵、重骑兵",56:"重步兵、重骑兵",57:"蹒跚者",
  58:"轻步兵、重步兵、弩手",59:"民兵、轻步兵、弓手",60:"民兵、轻步兵、弓手",
  61:"瓦提、巨魔",62:"鹿部族",63:"特里同人",64:"特里同人",65:"鱼人",66:"瓦提",
  67:"瓦提、矮人铁匠",68:"投石手、重步兵、战象",69:"阿斯梅格",70:"瓦提、黑精灵",71:"巨魔",
  72:"人鱼",73:"特里同人、特里同骑士",74:"轻步兵、轻骑兵、具装骑兵",
  75:"晚期霍伯格人",76:"早期霍伯格人",77:"阿塔维猿人",78:"狼部族",79:"熊部族",80:"狮部族",
  81:"苍白者",82:"美洲豹部族",83:"蟾蜍部族",84:"穴居人",85:"河童",86:"化物",87:"化物",
  88:"小鬼",89:"菲尔博格人",90:"龟部族特里同人",91:"鲨部族特里同人",92:"鲨部族、鲨鱼骑手",
  93:"蝙蝠人",94:"熔岩之子",95:"鱼人、萨满",96:"骨部族",97:"海妖 Merrow",98:"库鲁鲁",
  99:"青铜重装矛兵",100:"青铜重步兵",101:"青铜重骑兵、重步兵",102:"青铜重装枪兵",
  103:"犬首人",104:"贝克里德人",105:"湿地人",106:"枢纽"
};
function poptypeText(value) {
  return value == null ? "默认" : value + " · " + (populationTypes[value] ?? "自定义人口");
}
function pdText(value) {
  return value == null ? "默认" : value === 0 ? "不参战" : value+" 级";
}
function conditionsText(settings, names) {
  const items = [];
  if (settings?.pd !== undefined) items.push("省防 "+pdText(settings.pd));
  if (settings?.poptype !== undefined) items.push("人口 "+poptypeText(settings.poptype));
  if (settings?.dominion !== undefined) items.push(dominionText(settings,names));
  for (const key of Object.keys(scalePoles)) {
    const value = settings?.[key];
    if (value !== undefined) items.push(value === 0 ? scalePoles[key][0]+" 0" : scaleText(key,value));
  }
  return items.join(" · ") || "游戏默认";
}

const terrainLabels = Object.fromEntries([...id("terrain").options].map(o=>[o.value,o.text]));
terrainLabels.freshwater = "淡水";
function terrainText(key) {
  return key.split("+").map(part=>terrainLabels[part] ?? part).join("、");
}

const fieldConditions = (() => {
  const side = id("dominion-side"), strength = id("dominion-strength");
  const source = id("condition-source"), restore = id("restore-source");
  const terrain = id("terrain"), restoreTerrain = id("restore-terrain");
  const usePD = id("pd-enabled"), pd = id("pd-level"), pop = id("poptype"), restorePD = id("restore-pd");
  const pdEdits = new Set();
  options(pop,Object.keys(populationTypes).map(k=>[k,poptypeText(k)]),"游戏默认");
  const edited = new Set();
  let chosen = null, origin = null, gameDefaults = false, manualTerrain = null;
  options(strength, Array.from({length:10},(_,i)=>[i+1,i+1]),"—");
  strength.options[0].disabled = true;
  const rows = {};
  function candidates() {
    if (!info) return [];
    // The enemy replay is authoritative even if the simulated attack is reversed.
    const reports = selections.enemy.filter(p=>p.kind === "battle");
    if (reports.length) return reports.map(p=>({
      key:"battle/"+p.province+"/"+p.seed, field:p.field,
      terrain:p.terrain ?? sideInfo("enemy").provinces[p.province]?.terrain,
      label:"省 "+p.province+" · 战报 "+(p.number ?? p.seq+1)+" 开战时"
    }));
    const defender = id("attacker").value === "player" ? "enemy" : "player";
    return selections[defender].map(p=>({
      key:defender+"/"+p.province,
      field:(p.kind === "own" ? p.field : null) ?? sideInfo(defender).provinces[p.province]?.field,
      terrain:(p.kind === "own" ? p.terrain : null) ?? sideInfo(defender).provinces[p.province]?.terrain,
      label:"省 "+p.province+" · 防守方现况"
    }));
  }
  function syncTerrain() {
    const inherited = origin?.terrain;
    const key = manualTerrain ?? inherited ?? "plains";
    // A compound terrain is selectable while it belongs to the source.
    for (const option of terrain.querySelectorAll("[data-composite]")) {
      if (option.value !== inherited && option.value !== key) option.remove();
    }
    if (inherited && ![...terrain.options].some(o=>o.value === inherited)) {
      const option = new Option(terrainText(inherited),inherited);
      option.dataset.composite = "";
      terrain.add(option,0);
    }
    terrain.value = key;
    terrain.title = terrainText(key);
    terrain.classList.toggle("edited",manualTerrain !== null);
    restoreTerrain.hidden = !inherited;
    restoreTerrain.disabled = manualTerrain === null;
    restoreTerrain.textContent = manualTerrain === null ? "自动" : "还原";
    restoreTerrain.title = inherited ? origin.label+" · "+terrainText(inherited) : "";
  }
  function inheritPD() {
    const field = origin?.field;
    if (!pdEdits.has("pd")) {
      pd.value = field?.pd ?? "";
      usePD.checked = field?.pd !== 0;
    }
    const type = field?.poptype;
    if (type && !populationTypes[type] && ![...pop.options].some(o=>o.value === String(type))) {
      pop.add(new Option(poptypeText(type),String(type)));
    }
    if (!pdEdits.has("poptype")) pop.value = type ?? "";
    for (const option of [...pop.options]) {
      if (option.value && !populationTypes[option.value] && !option.selected && Number(option.value) !== type) {
        option.remove();
      }
    }
  }
  function readPD() {
    const values = {};
    if (!usePD.checked) values.pd = 0;
    else if (!pd.validity.valid) throw new Error("省防等级须为 0–125 的整数");
    else if (pd.value !== "") values.pd = pd.valueAsNumber;
    if (pop.value) values.poptype = Number(pop.value);
    return values;
  }
  function syncPD() {
    pd.disabled = !usePD.checked;
    pd.classList.toggle("edited",pdEdits.has("pd"));
    pop.classList.toggle("edited",pdEdits.has("poptype"));
    pop.title = pop.selectedOptions[0]?.text ?? "";
    restorePD.disabled = !pdEdits.size;
    restorePD.textContent = pdEdits.size ? "还原" : origin?.field?.pd != null ? "自动" : "默认";
    restorePD.title = "省防 "+pdText(origin?.field?.pd)+" · 人口 "+poptypeText(origin?.field?.poptype);
  }
  function refresh() {
    if (!info) {
      edited.clear();
      pdEdits.clear();
      manualTerrain = null;
    }
    const sources = candidates();
    if (!sources.some(s=>s.key === chosen)) chosen = null;
    const next = sources.find(s=>s.key === chosen) ?? sources.find(s=>s.field) ?? sources[0];
    // Clearing the entire form only opts out for this source. Individual
    // manual edits follow the user when they switch to a different province.
    if (origin?.key !== next?.key) gameDefaults = false;
    origin = next;
    source.closest(".condition-origin").hidden = !origin;
    options(source,sources.map(s=>[s.key,s.label+(s.terrain ? " · "+terrainText(s.terrain) : "")]));
    source.disabled = sources.length < 2;
    source.value = origin?.key ?? "";
    source.title = source.selectedOptions[0]?.text ?? "";
    syncTerrain();
    inheritPD();
    const field = gameDefaults ? null : origin?.field, nation = field?.dominion_nation;
    const allied = Number(armies.player.nation.value), hostile = Number(armies.enemy.nation.value);
    const third = nation && nation !== allied && nation !== hostile;
    const old = side.querySelector("[data-third]");
    if (old && (!third || old.value !== String(nation))) {
      if (old.selected) edited.delete("dominion");
      old.remove();
    }
    if (third && !side.querySelector("[data-third]")) {
      const option = new Option(info.nations[nation] ?? "国家 "+nation, String(nation));
      option.dataset.third = "";
      side.add(option);
    }
    if (!edited.has("dominion")) {
      side.value = !field ? "" : !field.dominion ? "none" :
        third ? String(nation) : nation === allied ? "player" : "enemy";
      strength.value = field?.dominion || "";
    }
    for (const [key,{select}] of Object.entries(rows)) {
      if (!edited.has(key)) select.value = field?.[key] ?? "";
    }
    sync();
  }
  function read() {
    const values = {};
    if (side.value) {
      values.dominion = side.value === "none" ? 0 :
        Number(strength.value) * (side.value === "enemy" ? -1 : 1);
      if (side.selectedOptions[0].hasAttribute("data-third")) values.dominion_nation = Number(side.value);
    }
    for (const [key,{select}] of Object.entries(rows)) {
      if (select.value !== "") values[key] = Number(select.value);
    }
    return values;
  }
  function sync() {
    syncPD();
    strength.disabled = !side.value || side.value === "none";
    strength.value = strength.disabled ? "" : strength.value || "1";
    const values = read();
    for (const control of [side,strength]) control.classList.toggle("edited",edited.has("dominion"));
    for (const [key,{track,select}] of Object.entries(rows)) {
      const v = values[key];
      select.classList.toggle("manual",v !== undefined);
      select.classList.toggle("edited",edited.has(key));
      for (const tick of track.children) {
        const n = Number(tick.value);
        tick.classList.toggle("lit",n !== 0 && n*v > 0 && Math.abs(n) <= Math.abs(v));
        tick.classList.toggle("tip",n === v);
      }
    }
    const summary = id("condition-summary");
    const parts = [];
    if ("dominion" in values) parts.push(dominionText(values));
    const count = Object.keys(scalePoles).filter(k=>k in values).length;
    if (origin && !gameDefaults) parts.push(!origin.field ? "无记录" : edited.size ? "已改 "+edited.size+" 项" :
      origin.key.startsWith("battle/") ? "战报" : "现况");
    else if (count) parts.push("天平 "+count+"/6");
    summary.textContent = parts.join(" · ") || "游戏默认";
    summary.title = conditionsText(values);
    id("conditions").classList.toggle("manual",!!parts.length);
    restore.disabled = !(origin?.field && (edited.size || gameDefaults || pdEdits.size) || origin?.terrain && manualTerrain);
    restore.title = [origin?.terrain && terrainText(origin.terrain),
      origin?.field && conditionsText(origin.field)].filter(Boolean).join(" · ");
    id("reset-conditions").disabled = !Object.keys(values).length;
    id("condition-drift").hidden = !Object.keys(values).length || id("mode").value !== "prebattle";
  }
  function edit(key) {
    edited.add(key);
    sync();
  }
  for (const [key,[left,right]] of Object.entries(scalePoles)) {
    const row = element("div"), track = element("div"), select = element("select");
    row.className = "scale-row";
    track.className = "scale-track";
    select.id = "scale-" + key;
    select.setAttribute("aria-label", left + "与" + right);
    select.add(new Option("默认",""));
    for (let i=-5;i<=5;i++) {
      const tick = element("button");
      tick.type = "button";
      tick.tabIndex = -1; // The adjacent select offers all positions by keyboard.
      tick.value = String(i);
      tick.title = scaleText(key,i);
      tick.setAttribute("aria-label",left+"与"+right+" · "+tick.title);
      tick.addEventListener("click",()=>{select.value = tick.value; edit(key);});
      track.append(tick);
      select.add(new Option(tick.title,tick.value));
    }
    select.addEventListener("change",()=>edit(key));
    row.append(element("span",left),track,element("span",right),select);
    id("scales").append(row);
    rows[key] = {select,track};
  }
  side.addEventListener("change",()=>edit("dominion"));
  strength.addEventListener("change",()=>edit("dominion"));
  source.addEventListener("change",()=>{chosen = source.value; refresh();});
  usePD.addEventListener("change",()=>{
    if (usePD.checked && pd.valueAsNumber === 0) pd.value = "1";
    pdEdits.add("pd");
    sync();
  });
  pd.addEventListener("input",()=>{pdEdits.add("pd"); sync();});
  pd.addEventListener("change",()=>{
    if (pd.valueAsNumber === 0) usePD.checked = false;
    pdEdits.add("pd");
    sync();
  });
  pop.addEventListener("change",()=>{pdEdits.add("poptype"); sync();});
  restorePD.addEventListener("click",()=>{pdEdits.clear(); inheritPD(); sync();});
  terrain.addEventListener("change",()=>{
    manualTerrain = terrain.value === origin?.terrain ? null : terrain.value;
    syncTerrain();
    sync();
  });
  restoreTerrain.addEventListener("click",()=>{manualTerrain = null; syncTerrain(); sync();});
  restore.addEventListener("click",()=>{
    if (origin?.field) {edited.clear(); pdEdits.clear(); gameDefaults = false;}
    manualTerrain = null;
    refresh();
  });
  id("conditions").addEventListener("toggle",event=>{
    const panel = event.currentTarget;
    if (panel.open) panel.scrollIntoView({block:"nearest",behavior:motion.matches ? "instant" : "smooth"});
  });
  id("neutral-scales").addEventListener("click",()=>{
    for (const [key,{select}] of Object.entries(rows)) {
      select.value = "0";
      edited.add(key);
    }
    sync();
  });
  id("reset-conditions").addEventListener("click",()=>{
    edited.clear();
    gameDefaults = !!origin?.field;
    refresh();
  });
  return {read:()=>({...read(),...readPD()}),sync,refresh};
})();

function syncModes() {
  const mode = id("mode").value;
  id("count-group").hidden = mode !== "batch";
  id("capture-group").hidden = !capabilities.combat_capture || mode === "prebattle";
  fieldConditions.sync();
  for (const button of id("modes").children) {
    button.setAttribute("aria-pressed",String(button.value === mode));
  }
}
for (const option of id("mode").options) {
  const button = element("button", option.text);
  button.value = option.value;
  on(button,"click",() => {
    id("mode").value = option.value;
    id("mode").dispatchEvent(new Event("change"));
  });
  id("modes").append(button);
}
syncModes();

function assignRoles() {
  for (const [side,panel] of Object.entries(armies)) {
    const role = panel.list.closest("fieldset").querySelector(".role");
    role.textContent = side === id("attacker").value ? "进攻" : "防守";
  }
  fieldConditions.refresh();
}
on(id("attacker"),"change",assignRoles);
function zoomAt(x, y, factor) {
  if (!plane) return;
  const minimum = Math.min(.05,canvas.clientWidth/plane.width,canvas.clientHeight/plane.height);
  const target = Math.max(minimum, Math.min(4, view.scale * factor));
  const ratio = target / view.scale;
  view.x = x - (x - view.x) * ratio;
  view.y = y - (y - view.y) * ratio;
  view.scale = target;
  render();
}
for (const [key,factor] of [["zoom-in",1.35],["zoom-out",1/1.35]]) {
  on(id(key),"click",() => zoomAt(canvas.clientWidth/2,canvas.clientHeight/2,factor));
}
function markProvince() {
  const ring = id("focus-ring");
  const anchor = plane && province != null && plane.anchors[province-plane.first];
  if (!anchor) delete ring.dataset.index;
  ring.hidden = !anchor;
  if (!anchor) return;
  ring.style.left = view.x + (anchor[0]+.5)*view.scale + "px";
  ring.style.top = view.y + (anchor[1]+.5)*view.scale + "px";
  if (ring.dataset.index !== String(province)) {
    ring.dataset.index = province;
    animateIn(ring, [{scale:2.4,opacity:0,rotate:"-55deg"},{scale:1,opacity:1,rotate:"0deg"}],440);
    animateIn(id("sources"),[{opacity:.25,translate:"0 6px"},{opacity:1,translate:"0"}]);
  }
}
const reportsObserver = new IntersectionObserver(([entry]) => {
  document.body.classList.toggle("reviewing",entry.isIntersecting);
},{rootMargin:"-70px 0px -38% 0px"});
reportsObserver.observe(id("reports"));
for (let i=0;i<36;i++) {
  const mote = element("i");
  mote.style.left = 5+Math.random()*90+"%";
  mote.style.animationDelay = -10*Math.random()+"s";
  mote.style.animationDuration = 5+Math.random()*5+"s";
  id("embers").append(mote);
}

for (const [side, label] of [["player", "我方"], ["enemy", "敌方"]]) {
  const field = id("army").content.firstElementChild.cloneNode(true);
  field.classList.add(side);
  const flag = element("img");
  flag.className = "army-flag";
  flag.alt = "";
  flag.hidden = true;
  field.querySelector("legend").append(flag, label);
  const nation = field.querySelector(".nation");
  const list = field.querySelector(".picks");
  const inputs = {};
  for (const [name, title] of Object.entries(schools)) {
    const labelNode = element("label", title);
    const input = element("input");
    input.type = "number";
    input.placeholder = "–";
    input.min = 0;
    input.max = 9;
    input.setAttribute("aria-label", label + title);
    labelNode.append(input);
    field.querySelector(".research").append(labelNode);
    inputs[name] = input;
  }
  const panel = { side, nation, list, inputs, label, circles:field.querySelector(".army-circles"), source: field.querySelector(".research-source"),
    state: [...field.querySelectorAll("[data-state]")],
    god: field.querySelector(".god-link"),
    compare: field.querySelector(".research-compare"),
    restore: field.querySelector(".restore-research"), edits: new Map() };
  armies[side] = panel;
  on(nation, "change", () => {
    fillResearch(panel);
    fieldConditions.refresh();
    if (!panel.compare.disabled) researchFocus = Number(nation.value);
    refreshProvince();
  });
  on(panel.compare, "click", async () => {
    await switchMap(side);
    openResearch(Number(nation.value));
  });
  on(panel.god, "click", async () => {
    await switchMap(side);
    openGods(Number(nation.value));
  });
  on(field.querySelector(".research"), "input", () => syncResearch(panel));
  on(panel.restore, "click", () => {
    panel.edits.delete(nation.value);
    fillResearch(panel);
  });
  on(field.querySelector(".all-six"), "click", () => {
    for (const input of Object.values(inputs)) input.value = 6;
    syncResearch(panel);
  });
  id("armies").append(field);
}

assignRoles();

function fillResearch(panel) {
  const info = sideInfo(panel.side);
  panel.god.disabled = !info?.designs?.[panel.nation.value];
  panel.god.title = panel.god.disabled ? "暂无神祇记录" : nationLabel(panel.nation.value) + " · 神祇与祝福";
  panel.compare.disabled = !info?.participants.includes(Number(panel.nation.value));
  panel.compare.title = panel.compare.disabled ? "请选择本局国家" : "在诸国科研中查看" + nationLabel(panel.nation.value);
  const flag = panel.nation.closest("fieldset").querySelector(".army-flag");
  flag.hidden = !info || !flagNations.has(Number(panel.nation.value));
  if (!flag.hidden) flag.src = "flags/" + Number(panel.nation.value) + ".png";
  const values = panel.edits.get(panel.nation.value) ?? info?.research?.[panel.nation.value]?.levels;
  for (const [school, input] of Object.entries(panel.inputs)) {
    input.value = values?.[school] ?? "";
  }
  syncResearch(panel);
}

function syncResearch(panel) {
  const info = sideInfo(panel.side);
  const nation = panel.nation.value;
  const profile = info?.research?.[nation];
  const origin = profile?.source === "replay" ? "战斗回放" : "国家存档";
  const values = {};
  let changed = 0;
  for (const [school, input] of Object.entries(panel.inputs)) {
    const original = profile?.levels[school] ?? "";
    const edited = input.value !== String(original) || input.validity.badInput;
    input.classList.toggle("edited", edited);
    input.title = profile ? `${origin} · ${schools[school]} ${original} 级` : "";
    if (edited) changed++;
    values[school] = input.value;
  }
  // Keep each side's drafts only for the currently loaded turn.
  if (changed && nation) panel.edits.set(nation, values);
  else panel.edits.delete(nation);
  panel.restore.disabled = !changed;
  panel.restore.textContent = profile ? "还原" : "清空";
  panel.restore.title = profile ? `恢复${origin}中的七系等级` : "清空本方科研设置";
  panel.source.classList.toggle("edited", changed > 0);
  panel.source.title = profile ? `${profile.file} · 第 ${info.turn} 回合 · ${origin}` : "";
  panel.source.textContent = profile ?
    `${origin} · ${changed ? "已改 " + changed + " 项" : "第 " + info.turn + " 回合"}` :
    changed ? "手动设置" : nation ? "无记录" : "";
}

function clearMap(message) {
  id("open-research").disabled = true;
  id("open-gods").disabled = true;
  researchFocus = null;
  plane = null;
  province = null;
  id("planes").disabled = true;
  id("province-id").disabled = id("locate").disabled = true;
  id("province-id").value = "";
  id("province-id").setCustomValidity("");
  id("fit").disabled = true;
  id("map-view").disabled = true;
  id("map-key").hidden = true;
  id("force-key").hidden = true;
  render();
  showEmpty(message);
}

// Keep live save names and archived turn IDs in separate namespaces. A slash
// cannot occur in a save folder name, even when a snapshot shares that name.
const archivedGames = new Map();
const backupKey = row => "/" + row.id;
function sourceFiles(key, preferred) {
  const backup = archivedGames.get(key);
  if (!backup) return games[key] ?? [];
  if (preferred && !backup.files.includes(preferred)) return [...backup.files,preferred];
  return backup.files;
}
const sourceLabel = src => src.game + " · 第 " + src.turn + " 回合" + (src.snapshot ? "备份" : "");

function backupOptions(entries, output) {
  if (output !== paths.output) return;
  const rows = [...entries].sort((a,b) => a.game.localeCompare(b.game) || b.turn-a.turn || b.time-a.time);
  const previous = new Map(archivedGames);
  archivedGames.clear();
  for (const row of rows) {
    const key = backupKey(row);
    archivedGames.set(key, {...row, output, files:previous.get(key)?.files ?? [row.file]});
  }
  for (const select of [id("game"), id("opponent-game")]) {
    const key = select.value;
    select.querySelector("optgroup")?.remove();
    select.querySelector("option[data-missing]")?.remove();
    if (archivedGames.size) {
      const group = element("optgroup");
      group.label = "回合备份";
      for (const [value,row] of archivedGames) {
        group.append(new Option("备份 " + row.turn + " · " + row.game, value));
      }
      select.append(group);
    }
    // Do not silently switch a loaded source if the user moves a backup.
    if (key.startsWith("/") && !archivedGames.has(key)) {
      const missing = new Option("备份已移走", key);
      missing.dataset.missing = "true";
      missing.disabled = true;
      select.add(missing);
    }
    select.value = key;
  }
  id("game").disabled = id("game").options.length <= 1;
}

async function readGames(preferred, nextPaths = paths, preferredTurn = null) {
  const [live, shelf] = await Promise.allSettled([
    api("games", {root:nextPaths.root}), api("turn-backups", {output:nextPaths.output})
  ]);
  const backups = shelf.value?.entries ?? [];
  if (live.status === "rejected" && !backups.length) throw live.reason;
  paths = nextPaths;
  ++turnLoad;
  info = primary = opponent = null;
  ++opponentLoad;
  changingSource = false;
  id("opponent-turn").hidden = true;
  selections.player = [];
  selections.enemy = [];
  games = live.value ?? {};
  archivedGames.clear();
  const names = Object.keys(games);
  options(id("opponent-game"), names.map(name => [name, name]), "与我方相同");
  options(id("game"), names.map(name => [name, name]), names.length ? `选择存档（${names.length} 局）` : "选择存档");
  backupOptions(backups, paths.output);
  options(id("turn"), [], "选择回合");
  id("turn").disabled = true;
  clearMap("选择战役");
  refreshArmies();
  const selected = names.includes(preferred) || archivedGames.has(preferred) ? preferred :
    names.length === 1 && !preferred?.startsWith("/") ? names[0] : "";
  showLibrary(!selected);
  if (selected) {
    id("game").value = selected;
    await chooseGame(preferredTurn);
  } else if (preferred?.startsWith("/")) status("找不到原回合备份，请重新选择");
  if (shelf.status === "rejected") status("回合备份目录读取失败 · " + shelf.reason.message);
}

async function chooseGame(preferredTurn = null) {
  const key = id("game").value;
  const turns = sourceFiles(key, preferredTurn);
  options(id("turn"), turns.map(name => [name, name]), turns.length ? undefined : "选择回合");
  if (turns.includes(preferredTurn)) id("turn").value = preferredTurn;
  id("turn").disabled = !turns.length;
  await readTurn();
}

function syncViewFiles(src, select) {
  if (!src.snapshot) return;
  const backup = archivedGames.get(src.sourceKey);
  if (!backup) return;
  backup.files = src.files;
  options(select, src.files.map(name => [name,name]));
  select.value = src.filename;
}

async function useBackup(side, row, file, target) {
  const key = backupKey(row), backup = archivedGames.get(key);
  if (!backup) throw new Error("回合备份不可用，请刷新目录");
  const src = side === "player" ? primary : opponent;
  if (src?.sourceKey === key && src.filename === file) {
    await switchMap(side);
  } else if (side === "player") {
    id("game").value = key;
    await chooseGame(file);
  } else {
    id("opponent-game").value = key;
    opponentFiles(key, file);
    await readOpponent();
  }
  if (!info || info.sourceKey !== key || info.filename !== file || !plane) return;
  id("workspace").scrollIntoView({block:"start",behavior:"instant"});
  if (target) {
    id("province-id").value = target;
    id("province-search").requestSubmit();
  }
}

async function readTurn() {
  const request = ++turnLoad;
  const key = id("game").value, turn = id("turn").value;
  const game = archivedGames.get(key)?.game ?? key;
  showLibrary(!key);
  // If both armies shared a map, pin an already selected enemy to its
  // original source when the player changes to or from a historical turn.
  if (key && primary && !opponent && selections.enemy.length &&
      (primary.snapshot || archivedGames.has(key)) && primary.sourceKey !== key) {
    opponent = primary;
    id("opponent-game").value = opponent.sourceKey;
    opponentFiles(opponent.sourceKey, opponent.filename);
  }
  ++opponentLoad;
  if (changingSource) {
    id("opponent-game").value = opponent?.sourceKey ?? "";
    opponentFiles(opponent?.sourceKey, opponent?.filename);
  }
  changingSource = false;
  info = primary = null;
  selections.player = [];
  if (!opponent) selections.enemy = [];
  clearMap(game && turn ? "正在读取省份地图…" : "选择战役");
  refreshArmies();
  if (!game || !turn) {
    window.scrollTo({top:0,behavior:"instant"});
    return;
  }
  if (!running) status("正在读取 " + game + " · " + turn);
  try {
    const loaded = await inspectTurn(key,turn,opponent?.id);
    if (request !== turnLoad) return;
    info = primary = loaded;
    syncViewFiles(primary, id("turn"));
    researchFocus = info.nation;
    id("open-research").disabled = false;
    id("open-gods").disabled = !Object.keys(info.designs ?? {}).length;
    ownerColors = countryColors(loaded.provinces);
    if (!info.snapshot) localStorage.setItem("dom6.game", game);
    const nations = Object.entries(info.nations).map(([id, name]) => [id, `${id} · ${name}`]);
    for (const [side, panel] of Object.entries(armies)) {
      if (side === "enemy" && opponent) continue;
      options(panel.nation, nations, "选择国家");
      panel.nation.value = side === "player" ? String(info.nation) : "";
      panel.nation.disabled = false;
      fillResearch(panel);
    }
    refreshArmies();
    options(id("planes"), info.planes.map((p, index) => [index, p.title]));
    if (info.map_error) {
      showEmpty(info.map_error);
      status("仅科研数据可用");
      return;
    }
    id("planes").disabled = false;
    await readPlane();
    if (request === turnLoad && primary === info) status(sourceLabel(info) + " · " + nationLabel(info.nation));
  } catch (error) {
    if (request === turnLoad) {
      showEmpty(error.message);
      status(error.message);
    }
  }
}

function syncCampaigns() {
  id("chapter").textContent = info ? "第 " + info.turn + " 回合" : "";
  id("map-campaigns").hidden = !opponent || !primary;
  if (!opponent || !primary) return;
  for (const [side, panel] of Object.entries(armies)) {
    const button = id(side+"-map"), src = sideInfo(side);
    button.textContent = panel.label + " · " + sourceLabel(src);
    button.title = sourceLabel(src) + " · " + src.filename;
    button.setAttribute("aria-pressed", String(src === info));
  }
}

async function switchMap(side) {
  const target = sideInfo(side);
  if (!target || !primary) return;
  if (target === info && plane) {
    refreshArmies();
    return;
  }
  if (info && plane) {
    info.mapView = {plane:id("planes").value, province, scale:view.scale,
      x:view.x - canvas.clientWidth/2, y:view.y - canvas.clientHeight/2};
  }
  info = target;
  clearMap("正在读取省份地图…");
  refreshArmies();
  researchFocus = info.nation;
  id("open-research").disabled = false;
  id("open-gods").disabled = !Object.keys(info.designs ?? {}).length;
  ownerColors = countryColors(info.provinces);
  options(id("planes"), info.planes.map((p, index) => [index, p.title]));
  id("planes").value = info.mapView?.plane ?? "0";
  if (info.map_error) return showEmpty(info.map_error);
  id("planes").disabled = false;
  await readPlane(info.mapView);
  if (target === info) status(sourceLabel(info) + " · " + nationLabel(info.nation));
}

function opponentFiles(game, turn) {
  const select = id("opponent-turn");
  options(select, sourceFiles(game, turn).map(name => [name, name]));
  select.hidden = !game;
  if (turn) select.value = turn;
}

async function readOpponent() {
  const version = ++opponentLoad;
  const game = id("opponent-game").value, turn = id("opponent-turn").value;
  if (!primary) return;
  changingSource = true;
  refreshArmies();
  let loaded;
  try {
    if (game) {
      status("正在读取敌方存档 · " + (archivedGames.get(game)?.game ?? game));
      loaded = await inspectTurn(game,turn,primary.id);
      if (loaded.map_error) throw new Error(loaded.map_error);
    }
  } catch (error) {
    if (version !== opponentLoad) return;
    id("opponent-game").value = opponent?.sourceKey ?? "";
    opponentFiles(opponent?.sourceKey, opponent?.filename);
    throw error;
  } finally {
    if (version === opponentLoad) {
      changingSource = false;
      refreshArmies();
    }
  }
  if (version !== opponentLoad) return;
  opponent = loaded ?? null;
  if (opponent) syncViewFiles(opponent, id("opponent-turn"));
  const src = sideInfo("enemy"), panel = armies.enemy;
  selections.enemy = [];
  panel.edits.clear();
  options(panel.nation, Object.entries(src.nations).map(([n,name])=>[n, n+" · "+name]), "选择国家");
  panel.nation.value = opponent ? String(src.nation) : "";
  fillResearch(panel);
  await switchMap(opponent ? "enemy" : "player");
}

on(id("opponent-game"), "change", () => {
  opponentFiles(id("opponent-game").value);
  return readOpponent();
});
on(id("opponent-turn"), "change", readOpponent);
on(id("player-map"), "click", () => switchMap("player"));
on(id("enemy-map"), "click", () => switchMap("enemy"));

async function readPlane(saved) {
  if (!info) return;
  const request = ++planeLoad, turn = info.id;
  plane = null;
  province = null;
  id("map-key").hidden = true;
  id("force-key").hidden = true;
  id("map-view").disabled = true;
  id("fit").disabled = true;
  render();
  refreshProvince();
  showEmpty("正在绘制地图…");
  const bytes = await api("plane", { id: turn, index: id("planes").value });
  if (request !== planeLoad || info?.id !== turn) return;
  const length = new DataView(bytes).getUint32(0, true);
  const metadata = JSON.parse(new TextDecoder().decode(new Uint8Array(bytes, 4, length)));
  const source = new DataView(bytes, 4 + length);
  const pixels = new Uint16Array(metadata.width * metadata.height);
  if (source.byteLength !== pixels.length * 2) throw new Error("地图像素数据不完整");
  for (let i = 0; i < pixels.length; i++) pixels[i] = source.getUint16(i * 2, true);
  plane = { ...metadata, pixels };
  plane.flags = flagAnchors(plane);
  id("empty").hidden = true;
  id("fit").disabled = false;
  id("province-id").disabled = id("locate").disabled = false;
  id("map-view").disabled = false;
  if (saved?.province && plane.anchors[saved.province - plane.first]) {
    province = saved.province;
    id("province-id").value = province;
  }
  refreshProvince();
  refreshLegend();
  paintPlane();
  if (saved) {
    view = {x:saved.x + canvas.clientWidth/2, y:saved.y + canvas.clientHeight/2, scale:saved.scale};
    render();
  } else fit();
  animateIn(canvas,[{opacity:.15,filter:"sepia(1)"},{opacity:1,filter:"sepia(0)"}],650);
}

function rgb(color) {
  const value = parseInt(color.slice(1), 16);
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255];
}

function countryColors(provinces) {
  const owners = [...new Set(Object.values(provinces).map(p => p.owner).filter(Boolean))]
    .sort((a, b) => a - b);
  const used = new Set([...countryPalette, unknownOwner[1], ...Object.values(selectionColors)]);
  let index = 0;
  return new Map(owners.map((owner, i) => {
    let color = countryPalette[i];
    if (!color) {
      do {
        const hue = Math.round(index * 137.508) % 360;
        const lightness = [44, 56, 68, 78][index % 4];
        imageContext.fillStyle = `hsl(${hue}, 49%, ${lightness}%)`;
        color = imageContext.fillStyle;
        index++;
      } while (used.has(color));
      used.add(color);
    }
    return [owner, color];
  }));
}

function ownerAt(global) {
  return info.provinces[global]?.owner;
}

function paintByOwner() {
  return id("map-view").value === "owners";
}

function nationFlag(nation) {
  if (!flagNations.has(nation)) return null;
  if (!flagImages.has(nation)) {
    const icon = new Image();
    icon.className = "map-flag";
    icon.alt = "";
    icon.addEventListener("load", render, { once: true });
    icon.src = `flags/${nation}.png`;
    flagImages.set(nation, icon);
  }
  return flagImages.get(nation);
}

function flagAnchors(map) {
  const territories = new Map();
  for (const [index, anchor] of map.anchors.entries()) {
    const owner = ownerAt(map.first + index);
    if (!flagNations.has(owner) || anchor[2][0] === "wall") continue;
    if (!territories.has(owner)) territories.set(owner, []);
    territories.get(owner).push(anchor);
  }
  return [...territories].sort((a, b) => b[1].length - a[1].length).map(([owner, anchors]) => {
    const center = anchors.reduce(([x, y], [ax, ay]) => [x + ax, y + ay], [0, 0])
      .map(sum => sum / anchors.length);
    const distance = ([x, y]) => (x - center[0]) ** 2 + (y - center[1]) ** 2;
    const closest = anchors.reduce((best, anchor) => distance(anchor) < distance(best) ? anchor : best);
    return [owner, closest];
  });
}

function refreshLegend() {
  const legend = id("map-legend");
  legend.replaceChildren();
  const terrainOnPlane = new Set(plane.anchors.map(([, , types]) => types[0]));
  let entries;
  if (paintByOwner()) {
    const owners = new Set();
    for (const [index, [, , types]] of plane.anchors.entries()) {
      if (types[0] !== "wall") owners.add(ownerAt(plane.first + index));
    }
    entries = [...ownerColors].filter(([owner]) => owners.has(owner))
      .map(([owner, color]) => [nationLabel(owner), color, owner]);
    if ([...owners].some(owner => !owner)) entries.push(unknownOwner);
    if (terrainOnPlane.has("wall")) entries.push(plane.terrain.wall);
  } else {
    entries = Object.entries(plane.terrain).filter(([kind]) => terrainOnPlane.has(kind))
      .map(([, entry]) => entry);
  }
  for (const [label, color, owner] of entries) {
    const item = element("li"), swatch = element("span");
    const target = info.participants.includes(owner) ? element("button") : item;
    if (target !== item) {
      target.className = "legend-research";
      target.title = "查看" + label + " 的科研";
      target.setAttribute("aria-haspopup", "dialog");
      on(target, "click", () => openResearch(owner));
      item.append(target);
    }
    swatch.className = "map-swatch";
    swatch.style.backgroundColor = color;
    target.append(swatch);
    const flag = nationFlag(owner);
    if (flag) target.append(flag);
    target.append(label);
    legend.append(item);
  }
  id("map-key").hidden = false;
}

function selectedProvinces() {
  const selected = new Map();
  for (const [side, picks] of Object.entries(selections)) {
    if (sideInfo(side) !== info) continue;
    for (const {province} of picks) {
      if (!selected.has(province)) selected.set(province, []);
      selected.get(province).push(side);
    }
  }
  return selected;
}

// A repeatable grain at several scales gives the flat ownership mask a paper surface.
// Generate one tile per application, then composite it only when the map changes.
let atlasTile;
function grain() {
  if (atlasTile) return atlasTile;
  const tile = document.createElement("canvas");
  tile.width = tile.height = 512;
  const ctx = tile.getContext("2d");
  let seed = 719;
  for (const size of [16,32,64,128,256,512]) {
    const layer = document.createElement("canvas");
    layer.width = layer.height = size;
    const brush = layer.getContext("2d");
    const patch = brush.createImageData(size,size);
    for (let i=0;i<patch.data.length;i+=4) {
      seed = (Math.imul(1664525,seed) + 1013904223) >>> 0;
      patch.data[i] = patch.data[i+1] = patch.data[i+2] = seed >>> 24;
      patch.data[i+3] = 255;
    }
    brush.putImageData(patch,0,0);
    ctx.globalAlpha = size === 16 ? 1 : size === 512 ? .42 : .28;
    ctx.drawImage(layer,0,0,512,512);
  }
  atlasTile = imageContext.createPattern(tile,"repeat");
  return atlasTile;
}
const relief = {
  mountains:"M-12 6 -5 -6 0 2 4 -9 13 6 M-3 6 1 0 M4 -9 8 5 M-5 -6 -3 1 M2 -3 4 -1 5 -3",
  forest:"M-12 4 -7 -5 -4 0 M12 4 7 -5 4 0 M-6 4 0 -9 6 4Z M0 5V8 M0 -7V3 M-7 1V6 M7 1V6",
  sea:"M-12 -1 Q-9 2 -6 -1T0 -1T6 -1T12 -1 M-8 3Q-5 6 -2 3T4 3T10 3",
  highland:"M-13 5Q-6 -11 1 4 M-1 0Q6 -11 12 4 M-9 5 -5 0 M4 3 7 -1",
  swamp:"M-10 5H9 M-6 2 -9 -4 M-5 2V-6 M-4 2 -1 -3 M2 2V-4 M4 2 8 -3",
  farm:"M-11 3 0 -4 11 3 0 8Z M-7 5 4 -2 M-3 7 8 1",
  waste:"M-12 4Q-5 1 -2 -4L6 4 M1 -1 5 -5 12 4",
  cave:"M-11 5 -5 -6 5 -6 11 5 M-5 5 Q0 -7 5 5Z",
  plains:"M-6 3 -9 0 M-4 3 -5 -3 M-2 3 0 -1 M5 -2 4 -5 M7 -2 9 -4"
};
const glyphs = new Map(Object.entries(relief).map(([key,path])=>[key,new Path2D(path)]));
function illuminateAtlas() {
  const ctx = imageContext;
  ctx.save();
  ctx.globalCompositeOperation = "overlay";
  ctx.fillStyle = grain();
  ctx.globalAlpha = .32;
  ctx.fillRect(0,0,image.width,image.height);
  ctx.restore();
  const unit = Math.min(6,Math.sqrt(image.width*image.height/plane.anchors.length)/28);
  for (const [x,y,[type]] of plane.anchors) {
    const path = glyphs.get(type === "deep" ? "sea" : type);
    if (!path) continue;
    ctx.save();
    ctx.translate(x,y);
    const scale = unit * (type === "plains" ? .57 : .82);
    ctx.scale(scale,scale);
    ctx.lineWidth = 1.45;
    ctx.lineJoin = ctx.lineCap = "round";
    ctx.strokeStyle = "#ffdf9a40";
    ctx.stroke(path);
    ctx.translate(0,-1);
    ctx.strokeStyle = type === "plains" ? "#20171057" : "#2017107a";
    ctx.stroke(path);
    ctx.restore();
  }
}

function paintPlane() {
  if (!plane) return;
  image.width = plane.width;
  image.height = plane.height;
  const paint = imageContext.createImageData(plane.width, plane.height);
  const selected = selectedProvinces();
  const byOwner = paintByOwner();
  const colors = [rgb("#26343b")], walls = [false], outlines = [null];
  for (const [index, [, , types]] of plane.anchors.entries()) {
    const global = plane.first + index;
    const kind = types[0], wall = kind === "wall";
    walls.push(wall);
    colors.push(rgb(byOwner && !wall ? ownerColors.get(ownerAt(global)) ?? unknownOwner[1] :
      plane.terrain[kind][1]));
    outlines.push(selected.get(global)?.map(side => rgb(selectionColors[side])));
  }
  const pixels = plane.pixels, width = plane.width, bytes = paint.data;
  const border = rgb("#3c3025");
  for (let i = 0; i < pixels.length; i++) {
    const p = pixels[i], x = i % width;
    const left = x >= 2 ? pixels[i - 2] : 0;
    const above = i >= width * 2 ? pixels[i - width * 2] : 0;
    const edge = p && ((left !== p && !(walls[p] && walls[left])) ||
      (above !== p && !(walls[p] && walls[above])));
    const outline = outlines[p];
    const selectedEdge = outline && (edge || x + 2 >= width || i + width * 2 >= pixels.length ||
      pixels[i + 2] !== p || pixels[i + width * 2] !== p);
    const color = selectedEdge ? outline[Math.floor((x + Math.floor(i / width)) / 8) % outline.length] :
      edge ? border : (colors[p] ?? colors[0]);
    let tone = 0;
    if (p && !edge && !selectedEdge && !walls[p]) {
      // Lit upper edge and a band of shadow along the lower side of each province.
      if (pixels[i - 5] !== p || pixels[i - width * 5] !== p) tone = 25;
      else if (pixels[i + 7] !== p || pixels[i + width * 7] !== p) tone = -21;
      else if (pixels[i + 14] !== p || pixels[i + width * 14] !== p) tone = -10;
    }
    bytes[4 * i] = color[0]+tone;
    bytes[4 * i + 1] = color[1]+tone;
    bytes[4 * i + 2] = color[2]+tone;
    bytes[4 * i + 3] = 255;
  }
  imageContext.putImageData(paint, 0, 0);
  illuminateAtlas();
}

function fit() {
  if (!plane) return;
  const { clientWidth: w, clientHeight: h } = canvas;
  if (!w || !h) return;
  const scale = Math.min(w / plane.width, h / plane.height);
  view = { scale, x: (w - plane.width * scale) / 2, y: (h - plane.height * scale) / 2 };
  render();
}

function render() {
  markProvince();
  id("map-tip").hidden = true;
  const forces = plane && id("show-forces").checked;
  id("force-key").hidden = !forces;
  const w = canvas.clientWidth, h = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * ratio);
  canvas.height = Math.round(h * ratio);
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  if (!plane) return;
  context.imageSmoothingEnabled = view.scale * ratio < 1;
  context.imageSmoothingQuality = "high";
  context.drawImage(image, view.x, view.y, plane.width * view.scale, plane.height * view.scale);
  if (paintByOwner()) {
    const drawn = [];
    for (const [nation, [ax, ay]] of plane.flags) {
      const icon = nationFlag(nation);
      if (!icon?.naturalWidth) continue;
      const x = ax * view.scale + view.x, y = ay * view.scale + view.y - 19;
      if (x < 0 || y < 0 || x > w || y > h ||
          drawn.some(([fx, fy]) => Math.abs(fx - x) < 27 && Math.abs(fy - y) < 22)) continue;
      const scale = Math.min(23 / icon.naturalWidth, 17 / icon.naturalHeight) * (view.scale < .13 ? .74 : 1);
      const width = icon.naturalWidth * scale, height = icon.naturalHeight * scale;
      context.fillStyle = "#dfbc76";
      context.fillRect(x - width / 2 - 3, y - 3, width + 6, height + 6);
      context.fillStyle = "#151611";
      context.fillRect(x - width / 2 - 2, y - 2, width + 4, height + 4);
      context.drawImage(icon, x - width / 2, y, width, height);
      drawn.push([x, y]);
    }
  }
  context.font = "600 12px system-ui";
  context.textAlign = "center";
  context.textBaseline = "middle";
  const markers = selectedProvinces();
  for (let i = 0; i < plane.anchors.length; i++) {
    const global = plane.first + i;
    const anchor = plane.anchors[i];
    const sides = markers.get(global);
    const labelled = global === province || sides || (view.scale >= .47 && anchor[2][0] !== "wall");
    if (!labelled && !forces) continue;
    const x = (anchor[0] + .5) * view.scale + view.x, y = (anchor[1] + .5) * view.scale + view.y;
    if (x < 0 || y < 0 || x > w || y > h) continue;
    const radius = forces && anchor[2][0] !== "wall" ? drawForces(x, y, global) : 0;
    const labelY = radius ? y + (y + radius + 18 > h ? -1 : 1) * (radius + 10) : y;
    if (!labelled) continue;
    const label = String(global);
    const width = context.measureText(label).width + 8;
    context.fillStyle = "#172429";
    context.fillRect(x - width / 2, labelY - 8, width, 16);
    if (sides) {
      for (const [index, side] of sides.entries()) {
        context.fillStyle = selectionColors[side];
        context.fillRect(x - width / 2 + index * width / sides.length, labelY + 7, width / sides.length, 2);
      }
    }
    context.fillStyle = sides?.length === 1 ? selectionColors[sides[0]] : "#fff";
    context.fillText(label, x, labelY);
  }
}

function nationLabel(nation) {
  return `${nation} · ${info?.nations[nation] ?? "未知"}`;
}

function describeProvince(num) {
  const p = info.provinces[num] ?? {};
  const types = plane.anchors[num - plane.first][2];
  const terrain = types.map(kind => plane.terrain[kind][0]).join("、");
  const owner = p.owner ? nationLabel(p.owner) : unknownOwner[0];
  return [num + " " + (p.name ?? ""), terrain, types[0] === "wall" ? "" : owner].filter(Boolean).join(" · ");
}

function armySources(num) {
  const p = info.provinces[num] ?? {};
  const sources = [];
  for (const force of p.forces ?? []) {
    sources.push({...force, title: `现有军队 · ${info.nations[force.nation]} · ${force.count} 单位`});
  }
  for (const pick of info.reports[num] ?? []) {
    const role = pick.copy === "attacker" ? "攻" : "守";
    sources.push({...pick, title: `战报 ${pick.number ?? pick.seq + 1} · ${info.nations[pick.nation]}（${role}）· ${pick.counts.join(" → ")}`});
  }
  if (p.scout) {
    const estimate = typeof p.scout === "number" ? `约 ${p.scout} 单位` : "数量未知";
    sources.push({kind: "scout", province: num, copy: "scout", nation: p.owner, title: "侦察估计 · " + estimate});
  }
  return sources;
}

function sourceForSide(source, side) {
  if (source.kind !== "scout") return source;
  const selected = Number(armies[side].nation.value);
  const nation = selected && selected !== info.nation ? selected : source.nation;
  if (!nation || nation === info.nation) return null;
  return {...source, nation, title: source.title + " · " + info.nations[nation]};
}

function refreshProvince() {
  const ready = province != null && info && plane;
  id("province").closest(".source-picker").hidden = !ready;
  id("province").textContent = ready ? describeProvince(province) : "";
  const sources = ready ? armySources(province) : [];
  const list = id("sources");
  list.replaceChildren();
  id("phase-control").hidden = !sources.some(source => source.kind === "battle");
  id("pick-status").hidden = true;
  if (ready && !sources.length) list.append(element("small", "暂无军队情报"));
  for (const source of sources) {
    const row = element("div");
    row.className = "source-row";
    row.dataset.kind = source.kind;
    if (source.trn) row.title = source.trn;
    row.append(element("span", source.title));
    for (const [side, panel] of Object.entries(armies)) {
      if (sideInfo(side) !== info) continue;
      const choice = sourceForSide(source, side);
      const selected = selections[side].find(pick => pick.province === province);
      const isBattle = choice?.kind === "battle";
      const phase = isBattle ? id("phase").value : "before";
      const same = selected && choice && selected.kind === choice.kind && selected.copy === choice.copy &&
        selected.nation === choice.nation && selected.trn === choice.trn &&
        (!isBattle || (selected.seq === choice.seq && selected.phase === phase));
      const button = element("button", (same ? "已加入" : "加入") + panel.label);
      button.type = "button";
      button.className = side;
      button.disabled = Boolean(same || (isBattle && phase === "after" && !choice.counts[1]));
      if (choice?.kind === "scout") button.title = choice.title;
      if (!choice) button.title = "请在交战配置中指定侦察对象的国家";
      on(button, "click", () => addPick(side, choice, phase));
      row.append(button);
    }
    list.append(row);
  }
}

function addPick(key, choice, phase) {
  if (sideInfo(key) !== info || changingSource) return;
  const panel = armies[key];
  const picks = selections[key];
  let message = "";
  if (!choice) message = "请先选择侦察对象所属的国家";
  else if (picks.some(p => p.province === choice.province)) message = "已选本省，请先移除原部队";
  else if (picks.some(p => p.nation !== choice.nation)) message = "同一方只能选择一个国家";
  else if (selections[key === "player" ? "enemy" : "player"].some(p => p.nation === choice.nation)) {
    message = "双方须选择不同的国家";
  }
  if (message) {
    id("pick-status").textContent = message;
    id("pick-status").hidden = false;
    return;
  }
  const pick = {...choice, phase};
  picks.push(pick);
  OrderRefresh.remember(key, pick);
  if (info.participants.includes(choice.nation)) researchFocus = choice.nation;
  if (Number(panel.nation.value) !== choice.nation) {
    panel.nation.value = choice.nation;
    fillResearch(panel);
  }
  refreshArmies();
  animateIn(panel.list.lastElementChild, [{opacity:.1,translate:"-9px"}, {opacity:1,translate:"0"}]);
  animateIn(panel.list.closest("fieldset"), [{boxShadow:"inset 0 0 35px var(--tint)"},{boxShadow:"inset 0 0 0 transparent"}],620);
}

function revealSources() {
  // Keep the map in reach even if a province contains many battle reports.
  const picker = id("sources").closest("section");
  const rect = picker.getBoundingClientRect();
  const bottom = document.querySelector("footer").getBoundingClientRect().top;
  const delta = Math.min(rect.bottom,rect.top+Math.min(245,innerHeight*.43)) - bottom + 8;
  if (delta > 0) window.scrollBy({top:delta,behavior:motion.matches ? "instant" : "smooth"});
}

function provinceAt(x, y) {
  if (!plane) return null;
  const px = Math.floor((x - view.x) / view.scale), py = Math.floor((y - view.y) / view.scale);
  if (px < 0 || px >= plane.width || py < 0 || py >= plane.height) return null;
  const local = plane.pixels[py * plane.width + px];
  return local > 0 && local <= plane.anchors.length ? plane.first + local - 1 : null;
}

function showIntel(x, y) {
  const tip = id("map-tip"), num = provinceAt(x, y);
  if (num === null) {
    tip.hidden = true;
    return;
  }
  if (tip.hidden || tip.dataset.province !== String(num)) {
    tip.dataset.province = num;
    tip.replaceChildren(element("strong", describeProvince(num)));
    const sources = armySources(num);
    for (const source of sources) {
      const line = element("div", source.title);
      line.className = source.kind;
      tip.append(line);
    }
    if (!sources.length) tip.append(element("div", "暂无军队情报"));
    tip.hidden = false;
  }
  const left = x + 16 + tip.offsetWidth < canvas.clientWidth ? x + 16 : x - tip.offsetWidth - 16;
  const top = y + 16 + tip.offsetHeight < canvas.clientHeight ? y + 16 : y - tip.offsetHeight - 16;
  tip.style.left = Math.max(3, left) + "px";
  tip.style.top = Math.max(3, top) + "px";
}

function drawForces(x, y, num) {
  const p = info.provinces[num] ?? {};
  const hasReport = info.reports[num]?.length;
  if (!p.forces?.length && !p.scout && !hasReport) return 0;
  const compact = view.scale < .13 ? .66 : 1;
  function radius(count) {
    if (count === true) return 6;
    if (count >= 100) return 9.5 * compact;
    if (count >= 50) return 7.5 * compact;
    if (count >= 10) return 5.5 * compact;
    return 3.5 * compact;
  }
  const dots = (p.forces ?? []).map(f => [radius(f.count), f.nation === info.nation ? "#65ecdc" : "#f79b80"]);
  if (p.scout && !p.forces?.some(f => f.nation !== info.nation)) dots.push([radius(p.scout), null]);
  const diameter = dots.reduce((sum, [r]) => sum + 2*r, 0) + Math.max(0, dots.length - 1) * 3;
  let cx = x - diameter / 2;
  context.save();
  for (const [size, solid] of dots) {
    cx += size;
    context.beginPath();
    context.arc(cx, y, size, 0, Math.PI * 2);
    context.strokeStyle = "#152522";
    context.lineWidth = 3;
    context.stroke();
    context.fillStyle = solid || "#263931";
    context.fill();
    if (!solid) {
      context.strokeStyle = "#ffd478";
      context.lineWidth = 2;
      context.stroke();
      if (p.scout === true) {
        context.font = "bold 9px system-ui";
        context.fillStyle = "#ffd478";
        context.fillText("?", cx, y);
      }
    }
    cx += size + 3;
  }
  if (hasReport) {
    context.translate(x + (diameter ? diameter / 2 + 6 : 0), y);
    context.rotate(Math.PI / 4);
    context.fillStyle = "#fff1cb";
    context.strokeStyle = "#48351f";
    context.lineWidth = 1.5;
    context.fillRect(-3.5, -3.5, 7, 7);
    context.strokeRect(-3.5, -3.5, 7, 7);
  }
  context.restore();
  return Math.max(4, ...dots.map(([r]) => r));
}

function refreshArmies() {
  id("opponent-game").disabled = !primary;
  id("opponent-turn").disabled = !primary;
  syncCampaigns();
  for (const [side, panel] of Object.entries(armies)) {
    panel.nation.disabled = !sideInfo(side);
    if (!sideInfo(side)) {
      panel.edits.clear();
      panel.nation.value = "";
      fillResearch(panel);
    }
    panel.list.replaceChildren();
    const picks = selections[side];
    for (const pick of picks) {
      const phase = pick.kind === "battle" ? (pick.phase === "before" ? " · 战前" : " · 战后") : "";
      const item = element("li");
      item.append(element("span", `省 ${pick.province} · ${pick.title}${phase}`));
      const selection = pick.selection;
      const choose = element("button", selection ? `已选 ${selection.ids.length}/${selection.total}` : "筛选参战");
      choose.className = "choose-roster";
      choose.disabled = OrderRefresh.busy;
      choose.title = "调整省 " + pick.province + " 的参战名单";
      choose.setAttribute("aria-haspopup", "dialog");
      on(choose, "click", () => openRoster(side, pick));
      const remove = element("button", "移除");
      on(remove, "click", () => {
        selections[side] = selections[side].filter(candidate => candidate !== pick);
        refreshArmies();
      });
      item.append(choose, remove);
      panel.list.append(item);
    }
  }
  const updating = changingSource || window.OrderRefresh?.busy;
  id("preview").disabled = updating || !info || !(selections.player.length || selections.enemy.length);
  window.KeyUnits?.refresh();
  window.OrderRefresh?.render();
  id("start").disabled = running || updating || !info || !selections.player.length || !selections.enemy.length ||
    Object.values(selections).some(picks => picks.some(pick => pick.selection?.ids.length === 0));
  id("save-plan").disabled = id("start").disabled;
  fieldConditions.refresh();
  refreshProvince();
  if (plane) paintPlane();
  render();
}

canvas.addEventListener("pointerdown", event => {
  if (!plane || event.button !== 0) return;
  id("map-tip").hidden = true;
  canvas.setPointerCapture(event.pointerId);
  pointer = { x: event.offsetX, y: event.offsetY, viewX: view.x, viewY: view.y, moved: false };
});
canvas.addEventListener("pointermove", event => {
  if (!pointer) {
    if (event.pointerType !== "touch") showIntel(event.offsetX, event.offsetY);
    return;
  }
  const dx = event.offsetX - pointer.x, dy = event.offsetY - pointer.y;
  if (Math.abs(dx) + Math.abs(dy) > 4) pointer.moved = true;
  if (pointer.moved) {
    view.x = pointer.viewX + dx;
    view.y = pointer.viewY + dy;
    render();
  }
});
canvas.addEventListener("pointerup", event => {
  if (pointer && !pointer.moved && plane) {
    const selected = provinceAt(event.offsetX, event.offsetY);
    if (selected !== null) {
      province = selected;
      refreshProvince();
      render();
      revealSources();
    }
  }
  pointer = null;
});
canvas.addEventListener("pointercancel", () => { pointer = null; });
canvas.addEventListener("wheel", event => {
  if (!plane) return;
  event.preventDefault();
  zoomAt(event.offsetX,event.offsetY,event.deltaY > 0 ? .86 : 1.16);
}, { passive: false });
new ResizeObserver(() => plane ? fit() : render()).observe(id("viewport"));

function request() {
  const mode = id("mode").value;
  const body = { engine: paths.engine, terrain: id("terrain").value,
    attacker: id("attacker").value, mode: mode === "prebattle" ? mode : "auto",
    count: mode === "batch" ? Number(id("count").value) : 1 };
  if (body.mode === "auto" && capabilities.combat_capture && id("capture-log").checked) body.capture = true;
  const conditions = fieldConditions.read();
  if (Object.keys(conditions).length) body.conditions = conditions;
  if (!body.engine) throw new Error("请在路径设置中填写 Dominions 6 游戏程序");
  if (!Number.isInteger(body.count) || body.count < 1 || body.count > 500) throw new Error("场数须为 1–500");
  for (const [side, panel] of Object.entries(armies)) {
    const nation = Number(panel.nation.value);
    if (!selections[side].length || selections[side].some(pick => pick.nation !== nation)) {
      throw new Error(`${panel.label}缺少与所选国家一致的部队`);
    }
    const research = {};
    for (const [school, input] of Object.entries(panel.inputs)) {
      if (input.validity.badInput) throw new Error("科研等级须为 0–9");
      if (!input.value) continue;
      const level = Number(input.value);
      if (!Number.isInteger(level) || level < 0 || level > 9) throw new Error("科研等级须为 0–9");
      research[school] = level;
    }
    const inherit = Object.fromEntries(panel.state.map(box => [box.dataset.state, box.checked]));
    body[side] = { nation, picks: selections[side], research, inherit };
  }
  if (body.player.nation === body.enemy.nation) throw new Error("双方须选择不同的国家");
  if (body.mode === "auto" && body[body.attacker].picks.every(p => p.selection?.commanders === 0)) {
    throw new Error("自动进攻至少需要一名指挥官");
  }
  const tracks = KeyUnits.settings();
  if (tracks.length) body.tracks = tracks;
  return body;
}

function drawResults(rows, nations, output, entry, tracks = []) {
  KeyUnits.live(rows, nations, {output,entry}, tracks);
  id("latest-archive").hidden = !entry || !rows.length;
  id("latest-archive").onclick = () => openArchive(entry, output);
  id("total").hidden = !rows.length;
  id("total").textContent = rows.length;
  const body = id("results");
  body.closest(".table-scroll").hidden = !rows.length;
  body.replaceChildren();
  const ordered = [...rows].sort((a, b) => a.attempt - b.attempt);
  for (const [index, result] of ordered.entries()) {
    // A slower trial can arrive after a later attempt.
    result.battle = index + 1;
    const tr = element("tr");
    if (result.sides) tr.className = result.player === result.winner ? "player" : "enemy";
    const loss = side => {
      const totals = result.sides?.[result[side]];
      return totals ? `${totals.lost_units} / ${totals.lost_commanders}` : "—";
    };
    const gold = result.sides ? ["player", "enemy"].map(side => {
      const totals = result.sides[result[side]];
      return number.format(totals.gold_loss) + (totals.unpriced_losses ? `（${totals.unpriced_losses} 未计价）` : "");
    }).join(" / ") : "—";
    for (const value of [index + 1, nations[result.winner] ?? "战前存档", loss("player"), loss("enemy"), gold,
      result.seed ?? "—"]) {
      tr.append(element("td", value));
    }
    if (result.conditions) {
      tr.cells[1].title = conditionsText(result.conditions,nations);
      if (result.mode === "prebattle") {
        const line = element("small",tr.cells[1].title);
        line.className = "prebattle-conditions";
        tr.cells[1].append(line);
      }
    }
    const cell = element("td");
    const open = element("button", "在游戏中打开");
    on(open, "click", async () => {
      status("正在调用 Dominions 6…");
      await api("open", null, { game: result.game, entry, output, engine:paths.engine });
      status("已在游戏中打开测试存档");
    });
    const actions = element("div");
    actions.className = "result-actions";
    if (result.sides) {
      const details = element("button", "战斗详情");
      combatHint(details, result, {entry, output});
      on(details, "click", () => showBattle(result, nations, index + 1, {entry, output}));
      actions.append(details);
    }
    if (result.mode === "prebattle") {
      const backup = element("button", "备份到主存档");
      on(backup, "click", () => openBackup(result.game, output));
      actions.append(backup);
    }
    actions.append(open);
    cell.append(actions);
    tr.append(cell);
    body.append(tr);
  }
  ReplayQueue.mount(id("result-replays"), {entry, output}, ordered, ordered, body, 0);
}

function cells(row, values, heading = false) {
  for (const value of values) {
    const cell = element(heading ? "th" : "td", value);
    if (heading) cell.scope = "col";
    row.append(cell);
  }
}

function drawBatchSummary(summary, request, nations, completed) {
  id("batch-summary-title").textContent = `批量汇总 · 已完成 ${completed} / ${request.count} 场`;
  const table = id("batch-averages");
  const score = document.querySelector(".balance");
  score.querySelector("i").style.width = ((summary.wins[request.player.nation] ?? 0) / completed * 100) + "%";
  table.replaceChildren();
  for (const side of ["player", "enemy"]) {
    const nation = request[side].nation;
    const totals = summary.average_losses[nation], wins = summary.wins[nation] ?? 0;
    const camp = score.querySelector("." + side);
    const flag = camp.querySelector("img");
    flag.hidden = !flagNations.has(nation);
    if (!flag.hidden && flag.dataset.nation !== String(nation)) {
      flag.dataset.nation = nation;
      flag.src = "flags/" + nation + ".png";
    }
    camp.querySelector("strong").textContent = nations[nation] ?? nation;
    camp.querySelector("span").textContent = wins + " 胜";
    const row = table.insertRow();
    const name = element("th", `${armies[side].label} · ${nations[nation] ?? nation}`);
    name.scope = "row";
    row.append(name);
    cells(row, [wins, completed - wins, percent.format(wins / completed),
      number.format(totals.gold_loss), number.format(totals.lost_commanders)]);
  }
  id("batch-summary").hidden = false;
}

function showLossTables(battle) {
  const container = id("loss-tables");
  container.replaceChildren();
  for (const side of ["player", "enemy"]) {
    const nation = battle.result[side], totals = battle.result.sides[nation];
    const wrapper = element("div"), table = element("table");
    wrapper.className = "loss-table";
    const summary = `估计 ${number.format(totals.gold_loss)} 金` +
      (totals.unpriced_losses ? ` · ${totals.unpriced_losses} 未计价` : "");
    table.createCaption().textContent = `${armies[side].label} · ${battle.nations[nation] ?? nation} · ${summary}`;
    cells(table.createTHead().insertRow(), ["单位类型", "战前", "战后", "损失", "估计单价", "估计金币损失"], true);
    const body = table.createTBody();
    for (const unit of battle.data.losses[nation]) {
      const tr = body.insertRow(), label = tr.insertCell();
      label.append(Codex.unit(unit.type,unit.name), element("small", unit.commander ? "指挥官" : "士兵"));
      cells(tr, [unit.before, unit.after, unit.lost < 0 ? `增加 ${-unit.lost}` : unit.lost,
        unit.unit_gold === null ? "未计价" : number.format(unit.unit_gold),
        unit.lost <= 0 ? "—" : unit.gold_loss === null ? "未计价" : number.format(unit.gold_loss)]);
    }
    wrapper.append(table);
    container.append(wrapper);
  }
}

const eventLabels = {
  spell: "施法", target: "目标", attack: "近战", damage: "伤害记录", death: "死亡",
  fatigue: "疲劳", retreat: "撤退", effect: "状态", gems: "宝石", kills: "击杀计数", log: "日志"
};
const causeLabels = {
  fatigue: "疲劳伤害", melee: "近战", spell: "法术", delayed_impact: "延迟伤害",
  retreat_loss: "撤退损失", cold: "寒冷", fire: "火焰", poison: "毒素", shock: "电击",
  acid: "酸蚀", explicit: "日志明确记录", unknown: "死因未确认"
};

async function showBattle(result, nations, index, locationArgs = {}, focus = null) {
  const args = {game:result.game, ...locationArgs};
  ReplayQueue.restore(result, args);
  const battle = { result, nations, data: null, args, index };
  activeBattle = battle;
  ReplayQueue.renderDetail();
  KeyUnits.battle(result, nations, index, locationArgs);
  id("battle-conditions").hidden = !result.conditions;
  id("battle-conditions").textContent = result.conditions ? "开战时　" + conditionsText(result.conditions,nations) : "";
  id("battle-title").textContent = `第 ${index} 场 · ${nations[result.winner] ?? result.winner} 胜`;
  id("download-log").hidden = result.log === false;
  id("download-log").href = endpoint("battle-log", args);
  id("loss-tables").replaceChildren(element("p", "正在读取战斗详情…"));
  id("view-timeline").disabled = true;
  id("view-combat").hidden = !result.combat?.count;
  id("view-review").hidden = !result.combat?.count;
  id("view-review").disabled = true;
  id("review-body").hidden = true;
  id("combat-rows").replaceChildren();
  id("view-combat").disabled = true;
  const warning = result.combat?.error || (result.combat?.truncated
    ? "战斗超过游戏日志容量，仅保留末尾 " + result.combat.count.toLocaleString() + " 条" : "");
  id("combat-warning").textContent = warning;
  id("combat-warning").hidden = !warning;
  selectBattleView(false);
  if (!id("battle-dialog").open) id("battle-dialog").showModal();
  try {
    battle.data = await api("battle-detail", args);
    if (activeBattle !== battle) return;
    showLossTables(battle);
    ReplayQueue.renderDetail();
    id("unit-search").value = "";
    id("unit-filter").value = "all";
    id("log-explanation").textContent = battle.data.log_matched ? "" : "回放种子与主机日志不匹配";
    id("view-timeline").disabled = result.log === false;
    id("view-combat").disabled = false;
    id("view-review").disabled = false;
    if (focus != null && result.log !== false) {
      id("unit-search").value = "#" + battle.data.participants[focus].uid;
      await selectBattleView(true, focus);
      id("battle-dialog").scrollTop = 0;
    }
  } catch (error) {
    if (activeBattle === battle) id("loss-tables").replaceChildren(element("p", error.message));
  }
}

function openBattlePanel(view) {
  const panels = {losses:"loss",tracks:"track",timeline:"timeline",combat:"combat",review:"review"};
  for (const [key, panel] of Object.entries(panels)) {
    id("view-" + key).setAttribute("aria-pressed", String(key === view));
    id(panel + "-details").hidden = key !== view;
  }
}

async function selectBattleView(timeline, focus = null) {
  openBattlePanel(timeline ? "timeline" : "losses");
  if (timeline) await filterParticipants(focus);
}

// Keep the engine's original zero-based indices, including in filtered exports.
const combatPageSize = 100;
async function showCombat(uid = null) {
  const battle = activeBattle;
  if (!battle?.data || !battle.result.combat?.count) return;
  openBattlePanel("combat");
  const panel = id("combat-details");
  if (!battle.journal) {
    id("combat-rows").replaceChildren();
    id("combat-count").textContent = "正在读取详细战斗日志…";
    for (const control of panel.querySelectorAll("input,select,button")) control.disabled = true;
    try {
      battle.loadingJournal ??= api("combat-log", battle.args);
      const data = await battle.loadingJournal;
      if (activeBattle !== battle || panel.hidden) return;
      if (data.format !== 1 || data.seed !== battle.result.seed ||
          data.province !== battle.result.province || data.winner !== battle.result.winner ||
          data.rows.length !== battle.result.combat.count) throw new Error("详细战斗日志与本场结果不符");
      const names = new Map();
      for (const unit of battle.data.participants) {
        if (!names.has(unit.uid)) names.set(unit.uid, new Set());
        names.get(unit.uid).add(unit.name);
      }
      for (const [key, values] of names) names.set(key, [...values].join(" / "));
      battle.journal = {rows:data.rows, names, matches:[], start:0};
      for (const control of panel.querySelectorAll("input,select,button")) control.disabled = false;
      clearCombatFilters(uid);
    } catch (error) {
      battle.loadingJournal = null;
      if (activeBattle === battle) id("combat-count").textContent = error.message;
    }
  } else if (uid != null) clearCombatFilters(uid);
}

function clearCombatFilters(uid = null) {
  id("combat-unit").value = uid == null ? "" : "#" + uid;
  id("combat-search").value = id("combat-level").value = "";
  filterCombat();
}

function filterCombat() {
  const journal = activeBattle?.journal;
  if (!journal) return;
  const unit = id("combat-unit").value.trim().toLowerCase();
  const query = id("combat-search").value.trim().toLowerCase();
  const level = Number(id("combat-level").value);
  const uids = new Set();
  if (/^#?\d+$/.test(unit)) uids.add(Number(unit.replace("#","")));
  else if (unit) {
    for (const [uid, name] of journal.names) if (name.toLowerCase().includes(unit)) uids.add(uid);
  }
  journal.matches = [];
  journal.rows.forEach(([a,b,lv,,text], i) => {
    if (level && level !== lv) return;
    if (unit && !uids.has(a) && !uids.has(b)) return;
    if (query && !text.toLowerCase().includes(query)) return;
    journal.matches.push(i);
  });
  drawCombat(0);
}

function drawCombat(offset) {
  const journal = activeBattle?.journal;
  if (!journal) return;
  const {rows, matches, names} = journal;
  const last = Math.max(0, Math.ceil(matches.length / combatPageSize) - 1) * combatPageSize;
  const start = journal.start = Math.min(last, Math.max(0, offset));
  const page = matches.slice(start, start + combatPageSize);
  const range = page.length ? number.format(start + 1) + "–" + number.format(start + page.length) : "0";
  id("combat-count").textContent = range + " / " + number.format(matches.length) + " 条" +
    (matches.length === rows.length ? "" : " · 全场 " + number.format(rows.length));
  id("combat-first").disabled = id("combat-prev").disabled = start === 0;
  id("combat-last").disabled = id("combat-next").disabled = start === last;
  id("combat-export").disabled = !page.length;
  const body = id("combat-rows");
  body.replaceChildren();
  for (const n of page) {
    const [a,b,level,,text] = rows[n];
    const tr = body.insertRow();
    tr.dataset.level = level;
    tr.dataset.record = n;
    cells(tr, [n, ["","Ⅰ","Ⅱ","Ⅲ","Ⅳ"][level]]);
    for (const uid of [a,b]) {
      const td = tr.insertCell();
      if (uid < 0) { td.textContent = "—"; continue; }
      const label = "#" + uid + (names.has(uid) ? " " + names.get(uid) : "");
      const button = element("button", label);
      button.type = "button";
      button.dataset.uid = uid;
      button.title = "筛选 " + label;
      td.append(button);
    }
    tr.insertCell().textContent = text;
  }
  body.closest(".timeline-scroll").scrollTop = 0;
}

function exportCombat() {
  const {result, journal} = activeBattle;
  if (!journal?.matches.length) return;
  const lines = ["序号\t单位 A\t单位 B\t等级\t附属标记\t游戏原文"];
  for (const n of journal.matches) {
    const [a,b,level,flag,raw] = journal.rows[n];
    const text = raw.replace(/[\t\r\n]/g," ").replace(/^(?=\s*[=+\-@])/, "'");
    lines.push([n,a,b,level,flag,text].join("\t"));
  }
  const link = element("a");
  link.download = result.game + "-" + result.seed + ".tsv";
  link.href = URL.createObjectURL(new Blob(["\ufeff",lines.join("\n")], {type:"text/tab-separated-values;charset=utf-8"}));
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

on(id("view-combat"), "click", () => showCombat());
for (const name of ["unit","search"]) on(id("combat-" + name), "input", filterCombat);
on(id("combat-level"), "change", filterCombat);
on(id("combat-reset"), "click", () => clearCombatFilters());
on(id("combat-first"), "click", () => drawCombat(0));
on(id("combat-prev"), "click", () => drawCombat(activeBattle.journal.start - combatPageSize));
on(id("combat-next"), "click", () => drawCombat(activeBattle.journal.start + combatPageSize));
on(id("combat-last"), "click", () => drawCombat(Infinity));
on(id("combat-export"), "click", exportCombat);
on(id("combat-rows"), "click", event => {
  const button = event.target.closest("button[data-uid]");
  if (button) {
    id("combat-unit").value = "#" + button.dataset.uid;
    filterCombat();
  }
});

async function filterParticipants(focus = null) {
  const battle = activeBattle;
  if (!battle?.data) return;
  const select = id("unit-choice"), previous = Number.isInteger(focus) ? String(focus) : select.value;
  const search = id("unit-search").value.trim().toLocaleLowerCase();
  const filter = id("unit-filter").value;
  const matches = battle.data.participants.filter(unit => {
    if (filter === "commanders" && !unit.commander) return false;
    if (filter === "troops" && unit.commander !== false) return false;
    if (filter === "deaths" && !unit.death) return false;
    return `${unit.name} ${unit.type} #${unit.uid}`.toLocaleLowerCase().includes(search);
  });
  matches.sort((a, b) => Number(Boolean(b.commander)) - Number(Boolean(a.commander)) ||
    a.name.localeCompare(b.name) || a.uid - b.uid);
  options(select, matches.map(unit => [unit.id,
    `${unit.name} #${unit.uid} · ${battle.nations[unit.nation] ?? "归属未确认"}${unit.death ? " · 死亡" : ""}`]),
  matches.length ? undefined : "没有符合条件的单位");
  if (matches.some(unit => String(unit.id) === previous)) select.value = previous;
  select.disabled = !matches.length;
  await showUnitEvents(0);
}

async function showUnitEvents(offset) {
  const request = ++timelineLoad, battle = activeBattle;
  if (!battle?.data) return;
  const value = id("unit-choice").value;
  const unit = value === "" ? null : battle.data.participants[Number(value)];
  const table = id("unit-events"), outcome = id("unit-outcome");
  table.replaceChildren();
  outcome.replaceChildren();
  id("earlier-events").disabled = true;
  id("later-events").disabled = true;
  id("event-count").textContent = "";
  if (!unit) return;
  const identity=element("div");
  identity.className="cx-log";
  identity.append(Codex.unit(unit.type_id,unit.type),element("small","#"+unit.uid));
  const castIds=[...new Set((unit.casts||[]).map(([n])=>n))];
  for (const n of castIds) identity.append(Codex.spell(n,battle.data.spells?.[n]));
  outcome.append(identity);
  if (battle.result.combat?.count) {
    const review = element("button", "伤害与死因");
    on(review, "click", () => CombatReview.open(unit.uid));
    identity.append(review);
    const link = element("button", "查看详细战斗日志");
    on(link, "click", () => showCombat(unit.uid));
    identity.append(link);
  }
  if (unit.death) {
    const death = unit.death;
    const prefix = (battle.result.combat?.count ? "调试日志 · " : "") +
      (death.evidence_kind === "context" ? "推定" : "死亡记录");
    outcome.append(element("p", `${prefix} · ${causeLabels[death.cause] ?? death.cause}` +
      (death.source ? ` · ${death.source}` : "") + ` · 日志第 ${death.line} 行`));
    if (death.evidence) {
      const evidence = element("p", `第 ${death.evidence_line} 行 · ${death.evidence}`);
      evidence.className = "hint";
      outcome.append(evidence);
    }
  } else {
    outcome.append(element("p", unit.starting ? "战前名单中有此单位 · 日志里没有它的死亡记录" : "战斗中出现的单位"));
  }
  if (!unit.event_count) {
    id("event-count").textContent = "没有可关联的日志事件";
    return;
  }
  eventOffset = offset;
  id("event-count").textContent = "正在读取日志…";
  const page = await api("battle-events", { ...battle.args, unit: unit.id, offset });
  if (request !== timelineLoad || activeBattle !== battle) return;
  for (const event of page.events) {
    const row=table.insertRow();
    cells(row, [event.line, event.round, eventLabels[event.kind] ?? event.kind, event.text]);
    const cast=event.text.match(/\bspl(\d+) \(([^)]+)\)/);
    if (cast) {
      const start=cast.index+cast[0].indexOf("(")+1;
      row.cells[3].replaceChildren(event.text.slice(0,start),Codex.spell(+cast[1],cast[2]),event.text.slice(start+cast[2].length));
    } else {
      const fav=event.text.match(/\bfavspell ([^)]+)\)/);
      if (fav && fav[1]!=="Nothing") {
        const start=fav.index+"favspell ".length;
        row.cells[3].replaceChildren(event.text.slice(0,start),Codex.spell(null,fav[1]),event.text.slice(start+fav[1].length));
      }
    }
  }
  id("earlier-events").disabled = offset === 0;
  id("later-events").disabled = offset + page.events.length >= page.total;
  id("event-count").textContent = `第 ${offset + 1}–${offset + page.events.length} 条，共 ${page.total} 条`;
}

async function run() {
  if (running) return;
  const body = request();
  const output = paths.output;
  const mode = id("mode").value;
  const nations = { ...info.nations };
  running = true;
  OrderRefresh.render();
  id("start").disabled = true;
  id("save-plan").disabled = true;
  id("cancel").disabled = true;
  const rows = [];
  let chartOpened = false;
  let error = "", entry = "";
  try {
    status("正在启动测试…");
    activeTask = await TestTask.start("run", { ...sourceIds(), request: body, output });
    id("cancel").disabled = false;
    id("batch-summary").hidden = true;
    id("loss-chart").hidden = true;
    id("chart-trial").value = 1;
    drawResults([], nations);
    id("dispatch").hidden = false;
    id("completion").max = body.count;
    id("completion").value = 0;
    id("dispatch").querySelector("span").textContent = "正在生成…";
    if (mode === "batch") id("reports").scrollIntoView({block:"start",behavior:"instant"});
    for await (const events of activeTask.updates()) {
      let summary;
      for (const event of events) {
        if (event.message) status(event.message);
        if (event.entry) entry = event.entry;
        if (event.error || event.line) error = event.error || event.line;
        if (event.result) {
          rows.push(event.result);
          summary = event.summary;
        }
        if (event.done) {
          const wins = rows.filter(row => row.winner === row.player).length;
          status(body.mode === "prebattle" ? `战前存档已生成 · ${entry}` :
            `${rows.length} 场完成 · 我方胜 ${wins} · 敌方胜 ${rows.length - wins} · ${entry}`);
        }
        if (event.exit) status(event.cancelled ? "已取消，已完成的存档已保留" : (error || "生成失败"));
      }
      if (events.some(event => event.result)) {
        drawResults(rows, nations, output, entry, body.tracks);
        id("completion").value = rows.length;
        id("dispatch").querySelector("span").textContent = rows.length + " / " + body.count;
      }
      if (mode === "batch" && summary?.average_losses) {
        drawBatchSummary(summary, body, nations, rows.length);
        showChart(rows, nations);
        // The report is only a short progress row until the first result arrives.
        // Follow it once, unless the user has returned to the map.
        if (!chartOpened && id("dispatch").getBoundingClientRect().top < innerHeight) {
          id("reports").scrollIntoView({block:"start"});
        }
        chartOpened = true;
      }
    }
    if (mode === "prebattle" && rows.length) id("reports").scrollIntoView({block:"start"});
    if (mode === "auto" && rows.length === 1) await showBattle(rows[0], nations, 1, {entry,output});
  } finally {
    activeTask = null;
    id("dispatch").hidden = true;
    running = false;
    id("cancel").disabled = true;
    refreshArmies();
  }
}

on(id("game"), "change", () => chooseGame());
on(id("turn"), "change", readTurn);
on(id("reload"), "click", async () => {
  if (!paths) return;
  const game = id("game").value, turn = id("turn").value, other = opponent;
  id("reload").disabled = true;
  try {
    await readGames(game, paths, turn);
    if (other && primary?.sourceKey === game && (archivedGames.has(other.sourceKey) || games[other.sourceKey]?.includes(other.filename))) {
      id("opponent-game").value = other.sourceKey;
      opponentFiles(other.sourceKey, other.filename);
      await readOpponent();
      await switchMap("player");
    }
  } finally { id("reload").disabled = false; }
});
on(id("planes"), "change", () => readPlane());
on(id("map-view"), "change", () => {
  if (!plane) return;
  refreshLegend();
  paintPlane();
  render();
});
on(id("fit"), "click", fit);
id("province-search").addEventListener("submit", async event => {
  event.preventDefault();
  if (!info) return;
  const input = id("province-id"), target = Number(input.value);
  const index = info.planes.findIndex(entry => entry.first <= target && target <= entry.last);
  if (index < 0) {
    input.setCustomValidity("本局没有这个省份编号");
    input.reportValidity();
    return;
  }
  const turn = info.id;
  try {
    if (Number(id("planes").value) !== index) {
      id("planes").value = index;
      await readPlane();
    }
    if (info?.id !== turn || !plane || Number(id("planes").value) !== index) return;
    const [x, y] = plane.anchors[target - plane.first];
    province = target;
    view.scale = Math.max(view.scale, .55);
    view.x = canvas.clientWidth / 2 - (x + .5) * view.scale;
    view.y = canvas.clientHeight / 2 - (y + .5) * view.scale;
    refreshProvince();
    render();
    revealSources();
  } catch (error) {
    status(error.message);
  }
});
id("province-id").addEventListener("input", event => event.target.setCustomValidity(""));
on(id("show-forces"), "change", render);
on(id("phase"), "change", refreshProvince);
canvas.addEventListener("pointerleave", () => { id("map-tip").hidden = true; });
on(id("mode"), "change", syncModes);
on(id("start"), "click", run);
on(id("close-battle"), "click", () => id("battle-dialog").close());
on(id("battle-dialog"), "close", () => { activeBattle = null; });
on(id("view-losses"), "click", () => selectBattleView(false));
on(id("view-timeline"), "click", () => selectBattleView(true));
on(id("unit-search"), "input", filterParticipants);
on(id("unit-filter"), "change", filterParticipants);
on(id("unit-choice"), "change", () => showUnitEvents(0));
on(id("earlier-events"), "click", () => showUnitEvents(Math.max(0, eventOffset - 100)));
on(id("later-events"), "click", () => showUnitEvents(eventOffset + 100));
on(id("stop-job"), "click", () => id("cancel").click());
on(id("cancel"), "click", () => activeTask?.cancel());
function pathStatus(message) {
  id("path-status").textContent = message;
  id("path-status").hidden = !message;
}

function setPathBusy(busy) {
  pathBusy = busy;
  for (const button of [...pathButtons, id("apply-paths"), id("close-paths"), id("default-root")]) {
    button.disabled = busy;
  }
  for (const key of pathKeys) id(key).readOnly = busy;
}

on(id("settings"), "click", () => {
  for (const key of pathKeys) id(key).value = paths[key];
  pickedGame = "";
  pathStatus("");
  id("path-dialog").showModal();
});
id("path-dialog").addEventListener("cancel", event => {
  if (pathBusy) event.preventDefault();
});
for (const button of pathButtons) {
  on(button, "click", async () => {
    const kind = button.dataset.pick;
    setPathBusy(true);
    pathStatus("正在选择路径…");
    try {
      const selected = await api("pick-path", null, { kind, initial: id(kind).value });
      if (selected.path !== null) {
        id(kind).value = selected.path;
        if (kind === "root") pickedGame = selected.preferred;
      }
      pathStatus("");
    } catch (error) {
      pathStatus(error.message);
    } finally {
      setPathBusy(false);
      button.focus();
    }
  });
}
on(id("root"), "input", () => { pickedGame = ""; });
on(id("default-root"), "click", () => {
  id("root").value = defaultRoot;
  pickedGame = "";
  pathStatus("");
});
on(id("close-paths"), "click", () => id("path-dialog").close());
on(id("apply-paths"), "click", async () => {
  const next = Object.fromEntries(pathKeys.map(key => [key, id(key).value.trim()]));
  next.root ||= defaultRoot;
  next.output ||= paths.output;
  setPathBusy(true);
  pathStatus("");
  try {
    const resolved = await api("paths", null, next);
    const preferred = resolved.preferred || pickedGame;
    if (resolved.root !== paths.root || resolved.engine !== paths.engine || preferred)
      await readGames(preferred || id("game").value, resolved);
    else if (resolved.output !== paths.output) {
      if (primary?.snapshot || opponent?.snapshot) await readGames("", resolved);
      else {
        const data = await api("turn-backups",{output:resolved.output});
        paths = resolved;
        archivedGames.clear();
        backupOptions(data.entries, paths.output);
      }
    } else paths = resolved;
    id("path-dialog").close();
  } catch (error) {
    pathStatus(error.message);
  } finally {
    setPathBusy(false);
  }
});
on(id("quit"), "click", async () => {
  await api("quit", null, {});
  id("quit").disabled = true;
  status("已退出");
});

api("settings").then(settings => {
  flagNations = new Set(settings.flags);
  paths = {...Object.fromEntries(pathKeys.map(key => [key, settings[key]])), is_default:settings.is_default};
  defaultRoot = paths.root;
  capabilities = settings.capabilities;
  for (const button of pathButtons) button.hidden = !capabilities.picker;
  for (const key of ["capture-log", "capture-series"]) {
    const field = id(key);
    field.disabled = !capabilities.combat_capture;
    if (field.disabled) field.checked = false;
    field.closest("label").title = capabilities.capture_hint || "";
  }
  id("capture-series-group").hidden = !capabilities.combat_capture;
  syncModes();
  id("settings").disabled = false;
  id("backup-list").disabled = false;
  id("open-archive").disabled = false;
  return readGames(settings.preferred || localStorage.getItem("dom6.game"));
}).catch(error => {
  id("campaigns").textContent = error.message;
  options(id("game"), [], "未载入存档");
  showEmpty(error.message);
  status(error.message);
});

// Backups always start from the pristine generated save, including after a page reload.
let archive = [], archiveOutput, backupBusy = false, archiveLoad = 0;

function backupStatus(message, error = false) {
  id("backup-status").textContent = message;
  id("backup-status").classList.toggle("error", error);
}

function nextBackupName(name, taken) {
  let suffix = 1;
  const base = name.replace(/_copy\d+$/, "").slice(0, 31);
  while (taken.has((base + "_copy" + suffix).toLowerCase())) suffix++;
  return base + "_copy" + suffix;
}

function suggestBackup(name, taken) {
  id("backup-name").value = nextBackupName(name, taken);
}

function registerMainCopy(result) {
  mainGames.add(result.name.toLowerCase());
  if (!paths.is_default || Object.hasOwn(games, result.name)) return;
  games[result.name] = result.turns;
  drawLibrary();
  for (const menu of [id("game"),id("opponent-game")])
    menu.add(new Option(result.name,result.name), menu.querySelector("optgroup"));
  id("game").disabled = false;
}

let mainGames = new Set(), backupOrigin = null;
function chooseBackup() {
  const entry = archive[id("backup-source").selectedIndex];
  if (!entry) return;
  const title = backupOrigin?.item.title ?? "";
  const name = /^[a-z0-9][a-z0-9_-]*$/i.test(title) ? title : entry.game || entry.plan;
  suggestBackup(name, mainGames);
  id("backup-target").textContent = "保存到 " + defaultRoot;
  id("backup-mods").textContent = "所需 Mod（缺失时自动补齐）　" +
    entry.mod_names.join("、");
  backupStatus("");
}

async function openBackup(game, output = paths.output, origin = null) {
  const version = ++archiveLoad;
  archiveOutput = output;
  backupOrigin = origin;
  const plan = origin?.item.kind === "plan" ? origin.item.id : null;
  id("backup-origin").hidden = !origin;
  id("backup-picker").hidden = !!origin;
  id("backup-title").textContent = plan ? "复制方案到主存档" : "复制战前存档到主存档";
  id("copy-backup").textContent = plan ? "创建战前副本" : "创建副本";
  if (origin) {
    id("backup-origin").querySelector("strong").textContent = origin.label;
    id("backup-origin").querySelector("small").textContent = origin.subtitle;
  }
  id("backup-form").hidden = true;
  id("backup-dialog").showModal();
  backupStatus("正在查找战前存档…");
  try {
    const [available, existing] = await Promise.all([
      origin ? [{game, plan, mod_names:origin.item.mod_names}] : api("prebattles", {output}),
      api("games", {root: defaultRoot}).catch(() => ({}))
    ]);
    if (version !== archiveLoad) return;
    if (!available.length) throw new Error("暂无战前存档");
    const index = game ? available.findIndex(entry => entry.game === game) : 0;
    if (index < 0) throw new Error("该战前存档已被移动或删除。");
    archive = available;
    mainGames = new Set(Object.keys(existing).map(name => name.toLowerCase()));
    options(id("backup-source"), archive.map(entry => {
      if (origin) return [entry.game || entry.plan, origin.label];
      const date = new Date(entry.time * 1000).toLocaleString("zh-CN", {hour12: false});
      return [entry.game, `${date} · ${entry.source} · ${entry.nations.join(" vs ")} · ${entry.game}`];
    }));
    id("backup-source").selectedIndex = index;
    id("backup-form").hidden = false;
    chooseBackup();
    id("backup-name").select();
  } catch (error) {
    if (version === archiveLoad) backupStatus(error.message, true);
  }
}

on(id("backup-list"), "click", () => openBackup());
on(id("backup-source"), "change", chooseBackup);
on(id("close-backup"), "click", () => {
  ++archiveLoad;
  id("backup-dialog").close();
});
id("backup-dialog").addEventListener("cancel", event => {
  if (backupBusy) event.preventDefault();
  else ++archiveLoad;
});
async function prepareBackup(entry, name) {
  backupStatus("正在查找方案的战前原档…");
  const ready = await api("prepare-plan", null, {
    output:archiveOutput, entry:entry.plan, name, engine:paths.engine
  });
  if (ready.game) return ready.game;
  const task = new TestTask(ready.task);
  let game, error, cancelled = false;
  const cancel = id("backup-cancel");
  cancel.disabled = false;
  cancel.onclick = async () => {
    cancel.disabled = true;
    cancelled = true;
    try { await task.cancel(); }
    catch (e) { backupStatus(e.message,true); }
  };
  id("copy-backup").hidden = true;
  id("backup-progress").hidden = false;
  backupStatus("正在从方案快照生成战前原档…");
  try {
    for await (const events of task.updates()) {
      for (const event of events) {
        if (event.result?.mode === "prebattle") game = event.result.game;
        if (event.error || event.line) error = event.error || event.line;
        if (event.exit && !cancelled) throw new Error(error || "生成战前存档失败");
      }
    }
    if (cancelled) return null;
    if (!game) throw new Error("未找到生成的战前存档");
    backupOrigin.refresh().catch(error => status(error.message));
    return game;
  } finally {
    id("copy-backup").hidden = false;
    id("backup-progress").hidden = true;
    cancel.onclick = null;
  }
}

id("backup-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (backupBusy) return;
  backupBusy = true;
  const controls = [...id("backup-dialog").querySelectorAll("button,input,select")];
  for (const control of controls) control.disabled = true;
  try {
    const entry = archive[id("backup-source").selectedIndex];
    const name = id("backup-name").value;
    const game = entry.plan ? await prepareBackup(entry, name) : entry.game;
    if (!game) return backupStatus("已取消生成");
    backupStatus("正在复制战前存档和地图…");
    const result = await api("copy-prebattle", null, {
      output: archiveOutput, game, name, plan:entry.plan
    });
    registerMainCopy(result);
    suggestBackup(result.name, mainGames);
    backupStatus("已创建 " + result.path);
    status("已备份至 " + result.path);
  } catch (error) {
    backupStatus(error.message, true);
  } finally {
    for (const control of controls) control.disabled = false;
    backupBusy = false;
  }
});
