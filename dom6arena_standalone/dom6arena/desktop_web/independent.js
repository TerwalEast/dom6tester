"use strict";

const IndependentAtlas = (() => {
  const R=IndependentRules, dialog=id("independent-dialog");
  const $=key=>id("ig-"+key);
  const el=(tag,css="",text="")=>{
    const node=document.createElement(tag);
    if (css) node.className=css;
    if (text!=="") node.textContent=text;
    return node;
  };
  const note=text=>el("small","",text);
  const button=(label,action)=>{
    const b=el("button","",label);
    b.type="button";
    b.onclick=action;
    return b;
  };
  const eras=["","早期","中期","晚期"];
  const traits={plain:"普通",evil:"邪恶",wild:"荒野",both:"邪恶与荒野",sea:"海域"};
  const roles={t:"主队",s:"分队",g:"护卫",x:"并入"};
  const size=24;
  const records=new Map();
  let data, model, results=[], filtered=[], page=0, chosenKey=null;
  let mode="pairs", vp=0, loading=false;
  let bookRequest;
  function book() {
    return bookRequest ??= api("independent.json").catch(error=>{
      bookRequest=null;
      throw error;
    });
  }
  const byNumber=(a,b)=>a.row.id.localeCompare(b.row.id);
  const rowKey=x=>[x.base?.row.id,x.extra?.row.id].join("/");
  const parts=x=>[x.base?.row,x.extra?.row].filter(Boolean);
  const full=(name,num)=>name+" #"+num;
  const poolName=p=>p==="off" ? "无基础野兵" :
    typeof p==="number" && p!==0 ? full(data.names[p],p) : data.names[p];
  const chance=p=>R.percent(p)+" · "+R.exact(p);
  const unitText=n=>full(data.units[n],n);
  const siteText=n=>full(data.sites[n],n);
  const personal=g=>[g.name,unitText(g.id)].filter(Boolean).join(" · ");
  const real=r=>r?.groups.length>0;
  const normalize=text=>text.normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/[’‘]/g,"'").toLowerCase();
  const rounded=n=>Number(n.toFixed(2));

  function indexRow(row) {
    const ids=new Set(), words=[row.id,poolName(row.pool)], flags=new Set();
    const add=(n,name)=>{ids.add(n); words.push(name);};
    if (typeof row.pool==="number" && row.pool) ids.add(row.pool);
    if (row.site) {
      flags.add("site");
      add(row.site,data.sites[row.site]);
    }
    for (const g of row.groups) {
      add(g.id,data.units[g.id]);
      if (g.name) { flags.add("named"); words.push(g.name); }
      // In the unrestricted index include troops possible at other strengths.
      const strengths=mode!=="index" ? [model.ctx.s] : typeof row.pool==="number" ? [10] : [0,10];
      for (const {type,skipped,amount} of strengths.flatMap(s=>R.squads(g,s))) {
        if (skipped || !amount.mean) continue;
        const units=R.randomUnits[type]?.flat() || [type];
        for (const n of units) add(n,data.units[n]);
      }
      for (const gear of g.gear || []) {
        if (Array.isArray(gear)) {
          flags.add("fixed");
          add(gear[0],data.items[gear[0]]);
        } else flags.add("roll");
      }
    }
    if (row.mages) words.push("法师团");
    if (typeof row.pool==="string" && real(row)) {
      for (const n of data.supplies) add(n,data.items[n]);
    }
    records.set(row.id,{ids,text:normalize(words.join(" ")),flags});
  }

  function setMode(value) {
    if (value==="index" || mode==="index") records.clear();
    mode=value;
    for (const b of $("modes").children) b.setAttribute("aria-pressed",b.dataset.mode===mode);
    $("body").classList.toggle("ig-index",mode==="index");
    $("controls-heading").textContent=mode==="index" ? "检索范围" : "省份条件";
    $("sort").options[0].textContent=mode==="index" ? "按类别排列" : "概率优先";
    if (model) buildResults();
  }
  function selectVP(n) {
    vp=n;
    for (const b of $("vp").children) b.setAttribute("aria-pressed",+b.dataset.vp===n);
  }
  function clearSearch() {
    $("query").value="";
    $("feature").value="";
  }
  function reset() {
    for (const [key,value] of Object.entries(R.defaults)) {
      if (key==="vp") selectVP(value);
      else if (key==="coast") $(key).checked=value;
      else $(key).value=value;
    }
    $("sort").value="odds";
    $("category").value="";
    $("index-pop").value="";
    clearSearch();
    chosenKey=null;
    model=null;
    setMode("pairs");
    refresh();
  }
  function setup() {
    $("version").textContent="原版 "+data.version;
    const categories=[["","全部编制"],["base","基础野兵"],["extra","额外守卫"],
      ...["normal","evil","wild","epic","sea"].map(key=>[key,poolName(key)])];
    $("category").replaceChildren(...categories.map(([k,label])=>
      new Option(label+" · "+data.rows.filter(r=>inCategory(r,k)).length,k)));
    $("index-pop").replaceChildren(new Option("不限人口类型",""));
    for (const key of Object.keys(data.names)) {
      if (Number.isInteger(+key)) $("index-pop").add(new Option(poolName(+key),key));
    }
    $("terrain").replaceChildren();
    $("throne").replaceChildren();
    for (const [n,title] of R.lands) $("terrain").add(new Option(title,n));
    $("throne").add(new Option("手动指定等级与属性",""));
    for (const level of [1,2,3]) {
      const group=el("optgroup");
      group.label=["","一级王座","二级王座","三级王座"][level];
      for (const [n,[name,v,trait]] of Object.entries(data.thrones)) {
        if (level!==v) continue;
        group.append(new Option(full(name,n)+" · "+traits[trait],n));
      }
      $("throne").append(group);
    }
    $("body").hidden=false;
    $("loading").hidden=true;
    reset();
  }
  async function open() {
    if (!dialog.open) dialog.showModal();
    if (data || loading) return;
    $("loading").replaceChildren("正在载入独立军谱…");
    loading=true;
    try {
      data=await book();
      setup();
      if (dialog.open) $("query").focus({preventScroll:true});
    } catch (error) {
      data=null;
      $("body").hidden=true;
      $("loading").hidden=false;
      $("loading").replaceChildren("读取军谱失败 · "+error.message,button("重试",open));
    } finally {
      loading=false;
    }
  }

  function populations(selected) {
    const select=$("poptype");
    const available=el("optgroup"), other=el("optgroup");
    available.label="当前可出现";
    other.label="其他人口类型";
    const {populations,ctx}=model;
    select.replaceChildren(new Option("不限人口类型",""));
    for (const key of Object.keys(data.names)) {
      if (!Number.isInteger(+key) || key==="0") continue;
      const p=populations.get(+key);
      (p ? available : other).append(new Option(poolName(+key)+(p ? " · "+R.percent(p) : ""),key));
    }
    if (available.childElementCount) select.append(available);
    if (other.childElementCount) select.append(other);
    select.value=selected;
    select.disabled=ctx.terrain===R.NEXUS;
    $("pop-note").textContent=select.disabled ? "枢纽单独生成灰骑士。" : !selected ?
      populations.size+" 种人口类型可出现" : model.mass[0] ?
      "该类型占 "+R.percent(model.mass)+"，显示类型内概率。" : "当前条件不会产生该人口类型。";
    $("pop-note").classList.toggle("ig-warning",!model.mass[0]);
    select.title=select.selectedOptions[0].textContent;
  }
  function describe(ctx) {
    const {s,delta,strength,terrain,era}=ctx;
    const nexus=terrain===R.NEXUS, sea=R.sea.includes(terrain);
    const coastOdds=R.percent(data.coast[era]);
    $("coast-odds").textContent=R.surface.includes(terrain) ? "沿海编制 "+coastOdds : "仅地表陆地";
    $("throne").disabled=nexus;
    $("throne").title=$("throne").selectedOptions[0].textContent;
    $("trait").disabled=!vp || vp===3 || sea;
    for (const b of $("vp").children) b.disabled=nexus;
    $("vp-note").textContent=nexus ? "枢纽不追加胜利点守卫。" : !vp ? "无额外守卫，可选王座带入条件。" :
      (sea ? "海域忽略属性。" : "")+Object.entries(ctx.extraWeights)
        .map(([pool,p])=>poolName(pool)+" "+R.percent(p)).join(" · ");
    const value=el("strong","",s);
    const body=el("div");
    const change=delta<0 ? " − "+(-delta) : " + "+delta;
    const formula=strength+change+" + "+3*ctx.vp;
    body.append(el("b","","有效强度 S"), note(!strength ? "全局强度为零" :
      formula+(strength+delta+3*ctx.vp<1 ? "，保底 1" : "")));
    $("strength-note").replaceChildren(value,body);
    $("strength-note").title="全局强度 + 人口修正 + 3 × 胜利点等级";
    $("strength-note").setAttribute("aria-label","有效强度 "+s);
  }
  function refresh() {
    if (!data) return;
    const terrain=+$("terrain").value;
    $("coast").disabled=!R.surface.includes(terrain);
    if ($("coast").disabled) $("coast").checked=false;
    if (terrain===R.NEXUS) {
      $("poptype").value="";
      $("throne").value="";
      selectVP(0);
    }
    const invalid=["strength","population"].find(key=>!$(key).value || !$(key).validity.valid);
    if (invalid) {
      model=null;
      $("strength-note").replaceChildren();
      $("pop-note").textContent="";
      $("vp-note").textContent="";
      $("scope").textContent="";
      $("list").replaceChildren();
      $("count").textContent="等待输入";
      $("prev").disabled=$("next").disabled=true;
      $("detail").replaceChildren(el("p","ig-empty",invalid==="strength" ?
        "请填写 0 到 25 的整数作为全局强度。" : "请填写 0 到 327,670 的整数作为开局人口。"));
      return;
    }
    const before=model?.ctx.s;
    model=R.calculate(data,{
      terrain,vp,era:+$("era").value,coast:$("coast").checked,
      strength:+$("strength").value,population:+$("population").value,
      poptype:$("poptype").value,trait:$("trait").value,throne:$("throne").value
    });
    if (before!==model.ctx.s) records.clear();
    populations(model.ctx.poptype);
    describe(model.ctx);
    // Keep an explicitly selected formation while changing strength. Never
    // jump to a later page just because the old first row changed rank.
    buildResults(chosenKey);
  }
  function inCategory(row,key) {
    if (!key) return true;
    if (key==="base") return typeof row.pool==="number";
    if (key==="extra") return typeof row.pool==="string";
    return row.pool===key;
  }
  function buildResults(selected) {
    if (mode==="index") {
      const category=$("category").value;
      $("index-pop").disabled=category!=="" && category!=="base";
      const pop=$("index-pop").disabled ? "" : $("index-pop").value;
      results=data.rows.filter(row=>inCategory(row,category) && (pop==="" || row.pool===+pop))
        .map(row=>typeof row.pool==="number" ? {base:{row}} : {extra:{row}});
    } else results=R.entries(model,mode);
    for (const entry of results) {
      for (const row of parts(entry)) if (!records.has(row.id)) indexRow(row);
    }
    const count=model.extra.filter(e=>real(e.row)).length;
    const b=model.base.filter(e=>real(e.row)).length;
    $("scope").textContent=mode==="index" ? results.length+" 种编制 · 人数按强度 S "+model.ctx.s+" 演算" :
      mode==="base" ? (model.ctx.poptype ? "限定人口类型，显示类型内概率" : "按地形与时代计算基础编制概率") :
      mode==="extra" ? (count ? "额外守卫独立于人口类型" : "当前条件没有额外守卫") :
      b+" 种基础野兵 · "+count+" 种额外守卫"+(model.ctx.vp===1 ? " · 含不追加" : "");
    search(selected);
  }
  function search(selected) {
    if (!model) return;
    const tokens=normalize($("query").value.trim()).split(/\s+/).filter(Boolean);
    const feature=$("feature").value;
    filtered=results.filter(entry=>{
      if (!tokens.length && !feature) return true;
      const sets=parts(entry).map(r=>records.get(r.id));
      return (!feature || sets.some(s=>s.flags.has(feature))) &&
        tokens.every(token=>sets.some(s=>/^#?\d+$/.test(token) ?
          s.ids.has(+token.replace("#","")) : s.text.includes(token)));
    });
    if ($("sort").value==="number") {
      filtered.sort((a,b)=>byNumber(a.base||a.extra,b.base||b.extra) ||
        (a.extra && b.extra ? byNumber(a.extra,b.extra) : 0));
    } else if (mode!=="index") {
      filtered.sort((a,b)=>R.numeric(b.p)-R.numeric(a.p));
    }
    const i=typeof selected==="string" ? filtered.findIndex(x=>rowKey(x)===selected) : -1;
    showPage(i<0 ? 0 : Math.floor(i/size),filtered[i]);
  }

  function previewUnit(node,group) {
    node.classList.add("cx-preview");
    Object.assign(node.dataset,{kind:"unit",num:group.id,name:data.units[group.id]});
  }
  function summary(row) {
    if (!real(row)) return poolName(row.pool);
    if (row.mages) return "游方法师团 · 七选一，可重复";
    const leader=row.groups.find(g=>g.name) || row.groups[0];
    const n=row.groups.filter(g=>g.id===leader.id && g.name===leader.name).length;
    return personal(leader)+(n>1 ? " ×"+n : "")+(row.groups.length>n ? " 等" : "");
  }
  function preview(entry,selected) {
    const base=entry.base?.row, extra=entry.extra?.row;
    const main=real(base) ? base : extra || base;
    const b=el("button","ig-result");
    b.type="button";
    b.dataset.key=rowKey(entry);
    b.setAttribute("aria-pressed",String(entry===selected));
    const crest=el("span","ig-crest"), lines=el("span","ig-lines");
    const title=el("strong","",summary(main));
    if (real(main)) {
      const leader=main.groups.find(g=>g.name) || main.groups[0];
      Codex.withUnitSprite(crest,leader.id,data.units[leader.id]);
      previewUnit(crest,leader);
      if (!main.mages) previewUnit(title,leader);
    } else crest.textContent="—";
    const line=parts(entry).filter(r=>r===main || real(r) || model.ctx.vp)
      .map(r=>poolName(r.pool)).join(" ＋ ");
    lines.append(note(line),title);
    if (main===base && real(extra)) {
      const second=note("＋ "+summary(extra));
      if (!extra.mages) previewUnit(second,extra.groups.find(g=>g.name) || extra.groups[0]);
      lines.append(second);
    }
    else if (main.site) lines.append(note(siteText(main.site)));
    else if (real(main)) {
      const numbers=[...R.roster([main],model.ctx.s).troops.keys()];
      const names=numbers.slice(0,2).map(n=>R.randomUnits[n] ? "混编" : unitText(n));
      if (names.length) lines.append(note(names.join(" · ")+(numbers.length>2 ? " …" : "")));
    }
    const odds=el("span","ig-list-odds",entry.p ? R.percent(entry.p) : main.id);
    if (entry.p) {
      odds.title=chance(entry.p);
      const tag=parts(entry).filter(real).map(r=>r.id);
      if (tag.length) odds.append(note(tag.join(" + ")));
    }
    b.append(crest,lines,odds);
    lines.firstChild.title=line;
    b.onclick=()=>{
      chosenKey=rowKey(entry);
      for (const row of $("list").children) row.setAttribute("aria-pressed",String(row===b));
      showDetail(entry);
      if (matchMedia("(max-width: 720px)").matches) $("detail").scrollIntoView({block:"start"});
    };
    return b;
  }
  function showPage(n,selected) {
    if (!model) return;
    const pages=Math.ceil(filtered.length/size);
    page=Math.max(0,Math.min(pages-1,n));
    const rows=filtered.slice(page*size,(page+1)*size);
    if (!selected) chosenKey=null;
    const current=selected || rows[0];
    $("list").replaceChildren(...rows.map(entry=>preview(entry,current)));
    $("list").scrollTop=0;
    if (selected) {
      const active=$("list").querySelector('[aria-pressed="true"]');
      if (active) $("list").scrollTop=active.offsetTop-$("list").offsetTop;
    }
    $("count").textContent=filtered.length+" 条"+(pages>1 ? "　"+(page+1)+" / "+pages+" 页" : "");
    $("prev").disabled=!page;
    $("next").disabled=page>=pages-1;
    if (current) showDetail(current);
    else empty();
  }
  function empty() {
    const body=el("div","ig-empty");
    if (!model.mass[0] && mode!=="extra" && mode!=="index") {
      const p=+model.ctx.poptype;
      body.append(el("h3","","该人口类型与条件不符"),el("p","",poolName(p)+" 在这里的出现概率为零。"),
        button("不限人口类型",()=>{ $("poptype").value=""; refresh(); }));
      sourceOptions(body,data.rows.filter(r=>r.pool===p));
    } else {
      body.append(el("h3","","没有匹配的编制"),el("p","","试试单位全名、专名或精确编号，例如 #105。"),
        button("清除检索",()=>{ clearSearch(); search(); }));
      if (results.length<data.rows.length || mode!=="index") {
        body.append(button("在全部编制中查找",()=>{
          $("category").value="";
          $("index-pop").value="";
          setMode("index");
        }));
      }
    }
    $("detail").replaceChildren(body);
  }

  function unit(n) {
    const link=Codex.unit(n,data.units[n]);
    link.append(note("#"+n));
    return link;
  }
  function item(n) {
    const link=Codex.link("relic",n,data.items[n]);
    link.prepend(Codex.miniature("item",n));
    link.append(note("#"+n));
    return link;
  }
  function fold(title) {
    const panel=el("details","ig-fold");
    panel.append(el("summary","",title));
    return panel;
  }
  function randomList(kind) {
    const batch=kind==="batch";
    const list=fold(batch ? "Longdead · 每批六选一" : "混编部队 · 逐人抽取");
    list.append(el("p","",batch ? "三批独立等概率抽取，允许重复，后两批并入首队。" :
      "每名士兵各抽一次。先抽常见或稀有组，再在组内等概率选单位。"));
    R.randomUnits[kind].forEach((group,i)=>{
      list.append(note(batch ? "每种 1/6" : i ? "稀有组 3% · 每种 0.375%" : "常见组 97% · 每种 9.7%"));
      const units=el("div","ig-unit-grid");
      for (const n of group) units.append(unit(n));
      list.append(units);
    });
    return list;
  }
  function troop({role,type,formula,amount,skipped}) {
    const guard=role==="g";
    const line=el("div","ig-troop"+(skipped ? " ig-skipped" : ""));
    const tag=el("span","ig-role",roles[role]);
    if (guard) tag.title="护卫每次最多 5 人";
    const dice=el("span","ig-dice");
    if (formula!==amount.text) dice.append(note(formula+" → "));
    dice.append(el("b","",amount.text));
    const mean=el("span","ig-mean",skipped ? "超出四队" :
      amount.fixed ? amount.mean+" 人" : "均 "+rounded(amount.mean));
    if (guard) mean.title="已按 0 至 5 人限制计算";
    line.append(tag,R.randomUnits[type] ? randomList(type) : unit(type),dice,mean);
    return line;
  }
  function equipment(group) {
    const box=el("div","ig-gear");
    for (const gear of group.gear) {
      if (Array.isArray(gear)) {
        const [n,p]=gear;
        const chip=el("span","ig-relic");
        chip.append(item(n),el("b","",p+"%"));
        box.append(chip);
      } else {
        const rolls=R.itemRolls(gear);
        const compact=rolls.map(([level,p])=>level+" 级 "+p+"%").join(" · ");
        const line=el("span","ig-bonus");
        line.append(el("b","","随机配装"),note(compact));
        line.title="每项独立判定。等级指锻造等级，抽中后仍需通过装备检查。每级魔法道另配 1 至 "+
          (gear+1)+" 颗对应宝石或血奴，血系再加 1d4−1，每系最多 40。";
        box.append(line);
      }
    }
    return box;
  }
  function commander(g,i,mag) {
    const card=el("article","ig-commander"), head=el("header");
    head.append(el("span","ig-ordinal",String(i+1).padStart(2,"0")));
    const who=el("div","ig-who");
    if (g.name) who.append(el("b","ig-person",g.name));
    who.append(unit(g.id));
    head.append(who, note(mag ? "每次 1/7" : "指挥官"));
    card.append(head);
    if (g.gear) card.append(equipment(g));
    const squads=R.squads(g,model.ctx.s);
    for (const squad of squads) card.append(troop(squad));
    if (squads.some(x=>x.skipped)) card.append(note("划线队伍超出四个编队位置，不计入兵力。"));
    return card;
  }
  function school() {
    const box=el("div","ig-school");
    box.append(el("p","","先抽一名法师，再独立判定五次，每次有 "+Math.min(100,10*model.ctx.s)+
      "% 的机会增派一名。下列七种法师每次等概率抽取，可重复。"));
    const odds=el("div","ig-draws");
    for (const {count,p} of R.mages(model.ctx.s)) {
      const tag=el("span","",count+" 人");
      tag.append(el("b","",R.percent(p)));
      tag.title=chance(p);
      odds.append(tag);
    }
    box.append(odds);
    return box;
  }
  function supplyNote() {
    const detail=fold("补给不足时的额外道具");
    const p=el("p");
    p.append("追加守卫后若当地补给不足，最多尝试六次向指挥官配发 ",
      item(data.supplies[0]),"。若选中具有自然魔法的指挥官，每次有 75% 机会改用 ",
      item(data.supplies[1]),"。具体人选和配发结果取决于现场条件。");
    detail.append(p);
    return detail;
  }

  function totals(rows) {
    const {leaders,troops,commanders,soldiers}=R.roster(rows,model.ctx.s);
    const panel=fold("兵力合计　指挥官 "+(rows.some(r=>r.mages) ? "均 " : "")+rounded(commanders)+
      " · 士兵均 "+rounded(soldiers));
    panel.classList.add("ig-total");
    panel.ontoggle=()=>{
      if (!panel.open || panel.childElementCount>1) return;
      for (const [label,group] of [["指挥官",leaders],["士兵",troops]]) {
        if (!group.size) continue;
        panel.append(note(label+" · 按单位编号合并，数值为生成均值"));
        const body=el("div","ig-breakdown");
        for (const [type,n] of [...group].sort((a,b)=>b[1]-a[1])) {
          const line=el("div");
          line.append(R.randomUnits[type] ? randomList(type) : unit(type),el("b","","× "+rounded(n)));
          body.append(line);
        }
        panel.append(body);
      }
    };
    return panel;
  }

  function formation(entry,isBase) {
    const r=entry.row, box=el("section","ig-formation");
    if (!isBase) box.classList.add("ig-reinforcements");
    const heading=el("div","ig-section-head");
    heading.append(el("h3","",isBase ? "基础野兵" : "额外守卫"),el("span","ig-pool",poolName(r.pool)));
    if (real(r)) heading.append(note(r.id));
    if (entry.p) heading.append(el("b","ig-part-chance",R.percent(entry.p)));
    box.append(heading);
    if (!real(r)) {
      const reason=isBase ? "全局强度为零，普通基础野兵不出场。" :
        model.ctx.vp ? "这次不追加守卫，基础强度仍包含胜利点加成。" :
        model.ctx.terrain===R.NEXUS ? "枢纽不追加胜利点守卫。" : "无胜利点。指定胜利点等级或选择王座后，可查看额外守卫。";
      box.append(el("p","ig-muted",reason));
      return box;
    }
    if (r.site) {
      const site=el("div","ig-site");
      const name=el("strong");
      name.append(Codex.link("site",r.site,data.sites[r.site],siteText(r.site)));
      site.append(note("尝试放置"),name);
      box.append(site);
    }
    if (r.quarter) box.append(el("p","ig-muted","此编制生成后，当地人口减至原来的四分之一。"));
    if (r.mages) box.append(school());
    r.groups.forEach((g,i)=>box.append(commander(g,i,r.mages)));
    if (!isBase) box.append(supplyNote());
    return box;
  }

  function explain(entry) {
    const details=fold("概率明细");
    for (const part of [entry.base,entry.extra].filter(Boolean)) {
      const r=part.row;
      const line=el("p");
      line.append(el("b","",poolName(r.pool)+"　"+chance(part.p)));
      details.append(line);
      for (const {key,outer,path,local,p} of part.routes) {
        const label=typeof r.pool==="number" ? key.endsWith("-coast") ? "沿海" : R.lands.get(model.ctx.terrain) : "守卫分支";
        const [n,d,...checks]=path;
        const factors=checks.map(([k,den,sign])=>{
          const x=k<0 ? "⌊S/"+(-k)+"⌋" : k===0 ? "S" : "(S−"+k+")";
          return (sign<0 ? "(1−" : "")+"限("+x+(den===1 ? "" : "/"+den)+")"+(sign<0 ? ")" : "");
        });
        const detail=el("div","ig-calc");
        detail.append(note(label+" "+R.exact(outer)+" × 分支内 "+R.exact(local)+" = "+chance(p)));
        if (factors.length) detail.append(note("分支内 "+[n+"/"+d,...factors].join(" × ")+"，限表示将概率限制在 0 到 1 之间。"));
        details.append(detail);
      }
      if (part===entry.base && model.ctx.poptype!=="" && real(r)) {
        details.append(note("地形下该编制 "+R.exact(part.raw)+" ÷ 人口类型 "+R.exact(model.mass)+" = "+R.exact(part.p)));
      }
    }
    if (entry.base && entry.extra) {
      details.append(el("p","","组合 "+R.exact(entry.base.p)+" × "+R.exact(entry.extra.p)+" = "+R.exact(entry.p)));
    }
    return details;
  }
  function sourceOptions(host,rows) {
    const group=el("div","ig-origin");
    const row=rows[0];
    if (typeof row.pool==="number") {
      const keys=new Set(rows.flatMap(r=>Object.keys(r.routes)));
      const regions=new Map();
      for (const era of [1,2,3]) {
        const land=[...keys].filter(k=>k.startsWith(era+"-")).map(k=>k.split("-")[1]);
        if (!land.length) continue;
        const text=land.map(n=>n==="coast" ? "沿海陆地" : R.lands.get(+n)).join("、");
        if (!regions.has(text)) regions.set(text,[]);
        regions.get(text).push(eras[era]);
      }
      for (const [text,names] of regions) {
        const line=el("p");
        line.append(el("b","",names.join(" / ")),"　"+text);
        group.append(line);
      }
    } else {
      const descriptions={
        sea:"海域的一级、二级或三级胜利点",
        epic:"陆地二级或三级胜利点",
        normal:"陆地一级或二级胜利点，通用分支",
        evil:"陆地一级或二级胜利点，具有邪恶属性",
        wild:"陆地一级或二级胜利点，具有荒野属性"
      };
      group.append(el("p","",descriptions[row.pool]));
    }
    const levels=[...new Set(rows.flatMap(R.strengths))].sort((a,b)=>a-b);
    const spans=[];
    for (const n of levels) {
      const previous=spans[spans.length-1];
      if (previous && previous[1]+1===n) previous[1]=n;
      else spans.push([n,n]);
    }
    const label=spans.map(([a,b])=>a===b ? String(a) : a+"–"+b).join(" 或 ");
    const available=levels.includes(model.ctx.s);
    const status=note("可出现的有效强度 S 为 "+label+(available ? "" : "。当前强度仅作人数演算。"));
    if (!available) status.className="ig-warning";
    group.append(status);
    host.append(group);
  }
  function showDetail(entry) {
    const detail=$("detail"), base=entry.base?.row, extra=entry.extra?.row;
    const title=el("header","ig-summary"), caption=el("div");
    const {terrain,era,s,coast,vp,throne,poptype}=model.ctx;
    const shown=parts(entry).filter(r=>real(r) || !parts(entry).some(real));
    const names=shown.map(r=>poolName(r.pool));
    const label=names.join(" ＋ ");
    if (mode==="index") {
      caption.append(note("编制索引 · 不限省份"),el("h3","",label));
      title.append(caption,el("span","ig-index-key",shown[0].id));
    } else {
      const context=[eras[era],R.lands.get(terrain),coast ? "沿海" : "",
        vp ? vp+" 级胜利点" : "", "强度 S "+s].filter(Boolean);
      caption.append(note(context.join(" · ")),el("h3","",label));
      if (throne) caption.append(note(full(data.thrones[throne][0],throne)));
      const percent=el("div","ig-percent");
      percent.append(el("strong","",R.percent(entry.p)),
        note(poptype && base ? "类型内概率" : mode==="pairs" ? "组合概率" : "出现概率"));
      percent.title=chance(entry.p);
      title.append(caption,percent);
    }
    detail.replaceChildren(title);
    if (mode==="index") sourceOptions(detail,shown);
    else {
      const odds=el("div","ig-odds");
      if (poptype && base) {
        const raw=R.times(entry.p,model.mass);
        const abs=note("不限人口类型时占 "+R.percent(raw));
        abs.title=chance(raw);
        odds.append(abs);
      } else if (base && extra && vp) {
        odds.append(note("基础 "+R.percent(entry.base.p)+" × "+(real(extra) ? "追加 " : "不追加 ")+R.percent(entry.extra.p)));
      }
      odds.append(explain(entry));
      detail.append(odds);
    }
    if (shown.some(real)) {
      const bar=el("div","ig-totals-bar");
      bar.append(totals(shown));
      if (real(base) && real(extra)) {
        bar.append(button("额外守卫 ↓",()=>detail.querySelector(".ig-reinforcements").scrollIntoView({block:"start"})));
      }
      detail.append(bar);
    }
    if (base) detail.append(formation(entry.base,true));
    if (extra && (!base || vp || real(extra))) detail.append(formation(entry.extra,false));
    detail.scrollTop=0;
  }

  id("open-independent").onclick=open;
  $("close").onclick=()=>dialog.close();
  $("help").onclick=()=>$("guide").showModal();
  $("guide-close").onclick=()=>$("guide").close();
  $("reset").onclick=reset;
  $("query").oninput=()=>search();
  $("feature").onchange=()=>search();
  $("category").onchange=()=>{
    $("index-pop").value="";
    buildResults();
  };
  $("index-pop").onchange=()=>buildResults();
  $("sort").onchange=()=>search(chosenKey);
  $("prev").onclick=()=>showPage(page-1);
  $("next").onclick=()=>showPage(page+1);
  for (const b of $("modes").children) b.onclick=()=>setMode(b.dataset.mode);
  for (const b of $("vp").children) b.onclick=()=>{
    if (+b.dataset.vp!==vp) {
      $("throne").value="";
      if (!+b.dataset.vp) $("trait").value="plain";
      selectVP(+b.dataset.vp);
      refresh();
    }
  };
  $("throne").onchange=()=>{
    const site=data.thrones[$("throne").value];
    if (site) {
      selectVP(site[1]);
      $("trait").value=site[2];
    }
    refresh();
  };
  $("trait").onchange=()=>{ $("throne").value=""; refresh(); };
  for (const key of ["era","terrain","coast","poptype"]) $(key).onchange=refresh;
  for (const key of ["population","strength"]) $(key).oninput=refresh;
  // Only an explicit “查阅军谱” click changes the standalone atlas filters.
  async function locate(options,key) {
    await open();
    if (!data || !dialog.open) return;
    model=null;
    setMode("pairs");
    clearSearch();
    $("sort").value="odds";
    $("throne").value="";
    for (const name of ["era","terrain","population","strength","poptype","trait"])
      $(name).value=options[name];
    $("coast").checked=options.coast;
    selectVP(options.vp);
    chosenKey=key;
    refresh();
  }
  return {book,locate};
})();
