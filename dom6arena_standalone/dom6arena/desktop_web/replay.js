"use strict";

// Game IDs stay stable when results arrive out of order or the archive is filtered.
const ReplayQueue = (() => {
  const groups = new Map(), panels = new WeakMap();
  let job = null;
  function group({output, entry}) {
    const key = JSON.stringify([output, entry]);
    if (!groups.has(key)) groups.set(key, {
      selected:new Set(), journals:new Map(), errors:new Map(), note:""
    });
    return groups.get(key);
  }
  function matches(row, summary) {
    return summary?.count && ["seed","winner","province"].every(k => summary[k] === row[k]);
  }
  function restore(row, scope) {
    const summary = group(scope).journals.get(row.game);
    if (matches(row, summary)) row.combat = summary;
  }
  function eligible(row) {
    return row.mode === "auto" && !!row.seed && !row.combat?.count &&
      row.save !== false && row.log !== false && row.detail !== false;
  }
  function refresh() {
    for (const panel of document.querySelectorAll(".replay-batch")) panels.get(panel)?.();
    const footer = id("replay-status");
    footer.hidden = !job;
    if (job) footer.textContent = "回放补抓　" + progress();
    renderDetail();
  }

  function mount(panel, scope, all, visible, body, column) {
    panel.hidden = true;
    panels.delete(panel);
    panel.replaceChildren();
    if (!capabilities.auto_replay || !scope.entry || !all.some(row => row.mode === "auto")) return;
    const state = group(scope);
    const picks = state.selected;
    const chosen = () => all.filter(row => eligible(row) && picks.has(row.game));
    const choices = visible.map((row, i) => {
      const cell = body.rows[i].cells[column], label = element("label");
      const box = element("input"), flag = element("small");
      box.type = "checkbox";
      box.setAttribute("aria-label", "补抓第 " + cell.textContent + " 场");
      box.onchange = () => {
        if (box.checked) picks.add(row.game);
        else picks.delete(row.game);
        refresh();
      };
      label.className = "replay-pick";
      label.append(box, cell.textContent, flag);
      cell.replaceChildren(label);
      return {row, box, flag, tr:cell.parentElement};
    });
    const label = element("label"), toggle = element("input");
    toggle.type = "checkbox";
    label.append(toggle, visible.length === all.length ? "全选缺失日志" : "全选筛选结果");
    toggle.onchange = () => {
      for (const row of visible.filter(eligible)) {
        if (toggle.checked) picks.add(row.game);
        else picks.delete(row.game);
      }
      refresh();
    };
    const start = element("button"), clear = element("button","清空"), stop = element("button","取消补抓");
    start.className = "gilded";
    start.onclick = () => run(scope, chosen());
    clear.onclick = () => { picks.clear(); refresh(); };
    stop.onclick = cancel;
    const info = element("span"), errors = element("details");
    info.setAttribute("role","status");
    panel.className = "bar replay-batch";
    panel.append(label, start, clear, info, stop, errors);
    function update() {
      for (const row of all) restore(row, scope);
      const busy = job?.state === state, missing = visible.filter(eligible), any = all.some(eligible);
      const count = chosen().length, here = missing.filter(row => picks.has(row.game)).length;
      panel.hidden = !busy && !any && !state.note;
      start.textContent = "自动补抓" + (count ? " · " + count + " 场" : "");
      toggle.checked = !!here && here === missing.length;
      toggle.indeterminate = !!here && here < missing.length;
      toggle.disabled = !!job || !missing.length;
      start.disabled = !!job || !count;
      clear.hidden = !count || busy;
      start.hidden = label.hidden = busy || !any;
      stop.hidden = !busy;
      stop.disabled = !job?.task || job.cancelling;
      info.textContent = busy ? progress() : count > here ? "含筛选外 " + (count-here) + " 场" : state.note;
      for (const {row,box,flag,tr} of choices) {
        const failed = state.errors.get(row.game);
        const current = busy && job.current === row.game;
        box.checked = eligible(row) && picks.has(row.game);
        box.disabled = !!job || !eligible(row);
        box.hidden = !eligible(row);
        flag.textContent = failed ? "失败" : current ? "回放中" : "";
        flag.title = failed || "";
        flag.hidden = !flag.textContent;
        tr.classList.toggle("replay-selected", box.checked);
        tr.classList.toggle("replay-current", current);
      }
      errors.hidden = !state.errors.size;
      if (state.errors.size) {
        errors.replaceChildren(element("summary", "查看 " + state.errors.size + " 场失败原因"));
        for (const row of all) {
          const error = state.errors.get(row.game);
          if (error) errors.append(element("p","第 " + row.battle + " 场 · " + error));
        }
      }
    }
    panels.set(panel,update);
    update();
  }

  function progress() {
    if (job.cancelling) return "正在取消补抓…";
    if (!job.current) return job.message;
    const row = job.rows.get(job.current);
    return job.position + " / " + job.rows.size + "　第 " + (row.battle || job.index) + " 场 · " + job.message;
  }
  async function cancel() {
    const current = job;
    if (!current?.task || current.cancelling) return;
    current.cancelling = true;
    refresh();
    try { await current.task.cancel(); }
    catch (error) {
      current.cancelling = false;
      current.message = error.message;
      refresh();
    }
  }
  function record(row, summary, error) {
    const {state} = job;
    if (!error && !matches(row, summary)) error = "回放与原场战报不符";
    if (error) {
      state.errors.set(row.game, error);
      job.failed++;
      return;
    }
    row.combat = summary;
    state.journals.set(row.game, summary);
    state.selected.delete(row.game);
    job.done++;
    for (const button of document.querySelectorAll("[data-journal-game]")) {
      if (button.dataset.journalGame === row.game && button.dataset.journalOutput === job.scope.output)
        combatHint(button, row, job.scope);
    }
    if (activeBattle && group(activeBattle.args) === state && activeBattle.args.game === row.game) {
      activeBattle.result.combat = summary;
      id("view-combat").hidden = id("view-review").hidden = false;
      id("combat-warning").hidden = !summary.truncated;
      id("combat-warning").textContent = summary.truncated ?
        "日志超过游戏容量，仅保留末尾 " + number.format(summary.count) + " 条" : "";
    }
  }

  async function run(scope, selected, {manual=false, detail=false, index} = {}) {
    if (job || !selected.length) return;
    const state = group(scope), rows = new Map(selected.map(row => [row.game,row]));
    const first = selected[0], {output,entry} = scope;
    const target = manual ? {game:first.game} : {games:[...rows.keys()]};
    for (const game of rows.keys()) state.errors.delete(game);
    job = {scope, state, rows, index, done:0, failed:0, skipped:0, message:"正在载入原场回放…"};
    state.note = "";
    if (detail) id("combat-warning").hidden = true;
    refresh();
    let failure, cancelled = false, openReview = false;
    try {
      job.task = await TestTask.start("recapture", {output, entry, ...target, engine:paths.engine});
      for await (const events of job.task.updates()) {
        for (const event of events) {
          if (event.position && rows.has(event.game)) {
            job.current = event.game;
            job.position = event.position;
            job.message = "正在载入…";
          }
          if (event.message) job.message = event.message;
          if (event.error || event.line) failure = event.error || event.line;
          if (event.cancelled) cancelled = true;
          if ((event.combat || event.failed) && rows.has(event.game)) {
            record(rows.get(event.game), event.combat, event.failed);
            if (event.skipped) job.skipped++;
            job.current = null;
          }
        }
        refresh();
      }
      if (!cancelled && job.done + job.failed !== rows.size) throw new Error(failure || "补抓中断");
      const report = [cancelled ? "已取消补抓" : "补抓结束", "已保存 " + (job.done-job.skipped) + " 场"];
      if (job.skipped) report.push("已存在 " + job.skipped + " 场");
      if (job.failed) report.push("失败 " + job.failed + " 场");
      state.note = report.join(" · ");
      if (detail && job.done) {
        state.note = "已补抓 " + number.format(first.combat.count) + " 条战斗记录";
        openReview = activeBattle && group(activeBattle.args) === state && activeBattle.args.game === first.game;
      }
    } catch (error) {
      state.note = error.message;
      if (detail) state.errors.set(first.game,error.message);
    } finally {
      job = null;
      refresh();
      status(state.note);
    }
    if (openReview) await CombatReview.open();
  }

  function renderDetail() {
    if (!activeBattle) return;
    const {result, args, data} = activeBattle, state = group(args);
    const busy = job?.state === state && job.rows.has(args.game) && !result.combat?.count;
    const start = id("recapture"), manual = id("manual-replay");
    start.hidden = !capabilities.replay_capture || !args.entry || !eligible(result) || busy;
    start.textContent = capabilities.auto_replay ? "自动补抓日志" : "回放补抓日志";
    start.title = capabilities.auto_replay ? "自动选国、播放并快进" : "在游戏中播放指定战报";
    manual.title = "手动选择战报并快进，结束时自动采集详细日志";
    manual.hidden = start.hidden || !capabilities.auto_replay;
    manual.disabled = start.disabled = !!job || !data?.log_matched;
    id("recapture-progress").hidden = !busy;
    if (busy) {
      id("recapture-message").textContent = progress();
      id("recapture-cancel").disabled = !job.task || job.cancelling;
      id("recapture-cancel").textContent = job.rows.size > 1 ? "取消整批补抓" : "取消补抓";
    } else if (state.errors.has(args.game)) {
      id("combat-warning").hidden = false;
      id("combat-warning").textContent = state.errors.get(args.game);
    }
  }

  function single(manual) {
    const battle = activeBattle;
    if (battle?.data?.log_matched && eligible(battle.result))
      return run(battle.args, [battle.result], {manual, detail:true, index:battle.index});
  }
  on(id("replay-status"), "click", () => {
    if (job) return openArchive(job.scope.entry, job.scope.output);
  });
  on(id("recapture"), "click", () => single(!capabilities.auto_replay));
  on(id("manual-replay"), "click", () => single(true));
  on(id("recapture-cancel"), "click", cancel);
  return {mount, renderDetail, restore};
})();

function combatHint(button, result, scope) {
  ReplayQueue.restore(result,scope);
  button.dataset.journalGame = result.game;
  button.dataset.journalOutput = scope.output;
  button.dataset.title ??= button.textContent;
  button.textContent = button.dataset.title;
  const info = result.combat;
  if (!info) return;
  const partial = info.truncated || info.error;
  button.textContent += partial ? " ⚠" : " ▤";
  button.title = info.error || "详细战斗日志 · " + (partial ? "末尾 " : "") + number.format(info.count) + " 条";
}
