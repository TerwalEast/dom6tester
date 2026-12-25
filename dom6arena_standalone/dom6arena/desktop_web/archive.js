"use strict";

const openArchive = (() => {
  const dialog = id("archive-dialog"), page = id("archive-page"), editor = id("notes-dialog");
  const selected = new Set(), unitCache = new Map();
  const kind = {plan:"战术方案", auto:"自动结算", prebattle:"旧战前档"};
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
      set.length ? (selected.size ? "结算勾选项" : set[0].world ? "测试当前方案" : "按此快照结算") : "开始结算";
    start.title = set.some(e=>!e.can_run) ? "档案缺失或正在编辑，无法复测" :
      "方案使用当前保存的状态，测试记录使用当时的快照";
    id("original-series-group").hidden=!set.length || !set.every(e=>e.world);
    id("manage-archive").disabled=busy || turns;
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
    for (const item of entries) {
      let parent=item.tree_parent;
      if(item.kind==="auto" && (get(parent)?.world || !get(parent))) {
        const key="results-"+parent;
        if(!branches.has(key)) branches.set(key,{key,parent,label:get(parent)?"测试记录":"直接测试记录",isBucket:true});
        if (!known.has(key) && get(parent)) folded.add(key);
        parent=key;
      }
      branches.set(item.id,{key:item.id,item,parent});
    }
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
    const label = item.world ? (item.world.editing?"编辑中":"战术方案"+(item.world.revision?" · v"+item.world.revision:"")) : item.stats ? item.completed + (item.completed<item.count?"/"+item.count:"") + " 场 · " + pct(item.stats.rate) :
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

  async function open(focus, folder=paths.output, forCreation=false) {
    if (!folder || busy) return;
    if (output !== folder) {folded.clear();branches.clear();}
    if (output !== folder || focus || forCreation) {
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
    try {
      await reload(focus || current);
      if(forCreation){
        const match=entries.find(e=>e.kind==="auto" || e.kind==="prebattle");
        if(match){
          id("shelf-filter").value=match.kind;
          await show(match.id);
          message("选择测试记录，点「创建战术方案」恢复战前配置");
        }else message("暂无测试记录。可先选好双方部队，或从已有战术方案直接派生。");
      }
    } catch (error) { message(error.message,true); }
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
    if (item.world) {
      const w=item.world;
      const load=button("载入测试机",()=>PlanLibrary.open(item.id,output),"gilded");
      const play=button("游戏内编辑",()=>PlanLibrary.edit(item.id,output));
      const fork=button("派生方案",()=>PlanLibrary.branch(w,output));
      load.disabled=fork.disabled=!item.can_run;
      play.disabled=w.editing;
      actions.prepend(load,play,fork);
      if(w.undo)actions.append(button("撤销上次编辑",()=>PlanLibrary.undo(w,output)));
      copy.append(node("div","volume-sub",w.editing?"游戏内编辑中 · 保存后退出窗口以刷新":w.error||
        "测试局第 "+w.turn+" 回合 · "+(w.revision?"版本 "+w.revision:"当前状态尚未测试")+" · "+w.versions+" 个留存版本"));
    } else {
      actions.append(button("创建战术方案",()=>PlanLibrary.fromResult(item.id,output),"gilded"));
      if (item.kind==="auto")copy.append(node("div","volume-sub", (item.original?"原局测试":"重建测试")+
        (item.parent_revision?" · 方案版本 "+item.parent_revision:"")+(item.rows.every(r=>!r.save)?" · 回放已精简":item.compressed?" · 回放已压缩":"")));
    }
    actions.append(button("管理与删除",()=>manage([item.id]),"manage-one"));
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
    if(item.created_from){
      const original=get(item.created_from);
      const text="来源测试 · "+(original?title(original):item.created_from)+
        (item.created_from_battle?" · 第 "+item.created_from_battle+" 场":"");
      if(original)related.append(button(text,()=>show(original.id),"parent-volume"));
      else related.append(element("small",text+"（已移除）"));
    }
    for (const [side,src] of Object.entries(item.plan_links||{})) {
      const origin=get(src.id);
      if(side==="player" && item.world && src.id===item.parent && origin)continue;
      const label=armies[side].label+" · "+(origin?title(origin):src.title)+" · 版本 "+src.revision;
      if(origin)related.append(button(label,()=>show(src.id),"parent-volume"));
      else related.append(element("small",label+"（已移除）"));
    }
    if(item.parent_revision && item.world && get(item.parent))related.append(button("派生自 "+title(get(item.parent))+" · 版本 "+item.parent_revision,()=>show(item.parent),"parent-volume"));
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
      item.world ? "方案状态　"+(item.turn_hash?.slice(0,12) ?? "未知") :
      "回合快照　"+(item.turn_hash?.slice(0,12) ?? "未知")+"　　 命令快照　"+(item.order_hash?.slice(0,12) ?? "无"),
      "Mod　"+item.mod_names.join(" · ")]) facts.append(element("p",line));
    parent.append(facts);
  }
  function referenceRows(item,parent,history) {
    const items=history ? entries.filter(e=>e.kind==="auto" && (e.parent===item.id || e.plan_links?.player?.id===item.id)) :
      entries.filter(e=>e.id!==item.id && ((e.world && e.parent===item.id) || e.plan_links?.enemy?.id===item.id));
    if(!items.length) {
      parent.append(node("p","hint",history?"尚未进行测试。可在下方设置场数并开始结算。":"暂无派生方案或引用此军队的其他记录。"));
      return;
    }
    const host=node("div","plan-references");
    for(const e of items){
      const row=node("div","plan-reference");
      const link=button(title(e),()=>show(e.id),"parent-volume");
      const src=e.plan_links?.player?.id===item.id?e.plan_links.player:e.plan_links?.enemy;
      const rev=src?.revision??e.parent_revision;
      const text=e.stats ? e.completed+" 场 · 胜率 "+pct(e.stats.rate)+" · 场均损失 "+fmt(e.stats.player.gold_loss)+" 金" : "派生方案";
      const info=node("div","");
      info.append(link,element("small",[date.format(e.time*1000),rev?"版本 "+rev:"",e.original?"原局测试":"",e.plan_links?.enemy?.id===item.id?"取用敌方":"",text].filter(Boolean).join(" · ")));
      const check=element("input");check.type="checkbox";check.checked=selected.has(e.id);
      check.setAttribute("aria-label","加入对比 · "+title(e));
      check.onchange=()=>{check.checked?selected.add(e.id):selected.delete(e.id);shelf();};
      row.append(check,info,button("查看",()=>show(e.id)));
      host.append(row);
    }
    parent.append(host);
  }
  function versions(item,parent){
    const history=item.world.history;
    parent.append(node("p","hint","首次测试或派生时保留当时的世界。同一状态只保留一次。"));
    for(const row of [...history].reverse()){
      const block=node("div","plan-reference"), copy=node("div","");
      copy.append(element("strong","版本 "+row.number+(row.number===item.world.revision?" · 当前":"")),
        element("small","第 "+row.turn+" 回合 · "+date.format(row.time*1000)));
      block.append(copy,button("从此版本派生",()=>PlanLibrary.branch(item.world,output,row.number)));
      parent.append(block);
    }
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
    if(item.world)views.push(["history","测试记录"],["versions","历史版本"],["related","派生与引用"]);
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
      else if(key==="history"||key==="related")referenceRows(item,content,key==="history");
      else if(key==="versions")versions(item,content);
      else configuration(item,content);
    }
    for (const [value,label] of views) {
      const b=button(label,()=>switchTab(value)); b.value=value; tabs.append(b);
    }
    page.append(tabs,content);
    switchTab(views.some(([key])=>key===tab)?tab:"config");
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

  function edit(item) {
    draft={item,...context(item)};
    id("notes-heading").textContent=item.world?"编辑方案信息":"编辑档案";
    id("entry-title").value=item?.title ?? "";
    id("entry-title").required=!!item.world;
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
      const result=await api("annotate",null,{...payload,...values});
      editor.close();
      Object.assign(get(item.id),result);
      if(item.world)PlanLibrary.renamed(item.id,result.title,output);
      await show(item.id,pane);
      message("已保存档案信息");
    } catch (error) { id("notes-hint").textContent=error.message; }
    finally {id("commit-notes").disabled=false;id("cancel-notes").disabled=false;}
  };

  async function runSeries() {
    const set=plans(), count=Number(id("series-count").value);
    if (running || !set.length || !Number.isInteger(count) || count<1 || count>500) return;
    const engine=paths.engine;
    const groups=[], data={output,entries:set.map(e=>e.id),count,engine,compress:id("pack-replays").checked,
      original:!id("original-series-group").hidden && id("original-series").checked,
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
  function manage(focus=[...selected]){
    return PlanLibrary.manage(output,async (items,trim)=>{
      if(!trim)for(const key of items)selected.delete(key);
      await reload(current);
    },focus);
  }
  id("manage-archive").onclick=guard(()=>manage());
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
