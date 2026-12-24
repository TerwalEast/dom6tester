"use strict";

// The same ledger is used for national turn reports and newly hosted trials.
const BattleCosts = (() => {
  const dialog = id("cost-dialog"), select = id("cost-report");
  let reports = [], source;
  const sum = obj => Object.values(obj).reduce((a, b) => a + b, 0);
  const format = n => number.format(n);
  const ids = values => values.map(uid => "#" + uid).join("、");
  const costText = (n, partial) => partial ? (n ? "≥ " + format(n) : "待核") : format(n);

  function gems(values) {
    const line = element("div");
    line.className = "cost-gems";
    if (!values) line.textContent = "待核";
    else if (!sum(values)) line.textContent = "0";
    else for (const path of "FAWESDNGB") {
      if (!values[path]) continue;
      const name = path === "B" ? "血奴" : Codex.elements[path];
      const badge = element("span", name + " ×" + values[path]);
      badge.className = "kit-gem";
      badge.prepend(Codex.miniature("gem", path));
      line.append(badge);
    }
    return line;
  }

  function metric(label, value, note) {
    const box = element("div");
    box.append(element("span", label), element("strong", value), element("small", note));
    return box;
  }

  function section(parent, title, headers, expanded = false) {
    const details = element("details"), box = element("div"), table = element("table");
    details.open = expanded;
    box.className = "cost-scroll";
    cells(table.createTHead().insertRow(), headers, true);
    box.append(table);
    details.append(element("summary", title), box);
    parent.append(details);
    return table.createTBody();
  }

  function command(parent, cost, provinceId, people, own) {
    if (!cost.commanders.length) return;
    const sorted = cost.commanders.slice().sort((a,b) => sum(b.loss ?? {}) - sum(a.loss ?? {}));
    const body = section(parent, "指挥官随身宝石 · " + sorted.length,
      ["指挥官", "结算依据", "战前", "结算时", "损失"]);
    for (const c of sorted) {
      const row = body.insertRow(), name = row.insertCell();
      const outcome = people.get(c.uid)?.label;
      const hidden = !own && (outcome === "逃跑" || c.state === "retreat_loss");
      const status = {next:"下场开战", final:c.location === provinceId ? "战后在场" : "战后 #" + c.location,
        dead:"损失", post_loss:"战后损失", retreat_loss:own ? "逃跑后阵亡" : "逃跑", unknown:"待核"};
      name.append(element("b", (c.name || c.type) + " #" + c.uid), element("small", c.type));
      row.insertCell().textContent = outcome || status[c.state];
      row.insertCell().append(gems(c.before));
      if (hidden) {
        row.insertCell().textContent = "—";
        row.insertCell().textContent = "—";
      } else {
        if (["dead","post_loss","retreat_loss"].includes(c.state)) row.insertCell().textContent = "全损";
        else row.insertCell().append(gems(c.after));
        row.insertCell().append(gems(c.loss));
      }
    }
  }

  function equipment(parent, items) {
    if (!items.length) return;
    const body = section(parent, "装备去向 · " + items.length + " 种", ["装备", "减少", "本方回收", "待核", "净损失"], true);
    for (const item of items) {
      const tr = body.insertRow(), label = tr.insertCell();
      const link = Codex.link("relic", item.id, item.name);
      link.prepend(Codex.miniature("item", item.id));
      label.append(link, element("small", "#" + item.id));
      const people = element("details");
      people.className = "cost-ids";
      people.append(element("summary", "携带者"), element("p", "减少　" + ids(item.holders)));
      if (item.recipients.length) people.append(element("p", "本方新增　" + ids(item.recipients)));
      label.append(people);
      cells(tr, [item.dropped, item.recovered, item.pending, item.pending ? "待核" : item.lost]);
    }
  }

  function units(parent, rows, people, own) {
    const body = section(parent, "兵力与金币 · " + rows.length + " 类",
      ["单位类型", "战前", "战报余", "追加损失", "总损失", "单价", "估计金币"], true);
    const ordered = rows.slice().sort((a,b) => b.lost - a.lost);
    for (const unit of ordered) {
      const tr = body.insertRow(), label = tr.insertCell();
      label.append(Codex.unit(unit.type, unit.name), element("small", unit.commander ? "指挥官" : "士兵"));
      const tracked = (own ? [["逃跑后阵亡", unit.retreat_ids], ["全部损失", unit.lost_ids],
        ["战后在其他省份", unit.escaped_ids]] :
        [["阵亡", unit.lost_ids.filter(uid => people.get(uid)?.label === "阵亡")]])
        .filter(([,list]) => list.length);
      if (tracked.length) {
        const details = element("details");
        details.className = "cost-ids";
        details.append(element("summary", "单位编号"));
        for (const [title, list] of tracked) details.append(element("p", title + "　" + ids(list)));
        label.append(details);
      }
      cells(tr, [unit.before, unit.reported_after, unit.verified ? unit.additional : "待核",
        unit.lost < 0 ? "增加 " + (-unit.lost) : unit.lost,
        unit.unit_gold == null ? "未计价" : format(unit.unit_gold),
        unit.lost <= 0 ? "—" : unit.gold_loss == null ? "未计价" : format(unit.gold_loss)]);
    }
  }

  function outcomes(rows, trace, nationId, own) {
    const people = new Map(), losses = new Set();
    const add = (person, label) => people.set(person.uid, {...person, label});
    for (const row of rows) {
      const person = uid => ({uid, name:row.name, commander:row.commander});
      for (const uid of row.present_ids ?? []) add(person(uid), "存活");
      for (const uid of row.lost_ids ?? []) {
        if (row.verified) losses.add(uid);
        // A mixed group can include unidentified post-battle losses.
        if (row.additional === row.retreat_ids.length) add(person(uid), "阵亡");
      }
      for (const uid of row.retreat_ids ?? []) add(person(uid), own ? "逃跑后阵亡" : "逃跑");
    }
    for (const u of trace?.roster ?? []) {
      if (u.nation !== +nationId) continue;
      if (["left","resolving","retreat_loss","died"].includes(u.state)) {
        const dead = ["retreat_loss","died"].includes(u.state) || losses.has(u.uid);
        add(u, own && dead ? "逃跑后阵亡" : "逃跑");
      } else if (u.state === "dead") add(u, "阵亡");
      else if (u.state === "standing") add(u, "存活");
    }
    return people;
  }

  function rosterTable(parent, people, total) {
    if (!people.size) return;
    const order = ["逃跑", "逃跑后阵亡", "阵亡", "存活"];
    const box = element("div");
    box.className = "cost-panel trace-exits";
    const sorted = Array.from(people.values()).sort((a,b) =>
      order.indexOf(a.label) - order.indexOf(b.label) || Number(b.commander) - Number(a.commander) || a.uid - b.uid);
    const summary = order.map(label => [label, sorted.filter(u => u.label === label).length])
      .filter(([,n]) => n).map(([label,n]) => label + " " + n);
    const body = section(box, "单位名单 · " + summary.join(" / "), ["编号", "单位", "身份", "战斗结果"]);
    for (const u of sorted) cells(body.insertRow(), ["#" + u.uid, u.name, u.commander ? "指挥官" : "士兵", u.label]);
    parent.append(box);
    if (total > people.size) parent.append(element("small", "另有 " + (total - people.size) + " 名单位结果待核，未列入名单。"));
  }

  function payments(parent, trace, nationId, people) {
    if (!trace?.events) return;
    const rows = trace.events.filter(e => e.nation === +nationId);
    if (!rows.length) {
      parent.append(element("p", "未观测到本方扣除记录，不能据此判定未用宝石。"));
      return;
    }
    const account = trace.totals[nationId];
    const heading = element("h4", "回放施法扣除 · 实验");
    parent.append(heading);
    const standing = {};
    for (const e of rows) {
      if (e.status === "standing" && !e.temporary)
        standing[e.path] = (standing[e.path] || 0) + e.amount;
    }
    for (const [label, values] of [["随身合计", account.carried], ["其中战末在场存活", standing], ["临时宝石", account.temporary]]) {
      const list = gems(values);
      list.prepend(element("span", label));
      parent.append(list);
    }
    const casters = new Map();
    for (const e of rows) {
      if (!casters.has(e.uid)) casters.set(e.uid, {...e, carry:{}, temp:{}});
      const who = casters.get(e.uid), bag = e.temporary ? who.temp : who.carry;
      bag[e.path] = (bag[e.path] || 0) + e.amount;
    }
    const body = section(parent, "施法者 · " + casters.size + " 人", ["指挥官", "战末状态", "随身消耗", "临时消耗"], true);
    for (const u of casters.values()) {
      const row = body.insertRow();
      cells(row, [u.name + " #" + u.uid, people.get(u.uid)?.label ?? "待核"]);
      row.insertCell().append(gems(u.carry));
      row.insertCell().append(gems(u.temp));
    }
    const events = section(parent, "逐次扣除 · " + rows.length + " 条", ["战斗轮", "编号", "来源", "用量", "余量"]);
    for (const e of rows) {
      const row = events.insertRow();
      cells(row, [e.round, "#" + e.uid, e.temporary ? "临时" : "随身"]);
      row.insertCell().append(gems({[e.path]: e.amount}));
      row.insertCell().textContent = e.left;
    }
  }

  let pending = null, currentView = null, notice = "";
  const traces = new WeakMap();
  const password = id("trace-password");
  const sameView = (a,b) => !!a.view_hash && a.view_hash === b.view_hash && a.view_nation === b.view_nation;
  function queue(battle) {
    return [battle, ...reports.filter(other => other !== battle && sameView(battle,other))]
      .filter(item => !traces.get(item)?.events);
  }
  function mark(battle) {
    const index = reports.indexOf(battle);
    if (index < 0) return;
    const option = select.options[index], trace = traces.get(battle);
    const prefix = trace?.error ? "⚠ " : trace?.events ? "✓ " : "";
    option.textContent = prefix + option.textContent.replace(/^[✓⚠] /, "");
  }
  function renderCapture(battle) {
    const auto = !!capabilities?.auto_replay && !!battle.view_hash && battle.view_nation != null;
    id("trace-tools").hidden = !capabilities?.replay_capture;
    id("trace-auto").hidden = !auto;
    if (!currentView || !sameView(currentView,battle)) {
      if (pending && currentView) pending.stop = true;
      password.value = "";
      currentView = battle;
    }
    const count = queue(battle).length;
    id("trace-view").textContent = auto ? nation(battle.view_nation) + " · 回放密码" : "";
    id("trace-turn").disabled = id("trace-manual").disabled = password.disabled = !!pending;
    id("trace-batch").disabled = !!pending || !count;
    id("trace-batch").textContent = "连续采集未完成 · " + count;
    id("trace-stop").hidden = !pending || pending.total <= 1;
    id("trace-stop").disabled = !!pending?.stop;
    const trace = traces.get(battle);
    const help = auto ?
      "LLDB 实验功能。连续采集限当前列表的同一国家视角。密码只在本窗口临时复用，切换视角或关闭后清空。" :
      "请在独立游戏窗口中播放所选战报至结束，可按 T 快进。";
    const result = trace?.error ? "采集停止 · " + trace.error : (trace?.events ? "回放扣除不含血奴，与阵亡全损不重复相加。" +
      (trace.unassigned.length || trace.unmatched.length ? "部分编号无法匹配，已排除。" : "") : help);
    id("trace-status").textContent = pending ?
      "正在采集 " + pending.step + " / " + pending.total + " · #" + pending.battle.province + "　" +
      (pending.stop ? "本场结束后将停止。" : pending.auto ?
        "请勿操作回放窗口。若密码框保持空白，可在游戏内输入。关闭游戏窗口可取消。" :
        "请手动打开这场战报并播放到结束。") : [notice, result].filter(Boolean).join("　");
  }

  async function capture(auto, batch) {
    const first = reports[select.selectedIndex], turn = source;
    if (!first || pending) return;
    const jobs = batch ? queue(first) : [first];
    if (!jobs.length) return;
    notice = "";
    const job = pending = {auto, total:jobs.length, stop:false, step:0};
    let done = 0;
    try {
      for (const battle of jobs) {
        if (job.stop || turn !== source) break;
        job.battle = battle;
        job.step++;
        renderCapture(reports[select.selectedIndex]);
        const request = {id:turn.id, index:turn.battle_costs.indexOf(battle), auto, view:battle.view_hash};
        if (auto && password.value && sameView(currentView,battle)) request.password = password.value;
        try {
          const result = await api("turn-trace", null, request);
          traces.set(battle, result);
          done++;
        } catch (error) {
          traces.set(battle, {...traces.get(battle),error:error.message});
          if (turn === source) {
            if (auto && sameView(currentView,battle)) password.value = "";
            if (reports[select.selectedIndex] !== battle)
              notice = "采集停止 · #" + battle.province + "　" + error.message;
          }
          break;
        } finally {
          if (turn === source) mark(battle);
        }
        if (turn === source && reports[select.selectedIndex] === battle) show(select.selectedIndex);
      }
      if (turn === source && !notice && batch) notice = "本次采集完成 " + done + " / " + jobs.length + " 场。";
    } finally {
      pending = null;
      if (reports[select.selectedIndex]) renderCapture(reports[select.selectedIndex]);
    }
  }
  on(id("trace-turn"), "click", () => capture(true,false));
  on(id("trace-manual"), "click", () => capture(false,false));
  on(id("trace-batch"), "click", () => capture(true,true));
  on(id("trace-stop"), "click", () => {
    if (pending) pending.stop = true;
    renderCapture(reports[select.selectedIndex]);
  });

  function panel(cost, rows, role, name, side, provinceId, trace, own = side === "player") {
    const people = outcomes(rows, trace, cost.nation, own);
    const wrap = element("section"), heading = element("h3", role + " · " + name);
    wrap.className = "cost-panel " + side;
    if (flagNations.has(cost.nation)) {
      const flag = element("img");
      flag.src = "flags/" + cost.nation + ".png";
      flag.alt = "";
      heading.prepend(flag);
    }
    const partial = cost.incomplete.includes("gems"), gear = cost.incomplete.includes("gear");
    const roster = cost.incomplete.includes("roster");
    const lost = rows.reduce((n, row) => n + Math.max(0, row.lost), 0);
    const items = key => cost.items.reduce((n, item) => n + item[key], 0);
    const overview = element("div");
    overview.className = "cost-overview";
    overview.append(
      metric("金币估损", costText(cost.gold, roster || cost.unpriced),
        "损失 " + lost + " 单位" + (cost.unpriced ? " · " + cost.unpriced + " 未计价" : "")),
      metric("宝石与血奴", costText(sum(cost.gems), partial),
        "幸存者 " + costText(sum(cost.spent), partial) + " · 阵亡 " + costText(sum(cost.fallen), partial)),
      metric("装备净损失", costText(items("lost"), gear || items("pending")),
        "本方回收 " + costText(items("recovered"), gear) + (items("pending") ? " · " + items("pending") + " 待核" : "")));
    wrap.append(heading, overview);
    const extra = roster && !cost.additional ? "战后追加损失待核" :
      "战报外追加 " + costText(cost.additional, roster) + " 个单位";
    const delta = element("p", extra + (own && cost.retreat_ids.length ?
      "　确认逃跑后阵亡 " + cost.retreat_ids.length + " 人　" + ids(cost.retreat_ids) : ""));
    delta.className = "cost-delta";
    wrap.append(delta);
    for (const [text, value] of [["幸存者净消耗", cost.spent], ["阵亡者随身损失", cost.fallen]]) {
      if (!sum(value)) continue;
      const line = gems(value);
      line.prepend(element("span", text));
      wrap.append(line);
    }
    const notes = [];
    if (cost.incomplete.includes("no_post")) notes.push("缺少该国完整战后名册，部分战损待核");
    if (roster && !cost.incomplete.includes("no_post")) notes.push("部分单位的身份或去向无法核实");
    if (cost.incomplete.includes("alignment")) notes.push("部分单位与战报名单不匹配，沿用战报人数");
    if (cost.bad_items) notes.push(cost.bad_items + " 名指挥官的装备槽异常，装备回收待核");
    if (cost.unresolved) notes.push(cost.unresolved + " 名指挥官的消耗或装备去向待核");
    if (notes.length) {
      const note = element("p", notes.join("。") + "。仅汇总可核实部分。");
      note.className = "cost-warning";
      wrap.append(note);
    }
    rosterTable(wrap, people, rows.reduce((sum,u) => sum + u.before, 0));
    payments(wrap, trace, cost.nation, people);
    command(wrap, cost, provinceId, people, own);
    equipment(wrap, cost.items);
    units(wrap, rows, people, own);
    const note = element("p", "追加损失按战报与战后名册之差估算。连战以该单位下次参战时的携带量结算。宝石按净减少量计，补给可能抵消消耗。回收按本方幸存者新增的同种装备推算，同种战利品无法区分来源。");
    note.className = "cost-note";
    wrap.append(note);
    return wrap;
  }

  const nation = n => source.nations[n] ?? (n === 0 ? "独立势力" : "国家 #" + n);
  function show(index) {
    const battle = reports[index];
    if (!battle) return;
    select.value = String(index);
    renderCapture(battle);
    id("prev-cost").disabled = !index;
    id("next-cost").disabled = index === reports.length - 1;
    const root = id("cost-sides");
    root.replaceChildren();
    for (const [n, role] of [[battle.attacker, "进攻"], [battle.defender, "防守"]]) {
      const cost = battle.sides[n];
      if (!cost) continue;
      const left = n === source.nation || (![battle.attacker,battle.defender].includes(source.nation) && n === battle.attacker);
      root.append(panel(cost, cost.rows, role, nation(n), left ? "player" : "enemy", battle.province, traces.get(battle), n === source.nation));
    }
    if (root.children.length === 1) {
      const absent = battle.sides[battle.attacker] ? battle.defender : battle.attacker;
      const note = element("p", nation(absent) + " 的战报未列出常规参战单位。");
      note.className = "cost-missing";
      root.prepend(note);
    }
    dialog.scrollTop = 0;
  }

  function open(local) {
    source = info;
    reports = (source?.battle_costs ?? []).filter(b => !local || b.province === province);
    if (!reports.length) return;
    id("cost-title").textContent = "第 " + source.turn + " 回合 · " + (local ? "本省" : "战斗") + "损耗";
    options(select, reports.map((battle,i) => {
      const p = battle.province, name = source.provinces[p]?.name ?? "";
      return [i, (i + 1) + " / " + reports.length + "　#" + p + " " + name + "　" +
        nation(battle.attacker) + "　→　" + nation(battle.defender)];
    }));
    reports.forEach(mark);
    show(Math.max(0, reports.findIndex(b => b.province === province)));
    dialog.showModal();
  }

  on(id("open-costs"), "click", () => open(false));
  on(id("province-costs"), "click", () => open(true));
  on(id("close-costs"), "click", () => dialog.close());
  on(id("prev-cost"), "click", () => show(select.selectedIndex - 1));
  on(id("next-cost"), "click", () => show(select.selectedIndex + 1));
  on(select, "change", () => show(select.selectedIndex));
  dialog.addEventListener("close", () => {
    if (pending) pending.stop = true;
    password.value = "";
    currentView = null;
    notice = "";
    source = null;
    reports = [];
    id("cost-sides").replaceChildren();
  });
  return {panel, outcomes, rosterTable};
})();
