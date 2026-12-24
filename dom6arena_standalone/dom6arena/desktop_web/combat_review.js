"use strict";

// A review is built lazily from one archived encounter. All references are
// battle-local unit numbers or original (zero-based) journal indices.
window.CombatReview = (() => {
  const metrics=CombatMetrics;
  const directions={enemy:"对敌",ally:"友军",self:"自身",unknown:"阵营未明"};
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
  const total = (items, key) => items.reduce((sum,item) => sum + (item[key] || 0),0);
  const isRoll = e => e.roll != null && e.roll_i == null;
  const points = e => e.hp ?? e.fatigue ?? e.poison ?? e.roll ?? 0;
  const pointsLabel = e => e.cast ? "施放" : e.hp != null ? "伤害" : e.fatigue != null ?
    "疲劳" : e.poison != null ? "施毒" : "掷骰";
  const amount = e => pointsLabel(e) + (e.cast ? "" : " " + fmt(points(e)));
  const byName = item => item.label.toLowerCase();
  const statusName = d => d ? statuses[d.status] : "—";

  function indexBattle(battle, data, estimate=false) {
    const s = {data, estimate, units:new Map(), byIndex:new Map(), tab:"sources",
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
    if (estimate) for (const hint of data.magic.summons) {
      for (const uid of hint.ids) {
        const u=unit(uid);
        u.summon=hint;
        u.nation=hint.nation;
        u.label+=" · 推";
      }
    }
    for (const d of data.deaths) {
      const u = unit(d.uid);
      if (u.row?.outcome !== "逃跑") u.death = d;
    }
    for (const e of data.events) {
      if (s.reused.has(e.a)) e.a = -1;
      if (s.reused.has(e.b)) e.b = -1;
      const src = e.a >= 0 ? unit(e.a) : null, dst = e.b >= 0 ? unit(e.b) : null;
      e.side = src?.nation ?? "?";
      e.direction=metrics.direction(e,src,dst);
      e.enemy=e.direction==="enemy"?e.hp||0:0;
      e.uncertainDamage=e.direction==="unknown"?e.hp||0:0;
      e.friendly = e.direction==="ally" || e.direction==="self" ? e.hp || 0 : 0;
      e.estimatedSide=!!(src?.summon || dst?.summon);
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
    s.network=metrics.network(s);
    return s;
  }

  function stats(events) {
    const casts = events.filter(e=>e.cast).length, hp = total(events,"hp");
    return {casts,hp,perCast:casts ? Math.round(10*hp/casts)/10 : null,
      enemy:total(events,"enemy"),unknown:total(events,"uncertainDamage"),
      estimated:events.filter(e=>e.type_estimate).length,estimatedHp:total(events.filter(e=>e.estimatedSide),"hp"),
      friendly:total(events,"friendly"),
      fatigue:total(events,"fatigue"),poison:total(events,"poison"),onlyRoll:total(events,"onlyRoll"),
      kills:events.filter(e=>e.kill).length, inferred:events.filter(e=>e.inferred).length,
      ...metrics.spellStats(events)};
  }

  function groups(s,events, spellView) {
    const book = new Map();
    for (const e of events) {
      if (spellView ? e.kind !== "spell" : e.cast) continue;
      const [key,label]=metrics.damageGroup(s,e,spellView?"source":s.mode);
      if (!book.has(key)) book.set(key,{key,label,kind:spellView||s.mode==="source"?e.kind:null,events:[]});
      book.get(key).events.push(e);
    }
    return Array.from(book.values(),g => Object.assign(g,stats(g.events)));
  }

  const columns = {
    sources:[["label","来源"],["hp","伤害"],["enemy","对敌"],["friendly","友伤"],["unknown","阵营未明"],["fatigue","疲劳"],["poison","施毒"],
      ["onlyRoll","仅掷骰"],["kills","击杀"],["inferred","推定击杀"]],
    spells:[["label","法术"],["casts","施放"],["hp","伤害"],["perCast","伤害/次"],["friendly","友伤"],
      ["fatigue","疲劳"],["passed","击穿"],["checks","检定"],["penetration","击穿率"],["scatter","偏靶率"],["kills","击杀"],["inferred","推定"]],
    units:[["label","单位"],["hp","造成伤害"],["taken","承受伤害"],["fatigueTaken","承受疲劳"],
      ["poisonTaken","中毒量"],["kills","击杀"],["inferred","推定"],["deathLabel","死因"]],
    deaths:[["label","阵亡单位"],["deathLabel","判定"],["cause","死因"],["killer","来源单位"],["last","致死记录"]]
  };
  const titles = {hp:"游戏结算值，包括过量伤害",friendly:"对开战时同阵营单位造成的伤害，含自身",
    scriptLabel:"开场按顺序施放的指定法术 / 脚本指定法术数",scriptRate:"脚本中指定法术的完成比例",
    penetration:"目标未能抵抗的次数 / 可关联的魔抗检定次数",scatter:"偏离瞄准格的落点数 / 已记录落点数，范围法术偏靶仍可能命中",
    average:"对敌直接伤害 / 实际施放次数",
    summonHp:"推定召唤物的总伤害，独立于法术直接伤害",
    uncertain:"未见结果或被后续准备替代",enemy:"已知双方开战时属于不同阵营的伤害",
    unknown:"来源或目标阵营不明的伤害",own:"主人在自己施法时承担的疲劳",
    received:"以奴隶身份分得的疲劳",peak:"分摊后记录到的个人最高疲劳值",
    hot:"分摊后疲劳达到或超过 100 的记录数",estimated:"按同名成员在完整名单中的顺序推定",
    onlyRoll:"独立的掷骰值，不计入伤害",kills:"明确标注击杀的命中次数",inferred:"推定致死次数，单列",
    passed:"目标抗性检定失败次数",checks:"可关联的魔抗检定，含抵抗、减弱和穿透",
    taken:"已记录的结算伤害总和，可能包含过量部分",poison:"施加的毒素量，后续掉血另计"};
  const unitFilters = [["commander","指挥官"],["slave","施放奴隶法术"],["starting","初始阵容"],["later","战斗中出现"]];
  const sideName = side => side === "?" ? "归属未明" : activeBattle.nations[side] ?? String(side);
  function setTab(s, tab, uid = null, group = null, searchText = "") {
    s.tab = tab;
    id("review-summon-option").hidden=tab==="network" || !s.data.magic.summons.length;
    const select=id("review-group"), modes=metrics.groups[tab]||[];
    select.hidden=!modes.length;
    options(select,modes);
    if (group) select.value=group;
    s.mode=select.value;
    id("review-direction").hidden=tab!=="sources";
    id("review-direction").value="";
    s.sort = tab === "deaths" ? "deathOrder" : "hp";
    if (tab==="network") s.sort="received";
    if (tab==="efficiency") s.sort="casts";
    s.down = tab !== "deaths";
    s.selected = null;
    for (const b of id("review-tabs").children) b.setAttribute("aria-pressed",String(b.value===tab));
    const unitTab = tab==="units" || tab==="deaths";
    const filters = tab==="sources" ? Object.entries(kinds) :
      tab==="efficiency" ? [["planned","有指定脚本"],["missing","脚本未完成"],["interrupted","施法中断"],["friendly","有友伤"],["checks","魔抗检定"],["off","有偏靶"]] :
      tab==="network" ? [["hot","疲劳达 100"],["estimated","含推定匹配"]] :
      tab==="spells" ? [["damaging","造成伤害"],["fatigue","造成疲劳"],["checks","魔抗检定"],["friendly","有友伤"]] :
      tab==="deaths" ? [...Object.entries(statuses),...unitFilters] : unitFilters;
    options(id("review-filter"),[["",unitTab ? "全部单位" : "全部类别"], ...filters]);
    const search = id("review-search");
    search.placeholder = unitTab ? "单位、#编号或死因" : tab==="spells" ? "法术名" :
      tab==="network" ? "成员或 #编号" : tab==="efficiency" ? "法师或 #编号" : "搜索来源";
    search.value = uid == null ? searchText : "#" + uid;
    if (uid != null) id("review-side").value = "";
    id("review-side").title = unitTab ? "按单位开战时的阵营" : "按伤害来源或施法者阵营";
    draw(s);
  }

  function filtered(s) {
    const side = id("review-side").value, filter = id("review-filter").value;
    const query = id("review-search").value.trim().toLowerCase();
    const match = n => !side || String(n)===side;
    if (s.tab==="efficiency" || s.tab==="network") {
      const list=s.tab==="efficiency"?metrics.efficiency(s,s.mode,side):
        (s.mode==="members"?s.network.nodes:s.network.edges).filter(g=>match(g.nation));
      return list.filter(g=>{
        if (filter && !g[filter]) return false;
        if (!query) return true;
        if (/^#?\d+$/.test(query)) return [g.master,g.slave,g.member,g.caster].includes(Number(query.replace("#","")));
        return byName(g).includes(query);
      });
    }
    if (s.tab==="units" || s.tab==="deaths") {
      return [...s.units.values()].filter(u => {
        if (!match(u.nation) || s.tab==="deaths" && !u.death) return false;
        if (filter && !(filter==="later" ? u.starting===false :
          Object.hasOwn(statuses,filter) ? u.death?.status===filter : u[filter])) return false;
        if (/^#?\d+$/.test(query)) return u.uid===Number(query.replace("#",""));
        return !query || [u.label,u.type,u.cause,u.killer,u.death?.reason].filter(Boolean).join(" ").toLowerCase().includes(query);
      });
    }
    const spells=s.tab==="spells",direction=id("review-direction").value;
    const events=s.data.events.filter(e=>{
      if (!match(e.side)) return false;
      return spells || ((!direction || direction===e.direction) && (!filter || e.kind===filter));
    });
    if (!spells && (s.mode==="actor" || s.mode==="victim") && /^#?\d+$/.test(query))
      return groups(s,events,false).filter(g=>Number(g.key)===Number(query.replace("#","")));
    return groups(s,events,spells).filter(g =>
      (!spells || !filter || (filter==="damaging" ? g.hp>0 : g[filter]>0)) &&
      (!query || byName(g).includes(query) || kinds[g.kind]?.includes(query)));
  }

  function totals(s) {
    const rows = s.shown, sum = key=>total(rows,key);
    const entries = s.tab==="network" ? metrics.networkTotals(rows,s.mode).map((n,i)=>[["主人","奴隶","分摊施法","转给奴隶的疲劳"][i],n]) :
      s.tab==="efficiency" ? [["实际施放",sum("casts")],["脚本完成",sum("planned")?sum("done")+" / "+sum("planned"):"—"],
        ["脚本完成率",sum("planned")?fmt(Math.round(1000*sum("done")/sum("planned"))/10)+"%":"—"],
        ["魔抗击穿",sum("checks")?sum("passed")+" / "+sum("checks"):"—"]] :
      s.tab==="deaths" ? [["死亡记录",rows.length], ...Object.entries(statuses).map(
      ([key,label])=>[label,rows.filter(u=>u.death.status===key).length])] :
      s.tab==="units" ? [["单位",rows.length],["造成伤害",sum("hp")],["承受伤害",sum("taken")],["击杀",sum("kills")]] :
      s.tab==="spells" ? [["施放",sum("casts")],["直接伤害",sum("hp")],["其中友伤",sum("friendly")],["疲劳",sum("fatigue")]] :
      [["结算伤害",sum("hp")],["其中友伤",sum("friendly")],["疲劳",sum("fatigue")],["明确击杀",sum("kills")]];
    const bar = id("review-totals");
    bar.dataset.tab = s.tab;
    bar.replaceChildren();
    for (const [name,value] of entries) {
      const box = element("div");
      box.append(element("small",name),element("strong",typeof value==="string"?value:fmt(value)));
      bar.append(box);
    }
  }

  const rowId = row => row.key ?? row.uid;
  function draw(s) {
    s.columns = columns[s.tab] || metrics.columns[s.tab==="efficiency" ? "efficiency" : s.mode==="members"?"members":"links"];
    if (s.tab==="sources" || s.tab==="efficiency") {
      const label={source:"来源",element:"伤害类型",actor:"攻击者",victim:"受击者",attackerType:"攻击兵种",victimType:"受击兵种",spell:"法术",caster:"施法者"}[s.mode];
      s.columns=[["label",label],...s.columns.slice(1)];
      if (s.mode==="spell" && s.estimate) s.columns.push(["summonHp","召唤伤害⁎"]);
    }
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
    table.classList.toggle("is-matrix",s.mode==="matrix");
    id("review-export").disabled=!s.shown.length;
    if (s.mode==="matrix") return drawMatrix(s,table);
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
      if (titles[field]) b.title=field==="average" && s.tab==="network"?"每次分得的平均疲劳":titles[field];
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
          const b=node("button","review-name",s.mode==="links"?"#"+row.master+" → #"+row.slave:row.label);
          b.type="button";
          b.title=row.label;
          const uid=row.uid ?? row.member ?? row.caster ??
            (s.tab==="sources" && ["actor","victim"].includes(s.mode) ? +row.key : null);
          const person=s.units.get(uid)?.row;
          if (person) Codex.withUnitSprite(b,person.type_id,person.type);
          cell.append(b);
          if (s.tab==="sources" && row.kind) cell.append(node("small","review-kind",kinds[row.kind]));
          if (s.mode==="element" && row.estimated) cell.append(node("small","review-kind","含推定"));
          if (row.nation != null) cell.title=sideName(row.nation);
        } else {
          cell.textContent = typeof value==="number" ? fmt(value)+(["scriptRate","scatter","penetration"].includes(field)?"%":"") : value ?? "—";
          if (field==="deathLabel" && row.death) cell.dataset.verdict=row.death.status;
          if (field===key && value>0) cell.style.setProperty("--share",(value*100/max)+"%");
        }
      }
    }
    id("review-list").scrollTop=0;
    if (!s.shown.length) {
      const cell=body.insertRow().insertCell();
      cell.colSpan=s.columns.length;
      cell.textContent=s.tab==="network" && !s.data.magic.matched ? "主机与详细日志无法逐次对齐" : "没有匹配的记录";
    }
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
    b.title=sideName(u.nation)+" · "+u.label+(u.summon?" · "+u.summon.spell:"");
    return b;
  }
  function evidence(s, e, target) {
    const box=node("div","review-event");
    const ref=button("§ "+e.i,()=>jump(s,e.i),"review-ref");
    ref.title="定位详细记录 "+e.i;
    const value = node("span","review-value",amount(e));
    if (e.kill) value.append(" · 击杀");
    else if (e.inferred) value.append(" · 推定致死");
    if (!e.cast && e.direction!=="enemy") value.append(" · "+directions[e.direction]);
    const title=node("div","review-event-title");
    title.append(ref,node("b","",e.name),value);
    const pair=node("div","review-pair");
    pair.append(unitLink(s,e.a));
    const victim = e.check_target ?? e.b;
    if (victim>=0) pair.append(element("small","→"),unitLink(s,victim));
    box.append(title,pair);
    const more=node("div","review-event-extra");
    if (e.roll_i != null) more.append(button("掷骰 "+e.roll+"  § "+e.roll_i,()=>jump(s,e.roll_i)));
    if (e.mr_i != null) more.append(button(({fail:"击穿",resist:"抵抗",reduce:"效果减弱"})[e.mr]+"  § "+e.mr_i,()=>jump(s,e.mr_i)));
    if (e.resists?.length>1) more.append(element("small","共 "+e.resists.length+" 次检定"));
    if (e.impacts) {
      const aim=node("details","net-proof");
      aim.append(element("summary","瞄准 "+e.aim.join(",")+" · "+e.impacts.length+" 个落点"));
      for (const [x,y,n] of e.impacts) aim.append(element("p",x+","+y+" · "+
        (x===e.aim[0]&&y===e.aim[1]?"原格":"偏靶")+" · 主机第 "+n+" 行"));
      box.append(aim);
    }
    if (e.origin!=null) more.append(button("关联  § "+e.origin,()=>jump(s,e.origin)));
    if (e.damage_type && e.damage_type!=="未注明") {
      const label=e.damage_type+(e.type_estimate?" · 推":"");
      more.append(e.type_i==null?element("small",label):button(label+"  § "+e.type_i,()=>jump(s,e.type_i)));
    }
    if (e.prepared!=null) more.append(button("准备  § "+e.prepared,()=>jump(s,e.prepared)));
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
    let axis=unit || ["actor","victim","element","attackerType","victimType"].includes(s.mode) ? "source":"actor";
    const axisKey=e=>metrics.damageGroup(s,e,axis)[0];
    const render=()=>{
      const condition=filter.value;
      const matches=pool.filter(e=>{
        if (selected!=null && axisKey(e)!==selected) return false;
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
        const [key,label]=metrics.damageGroup(s,e,axis);
        if (!counts.has(key)) counts.set(key,{key,label,events:[]});
        counts.get(key).events.push(e);
      }
      sub.replaceChildren();
      const entries=Array.from(counts.values(),group=>Object.assign(group,stats(group.events)))
        .sort((a,b)=>b.hp-a.hp || b.fatigue-a.fatigue || b.poison-a.poison || b.events.length-a.events.length);
      if (entries.length) {
        const header=node("div","review-break-row");
        for (const h of [metrics.groups.sources.find(([key])=>key===axis)[1].slice(1),"伤害","疲劳","施毒","掷骰"]) header.append(element("small",h));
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
          const label=g.label+(axis==="element" && g.estimated?" · 推":"");
          for (const text of [label,...[g.hp,g.fatigue,g.poison,g.onlyRoll].map(v=>v?fmt(v):"·")]) b.append(element("span",text));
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
    const group=node("div","bar review-direction");
    for (const [key,text] of metrics.groups.sources) {
      const b=button(text.replace(/^按/,""),()=>{
        axis=key;
        for (const btn of group.children) btn.setAttribute("aria-pressed",String(btn===b));
        fill();
      });
      b.setAttribute("aria-pressed",String(key===axis));
      group.append(b);
    }
    panel.append(group,sub,tools,list);
    on(sort,"change",render);
    on(filter,"change",render);
    fill();
  }

  function memberName(s,uid) {
    return s.units.get(uid)?.label || "#"+uid;
  }
  function drawMatrix(s,table) {
    const bySide=new Map();
    for (const edge of s.shown) {
      if (!bySide.has(edge.nation)) bySide.set(edge.nation,[]);
      bySide.get(edge.nation).push(edge);
    }
    const maxColumns=Math.max(0,...[...bySide.values()].map(edges=>new Set(edges.map(e=>e.master)).size));
    const body=table.createTBody();
    if (!s.shown.length) {
      const cell=body.insertRow().insertCell();
      cell.textContent="没有匹配的分摊联系";
      const panel=id("review-focus");
      panel.replaceChildren(element("p",s.data.magic.matched?"可在成员视图查看入阵与反噬记录。":"未取得可配对的主机分摊记录。"));
      return;
    }
    const picked=s.shown.find(e=>e.key===s.selected) || s.shown[0];
    s.selected=picked.key;
    for (const [nation,edges] of bySide) {
      const masters=[...new Set(edges.map(e=>e.master))].sort((a,b)=>a-b);
      const slaves=[...new Set(edges.map(e=>e.slave))];
      const map=new Map(edges.map(e=>[e.key,e]));
      const max=Math.max(...edges.map(e=>e.received),1);
      const title=body.insertRow().insertCell();
      title.colSpan=maxColumns+2;
      title.className="net-nation";
      title.textContent=sideName(nation)+"  ·  "+masters.length+" 主人 / "+slaves.length+" 奴隶    ·    累计分摊疲劳";
      const head=body.insertRow();
      head.className="net-label";
      head.insertCell().textContent="奴隶 ↓   主人 →";
      for (const uid of masters) {
        const th=head.insertCell();
        const full=memberName(s,uid);
        th.title=full;
        th.append(element("span",full.split(" the ")[0]),element("small","#"+uid));
      }
      head.insertCell().textContent="合计";
      for (const uid of slaves) {
        const tr=body.insertRow(), u=s.units.get(uid);
        const label=tr.insertCell();
        label.title=memberName(s,uid);
        label.append(element("span",memberName(s,uid).split(" the ")[0].replace(/\s+#\d+$/,"")),element("small","#"+uid));
        if (u?.death) label.append(node("small","net-lost","†"));
        let sum=0;
        for (const master of masters) {
          const td=tr.insertCell(),edge=map.get(master+"/"+uid);
          if (!edge) { td.textContent="·"; continue; }
          sum+=edge.received;
          const b=button(fmt(edge.received),()=>{
            s.selected=edge.key;
            table.querySelector('button[aria-pressed="true"]')?.setAttribute("aria-pressed","false");
            b.setAttribute("aria-pressed","true");
            focusRow(s,edge);
          },"net-cell");
          b.style.setProperty("--heat",String(.07+.56*edge.received/max));
          b.setAttribute("aria-pressed",String(edge===picked));
          b.title=edge.label+" · "+edge.times+" 次 · 疲劳 "+edge.received+(edge.estimated?" · 同名推定 "+edge.estimated+" 次":"");
          b.setAttribute("aria-label",b.title);
          td.append(b);
        }
        tr.insertCell().textContent=fmt(sum);
      }
    }
    id("review-list").scrollTop=0;
    focusRow(s,picked);
  }

  function pageFeed(parent,items,render) {
    const box=node("div","review-feed");
    box.append(element("small",fmt(items.length)+" 条记录"));
    let offset=0;
    function more() {
      for (const x of items.slice(offset,offset+15)) box.append(render(x));
      offset+=15;
      if (offset<items.length) {
        const b=button("再看 15 条",()=>{b.remove();more();},"review-more");
        box.append(b);
      }
    }
    more();
    parent.replaceChildren(box);
  }

  function networkDetail(s,row,panel) {
    const member=row.member!=null, header=node("div","review-focus-title");
    if (member) {
      header.append(element("h3",row.label),element("small",(row.system==="未注明"?"":row.system)+row.role+" · "+sideName(row.nation)),
        button("单位表现",()=>setTab(s,"units",row.member)));
      panel.append(header);
      const joined=node("div","bar net-joins");
      for (const i of row.joins) joined.append(button(s.byIndex.get(i).name+" § "+i,()=>jump(s,i)));
      if (!row.joins.length && row.times) joined.append(element("small","由实际分摊识别"));
      for (const i of row.backlashes) joined.append(button("反噬 § "+i,()=>jump(s,i)));
      panel.append(joined);
      if (row.masterRole) panel.append(node("p","hint","本人承担 "+fmt(row.own)+" · 转给奴隶 "+fmt(row.given)));
      if (row.slaveRole) panel.append(node("p","hint","累计分得 "+fmt(row.received)+" · 反噬 "+row.backlash+" 次"));
    } else {
      const pair=node("div","net-route");
      for (const [uid,label] of [[row.master,"主人"],[row.slave,"奴隶"]]) {
        const line=node("div","review-pair");
        line.append(element("small",label),unitLink(s,uid));
        pair.append(line);
      }
      panel.append(pair,node("p","hint",row.times+" 次分摊 · 疲劳 "+fmt(row.received)+" · 平均 "+fmt(row.average)));
    }
    const transfers=member?[...row.transfers,...row.personal.filter(t=>t.f.uid===t.d.master)]:row.transfers;
    if (row.estimated) panel.append(node("p","hint","其中 "+row.estimated+" 条个人疲劳记录按同名成员顺序推定"));
    const samples=member?row.personal:transfers;
    const peak=samples.reduce((best,t)=>!best || t.f.after>best.f.after?t:best,null);
    if (peak) {
      const spark=node("div","net-chart");
      spark.append(element("small","分摊后疲劳 · 峰值 "+peak.f.after+" · ≥100 共 "+row.hot+" 次"));
      const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
      svg.setAttribute("viewBox","0 0 300 60");
      svg.setAttribute("role","img");
      svg.setAttribute("aria-label","按分摊先后排列的疲劳变化，峰值 "+peak.f.after);
      const y=n=>57-54*n/Math.max(110,peak.f.after);
      function line(points,cls) {
        const p=document.createElementNS(svg.namespaceURI,"polyline");
        p.setAttribute("points",points); p.setAttribute("class",cls); svg.append(p);
      }
      line("0,"+y(100)+" 300,"+y(100),"net-limit");
      line(samples.length===1?"147,"+y(peak.f.after)+" 153,"+y(peak.f.after):
        samples.map((x,i)=>(2+296*i/(samples.length-1))+","+y(x.f.after)).join(" "),"net-trace");
      spark.append(svg);
      panel.append(spark);
    }
    if (!transfers.length) return;
    const tools=node("div","bar review-evidence-tools");
    const bySpell=element("select"),order=element("select"), list=element("div"), scope=element("select");
    bySpell.setAttribute("aria-label","分摊法术");
    order.setAttribute("aria-label","分摊顺序");
    const amounts=new Map();
    for (const {d,f} of transfers) amounts.set(d.name,(amounts.get(d.name)||0)+f.gain);
    options(bySpell,[["","全部法术"],...[...amounts.entries()].sort((a,b)=>b[1]-a[1]).map(([name,gain])=>[name,name+" · "+fmt(gain)])]);
    options(order,[["peak","疲劳最高"],["gain","单次最多"],["early","最早"],["late","最近"]]);
    tools.append(bySpell,order);
    if (member && row.masterRole) {
      scope.setAttribute("aria-label","分摊对象");
      options(scope,[["","全部分摊"],["self","本人承担"],["sent","转给奴隶"],...(row.slaveRole?[["got","分得"]]:[])]);
      tools.prepend(scope);
      on(scope,"change",render);
    }
    panel.append(tools,list);
    function render() {
      const items=transfers.filter(x=>(!bySpell.value || x.d.name===bySpell.value) &&
        (!scope.value || scope.value===(x.f.uid===x.d.master?"self":x.d.master===row.member?"sent":"got")));
      items.sort((a,b)=>order.value==="gain"?b.f.gain-a.f.gain:order.value==="early"?a.d.i-b.d.i:
        order.value==="late"?b.d.i-a.d.i:b.f.after-a.f.after);
      pageFeed(list,items,({d,f})=>{
        const card=node("div","review-event");
        const title=node("div","review-event-title");
        title.append(button("§ "+d.i,()=>jump(s,d.i),"review-ref"),element("b",d.name),
          node("span","review-value","+"+f.gain+" → "+f.after));
        card.append(title);
        const self=f.uid===d.master;
        const pair=node("div","review-pair");
        pair.append(unitLink(s,d.master));
        if (self) pair.append(element("small","本人承担"));
        else pair.append(element("small","→"),unitLink(s,f.uid));
        card.append(pair);
        const details=node("details","net-proof");
        details.append(element("summary",(d.turn==null?"":"约第 "+d.turn+" 轮 · ")+d.count+" 名奴隶 · 主机第 "+f.line+" 行"+
          (f.method==="order"?" · 同名推定":"")));
        details.append(element("p",d.raw),element("p",f.raw));
        card.append(details);
        return card;
      });
    }
    on(bySpell,"change",render); on(order,"change",render); render();
  }

  function efficiencyDetail(s,row,panel) {
    const heading=node("div","review-focus-title");
    heading.append(element("h3",row.label));
    if (row.caster!=null && row.caster>=0) heading.append(button("单位表现",()=>setTab(s,"units",row.caster)));
    panel.append(heading);
    if (row.planned) {
      const script=node("div","review-script");
      script.append(element("small","脚本完成 "+row.scriptLabel+" · "+row.scriptRate+"%"));
      for (const o of row.orders) {
        const step=node("div","review-event-title");
        step.append(element("small","第 "+o.slot+" 格"),byCasterName(o),
          o.hit==null?node("span","review-value","未匹配"):button("✓ § "+o.hit,()=>jump(s,o.hit),"review-ref"));
        script.append(step);
      }
      function byCasterName(o) {
        return row.caster==null?unitLink(s,o.uid):element("b",o.name+(o.repeat?" × "+o.repeat:""));
      }
      if (row.caster!=null && row.orders[0].opening.length) {
        const line=node("div","review-event-extra");
        line.append(element("small","开场实放"));
        for (const i of row.orders[0].opening) line.append(button(s.byIndex.get(i).name,()=>jump(s,i)));
        script.append(line);
      }
      panel.append(script);
    }
    if (row.drains) {
      const note=node("div","review-verdict","共鸣分摊 "+row.drains+" 次");
      note.append(element("p","主人自担 "+fmt(row.own)+" · 转给奴隶 "+fmt(row.given)));
      if (row.caster!=null) note.append(button("查看共鸣联系",()=>setTab(s,"network",row.caster),"review-ref"));
      panel.append(note);
    }
    for (const g of row.indirect||[]) {
      const note=node("div","review-verdict");
      note.append(element("strong",g.kind+" × "+g.ids.length+" · 推定 · "+sideName(g.nation)),
        element("p","总伤害 "+fmt(g.hp)+" · 承伤 "+fmt(g.taken)+" · 击杀 "+g.kills),
        element("p","对敌 "+fmt(g.enemy)+" · 同阵营 "+fmt(g.friendly)+" · 未明 "+fmt(g.unknown)),
        button("首次施放 § "+g.first,()=>jump(s,g.first),"review-ref"),
        element("small","  ·  "),
        button("查看输出",()=>setTab(s,"sources",null,"attackerType",g.kind),"review-ref"));
      panel.append(note);
    }
    const byCaster=s.mode==="caster", lines=new Map();
    function bucket(x) {
      const label=byCaster?(x.name||"法术未明"):memberName(s,x.a);
      if (!lines.has(label)) lines.set(label,{label,attempts:[],events:[],orders:[]});
      return lines.get(label);
    }
    for (const x of row.attempts) bucket(x).attempts.push(x);
    for (const x of row.events) bucket(x).events.push(x);
    for (const o of row.orders) bucket({name:o.name,a:o.uid}).orders.push(o);
    const table=node("div","review-breakdown");
    const header=node("div","review-break-row");
    for (const text of [byCaster?"法术":"施法者","脚本","施放","检定","敌伤"]) header.append(element("small",text));
    table.append(header);
    const feed=element("div"), select=element("select");
    let selected=null;
    const data=Array.from(lines.values(),g=>Object.assign(g,metrics.castStats(g.attempts,g.events,s.data.truncated,g.orders)));
    for (const g of data.sort((a,b)=>b.casts-a.casts || b.prepared-a.prepared)) {
      const b=button("",()=>{
        selected=selected===g?null:g;
        for (const el of table.querySelectorAll("button")) el.setAttribute("aria-pressed",String(el===b && selected===g));
        render();
      },"review-break-row");
      b.title=g.label;
      b.style.setProperty("--share",100*g.casts/Math.max(1,row.casts)+"%");
      for (const text of [g.label,g.scriptLabel,g.casts,g.checks,g.enemy]) b.append(element("span",text));
      table.append(b);
    }
    select.setAttribute("aria-label","查看施法阶段");
    options(select,[["casts","实际施放"],["checks","全部魔抗检定"],["fail","击穿"],["resist","抵抗"],["reduce","效果减弱"],
      ["off","有偏靶的施放"],["unchecked","未见施法检定"],["hits","命中记录"],["interrupted","施法中断"]]);
    if (row.checks && !byCaster) select.value="checks";
    const summary=node("p","hint");
    panel.append(table,summary,select,feed);
    function render() {
      const g=selected||row, v=select.value;
      const standalone=g.checkedCasts>0 && g.events.every(x=>x.cast || !x.mr) && (!byCaster || selected);
      const noCheck=select.querySelector('[value="unchecked"]');
      noCheck.disabled=!standalone;
      if (!standalone && v==="unchecked") {select.value="casts";return render();}
      summary.textContent=[
        g.checks?"击穿 "+g.passed+"/"+g.checks+"（"+g.penetration+"%） · 抵抗 "+(g.checks-g.passed-g.reduced)+" · 减弱 "+g.reduced:"",
        g.impacts?"偏离目标格 "+g.off+"/"+g.impacts+"（"+g.scatter+"%）":"",
        standalone?"未见检定 "+(g.casts-g.checkedCasts)+"/"+g.casts+"（"+fmt(Math.round((g.casts-g.checkedCasts)*10000/g.casts)/100)+"%）":"",
        "对敌 "+fmt(g.enemy)+" · 友伤 "+fmt(g.friendly)+" · 未明 "+fmt(g.unknown)
      ].filter(Boolean).join("\n");
      if (["checks","fail","resist","reduce"].includes(v)) {
        const checks=g.events.flatMap(e=>metrics.rolls(e).filter(x=>v==="checks"||x.result===v).map(x=>({e,x})));
        pageFeed(feed,checks,({e,x})=>{
          const box=node("div","review-event"), top=node("div","review-event-title");
          top.append(button("§ "+x.i,()=>jump(s,x.i),"review-ref"),element("b",e.name),
            node("span","review-value",({fail:"击穿",resist:"抵抗",reduce:"减弱"})[x.result]));
          const pair=node("div","review-pair");
          pair.append(unitLink(s,e.a),element("small","→"),unitLink(s,x.target));
          box.append(top,pair,button((e.cast?"施放":"命中")+" § "+e.i,()=>jump(s,e.i),"review-ref"));
          return box;
        });
        return;
      }
      if (v!=="interrupted") {
        pageFeed(feed,g.events.filter(x=>v==="casts"?x.cast:v==="unchecked"?x.cast&&!x.mr:
          v==="off"?x.impacts?.some(([a,b])=>a!==x.aim[0]||b!==x.aim[1]):!x.cast),e=>{
          const box=element("div"); evidence(s,e,box); return box;
        });
        return;
      }
      const list=g.attempts.filter(x=>x.result==="interrupted"||x.result==="unmatched");
      pageFeed(feed,list,a=>{
        const box=node("div","review-event"), top=node("div","review-event-title");
        top.append(button("§ "+a.i,()=>jump(s,a.i),"review-ref"),element("b",a.name||"法术未明"),
          node("span","review-value",metrics.results[a.result]));
        const pair=node("div","review-pair");
        pair.append(unitLink(s,a.a));
        if (a.end!=null) pair.append(button((a.result==="changed"?"→ "+a.actual+" ":"")+"§ "+a.end,()=>jump(s,a.end),"review-ref"));
        box.append(top,pair); return box;
      });
    }
    on(select,"change",render);render();
  }

  function focusRow(s,row) {
    const panel=id("review-focus");
    panel.replaceChildren();
    panel.scrollTop=0;
    if (!row) {
      panel.append(element("p","没有匹配的记录"));
      return;
    }
    if (s.tab==="network") return networkDetail(s,row,panel);
    if (s.tab==="efficiency") return efficiencyDetail(s,row,panel);
    const isUnit = row.uid != null;
    const heading = node("div","review-focus-title");
    heading.append(element("h3",row.label));
    if (isUnit) {
      heading.append(element("small",sideName(row.nation)));
      if (s.data.magic.scripts.some(script=>script.uid===row.uid) || row.casts)
        heading.append(button("脚本与施法",()=>setTab(s,"efficiency",row.uid)));
      if (!s.reused.has(row.uid)) heading.append(button("个人记录",()=>showCombat(row.uid)));
      panel.append(heading);
      if (row.summon) panel.append(button("推定归属 · "+row.summon.spell+" § "+row.summon.first,()=>jump(s,row.summon.first),"review-ref"));
      verdict(s,row,panel);
      breakdown(s,panel,row.incoming.length?row.incoming:row.outgoing,row);
    } else {
      heading.append(element("small",(kinds[row.kind]?kinds[row.kind]+" · ":"")+fmt(row.events.length)+" 条"));
      panel.append(heading);
      if (row.hp) panel.append(node("p","hint","对敌 "+fmt(row.enemy)+" · 友伤 "+fmt(row.friendly)+" · 阵营未明 "+fmt(row.unknown)+
        (row.estimatedHp?" · 涉及推定阵营 "+fmt(row.estimatedHp):"")));
      if (row.checks) panel.append(node("p","hint","魔抗检定 "+row.checks+" 次 · 击穿 "+row.passed+
        " · 减弱 "+row.reduced+" · 抵抗 "+(row.checks-row.passed-row.reduced)));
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
    else if (s.tab==="network") header.push("阵营","主人编号","奴隶编号","成员编号");
    else if (s.tab==="efficiency") header.push("阵营","完成格数","指定格数","总伤害","友伤","阵营未明","魔抗击穿","效果减弱","偏靶数","落点数","分摊施法","主人自担","转给奴隶","施放后有独立检定");
    else header.push("类别","来源阵营筛选","去向筛选","推定类型条数");
    if (!actors || s.estimate) header.push("推定召唤归属");
    if (s.tab==="sources" || s.tab==="spells") header.push("涉及推定阵营的伤害");
    const lines=[header.join("\t")];
    for (const row of s.shown) {
      const values=fields.map(k=>row[k]);
      if (actors) values.push(sideName(row.nation),row.death?.reason,row.death?.hit,row.death?.line);
      else if (s.tab==="network") values.push(sideName(row.nation),row.master,row.slave,row.member);
      else if (s.tab==="efficiency") values.push(row.nation!=null?sideName(row.nation):id("review-side").selectedOptions[0].text,
        row.done,row.planned,row.hp,row.friendly,row.unknown,row.passed,row.reduced,row.off,row.impacts,row.drains,row.own,row.given,row.checkedCasts);
      else values.push(kinds[row.kind]||id("review-filter").selectedOptions[0].text,id("review-side").selectedOptions[0].text,
        id("review-direction").selectedOptions[0].text,row.estimated);
      if (!actors || s.estimate) values.push(s.estimate?"启用":"关闭");
      if (s.tab==="sources" || s.tab==="spells") values.push(row.estimatedHp);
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
      id("review-summons").checked=false;
      const notes=[];
      if (data.truncated) notes.push("详细记录已截断，仅统计可见部分，不计算施法率或均值");
      if (data.unparsed.length) notes.push("有 "+data.unparsed.length+" 条伤害记录未能识别");
      if (!data.host) notes.push("缺少调试日志，无法交叉核对死亡记录");
      if (!data.magic.matched) notes.push("无法对齐主机施法顺序，仅显示入阵和反噬等直接记录");
      if (data.magic.unresolved) notes.push(data.magic.unresolved+" 次分摊未能确定单位");
      if (data.magic.skipped || data.magic.incomplete || data.magic.unread) notes.push("部分分摊记录缺失，疲劳只统计已匹配的记录");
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
  on(id("review-summons"),"change",()=>{
    const s=current();
    if (!s) return;
    const next=indexBattle(activeBattle,s.data,id("review-summons").checked);
    Object.assign(s,{units:next.units,network:next.network,byIndex:next.byIndex,estimate:next.estimate});
    draw(s);
  });
  for (const b of id("review-tabs").children) on(b,"click",()=>setTab(current(),b.value));
  on(id("review-group"),"change",()=>{
    const s=current();
    if (!s) return;
    s.mode=id("review-group").value;
    s.selected=null;
    s.sort=s.tab==="network"?"received":s.tab==="efficiency"?"casts":"hp";
    s.down=true;
    id("review-search").value="";
    id("review-search").placeholder=s.tab==="efficiency"?(s.mode==="spell"?"法术名":"法师或 #编号"):s.tab==="network"?"成员或 #编号":
      "搜索"+id("review-group").selectedOptions[0].text.replace(/^按/,"");
    if (s.tab==="network") options(id("review-filter"),[["","全部类别"],...(s.mode==="members" ?
      [["masterRole","主人"],["slaveRole","奴隶"],["backlash","遭到反噬"]]:[]),["hot","疲劳达 100"],["estimated","含推定匹配"]]);
    draw(s);
  });
  for (const name of ["side","filter","search","direction"]) on(id("review-"+name),name==="search"?"input":"change",()=>{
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
