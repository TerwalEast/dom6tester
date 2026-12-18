"use strict";

// A review is built lazily from one archived encounter. All references are
// battle-local unit numbers or original (zero-based) journal indices.
window.CombatReview = (() => {
  const kinds = {spell:"法术",weapon:"近战",ranged:"远程",effect:"附加效果",counter:"反击",
    dot:"持续与过劳",field:"战场效果",other:"独立掷骰"};
  const statuses = {confirmed:"明确",inferred:"推定",unknown:"未确认"};
  const slaves = new Set(["Communion Slave","Sabbath Slave","Chorus Slave"]);
  const fmt = value => number.format(value);
  const node = (tag, cls, text) => {
    const el = element(tag,text);
    if (cls) el.className = cls;
    return el;
  };
  function button(text, action, cls = "") {
    const b = node("button",cls,text);
    b.type = "button";
    on(b,"click",action);
    return b;
  }
  const current = () => activeBattle?.review;
  const keyOf = e => e.kind + "/" + e.name;
  const total = (items, key) => items.reduce((sum,item) => sum + (item[key] || 0),0);
  const isRoll = e => e.roll != null && e.roll_i == null;
  const points = e => e.hp ?? e.fatigue ?? e.poison ?? e.roll ?? 0;
  const pointsLabel = e => e.cast ? "施放" : e.hp != null ? "伤害" : e.fatigue != null ?
    "疲劳" : e.poison != null ? "施毒" : "掷骰";
  const amount = e => pointsLabel(e) + (e.cast ? "" : " " + fmt(points(e)));
  const byName = item => item.label.toLowerCase();
  const statusName = d => d ? statuses[d.status] : "—";

  function indexBattle(battle, data) {
    const s = {data, units:new Map(), byIndex:new Map(), tab:"sources",
      selected:null, sort:"hp", down:true, shown:[], columns:[], reused:new Set(data.reused)};
    const unit = uid => {
      if (!s.units.has(uid)) s.units.set(uid,{uid,label:"#" + uid, nation:"?", outgoing:[],incoming:[]});
      return s.units.get(uid);
    };
    for (const row of battle.data.participants) {
      const u = unit(row.uid);
      if (s.reused.has(row.uid)) { u.label = "#" + row.uid + " · 编号重复"; continue; }
      Object.assign(u,{label:row.name + "  #" + row.uid, nation:row.nation ?? "?",
        commander:row.commander,starting:row.starting,type:row.type,row});
    }
    for (const d of data.deaths) unit(d.uid).death = d;
    for (const e of data.events) {
      if (s.reused.has(e.a)) e.a = -1;
      if (s.reused.has(e.b)) e.b = -1;
      const src = e.a >= 0 ? unit(e.a) : null, dst = e.b >= 0 ? unit(e.b) : null;
      e.side = src?.nation ?? "?";
      e.friendly = e.side !== "?" && dst?.nation === e.side ? e.hp || 0 : 0;
      e.inferred = dst?.death?.status === "inferred" && dst.death.hit === e.i;
      e.onlyRoll = isRoll(e) ? e.roll : 0;
      if (e.cast && slaves.has(e.name) && src) src.slave = true;
      src?.outgoing.push(e);
      dst?.incoming.push(e);
      if (e.check_target != null && !s.reused.has(e.check_target)) unit(e.check_target);
      s.byIndex.set(e.i,e);
    }
    for (const u of s.units.values()) {
      const out = stats(u.outgoing);
      Object.assign(u,out,{taken:total(u.incoming,"hp"),fatigueTaken:total(u.incoming,"fatigue"),
        poisonTaken:total(u.incoming,"poison"),deathLabel:statusName(u.death)});
      if (u.death) {
        const hit = s.byIndex.get(u.death.hit);
        u.cause = hit?.name || (u.death.status === "unknown" ? "—" : u.death.reason);
        u.killer = hit?.a >= 0 ? s.units.get(hit.a).label : "—";
        u.last = hit ? amount(hit) : "—";
        u.deathOrder = u.death.line ?? Infinity;
      }
    }
    return s;
  }

  function stats(events) {
    const casts = events.filter(e=>e.cast).length, hp = total(events,"hp");
    return {casts,hp,perCast:casts ? Math.round(10*hp/casts)/10 : null,
      friendly:total(events,"friendly"),
      fatigue:total(events,"fatigue"),poison:total(events,"poison"),onlyRoll:total(events,"onlyRoll"),
      kills:events.filter(e=>e.kill).length, inferred:events.filter(e=>e.inferred).length,
      checks:events.filter(e=>e.mr).length, passed:events.filter(e=>e.mr==="fail").length};
  }

  function groups(events, spellView) {
    const book = new Map();
    for (const e of events) {
      if (spellView ? e.kind !== "spell" : e.cast) continue;
      const key = keyOf(e);
      if (!book.has(key)) book.set(key,{key,label:e.name,kind:e.kind,events:[]});
      book.get(key).events.push(e);
    }
    return Array.from(book.values(),g => Object.assign(g,stats(g.events)));
  }

  const columns = {
    sources:[["label","来源"],["hp","伤害"],["friendly","友伤"],["fatigue","疲劳"],["poison","施毒"],
      ["onlyRoll","仅掷骰"],["kills","击杀"],["inferred","推定"]],
    spells:[["label","法术"],["casts","施放"],["hp","伤害"],["perCast","伤害/次"],["friendly","友伤"],
      ["fatigue","疲劳"],["passed","穿透"],["checks","检定"],["kills","击杀"],["inferred","推定"]],
    units:[["label","单位"],["hp","造成伤害"],["taken","承受伤害"],["fatigueTaken","承受疲劳"],
      ["poisonTaken","中毒量"],["kills","击杀"],["inferred","推定"],["deathLabel","死因"]],
    deaths:[["label","阵亡单位"],["deathLabel","判定"],["cause","死因"],["killer","来源单位"],["last","致死记录"]]
  };
  const titles = {hp:"游戏结算值，包括过量伤害",friendly:"对开战时同阵营单位造成的伤害，含自身",
    onlyRoll:"独立的掷骰值，不计入伤害",kills:"明确标注击杀的命中次数",inferred:"推定致死次数，单列",
    passed:"目标抗性检定失败次数",checks:"可关联的魔抗检定，含抵抗、减弱和穿透",
    taken:"已记录的结算伤害总和，可能包含过量部分",poison:"施加的毒素量，后续掉血另计"};
  const unitFilters = [["commander","指挥官"],["slave","施放奴隶法术"],["starting","初始阵容"],["later","战斗中出现"]];
  const sideName = side => side === "?" ? "归属未明" : activeBattle.nations[side] ?? String(side);
  function setTab(s, tab, uid = null) {
    s.tab = tab;
    s.sort = tab === "deaths" ? "deathOrder" : "hp";
    s.down = tab !== "deaths";
    s.selected = null;
    for (const b of id("review-tabs").children) b.setAttribute("aria-pressed",String(b.value===tab));
    const unitTab = tab==="units" || tab==="deaths";
    const filters = tab==="sources" ? Object.entries(kinds) :
      tab==="spells" ? [["damaging","造成伤害"],["fatigue","造成疲劳"],["checks","魔抗检定"],["friendly","有友伤"]] :
      tab==="deaths" ? [...Object.entries(statuses),...unitFilters] : unitFilters;
    options(id("review-filter"),[["",unitTab ? "全部单位" : "全部类别"], ...filters]);
    const search = id("review-search");
    search.placeholder = unitTab ? "单位、#编号或死因" : tab==="spells" ? "法术名" : "武器、法术或效果";
    search.value = uid == null ? "" : "#" + uid;
    if (uid != null) id("review-side").value = "";
    id("review-side").title = unitTab ? "按单位开战时的阵营" : "按伤害来源或施法者阵营";
    draw(s);
  }

  function filtered(s) {
    const side = id("review-side").value, filter = id("review-filter").value;
    const query = id("review-search").value.trim().toLowerCase();
    const match = n => !side || String(n)===side;
    if (s.tab==="units" || s.tab==="deaths") {
      return [...s.units.values()].filter(u => {
        if (!match(u.nation) || s.tab==="deaths" && !u.death) return false;
        if (filter && !(filter==="later" ? u.starting===false :
          Object.hasOwn(statuses,filter) ? u.death?.status===filter : u[filter])) return false;
        if (/^#?\d+$/.test(query)) return u.uid===Number(query.replace("#",""));
        return !query || [u.label,u.type,u.cause,u.killer,u.death?.reason].filter(Boolean).join(" ").toLowerCase().includes(query);
      });
    }
    return groups(s.data.events.filter(e=>match(e.side)),s.tab==="spells").filter(g =>
      (!filter || g.kind===filter || (filter==="damaging" ? g.hp>0 : g[filter]>0)) &&
      (!query || byName(g).includes(query) || kinds[g.kind].includes(query)));
  }

  function totals(s) {
    const rows = s.shown, sum = key=>total(rows,key);
    const entries = s.tab==="deaths" ? [["死亡记录",rows.length], ...Object.entries(statuses).map(
      ([key,label])=>[label,rows.filter(u=>u.death.status===key).length])] :
      s.tab==="units" ? [["单位",rows.length],["造成伤害",sum("hp")],["承受伤害",sum("taken")],["击杀",sum("kills")]] :
      s.tab==="spells" ? [["施放",sum("casts")],["直接伤害",sum("hp")],["其中友伤",sum("friendly")],["疲劳",sum("fatigue")]] :
      [["结算伤害",sum("hp")],["其中友伤",sum("friendly")],["疲劳",sum("fatigue")],["明确击杀",sum("kills")]];
    const bar = id("review-totals");
    bar.dataset.tab = s.tab;
    bar.replaceChildren();
    for (const [name,value] of entries) {
      const box = element("div");
      box.append(element("small",name),element("strong",fmt(value)));
      bar.append(box);
    }
  }

  const rowId = row => row.key ?? row.uid;
  function draw(s) {
    s.columns = columns[s.tab];
    s.shown = filtered(s);
    if (s.data.truncated && s.tab==="spells") for (const row of s.shown) row.perCast=null;
    const key = s.sort;
    const query = id("review-search").value.trim().toLowerCase();
    s.shown.sort((x,y)=>{
      if (query && s.tab==="deaths" && key==="deathOrder") {
        const rank=Number(byName(y).includes(query))-Number(byName(x).includes(query));
        if (rank) return rank;
      }
      const a=x[key], b=y[key];
      const order = typeof a==="string" ? a.localeCompare(b,"zh-CN") : (a??-1)-(b??-1);
      return (s.down ? -order : order) || (y.casts-x.casts) || byName(x).localeCompare(byName(y));
    });
    totals(s);
    const table=id("review-table");
    table.replaceChildren();
    const head=table.createTHead().insertRow();
    for (const [field,name] of s.columns) {
      const th = element("th"), selected = s.sort===field;
      if (selected) th.setAttribute("aria-sort",s.down?"descending":"ascending");
      const b=button(name+(selected ? (s.down?" ↓":" ↑") : ""),()=>{
        s.down = selected ? !s.down : field!=="label";
        s.sort = field;
        s.selected = null;
        draw(s);
      });
      if (titles[field]) b.title=titles[field];
      th.append(b);
      head.append(th);
    }
    const body = table.createTBody();
    s.selected = s.shown.find(item=>rowId(item)===s.selected) ?
      s.selected : s.shown.length ? rowId(s.shown[0]) : null;
    const max = Math.max(1,...s.shown.map(x=>x[key]).filter(Number.isFinite));
    for (const [index,row] of s.shown.entries()) {
      const tr=body.insertRow();
      tr.dataset.index=index;
      tr.setAttribute("aria-selected",String(rowId(row)===s.selected));
      if (row.nation != null) tr.dataset.side = row.nation===activeBattle.result.player ? "player" :
        row.nation===activeBattle.result.enemy ? "enemy" : "unknown";
      for (const [field] of s.columns) {
        const value=row[field], cell=tr.insertCell();
        if (field==="label") {
          const b=node("button","review-name",row.label);
          b.type="button";
          b.title=row.label;
          cell.append(b);
          if (s.tab==="sources") cell.append(node("small","review-kind",kinds[row.kind]));
          if (row.nation != null) cell.title=sideName(row.nation);
        } else {
          cell.textContent = typeof value==="number" ? fmt(value) : value ?? "—";
          if (field==="deathLabel" && row.death) cell.dataset.verdict=row.death.status;
          if (field===key && value>0) cell.style.setProperty("--share",(value*100/max)+"%");
        }
      }
    }
    id("review-list").scrollTop=0;
    id("review-export").disabled=!s.shown.length;
    focusRow(s,s.shown.find(x=>rowId(x)===s.selected));
  }

  async function jump(s, index) {
    if (current()!==s) return;
    await showCombat();
    if (current()!==s || !activeBattle.journal || id("combat-details").hidden) return;
    clearCombatFilters();
    drawCombat(Math.floor(index/combatPageSize)*combatPageSize);
    const tr=id("combat-rows").querySelector('[data-record="'+index+'"]');
    if (tr) {
      tr.classList.add("review-hit");
      tr.scrollIntoView({block:"center"});
    }
  }

  function unitLink(s, uid) {
    const u=s.units.get(uid);
    if (!u) return element("small","来源未明");
    const b=button(u.label,()=>setTab(s,"units",uid),"review-person");
    b.title=sideName(u.nation)+" · "+u.label;
    return b;
  }
  function evidence(s, e, target) {
    const box=node("div","review-event");
    const ref=button("§ "+e.i,()=>jump(s,e.i),"review-ref");
    ref.title="定位详细记录 "+e.i;
    const value = node("span","review-value",amount(e));
    if (e.kill) value.append(" · 击杀");
    else if (e.inferred) value.append(" · 推定致死");
    if (e.friendly) value.append(" · 友伤");
    const title=node("div","review-event-title");
    title.append(ref,node("b","",e.name),value);
    const pair=node("div","review-pair");
    pair.append(unitLink(s,e.a));
    const victim = e.check_target ?? e.b;
    if (victim>=0) pair.append(element("small","→"),unitLink(s,victim));
    box.append(title,pair);
    const more=node("div","review-event-extra");
    if (e.roll_i != null) more.append(button("掷骰 "+e.roll+"  § "+e.roll_i,()=>jump(s,e.roll_i)));
    if (e.mr_i != null) more.append(button(({fail:"穿透",resist:"抵抗",reduce:"效果减弱"})[e.mr]+"  § "+e.mr_i,()=>jump(s,e.mr_i)));
    if (e.origin!=null) more.append(button("关联  § "+e.origin,()=>jump(s,e.origin)));
    if (more.childElementCount) box.append(more);
    target.append(box);
  }

  function verdict(s, u, panel) {
    const d=u.death;
    if (!d) return;
    const block=node("div","review-verdict");
    const badge=node("strong","",statusName(d)+" · "+(u.cause==="—" ? "死因未明" : u.cause));
    badge.dataset.verdict=d.status;
    block.append(badge);
    if (d.reason!==u.cause) block.append(element("p",d.reason));
    if (d.hit!=null) evidence(s,s.byIndex.get(d.hit),block);
    else if (d.last!=null) {
      block.append(element("small","末次记录 · 未认定为死因"));
      evidence(s,s.byIndex.get(d.last),block);
    }
    if (d.text) {
      const note=element("details");
      note.append(element("summary","主机日志第 "+d.line+" 行 · 死亡时 HP "+d.hp));
      if (d.evidence) note.append(element("p",d.evidence));
      note.append(element("p",d.text));
      block.append(note);
    }
    panel.append(block);
  }

  function breakdown(s, panel, events, unit) {
    const sub=node("div","review-breakdown");
    const list=node("div","review-feed");
    const tools=node("div","bar review-evidence-tools"), sort=element("select"), filter=element("select");
    sort.setAttribute("aria-label","记录顺序");
    filter.setAttribute("aria-label","筛选证据");
    options(sort,[["recent","最近"],["first","最早"],["largest","数值最高"]]);
    options(filter,[["","全部记录"],["positive","造成伤害"],["fatal","致死记录"],["friendly","友伤"],
      ["fatigue","疲劳"],["poison","施毒"],["roll","仅掷骰"],["cast","施放记录"],["check","魔抗检定"]]);
    tools.append(filter,sort);
    let selected=null, pool=events;
    const render=()=>{
      const condition=filter.value;
      const matches=pool.filter(e=>{
        if (selected!=null && (unit ? keyOf(e) : e.a)!==selected) return false;
        if (condition==="positive") return e.hp>0;
        if (condition==="fatal") return e.kill || e.inferred;
        if (condition==="roll") return isRoll(e);
        if (condition==="check") return e.mr;
        return !condition || e[condition];
      });
      matches.sort((a,b)=>sort.value==="first"?a.i-b.i:sort.value==="largest"?points(b)-points(a):b.i-a.i);
      list.replaceChildren(element("small",fmt(matches.length)+" 条记录"));
      let offset=0;
      const next=()=>{
        for (const e of matches.slice(offset,offset+20)) evidence(s,e,list);
        offset+=20;
        if (offset<matches.length) {
          const more=button("再看 20 条",()=>{more.remove();next();},"review-more");
          list.append(more);
        }
      };
      next();
    };
    const fill=()=>{
      selected=null;
      const counts=new Map();
      for (const e of pool) {
        const key=unit?keyOf(e):e.a;
        if (!counts.has(key)) counts.set(key,{key,label:unit?e.name:s.units.get(e.a)?.label ?? "来源未明",events:[]});
        counts.get(key).events.push(e);
      }
      sub.replaceChildren();
      const entries=Array.from(counts.values(),group=>Object.assign(group,stats(group.events)))
        .sort((a,b)=>b.hp-a.hp || b.fatigue-a.fatigue || b.poison-a.poison || b.events.length-a.events.length);
      if (entries.length) {
        const header=node("div","review-break-row");
        for (const h of [unit?"来源":"来源单位","伤害","疲劳","施毒","掷骰"]) header.append(element("small",h));
        sub.append(header);
        const max=Math.max(1,entries[0].hp);
        for (const g of entries) {
          const b=button("",()=>{
            selected=selected===g.key ? null : g.key;
            for (const el of sub.querySelectorAll("button")) el.setAttribute("aria-pressed",String(el===b && selected!=null));
            render();
          },"review-break-row");
          b.setAttribute("aria-pressed","false");
          b.title=g.label+" · "+fmt(g.events.length)+" 条";
          b.style.setProperty("--share",100*g.hp/max+"%");
          for (const text of [g.label,...[g.hp,g.fatigue,g.poison,g.onlyRoll].map(v=>v?fmt(v):"·")]) b.append(element("span",text));
          sub.append(b);
        }
      }
      render();
    };
    if (unit) {
      const choices=node("div","bar review-direction");
      for (const [field,text] of [["incoming","承伤"],["outgoing","输出"]]) {
        const b=button(text+" "+fmt(total(unit[field],"hp")),()=>{
          pool=unit[field];
          for (const btn of choices.children) btn.setAttribute("aria-pressed",String(btn===b));
          filter.value="";
          fill();
        });
        b.setAttribute("aria-pressed",String(unit[field]===pool));
        choices.append(b);
      }
      panel.append(choices);
    }
    panel.append(sub,tools,list);
    on(sort,"change",render);
    on(filter,"change",render);
    fill();
  }

  function focusRow(s,row) {
    const panel=id("review-focus");
    panel.replaceChildren();
    panel.scrollTop=0;
    if (!row) {
      panel.append(element("p","没有匹配的记录"));
      return;
    }
    const isUnit = row.uid != null;
    const heading = node("div","review-focus-title");
    heading.append(element("h3",row.label));
    if (isUnit) {
      heading.append(element("small",sideName(row.nation)));
      if (!s.reused.has(row.uid)) heading.append(button("个人记录",()=>showCombat(row.uid)));
      panel.append(heading);
      verdict(s,row,panel);
      breakdown(s,panel,row.incoming.length?row.incoming:row.outgoing,row);
    } else {
      heading.append(element("small",kinds[row.kind]+" · "+fmt(row.events.length)+" 条"));
      panel.append(heading);
      if (row.checks) panel.append(node("p","hint","魔抗检定 "+row.checks+" 次 · 穿透 "+row.passed+
        " · 减弱 "+row.events.filter(e=>e.mr==="reduce").length+" · 抵抗 "+row.events.filter(e=>e.mr==="resist").length));
      if (row.onlyRoll) panel.append(node("p","hint","掷骰合计 "+fmt(row.onlyRoll)+" · 未计入结算伤害"));
      breakdown(s,panel,row.events,null);
    }
  }

  function exportTable(s) {
    const fields=s.columns.map(([key])=>key);
    const header=s.columns.map(([,label])=>label);
    const actors=s.tab==="units" || s.tab==="deaths";
    const clean = v => String(v??"").replace(/[\t\r\n]/g," ").replace(/^(?=\s*[=+\-@])/,"'");
    if (actors) header.push("阵营","死亡判定","详细记录序号","主机死亡行");
    else header.push("类别","来源阵营筛选");
    const lines=[header.join("\t")];
    for (const row of s.shown) {
      const values=fields.map(k=>row[k]);
      if (actors) values.push(sideName(row.nation),row.death?.reason,row.death?.hit,row.death?.line);
      else values.push(kinds[row.kind],id("review-side").selectedOptions[0].text);
      lines.push(values.map(clean).join("\t"));
    }
    const a=element("a");
    a.href=URL.createObjectURL(new Blob(["\ufeff",lines.join("\n")],{type:"text/tab-separated-values;charset=utf-8"}));
    a.download=activeBattle.result.game+"-"+s.tab+(s.data.truncated?"-partial":"")+".tsv";
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }

  async function open(uid=null) {
    const battle=activeBattle;
    if (!battle?.data || !battle.result.combat?.count) return;
    openBattlePanel("review");
    if (battle.review) {
      if (uid!=null) setTab(battle.review,"units",uid);
      return;
    }
    const status=id("review-status");
    status.textContent="正在核对命中与死亡记录…";
    try {
      battle.readingReview ??= api("combat-analysis",battle.args);
      const data=await battle.readingReview;
      if (activeBattle!==battle || id("review-details").hidden) return;
      if (data.seed!==battle.result.seed || data.count!==battle.result.combat.count ||
          data.winner!==battle.result.winner || data.province!==battle.result.province) {
        throw new Error("详细日志与战报不匹配");
      }
      const s=battle.review=indexBattle(battle,data);
      const notes=[];
      if (data.unparsed.length) notes.push("有 "+data.unparsed.length+" 条伤害记录未能识别");
      if (!data.host) notes.push("缺少调试日志，无法交叉核对死亡记录");
      if (data.reused.length) notes.push("重复单位编号 "+data.reused.join("、")+"，仅计入来源汇总");
      status.textContent=notes.join(" · ");
      options(id("review-side"),[["","全部阵营"],...[battle.result.player,battle.result.enemy,"?"].map(n=>[n,sideName(n)])]);
      id("review-body").hidden=false;
      setTab(s,uid==null?"sources":"units",uid);
    } catch (error) {
      battle.readingReview=null;
      battle.review=null;
      if (activeBattle===battle) status.textContent=error.message;
    }
  }
  on(id("view-review"),"click",()=>open());
  for (const b of id("review-tabs").children) on(b,"click",()=>setTab(current(),b.value));
  for (const name of ["side","filter","search"]) on(id("review-"+name),name==="search"?"input":"change",()=>{
    const s=current();
    if (s) { s.selected=null; draw(s); }
  });
  on(id("review-table"),"click",event=>{
    const tr=event.target.closest("tr[data-index]"), s=current();
    if (!tr || !s) return;
    const item=s.shown[Number(tr.dataset.index)];
    if (!item) return;
    s.selected=rowId(item);
    id("review-table").querySelector('tr[aria-selected="true"]')?.setAttribute("aria-selected","false");
    tr.setAttribute("aria-selected","true");
    focusRow(s,item);
  });
  on(id("review-export"),"click",()=>exportTable(current()));
  return {open};
})();
