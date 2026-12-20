"use strict";

// A roster key covers the ordered (type, uid) pairs from the .trn. Only
// compare row numbers inside one unchanged source, never across provinces.
function reconcileOrders(pick, previous, next, autoAttack) {
  if (next.province !== pick.province || (previous && previous.key !== next.key) ||
      (pick.selection && pick.selection.key !== next.key))
    throw new Error("省 " + pick.province + " 的部队已变化，请重读存档");
  if (pick.kind !== "own") return {selection:pick.selection, changes:0};
  if ((previous?.order_hash || pick.order_hash) && !next.order_hash)
    throw new Error(pick.trn.replace(/\.trn$/i, ".2h") + " 已缺失，请检查存档");
  if (!previous) return {selection:pick.selection, changes:0};
  if (previous.units.length !== next.units.length)
    throw new Error("省 " + pick.province + " 的单位数已变化，请重读存档");
  const active = rosterSelection(previous.units, autoAttack, pick.selection);
  let changes = 0;
  for (const unit of next.units) {
    const before = previous.units[unit.id];
    if (!before || before.uid !== unit.uid || before.commander !== unit.commander)
      throw new Error("省 " + pick.province + " 的指挥官身份已变化，请重读存档");
    if (unit.commander || before.leader === unit.leader) continue;
    changes++;
    if (unit.leader != null && active.has(unit.leader)) active.add(unit.id);
    else active.delete(unit.id);
  }
  // Leave an automatic source automatic when its defaults still give the
  // same roster. A captain losing the last soldier may need an explicit pick.
  if (!pick.selection) {
    const defaults = rosterSelection(next.units, autoAttack);
    if (defaults.size === active.size && [...active].every(i => defaults.has(i)))
      return {selection:undefined, changes};
  }
  return {selection:rosterSnapshot(next.key, next.units, active), changes};
}

// Only live, present-day formations can receive revised orders. Battle
// reports and archived .2h files belong to the turn that produced them.
function refreshableOrders(source, picks) {
  if (!source || source.snapshot) return [];
  return picks.filter(pick => pick.kind === "own");
}

window.OrderRefresh = (() => {
  const sides = ["player", "enemy"], snapshots = new WeakMap();
  const button = id("refresh-orders"), note = id("order-message");
  let busy = false;
  const auto = side => id("mode").value !== "prebattle" && id("attacker").value === side;
  function message(text, error=false) {
    note.hidden = !text;
    note.textContent = text;
    note.classList.toggle("error", error);
  }
  const currentPicks = side => refreshableOrders(sideInfo(side), selections[side]);
  function render() {
    const editable = sides.some(side => currentPicks(side).length);
    button.title = sides.some(side => sideInfo(side)?.snapshot) ?
      "仅刷新当前存档的命令，备份使用原有 .2h" : "重读双方现有军队的命令，保留参战筛选";
    button.disabled = !editable || busy || running || changingSource || !primary;
    button.setAttribute("aria-busy", String(busy));
    if (!editable && !busy) message("");
    id("reload").title = primary ? "重读双方存档和地图，清空所选部队" : "重新扫描存档";
    for (const side of sides) {
      const bar = armies[side].circles, group = selections[side];
      const counts = reinforcementCounts(group, group.map(p => snapshots.get(p)), auto(side));
      bar.replaceChildren();
      if (counts) for (const [key, [name]] of Object.entries(circles)) {
        const masters = counts[key + "master"] || 0, slaves = counts[key + "slave"] || 0;
        if (masters || slaves) bar.append(element("span", name + "　主 " + masters + " · 奴 " + slaves));
      }
      bar.hidden = !bar.childElementCount;
    }
  }
  function save(pick, source) {
    // Keep the comparison data out of request.json, plans and archive entries.
    const units = source.units.map(({id,uid,commander,leader,formed,pretender,roles}) =>
      ({id,uid,commander,leader,formed,pretender,roles}));
    const {key, province, order_hash} = source;
    snapshots.set(pick, {key, province, order_hash, units});
    if (pick.kind === "own") pick.order_hash = order_hash;
  }
  async function remember(side, pick) {
    message("");
    try {
      const result = await api("preview", null, {...sourceIds(), player:[], enemy:[], [side]:[pick],
        attacker:id("attacker").value, roster:true});
      if (!selections[side].includes(pick) || snapshots.has(pick)) return;
      save(pick, result[side][0]);
      render();
    } catch (error) {
      if (selections[side].includes(pick) && !snapshots.has(pick)) message(error.message, true);
    }
  }
  async function refresh() {
    if (button.disabled) return;
    const ids = sourceIds(), attacker = id("attacker").value, mode = id("mode").value;
    const groups = {}, payload = {...ids, attacker, roster:true};
    for (const side of sides) {
      groups[side] = currentPicks(side);
      payload[side] = groups[side].map(({order_hash, ...pick}) => pick);
    }
    busy = true;
    refreshArmies();
    message("正在读取双方命令…");
    try {
      const result = await api("preview", null, payload);
      if (primary?.id !== ids.id || opponent?.id !== ids.enemy_id ||
          sides.some(s => {
            const current = currentPicks(s);
            return groups[s].length !== current.length || groups[s].some((p,i) => p !== current[i]);
          }))
        return message("");
      if (attacker !== id("attacker").value || mode !== id("mode").value)
        throw new Error("攻守或模式已切换，请再次刷新 .2h");
      if (result.stale_orders) throw new Error("命令过期或校验失败，双方名单均未更新");
      const updates = [], files = new Set();
      let changed = 0, moved = 0;
      for (const side of sides) {
        const source = sideInfo(side);
        for (const [index, pick] of groups[side].entries()) {
          const next = result[side][index], old = snapshots.get(pick);
          const {selection, changes} = reconcileOrders(pick, old, next, auto(side));
          if (next.order_hash) {
            const name = source.game + "/" + pick.trn;
            if (!files.has(name) && old?.order_hash !== next.order_hash) changed++;
            files.add(name);
          }
          moved += changes;
          updates.push({pick, next, selection});
        }
      }
      // No mutation until both views and every reinforcement have passed.
      for (const {pick, next, selection} of updates) {
        if (selection) pick.selection = selection;
        save(pick, next);
      }
      const empty = updates.find(u => u.selection?.ids.length === 0);
      if (empty) message("省 " + empty.pick.province + " 已无出阵单位，请重新筛选或移除", true);
      else message(files.size ? "已读取 " + files.size + " 份 .2h · " + changed + " 份更新 · " + moved + " 名士兵改隶" :
        "没有本回合的 .2h，沿用回合初编队");
    } catch (error) {
      message(error.message, true);
    } finally {
      busy = false;
      refreshArmies();
    }
  }
  on(button, "click", refresh);
  on(id("attacker"), "change", render);
  on(id("mode"), "change", render);
  return {remember, render, save, get busy() { return busy; }};
})();
