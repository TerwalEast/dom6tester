"use strict";

const openArchive = (() => {
  const dialog = id("archive-dialog"), page = id("archive-page"), editor = id("notes-dialog");
  const selected = new Set(), unitCache = new Map();
  const kind = {plan:"战术方案", auto:"自动结算", prebattle:"战前存档"};
  const sides = ["player","enemy"];
  const longKeys = ["conjuration","alteration","evocation","construction","enchantment","thaumaturgy","blood"];
  const date = new Intl.DateTimeFormat("zh-CN", {month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
  const decimal = new Intl.NumberFormat("zh-CN", {maximumFractionDigits:2});
  const fmt = v => v == null ? "—" : decimal.format(v);
  const signed = v => v > 0 ? "+" + fmt(v) : fmt(v);
  const pct = v => (v*100).toFixed(1) + "%";
  const name = (item,side) => item.names[item[side].nation] ?? item[side].nation;
  const match = item => name(item,"player") + "  ×  " + name(item,"enemy");
  const title = item => item.title || match(item);
  const stamp = item => item.game + (item.turn ? " · 第 " + item.turn + " 回合" : "") +
    (item.opponent ? " × " + item.opponent.game + " · 第 " + item.opponent.source_turn + " 回合" : "");
  const context = item => ({output,entry:item.id});
  const get = key => entries.find(e => e.id === key);
  const choices = () => [...selected].map(get).filter(Boolean);
  const plans = () => selected.size ? choices() : [get(current)].filter(Boolean);
  let output, entries = [], current = "", comparing = false, revision = 0, busy = false, unfinished = 0;
  let draft = null, pane = "battles", cancelRequested = false, seriesTask = null, plotObserver;

  function node(tag, cls, text) {
    const n = element(tag,text);
    if (cls) n.className = cls;
    return n;
  }
  function message(text, error=false) {
    id("archive-status").textContent = text;
    id("archive-status").classList.toggle("error",error);
  }
  function guard(fn) {
    return async event => {
      try { await fn(event); } catch (error) { message(error.message,true); }
    };
  }
  function button(text, fn, cls) {
    const b = node("button",cls,text);
    b.type = "button";
    b.onclick = guard(fn);
    return b;
  }
  function flag(item,side) {
    const n = item[side].nation, img = nationFlag(n);
    const sigil = node("span","archive-flag "+side);
    sigil.title = name(item,side);
    sigil.append(img ? img.cloneNode() : String(n));
    return sigil;
  }
  function selectMenu(label, pairs, fn) {
    const menu = element("select");
    menu.setAttribute("aria-label",label);
    options(menu,pairs);
    menu.onchange = () => fn(menu.value);
    return menu;
  }
  function table(headers, cls) {
    const t = node("table",cls);
    cells(t.createTHead().insertRow(),headers,true);
    return t;
  }
  function scrollTable(t) {
    const div = node("div","archive-table");
    div.append(t);
    return div;
  }

  function controls() {
    id("compare-count").textContent = selected.size;
    const turns = !id("turn-library").hidden;
    id("view-turns").disabled = busy;
    id("view-turns").setAttribute("aria-pressed", String(turns));
    id("view-entry").setAttribute("aria-pressed", String(!turns && !comparing));
    id("view-compare").setAttribute("aria-pressed", String(!turns && comparing));
    id("clear-comparison").disabled = !selected.size;
    id("archive-count").textContent = turns ? "" : entries.length + " 卷";
    const set = plans(), count = Number(id("series-count").value);
    const start = id("start-series");
    start.disabled = running || !set.length || set.some(e=>!e.can_run) || !Number.isInteger(count) || count<1 || count>500;
    start.textContent = set.length > 1 ? "结算 "+set.length+" 组 · 共 "+fmt(set.length * count)+" 场" :
      set.length ? (selected.size ? "结算勾选方案" : "按此快照结算") : "开始结算";
    start.title = set.some(e=>!e.can_run) ? "缺少快照或 Mod，无法复测" : "使用保存时的回合、命令和 Mod，生成新的战斗存档";
    id("shelf-refresh").disabled = busy;
    id("close-archive").disabled = busy;
    id("series-controls").hidden = busy || turns;
    id("series-progress").hidden = id("stop-series").hidden = !busy;
  }

  // A row can itself have children. Keep its disclosure separate from the
  // comparison checkbox and from opening the report.
  const branches = new Map(), folded = new Set(), searchFolds = new Set();
  let visible = new Map(), lastFilter = "";
  const folds = () => id("shelf-filter").value || id("shelf-search").value.trim() ? searchFolds : folded;

  function indexShelf(folders) {
    const known = new Set(branches.keys());
    branches.clear();
    const names = new Map(), newest = new Map();
    for (const f of Object.values(folders)) {
      if ("turn" in f) newest.set(f.parent,Math.max(newest.get(f.parent) ?? -1,f.turn ?? -1));
      else names.set(f.name,(names.get(f.name) || 0)+1);
    }
    for (const [key,folder] of Object.entries(folders)) {
      const isTurn="turn" in folder;
      const label = folder.name + (!isTurn && names.get(folder.name)>1 ? " · "+key.slice(0,8) : "");
      branches.set(key,{key,label,parent:folder.parent,isTurn,turn:folder.turn});
      if (isTurn && !known.has(key) && (folder.turn ?? -1)<newest.get(folder.parent)) folded.add(key);
    }
    for (const item of entries) branches.set(item.id,{key:item.id,item,parent:item.tree_parent});
    for (const key of folded) if (!branches.has(key)) folded.delete(key);
  }

  function pathTo(key) {
    const path=[];
    for (let branch=branches.get(key); branch; branch=branches.get(branch.parent)) path.push(branch);
    return path.reverse();
  }

  function reveal(key) {
    for (const branch of pathTo(key)) if (branch.key!==key) {
      folded.delete(branch.key);
      searchFolds.delete(branch.key);
    }
  }

  function locate(key) {
    id("shelf-search").value=id("shelf-filter").value="";
    reveal(key);
    folded.delete(key);
    shelf();
    const target=visible.get(key)?.row;
    if (target) {
      target.scrollIntoView({block:"nearest",behavior:"instant"});
      animateIn(target,[{filter:"brightness(1.65)"},{filter:"brightness(1)"}]);
    }
  }

  function setFold(link,collapse) {
    const closed=folds();
    if (collapse) closed.add(link.branch.key);
    else closed.delete(link.branch.key);
    link.toggle.setAttribute("aria-expanded",String(!collapse));
    link.children.hidden=collapse;
  }

  function foldControls() {
    id("shelf-locate").disabled=!get(current);
    id("shelf-expand").disabled=![...visible.values()].some(v=>v.toggle && v.children.hidden);
    id("shelf-fold").disabled=![...visible.values()].some(v=>v.toggle && !v.children.hidden);
  }

  function foldAll(collapse) {
    for (const link of visible.values()) if (link.toggle) setFold(link,collapse);
    foldControls();
  }

  function addBranch(link) {
    const {branch,children,row}=link;
    const {key,item,label,isTurn}=branch;
    const toggle=button("",()=>{
      setFold(link,!children.hidden);
      foldControls();
    }, item ? "branch-toggle" : isTurn ? "turn-toggle" : "campaign-toggle");
    toggle.append(node("span","tree-arrow"));
    const count=link.total-(link.matched ? 1 : 0);
    const countText=link.checked ? link.checked+" 已选" : count+" 卷";
    toggle.title=(item ? title(item) : label)+" · "+count+" 卷";
    toggle.setAttribute("aria-label",toggle.title+(link.checked?" · "+countText:""));
    if (item) {
      toggle.append(element("small",count));
      row.prepend(toggle);
    } else {
      toggle.append(node("strong","campaign-name",label),node("small","campaign-count",countText));
      if (isTurn) row.parentElement.dataset.turn=branch.turn ?? -1;
      row.append(toggle);
    }
    children.id="branch-"+key;
    toggle.setAttribute("aria-controls",children.id);
    link.toggle=toggle;
    setFold(link,folds().has(key));
  }

  function shelf() {
    const list=id("shelf-list"), offset=list.scrollTop;
    const filter=id("shelf-filter").value, term=id("shelf-search").value.trim().toLowerCase();
    const key=filter+"|"+term;
    if (lastFilter!==key) searchFolds.clear();
    lastFilter=key;
    visible=new Map();
    const root=node("ul","campaigns");
    // Newest descendant determines the order of sibling branches. A filtered
    // view keeps each matching path, including otherwise hidden ancestors.
    for (const item of entries) {
      if (filter && !(filter==="stars" ? item.stars.length : filter==="checked" ? selected.has(item.id) : item.kind===filter)) continue;
      const path=pathTo(item.id);
      if (term && ![title(item),stamp(item),match(item),item.id,item.notes,item.tags,terrainText(item.terrain),
          ...path.map(b=>b.label)].join(" ").toLowerCase().includes(term)) continue;
      let group=root;
      let depth=0;
      for (const branch of path) {
        if (!branch.isTurn) depth++;
        if (!visible.has(branch.key)) {
          const li=node("li","shelf-branch"), children=node("ul","shelf-children");
          const row=node("div",branch.item ? "entry-row" : branch.isTurn ? "turn-row" : "campaign-row");
          if (branch.isTurn || depth>6) children.classList.add("tree-flat");
          else if (depth>3) children.classList.add("tree-deep");
          li.append(row,children);
          group.append(li);
          visible.set(branch.key,{branch,row,children,total:0,checked:0});
        }
        const link=visible.get(branch.key);
        link.total++;
        if (selected.has(item.id)) link.checked++;
        if (item.id===branch.key) link.matched=true;
        group=link.children;
      }
    }
    for (const link of visible.values()) {
      const {item,key}=link.branch;
      if (item) {
        if (link.matched) link.row.append(volume(item));
        else link.row.append(button(title(item),()=>{locate(key); return show(key);},"branch-context"));
        link.row.classList.toggle("has-children",!!link.children.childElementCount);
      }
      if (link.children.childElementCount) addBranch(link);
      else link.children.remove();
    }
    for (const link of visible.values()) {
      if (link.branch.item || link.branch.isTurn || link.children.childElementCount<2) continue;
      const turns=[...link.children.children];
      turns.sort((a,b)=>Number(b.dataset.turn)-Number(a.dataset.turn));
      link.children.replaceChildren(...turns);
    }
    list.replaceChildren(visible.size ? root : node("p","hint",entries.length ? "没有匹配的档案" : "还没有档案"));
    list.scrollTop=offset;
    controls();
    foldControls();
  }

  function volume(item) {
    const book = node("div","volume "+item.kind);
    book.dataset.entry = item.id;
    book.classList.toggle("current",item.id===current && !comparing);
    const check = element("input");
    check.type = "checkbox";
    check.setAttribute("aria-label","加入对比 · "+title(item)+" "+item.id);
    check.checked = selected.has(item.id);
    check.onchange = () => {
      check.checked ? selected.add(item.id) : selected.delete(item.id);
      if (comparing) compare();
      else shelf();
      visible.get(item.id)?.row.querySelector("input")?.focus({preventScroll:true});
    };
    const open = button("",()=>show(item.id),"open-volume");
    const heading = node("span","volume-name",title(item));
    const label = item.stats ? item.completed + (item.completed<item.count?"/"+item.count:"") + " 场 · " + pct(item.stats.rate) :
      kind[item.kind];
    const bottom = node("span","volume-line");
    bottom.append(element("small",date.format(item.time*1000)),element("span",label));
    if (item.stars.length) bottom.append(node("span","starlit","★ "+item.stars.length));
    const top = node("span","volume-line");
    top.append(heading);
    for (const side of sides) {
      const img = nationFlag(item[side].nation);
      if (img) top.append(img.cloneNode());
    }
    open.append(top,bottom);
    open.title = title(item) + " · " + item.id;
    book.append(check,open);
    return book;
  }

  async function reload(focus, group=[]) {
    const version = ++revision;
    const data = await api("archive",{output});
    if (version!==revision || !dialog.open) return;
    entries = data.entries;
    indexShelf(data.folders);
    unfinished = data.skipped;
    unitCache.clear();
    if (group.length) {
      selected.clear();
      for (const key of group) if (get(key)) selected.add(key);
    }
    for (const key of selected) if (!get(key)) selected.delete(key);
    current = get(focus)?.id || entries[0]?.id || "";
    for (const key of group) reveal(key);
    if (group.length > 1 && selected.size > 1) compare();
    else if (current) await show(current);
    else {
      page.replaceChildren(node("p","empty-volume","暂无档案"));
      shelf();
    }
    if (!busy) message(unfinished ? "已跳过 "+unfinished+" 个无结果的目录" : "");
  }

  async function open(focus, folder=paths.output) {
    if (!folder || busy) return;
    if (output !== folder) {folded.clear();branches.clear();}
    if (output !== folder || focus) {
      selected.clear();
      current = "";
    }
    switchLibrary(false);
    output = folder;
    id("shelf-search").value = id("shelf-filter").value = "";
    if (!dialog.open) dialog.showModal();
    entries=[];
    controls();
    page.replaceChildren();
    id("shelf-list").replaceChildren();
    message("正在查阅档案…");
    try { await reload(focus || current); } catch (error) { message(error.message,true); }
  }

  function intro(item) {
    const path=pathTo(item.id).slice(0,-1);
    if (path.length) {
      const trail=node("div","campaign-path");
      trail.setAttribute("aria-label","档案来源");
      for (const branch of path) {
        if (trail.childElementCount) trail.append(element("span","›"));
        const crumb=button(branch.item ? title(branch.item) : branch.label,()=>{
          locate(branch.key);
          if (branch.item) return show(branch.key);
        },branch.item?"path-entry":branch.isTurn?"path-turn":"path-folder");
        crumb.title=branch.item ? "打开上级档案 · "+branch.key : "定位战役 · "+branch.label;
        trail.append(crumb);
      }
      page.append(trail);
    }
    const head = node("div","volume-head"), emblems = node("div","volume-flags"), copy = element("div");
    emblems.append(flag(item,"player"),flag(item,"enemy"));
    copy.append(element("small",kind[item.kind]+"　·　"+stamp(item)+"　·　"+date.format(item.time*1000)),
      element("h3",title(item)),node("div","volume-sub",(item.title ? match(item)+"　·　" : "")+
      name(item,item.attacker)+" 进攻　·　"+terrainText(item.terrain)));
    if (Object.keys(item.conditions ?? {}).length) {
      copy.append(node("div","volume-sub","指定　"+conditionsText(item.conditions,item.names)));
    }
    if (item.kind==="prebattle" && item.rows[0].conditions) {
      copy.append(node("div","volume-sub","战前　"+conditionsText(item.rows[0].conditions,item.names)));
    }
    const actions=node("div","bar volume-actions");
    actions.append(button("编辑档案",()=>edit(item)));
    if (item.run_log) {
      const log = element("a", "下载运行日志");
      log.href = endpoint("batch-log", {output,entry:item.id});
      log.download = item.id + "-batch.log";
      actions.append(log);
    }
    if (item.kind==="prebattle") {
      const preview=openGame(item,item.rows[0]);
      if (!preview.disabled) {
        preview.textContent="临时预览";
        preview.title="在游戏中打开临时副本，修改不会写回原档";
      }
      actions.append(preview);
    }
    if (item.kind==="prebattle" || item.kind==="plan") {
      const row=item.rows[0];
      const duplicate=button("复制到主存档",()=>openBackup(row?.game,output,{
        item, label:title(item), subtitle:stamp(item)+(item.title ? " · "+match(item) : ""),
        refresh:()=>reload(item.id)
      }), "archive-copy");
      duplicate.disabled = item.kind==="prebattle" ? !row.save : !item.can_run;
      duplicate.title = duplicate.disabled ? (row ? "战前原档已缺失" : "方案快照或 Mod 缺失") :
        row ? "从此战前原档创建独立副本" : "按方案快照生成战前存档并复制";
      actions.append(duplicate);
    }
    head.append(emblems,copy,actions);
    head.title = item.id;
    page.append(head);
    if (item.tags || item.notes) {
      const memo = node("div","volume-memo");
      if (item.tags) memo.append(element("strong",item.tags));
      if (item.notes) memo.append(element("span",item.notes));
      page.append(memo);
    }
    const related=node("div","bar");
    if (item.parent && get(item.parent) && !path.some(b=>b.key===item.parent))
      related.append(button("原方案　"+title(get(item.parent)),()=>show(item.parent),"parent-volume"));
    if (item.series) {
      const group=entries.filter(e=>e.series===item.series).sort((a,b)=>a.series_index-b.series_index);
      if (group.length>1) related.append(button("重看本次对比 · "+group.length+" 组",()=>{
        selected.clear();
        for (const sibling of group) selected.add(sibling.id);
        id("shelf-filter").value="checked";
        id("shelf-search").value="";
        compare();
      },"parent-volume"));
    }
    if (related.childElementCount) page.append(related);
    if (item.completed && item.completed<item.count) page.append(node("p","archive-caution",
      "未完成 · 已结算 "+item.completed+" / "+item.count+" 场"));
  }

  function statBox(label,value,extra) {
    const b=node("div","archive-stat");
    b.append(element("small",label),element("strong",value),element("small",extra));
    return b;
  }
  function summary(item) {
    const s=item.stats, blocks=node("div","archive-stats");
    const avg = key => fmt(s.player[key])+" / "+fmt(s.enemy[key]);
    blocks.append(statBox("我方胜率",pct(s.rate),s.wins+" 胜 · "+(item.completed-s.wins)+" 负"),
      statBox("场均金币损失",avg("gold_loss"),"我方 / 敌方"),
      statBox("场均指挥官损失",avg("lost_commanders"),"我方 / 敌方"),
      statBox("场均金币净差",signed(s.net),"敌损 − 我损"));
    page.append(blocks);
    if (s.player.unpriced || s.enemy.unpriced) page.append(node("small","unpriced",
      "未计价单位　我方 "+s.player.unpriced+" / 敌方 "+s.enemy.unpriced));
  }
  function sourceText(pick) {
    const kind = pick.kind==="battle" ? "战报 "+(pick.number ?? pick.seq+1)+" · "+(pick.phase==="after"?"战后":"战前") :
      pick.formation ? pick.title : pick.kind==="scout" ? "侦察" : "现有军队";
    return "省 "+pick.province+" · "+kind+(pick.selection ? " · 手选 "+pick.selection.ids.length+"/"+pick.selection.total : "");
  }
  function sourceIdentity(pick) {
    return [pick.kind,pick.province,pick.nation,pick.copy,pick.seq,pick.seed,pick.trn,
      pick.kind==="battle" ? pick.phase : null,pick.selection?.key,pick.selection?.ids,pick.formation?.groups];
  }
  function tech(item,side) {
    const s=item[side];
    return Object.keys(schools).map((k,i)=>s.actual?.[longKeys[i]] ?? s.research[k] ?? "–");
  }
  function inheritance(data) {
    if (!data.inherit) return "原配置";
    return [["xp","经验"],["health","生命与伤病"],["hero","英雄能力"]]
      .filter(([key])=>data.inherit[key]).map(([,label])=>label).join("、") || "无";
  }
  function configuration(item, parent) {
    const section=node("div","archive-config");
    for (const side of sides) {
      const data=item[side], group=node("div","faction-record "+side), header=node("div","bar");
      header.append(flag(item,side),element("strong",name(item,side)),element("small",item.attacker===side?"进攻":"防守"));
      group.append(header);
      if (item.opponent) {
        const src=side==="enemy" ? item.opponent : {game:item.game,source_turn:item.turn};
        group.append(element("small",src.game+" · 第 "+src.source_turn+" 回合"));
      }
      if (data.inherit) group.append(element("p","继承　"+inheritance(data)));
      for (const pick of data.picks) {
        const line=element("details");
        line.append(element("summary",sourceText(pick)));
        line.append(element("small",pick.title + (pick.kind==="battle" ? " · 回放种子 "+pick.seed : "")));
        if (pick.selection) line.append(element("p","名单序号（从 1 起）　"+pick.selection.ids.map(i=>i+1).join("、")));
        group.append(line);
      }
      const grid=node("div","volume-levels");
      tech(item,side).forEach((v,i)=>{
        const level=element("span",Object.values(schools)[i]); level.append(element("b",v)); grid.append(level);
      });
      group.append(grid);
      for (const g of item.tracks||[]) if (g.side===side) {
        const line=element("details");
        line.append(element("summary","★ "+g.name+(g.spell?" · "+g.spell:"")));
        for (const source of g.sources) line.append(element("small","省 "+source.province+" · 名单序号 "+
          source.ids.map(i=>i+1).join("、")));
        group.append(line);
      }
      section.append(group);
    }
    parent.append(section);
    const facts=node("div","volume-facts");
    for (const line of [item.id,
      "回合快照　"+(item.turn_hash?.slice(0,12) ?? "未知")+"　　 命令快照　"+(item.order_hash?.slice(0,12) ?? "无"),
      "Mod　"+item.mod_names.join(" · ")]) facts.append(element("p",line));
    parent.append(facts);
  }
  async function show(key, tab="battles", trackIndex=0) {
    const token=++revision;
    current=key;
    comparing=false;
    reveal(key);
    shelf();
    const book=id("shelf-list").querySelector(".current");
    if (book) book.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    plotObserver?.disconnect();
    page.replaceChildren(node("p","hint","正在读取档案…"));
    const item=await api("archive-detail",{entry:key,output});
    if (token!==revision) return;
    page.replaceChildren();
    page.scrollTop=0;
    intro(item);
    if (item.stats) summary(item);
    const tabs=node("div","bar volume-tabs"), content=element("div");
    const views=item.stats ? [["battles","逐场战报"],["config","参战配置"],["units","兵种损失"],["plot","战损趋势"]] : [["config","参战配置"]];
    if (item.tracks?.length && item.rows.some(r=>r.tracking)) {
      KeyUnits.register(item.rows,item.tracks);
      views.splice(1,0,["tracks","★ 关键单位"]);
    }
    function switchTab(key) {
      pane=key;
      plotObserver?.disconnect();
      for (const b of tabs.children) b.setAttribute("aria-pressed",String(b.value===key));
      content.replaceChildren();
      if (key==="battles") battles(item,content);
      else if (key==="tracks") {
        KeyUnits.report(content,item.rows,item.names,context(item),item.tracks);
        const choice=content.querySelector(".track-nav select");
        if (choice && trackIndex) { choice.value=trackIndex; choice.onchange(); }
      }
      else if (key==="units") unitTable([item],content);
      else if (key==="plot") lossPlot(item,content);
      else configuration(item,content);
    }
    for (const [value,label] of views) {
      const b=button(label,()=>switchTab(value)); b.value=value; tabs.append(b);
    }
    page.append(tabs,content);
    switchTab(item.stats?tab:"config");
    animateIn(page,[{opacity:.68},{opacity:1}],190);
  }

  function lossPlot(item,parent) {
    const history=entries.filter(e=>e.stats && e.campaign===item.campaign && sides.every(s=>e[s].nation===item[s].nation)).reverse();
    const tools=node("div","bar archive-tools"), canvas=node("canvas","archive-plot");
    const probe=node("div","bar chart-probe"), slider=element("input"), readout=element("output");
    const legend=node("div","bar plot-legend");
    const scope=selectMenu("统计范围",[["rows","本批逐场"],["history","同局同双方 · 历次场均"]],reset);
    const metric=id("chart-metric").cloneNode(true);
    metric.removeAttribute("id");
    metric.setAttribute("aria-label","损失指标");
    metric.onchange=draw;
    slider.type="range"; slider.min=1; slider.setAttribute("aria-label","选择场次或批次");
    slider.oninput=draw;
    const jump=button("查看详情",()=>{
      const row=point();
      return historical() ? show(row.id) : showBattle(row,item.names,row.battle,context(item));
    });
    const historical=()=>scope.value==="history";
    const records=()=>historical()?history:item.rows;
    const point=()=>records()[Number(slider.value)-1];
    function reset() {
      slider.max=records().length;
      slider.value=historical()?history.findIndex(e=>e.id===item.id)+1:1;
      draw();
    }
    function draw() {
      const row=point(), index=Number(slider.value)-1;
      const values=sides.map(side=>records().map(r=>(historical()?r.stats[side]:r.sides[r[side]])[metric.value]));
      drawLossLines(canvas,values,index,historical()?"批":"场");
      const prefix=historical()?"第 "+(index+1)+" 批 · "+title(row)+" · "+stamp(row)+" · "+date.format(row.time*1000)+" · "+row.completed+" 场，胜率 "+pct(row.stats.rate):
        "第 "+row.battle+" 场 · "+item.names[row.winner]+" 胜";
      readout.textContent=prefix;
      jump.textContent=historical()?"查看该批":"查看该场";
      jump.disabled=!historical() && !row.detail;
      legend.replaceChildren(...sides.map((s,i)=>node("strong",s,name(item,s)+"　"+fmt(values[i][index]))));
    }
    function pick(event) {
      const rect=canvas.getBoundingClientRect(), {left,right}=chartGeometry(rect.width,rect.height);
      slider.value=1+Math.round((event.clientX-rect.left-left)/(right-left)*(records().length-1));
      draw();
    }
    canvas.onpointerdown=pick;
    canvas.onpointermove=event=>{if(event.buttons===1)pick(event);};
    canvas.setAttribute("aria-label","战损趋势图，使用滑块查看各点数值");
    tools.append(scope,metric,legend);
    probe.append(readout,slider,jump);
    parent.append(tools,canvas,probe);
    reset();
    plotObserver=new ResizeObserver(draw);
    plotObserver.observe(canvas);
  }

  function openGame(item,row) {
    const b=button(row.save?"游戏打开":"无存档",async()=>{
      b.disabled=true;
      message("正在载入独立存档副本…");
      try {
        await api("open",null,{...context(item),game:row.game,engine:paths.engine});
        message("已在 Dominions 6 打开第 "+row.battle+" 场");
      } finally { b.disabled=false; }
    });
    b.disabled=!row.save;
    if (row.packed) b.title="从压缩回放打开独立副本";
    return b;
  }
  function battles(item,parent) {
    const tools=node("div","bar archive-tools");
    const t=table(["收藏","场次","胜方","总损失","指挥官","金币损失","净差","回看"],"past-battles");
    const list=t.createTBody(), replays=element("div");
    const net=r=>r.sides[r.enemy].gold_loss-r.sides[r.player].gold_loss;
    let filter="all", sort="number";
    tools.append(selectMenu("筛选战报",[["all","全部场次"],["stars","★ 已收藏"],["wins","我方胜利"],["loss","我方战败"]],v=>{filter=v;draw();}),
      selectMenu("排序战报",[["number","场次顺序"],["worst","交换最差优先"],["best","交换最佳优先"],["cmd","指挥官损失最多"]],v=>{sort=v;draw();}),
      element("small","我方 / 敌方"));
    function draw() {
      list.replaceChildren();
      const rows=item.rows.filter(r=>filter==="all" || (filter==="stars" ? item.stars.includes(r.game) :
        (r.winner===r.player)===(filter==="wins")));
      if (sort!=="number") rows.sort((a,b)=>sort==="worst"?net(a)-net(b):sort==="best"?net(b)-net(a):
          b.sides[b.player].lost_commanders-a.sides[a.player].lost_commanders);
      if (!rows.length) {
        const cell=list.insertRow().insertCell(); cell.colSpan=8; cell.textContent="没有符合条件的战报";
      }
      for (const row of rows) {
        const tr=list.insertRow(), fav=item.stars.includes(row.game);
        tr.className=row.winner===row.player?"player":"enemy";
        const star=button(fav?"★":"☆",async()=>{
          star.disabled=true;
          try {
            const meta=await api("annotate",null,{...context(item),star:row.game,enabled:!fav});
            Object.assign(item,meta); Object.assign(get(item.id),meta);
            shelf(); draw();
          } finally {star.disabled=false;}
        },"star-trial");
        star.setAttribute("aria-pressed",String(fav));
        star.title=(fav?"取消收藏":"收藏")+"第 "+row.battle+" 场";
        tr.insertCell().append(star);
        const pair=k=>fmt(row.sides[row.player][k])+" / "+fmt(row.sides[row.enemy][k]);
        cells(tr,[row.battle,item.names[row.winner],pair("lost_units"),pair("lost_commanders"),pair("gold_loss"),signed(net(row))]);
        tr.cells[1].title="回放种子 "+row.seed;
        if (row.conditions) tr.cells[2].title=conditionsText(row.conditions,item.names);
        const actions=node("div","trial-buttons"), info=button("详情",()=>showBattle(row,item.names,row.battle,context(item)));
        info.disabled=!row.detail;
        combatHint(info,row,context(item));
        actions.append(info,openGame(item,row));
        tr.insertCell().append(actions);
      }
      ReplayQueue.mount(replays,context(item),item.rows,rows,list,1);
    }
    draw();
    parent.append(tools,replays,scrollTable(t));
  }

  async function unitTable(set,parent,columns=set) {
    const box=node("div","unit-comparison","正在汇总各场战损…");
    parent.append(box);
    try {
      const groups = [];
      for (const item of set) {
        if (!box.isConnected) return;
        if (!unitCache.has(item.id)) unitCache.set(item.id,await api("archive-units",context(item)));
        groups.push(unitCache.get(item.id));
      }
      const types=new Map();
      const byGroup=groups.map(group=>{
        const map=new Map();
        for (const u of group.units) {
          const k=[u.side,u.type,u.commander].join("/");
          types.set(k,u);
          map.set(k,u);
        }
        return map;
      });
      const tools=node("div","bar archive-tools");
      const search=element("input");
      search.type="search"; search.placeholder="查找兵种或编号";
      search.setAttribute("aria-label","查找兵种或编号");
      let filter="all";
      tools.append(search,selectMenu("单位类别",[["all","全部单位"],["commanders","仅指挥官"],["player","我方"],["enemy","敌方"]],
        v=>{filter=v;draw();}));
      const t=table(["兵种", ...set.map(e=>columns.length===1?"累计损失 / 出场数":String(columns.indexOf(e)+1)+" · "+title(e))],"archive-unit-table");
      const body=t.createTBody();
      const sorted=[...types].sort((a,b)=>Number(b[1].commander)-Number(a[1].commander) || a[1].name.localeCompare(b[1].name));
      function draw() {
        body.replaceChildren();
        for (const [k,u] of sorted) {
          if (filter!=="all" && !(filter==="commanders"?u.commander:filter===u.side)) continue;
          if (!(u.name+" "+u.type).toLowerCase().includes(search.value.toLowerCase().trim())) continue;
          const row=body.insertRow();
          row.className=u.side;
          const name=row.insertCell();
          const title=element("strong");
          title.append(Codex.unit(u.type,u.name));
          name.append(title,element("small",armies[u.side].label+" · "+(u.commander?"指挥官":"士兵")+" #"+u.type));
          for (const map of byGroup) {
            const g=map.get(k),cell=row.insertCell();
            if (!g) {cell.textContent="—";continue;}
            cell.append(element("strong",fmt(g.lost)+" / "+fmt(g.before)+"　"+pct(g.lost/g.before)),
              element("small","出场 "+g.games+" 场 · 全损 "+g.wiped+" 场"));
          }
        }
        if (!body.rows.length) {const c=body.insertRow().insertCell();c.colSpan=set.length+1;c.textContent="没有匹配的单位记录";}
      }
      search.oninput=draw;
      draw();
      if (columns.length>1) tools.append(element("small","累计损失 / 出场数"));
      box.replaceChildren(tools);
      if (groups.some((g,i)=>g.covered!==set[i].completed)) box.append(node("p","archive-caution",
        "可读战报　"+groups.map((g,i)=>g.covered+"/"+set[i].completed).join("、")+" 场"));
      box.append(scrollTable(t));
    } catch (error) {box.textContent="无法读取兵种损失 · "+error.message;}
  }

  function compare() {
    ++revision; comparing=true; shelf();
    plotObserver?.disconnect();
    const set=choices(), measured=set.filter(e=>e.stats);
    page.replaceChildren();
    page.scrollTop=0;
    const head=node("div","bar comparison-title");
    head.append(element("h3","方案对比"),element("small","已选 "+set.length+" 组 · "+measured.reduce((sum,e)=>sum+e.completed,0)+" 场实测"));
    page.append(head);
    if (set.length<2) {
      page.append(node("p","empty-volume","至少勾选两份档案"));
      return;
    }
    const warnings = [];
    for (const [label,value] of [
      ["源回合",e=>e.turn_hash],["命令快照",e=>e.order_hash],["双方国家",e=>sides.map(s=>e[s].nation)],
      ["攻守",e=>e.attacker],["地形",e=>e.terrain],["Mod 列表",e=>e.mods],
      ["省防",e=>e.conditions?.pd],["人口类型",e=>e.conditions?.poptype],
      ["神域",e=>[e.conditions?.dominion,e.conditions?.dominion_nation]],
      ["天平",e=>Object.keys(scalePoles).map(k=>e.conditions?.[k])],
      ...sides.map(s=>[armies[s].label+"继承",e=>inheritance(e[s])]),
      ...sides.map(s=>[armies[s].label+"部队",e=>e[s].picks.map(sourceIdentity)])
    ]) if (new Set(set.map(e=>JSON.stringify(value(e)))).size>1) warnings.push(label);
    for (const side of sides) {
      const levels=set.map(e=>tech(e,side));
      Object.values(schools).forEach((label,i)=>{
        const values=levels.map(row=>row[i]);
        if (new Set(values).size>1) warnings.push(armies[side].label+label+"（"+values.join(" / ")+"）");
      });
    }
    if (new Set(set.map(e=>e.mod_hash).filter(Boolean)).size>1) warnings.push("Mod 文件内容");
    if (warnings.length) page.append(node("p","archive-caution","条件差异　"+warnings.join("、")));
    const t=table(["方案",...set.map((e,i)=>(i+1)+" · "+title(e))],"comparison-grid");
    set.forEach((e,i)=>{
      const th=t.tHead.rows[0].cells[i+1];
      th.replaceChildren(button(th.textContent,()=>show(e.id)));
      th.append(element("small",date.format(e.time*1000)+" · "+e.id.slice(-5)));
    });
    const body=t.createTBody();
    function line(label,fn) {
      const row=body.insertRow(); row.append(element("th",label));
      for (const e of set) {
        const value=fn(e), cell=row.insertCell();
        cell.append(value ?? "—");
      }
      return row;
    }
    function metric(label,fn,format=fmt,better=0) {
      const values=measured.map(e=>fn(e.stats)).filter(Number.isFinite);
      const best=better>0?Math.max(...values):Math.min(...values);
      line(label,e=>{
        if (!e.stats) return;
        const n=fn(e.stats);
        if (n==null) return;
        const b=node("strong",better && n===best && new Set(values).size>1?"metric-best":"",format(n));
        if (label==="我方胜率") {
          const bar=node("div","rate-meter");
          const fill=element("i");fill.style.width=(n*100)+"%";bar.append(fill);b.append(bar);
        }
        return b;
      });
    }
    line("战役",stamp);
    line("交战双方",match);
    line("进攻与地形",e=>name(e,e.attacker)+" · "+terrainText(e.terrain));
    if (set.some(e=>e.conditions?.pd !== undefined)) line("省防",e=>pdText(e.conditions?.pd));
    if (set.some(e=>e.conditions?.poptype !== undefined)) line("人口类型",e=>poptypeText(e.conditions?.poptype));
    if (set.some(e=>Object.keys(e.conditions ?? {}).length)) {
      line("指定神域",e=>dominionText(e.conditions,e.names));
      for (const [key,poles] of Object.entries(scalePoles)) {
        if (set.some(e=>e.conditions?.[key] !== undefined)) {
          line(poles.join(" / "),e=>e.conditions?.[key] === undefined ? "默认" : scaleText(key,e.conditions[key]));
        }
      }
    }
    line("实测场数",e=>e.stats ? e.completed+" / "+e.count+" 场 · "+e.stats.wins+" 胜 "+(e.completed-e.stats.wins)+" 负" : kind[e.kind]);
    if (measured.length) {
      metric("我方胜率",s=>s.rate,pct,1);
      line("95% 置信区间",e=>e.stats?.interval.map(pct).join(" – ")).cells[0].title="Wilson 置信区间";
      metric("我方场均金币损失",s=>s.player.gold_loss,fmt,-1);
      metric("敌方场均金币损失",s=>s.enemy.gold_loss,fmt,1);
      metric("场均金币净差",s=>s.net,signed,1);
      metric("金币交换比（敌 / 我）",s=>s.ratio,n=>fmt(n)+" 倍",1);
      for (const s of sides) {
        metric(armies[s].label+"场均指挥官损失",a=>a[s].lost_commanders,fmt,s==="player"?-1:1);
        metric(armies[s].label+"场均总损失",a=>a[s].lost_units,fmt,s==="player"?-1:1);
        line(armies[s].label+"开场总数 / 指挥官",e=>e.stats && fmt(e.stats[s].starting_units)+" / "+fmt(e.stats[s].starting_commanders));
      }
      line("未计价损失（我 / 敌）",e=>e.stats && e.stats.player.unpriced+" / "+e.stats.enemy.unpriced);
    }
    for (const s of sides) {
      line(armies[s].label+"来源",e=>e[s].picks.map(sourceText).join("、"));
      line(armies[s].label+"继承",e=>inheritance(e[s]));
      line(armies[s].label+"科研",e=>tech(e,s).map((v,i)=>Object.values(schools)[i]+" "+v).join("　"));
    }
    line("存档 / 命令快照",e=>(e.turn_hash?.slice(0,8)??"无")+" / "+(e.order_hash?.slice(0,8)??"无"));
    line("备注",e=>e.notes || "—");
    const overview=element("div");
    overview.append(scrollTable(t));
    page.append(overview);
    if (measured.length) {
      const breakdown=element("div");
      breakdown.hidden=true;
      page.append(breakdown);
      const toggle=button("兵种损失对比",()=>{
        overview.hidden=!overview.hidden;
        breakdown.hidden=!overview.hidden;
        toggle.textContent=overview.hidden?"返回综合对比":"兵种损失对比";
        if (overview.hidden && !breakdown.childElementCount) unitTable(measured,breakdown,set);
      });
      head.append(toggle);
      const tracked=measured.filter(item=>item.tracks?.length);
      if (tracked.length) {
        const board=element("div");
        board.hidden=true;
        page.append(board);
        head.append(button("关键单位对比",async()=>{
          if (!board.childElementCount) {
            const items=await Promise.all(tracked.map(e=>api("archive-detail",context(e))));
            if (!board.isConnected) return;
            if (!board.childElementCount) KeyUnits.compare(board,items,(item,g)=>show(item.id,"tracks",item.tracks.indexOf(g)));
          }
          board.hidden=!board.hidden;
          if (!board.hidden) board.scrollIntoView({block:"nearest"});
        }));
      }
    }
  }

  function edit(item=null) {
    draft=item ? {item, ...context(item)} : {...sourceIds(),output:paths.output,request:structuredClone(request())};
    id("notes-heading").textContent=item?"编辑档案":"保存战术方案";
    id("entry-title").value=item?.title ?? "";
    id("entry-title").required=!item;
    id("entry-tags").value=item?.tags ?? "";
    id("entry-notes").value=item?.notes ?? "";
    id("notes-hint").textContent="";
    editor.showModal();
  }

  id("notes-form").onsubmit=async event=>{
    event.preventDefault();
    const values={title:id("entry-title").value.trim(),tags:id("entry-tags").value,notes:id("entry-notes").value};
    const {item,...payload}=draft;
    id("commit-notes").disabled=true;
    id("cancel-notes").disabled=true;
    try {
      id("notes-hint").textContent="正在保存…";
      const result=await api(item?"annotate":"plan",null,{...payload,...values});
      editor.close();
      if (item) {
        Object.assign(get(item.id),result);
        await show(item.id,pane);
        message("已保存档案信息");
      } else {
        await open(result.entry,payload.output);
        message("方案已保存");
      }
    } catch (error) { id("notes-hint").textContent=error.message; }
    finally {id("commit-notes").disabled=false;id("cancel-notes").disabled=false;}
  };

  async function runSeries() {
    const set=plans(), count=Number(id("series-count").value);
    if (running || !set.length || !Number.isInteger(count) || count<1 || count>500) return;
    const engine=paths.engine;
    const groups=[], data={output,entries:set.map(e=>e.id),count,engine,compress:id("pack-replays").checked,
      capture:capabilities.combat_capture && id("capture-series").checked};
    const progress=id("series-progress");
    const log=new RunLog(id("export-series-log"));
    let complete=0, error="", failed=false;
    busy=running=true;
    cancelRequested=false;
    id("stop-series").disabled=true;
    progress.max=count*set.length;
    progress.value=0;
    controls();
    try {
      log.record({message:"正在校验所有方案的存档快照…"});
      message("正在校验所有方案的存档快照…");
      seriesTask=await TestTask.start("series",data);
      id("stop-series").disabled=false;
      for await (const events of seriesTask.updates()) {
        for (const event of events) {
          log.record(event);
          if (event.group) groups.push(event.entry);
          if (event.result) progress.value=++complete;
          if (event.error || event.line) error=event.error || event.line;
          if (event.exit) failed=true;
        }
        const stage=events.at(-1)?.message;
        if (events.length) message("第 "+Math.max(1,groups.length)+" / "+set.length+" 组　已完成 "+complete+" / "+progress.max+" 场"+(stage ? " · "+stage : ""));
      }
      id("shelf-filter").value=id("shelf-search").value="";
      await reload(groups.at(-1),groups);
      message(cancelRequested ? "已停止，保留 "+complete+" 场" :
        failed ? error || "结算失败，请检查配置" : "已完成 "+set.length+" 组，共 "+complete+" 场",failed && !cancelRequested);
    } catch(e) {
      if (!log.finished) log.record({error:e.message,failed:true});
      throw e;
    } finally {
      log.stop();
      seriesTask=null;
      busy=running=false;
      controls();
      refreshArmies();
    }
  }

  id("open-archive").onclick=()=>open();
  id("save-plan").onclick=()=>{try {edit();} catch(error) {status(error.message);}};
  id("cancel-notes").onclick=()=>editor.close();
  editor.oncancel=e=>{if(id("commit-notes").disabled)e.preventDefault();};
  dialog.oncancel=e=>{if(busy)e.preventDefault();};
  dialog.onclose=()=>{++revision;plotObserver?.disconnect();};
  id("close-archive").onclick=()=>dialog.close();
  id("shelf-search").oninput=shelf;
  id("shelf-expand").onclick=()=>foldAll(false);
  id("shelf-fold").onclick=()=>foldAll(true);
  id("shelf-locate").onclick=()=>locate(current);
  id("shelf-filter").onchange=shelf;
  id("shelf-refresh").onclick=guard(()=>reload(current));
  function switchLibrary(turns) {
    id("turn-library").hidden = !turns;
    id("trial-library").hidden = turns;
    controls();
    message("");
  }
  id("view-turns").onclick=guard(async()=>{
    if (busy) return;
    switchLibrary(true);
    await TurnLibrary.open(output);
  });
  id("view-compare").onclick=()=>{switchLibrary(false);compare();};
  id("view-entry").onclick=guard(()=>{switchLibrary(false);return current && show(current);});
  id("clear-comparison").onclick=guard(()=>{
    selected.clear();
    if (id("shelf-filter").value==="checked") id("shelf-filter").value="";
    if(current) return show(current);
    shelf();
  });
  id("series-count").oninput=controls;
  id("start-series").onclick=guard(runSeries);
  id("stop-series").onclick=guard(async()=>{
    cancelRequested=true;
    id("stop-series").disabled=true;
    await seriesTask?.cancel();
  });
  return open;
})();
