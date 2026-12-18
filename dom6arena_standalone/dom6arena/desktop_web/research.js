"use strict";

// Only the current turn's verified records feed this view. The test editor
// keeps its own drafts, and filtering rows never changes the global baseline.
const researchDialog = id("research-dialog");
const schoolKeys = Object.keys(schools);
const researchOrder = {key: "nation", descending: false};
let researchRows = [], schoolStats = {};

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
  return {nation, name, source, file:profile?.file, sum, ...levels};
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
  researchRows = info.participants.map(researchRecord);
  researchDialog.style.setProperty("--nation-count", Math.min(18, researchRows.length));
  researchDialog.classList.toggle("short-register", researchRows.length <= 8);
  schoolStats = Object.fromEntries(schoolKeys.map(k => [k, researchStats(researchRows, k)]));
  researchFocus = info.participants.includes(nation) ? nation : info.nation;
  const known = researchRows.filter(row => row.sum !== null).length;
  id("research-turn").textContent = info.game + " · 第 " + info.turn + " 回合";
  id("research-coverage").textContent = known + " / " + researchRows.length + " 国有记录";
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
  drawResearchRows(true);
  chooseResearch(researchFocus);
}

function makeResearchColumns() {
  for (const [key, text] of Object.entries({nation:"国家", ...schools, sum:"等级和"})) {
    const th = element("th"), button = element("button");
    th.scope = "col";
    th.dataset.key = key;
    if (schools[key]) button.append(researchIcon(key));
    button.append(text, element("i"));
    button.title = key === "sum" ? "七系等级之和" : key === "nation" ? "国家编号" : text + "等级";
    button.onclick = () => {
      researchOrder.descending = researchOrder.key === key ? !researchOrder.descending : key !== "nation";
      researchOrder.key = key;
      drawResearchRows(false);
    };
    th.append(button);
    id("research-columns").append(th);
  }
}

function drawResearchRows(locate) {
  const {key, descending} = researchOrder;
  for (const th of id("research-columns").children) {
    if (th.dataset.key === key) th.setAttribute("aria-sort", descending ? "descending" : "ascending");
    else th.removeAttribute("aria-sort");
  }
  const filter = id("research-search").value.trim().toLowerCase();
  const visible = researchRows.filter(row => (row.name + " #" + row.nation).toLowerCase().includes(filter));
  visible.sort((a,b) => {
    const missing = Number(a[key] == null) - Number(b[key] == null);
    return missing || (descending ? b[key] - a[key] : a[key] - b[key]) || a.nation - b.nation;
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
    button.title = row.name + " · " + row.source;
    th.append(button);
    tr.append(th);
    for (const k of schoolKeys) {
      const level = row[k], td = element("td"), cell = element("span", level ?? "—");
      if (level != null) {
        cell.dataset.level = level;
        if (level > 0 && level === schoolStats[k].best) cell.className = "highest";
      }
      td.title = [row.name, schools[k], level == null ? row.source : level + " 级 · " + row.source].join(" · ");
      td.append(cell);
      tr.append(td);
    }
    tr.append(element("td", row.sum ?? "—"));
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
  const bars = id("research-bars");
  bars.replaceChildren();
  for (const key of schoolKeys) {
    const stat = schoolStats[key], value = row[key];
    const line = element("div"), label = element("span", schools[key]);
    const track = element("div"), fill = element("i");
    label.prepend(researchIcon(key));
    line.className = "school-line";
    track.className = "school-track";
    track.setAttribute("aria-hidden", "true");
    fill.style.width = ((value ?? 0) / 9 * 100) + "%";
    track.append(fill);
    if (stat.mean !== null) {
      const marker = element("b");
      marker.style.left = (stat.mean / 9 * 100) + "%";
      track.append(marker);
    }
    const rank = value == null ? null : stat.rank(value);
    const place = element("span", rank === null ? "—" : (stat.tied(value) ? "并列 " : "") + rank);
    if (rank === 1 && value > 0) line.classList.add("leading");
    line.append(label, element("strong", value ?? "—"), element("span", stat.mean?.toFixed(1) ?? "—"), place, track);
    bars.append(line);
  }
}

makeResearchColumns();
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
