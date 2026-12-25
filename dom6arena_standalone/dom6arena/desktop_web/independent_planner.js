"use strict";

window.IndependentPlanner=(()=>{
  const S=IndependentScout, R=IndependentRules;
  const $=name=>id("ip-"+name);
  const dialog=id("independent-planner"), form=$("conditions");
  const input=name=>form.elements.namedItem(name);
  const eras=["","早期","中期","晚期"];
  const traits={plain:"普通",evil:"邪恶",wild:"荒野",both:"邪恶与荒野",sea:"海域"};
  const role={t:"主队",s:"分队",g:"护卫",x:"并入"};
  const el=(tag,cls="",text="")=>{
    const node=document.createElement(tag);
    if (cls) node.className=cls;
    node.textContent=text;
    return node;
  };
  const note=(text,cls="")=>el("small",cls,text);
  function button(text,fn,cls="") {
    const node=el("button",cls,text);
    node.type="button";
    node.onclick=fn;
    return node;
  }
  const fmt=n=>number.format(n);
  const code=c=>S.rows(c).map(r=>r.id).join(" + ");
  const lead=row=>row.groups.find(g=>g.name) || row.groups[0];
  const headline=report=>report.total ? "约 "+fmt(report.total)+" 人" : "总数未知";
  const matchText=c=>"命中 "+c.hits.length+" / "+(c.hits.length+c.missing.length);
  const visibleSides=source=>["player","enemy"].filter(k=>sideInfo(k)===source);
  const initialPick=(source,num)=>visibleSides(source).map(side=>({
    side,pick:selections[side].find(p=>p.province===num && p.kind==="scout" && p.nation===0)
  })).find(x=>x.pick);
  let data, state, last, requestId=0;
  const pool=r=>data.names[r.pool]+(typeof r.pool==="number" && r.pool ? " #"+r.pool : "");
  const title=c=>S.rows(c).map(pool).join(" ＋ ");
  function unit(id,name=data.units[id]) {
    const link=Codex.unit(id,name);
    link.append(note("#"+id));
    return link;
  }
  function badge(group) {
    const node=el("span","ip-crest cx-preview");
    Object.assign(node.dataset,{kind:"unit",num:group.id,name:data.units[group.id]});
    Codex.withUnitSprite(node,group.id,data.units[group.id]);
    return node;
  }
  function leaders(c) {
    return S.rows(c).map(row=>{
      if (row.mages) return "游方法师团";
      const g=lead(row);
      const copies=row.groups.filter(t=>t.id===g.id && t.name===g.name).length;
      return (g.name || data.units[g.id])+" #"+g.id+(copies>1 ? " ×"+copies : "")+
        (row.groups.length>copies ? " 等" : "");
    }).join(" · ");
  }
  function automatic(p) {
    if (last?.province===p) return last;
    last={province:p,...S.suggest(data,p)};
    return last;
  }

  // One compact recommendation below the unmodified dispatch. A slow book
  // fetch must not overwrite the result of a subsequent province click.
  async function hint(source,num) {
    const host=id("independent-hint"), p=source?.provinces[num], token=++requestId;
    host.hidden=!S.isScout(p);
    host.replaceChildren();
    if (host.hidden) return;
    host.append(note("正在比对独立军谱…"));
    try {
      data=await IndependentAtlas.book();
      if (token!==requestId) return;
      const {result,relaxed}=automatic(p);
      const saved=initialPick(source,num);
      const edit=saved?.pick.formation;
      const c=result.list[0];
      const details=el("div","ip-recommendation");
      const h=el("strong","",edit ? "独立军编制" : "独立军推测");
      const sub=el("div","ip-recommend-sub");
      if (edit) {
        const first=edit.groups.find(g=>g.count);
        const selected=data.rows.filter(row=>row.id===edit.base || row.id===edit.extra);
        sub.append(unit(first.id)," · "+selected.map(pool).join(" ＋ ")+" · "+selected.map(r=>r.id).join(" + "));
        h.append(note("已选 · "+armies[saved.side].label));
      } else if (c) {
        const leader=lead(S.rows(c)[0]);
        h.append(note((relaxed ? "不限人口类型 · " : "")+result.list.length+" 种候选"));
        sub.append(unit(leader.id), " · "+title(c)+" · "+code(c)+" · "+matchText(c));
        if (c.missing.length) sub.append(note("部分兵种未匹配","ip-alert"));
      } else sub.textContent="当前条件没有匹配的开局守军，可调整省情后重试。";
      details.append(h,sub);
      const action=button(edit ? "调整编制" : "选编制与人数",
        ()=>open(source,num,saved?.side,saved?.pick),"ip-open");
      action.setAttribute("aria-haspopup","dialog");
      host.replaceChildren(details);
      if (c || edit) {
        const size=el("div","ip-hint-range");
        const estimate=edit ? null : S.estimate(c);
        size.append(note(edit ? "参战人数" : estimate.anchored ? "据报推测人数" : "开局常见人数"),
          el("b","",edit ? fmt(saved.pick.selection?.ids.length ?? S.counts(edit).total) : S.range(estimate)));
        host.append(size);
      }
      host.append(action);
    } catch (err) {
      if (token===requestId) host.replaceChildren(note("比对独立军谱失败 · "+err.message,"ip-alert"),
        button("重试",()=>hint(source,num)));
    }
  }

  function setOptions(opts) {
    for (const name of ["terrain","era","strength","population","poptype","vp","trait"])
      input(name).value=opts[name];
    input("coast").checked=opts.coast;
    syncForm();
  }
  function syncForm() {
    const terrain=+input("terrain").value, sea=R.sea.includes(terrain), nexus=terrain===R.NEXUS;
    input("coast").disabled=!R.surface.includes(terrain);
    if (input("coast").disabled) input("coast").checked=false;
    input("vp").disabled=input("poptype").disabled=nexus;
    if (nexus) { input("vp").value="0"; input("poptype").value=""; }
    input("trait").disabled=sea || !+input("vp").value || +input("vp").value===3;
    if (sea) input("trait").value="sea";
    else if (input("trait").value==="sea") input("trait").value="plain";
  }
  function readOptions() {
    const o={};
    for (const k of ["terrain","era","strength","population","vp"]) o[k]=+input(k).value;
    o.poptype=input("poptype").value==="" ? "" : +input("poptype").value;
    o.trait=input("trait").value;
    o.coast=input("coast").checked;
    return o;
  }
  function conditions() {
    const {p,opts,result,relaxed,adjusted}=state, {ctx}=result.model;
    const origin=p.independent || {};
    const pop=opts.poptype==="" ? "不限人口类型" : data.names[opts.poptype]+" #"+opts.poptype;
    const facts=[eras[ctx.era],R.lands.get(ctx.terrain)+(ctx.coast ? " · 沿海" : ""),pop,
      (ctx.vp ? ctx.vp+" 级胜利点 · "+traits[ctx.trait] : "无胜利点"),
      "人口 "+fmt(ctx.population),"强度 "+ctx.strength+" → S "+ctx.s];
    const notes=[];
    const {current,template}=S.terrainInfo(p);
    if (!adjusted && template!=null && current!==template) {
      notes.push(ctx.terrain===current ? "按本回合地形推测，地图模板为"+R.lands.get(template) :
        "本回合为"+R.lands.get(current)+"，按已知人口类型采用地图模板地形");
    }
    if (relaxed) notes.push("当前省情不生成该人口类型，已放宽人口类型");
    if (origin.era==null && ctx.era===R.defaults.era) notes.push("未读到时代，默认中期");
    if (origin.strength==null && ctx.strength===R.defaults.strength) notes.push("未读到全局强度，默认 5");
    if (origin.initial==null && ctx.population===(p.population ?? R.defaults.population))
      notes.push(p.population!=null ? "按当前人口估算开局" : "人口未知，默认 8,000");
    if (p.throne) notes.push((p.throne.name || "王座")+" #"+p.throne.id);
    if (origin.vp==null && !p.throne && !ctx.vp) notes.push("未读到胜利点，默认无");
    if (!adjusted && ctx.vp && ctx.vp<3 && ctx.trait==="plain" && !data.thrones[p.throne?.id])
      notes.push("守卫属性未知，暂按普通");
    if (adjusted) notes.unshift("已手动调整");
    $("facts").replaceChildren(el("b","",facts.join("　·　")));
    if (notes.length) $("facts").append(note(notes.join(" · ")));
    $("origin").textContent="仅影响本次军谱推测。测试地形和省防仍由交战配置决定。";
    setOptions(opts);
  }

  function recalculate(opts,relaxed=false,adjusted=true,selected=null) {
    const s=state;
    s.opts=opts;
    s.adjusted=adjusted;
    s.relaxed=relaxed;
    s.result=S.rank(data,s.p,opts);
    s.current=s.result.list.find(c=>S.key(c)===selected) || s.result.list[0];
    $("search").value="";
    $("context").open=false;
    conditions();
    filter();
    desk();
  }

  async function open(source,num,side,pick) {
    const p=source?.provinces[num];
    if (!S.isScout(p)) return;
    const st=state={source,num,p,side,pick,report:p.scout_report,drafts:new Map()};
    $("place").textContent="省 "+num+(p.name ? " · "+p.name : "")+"　/　回合 "+source.turn;
    $("main").hidden=true;
    $("status").hidden=false;
    $("status").textContent="正在比对独立军谱…";
    $("atlas").disabled=true;
    if (!dialog.open) dialog.showModal();
    try {
      data=await IndependentAtlas.book();
      if (st!==state || !dialog.open) return;
      input("terrain").replaceChildren(...Array.from(R.lands,([id,name])=>new Option(name,id)));
      input("poptype").replaceChildren(new Option("不限人口类型",""),
        ...Object.entries(data.names).filter(([n])=>Number(n)>0).map(([n,t])=>new Option(t+" #"+n,n)));
      const ref=automatic(p), prior=pick?.formation;
      const opts=prior?.options || ref.opts;
      const selected=prior ? prior.base+"/"+prior.extra : null;
      if (prior) st.drafts.set(draftKey(opts,selected),structuredClone(prior));
      $("status").hidden=true;
      $("main").hidden=false;
      recalculate(opts,!prior && ref.relaxed,!!prior && !sameOptions(opts,ref.opts),selected);
      $("search").focus({preventScroll:true});
    } catch (err) {
      if (state!==st) return;
      $("main").hidden=true;
      $("status").hidden=false;
      $("status").replaceChildren("无法推测编制 · "+err.message,button("重试",()=>open(source,num,side,pick)));
    }
  }
  const optionKey=opts=>[opts.era,opts.terrain,+opts.coast,opts.strength,opts.population,opts.poptype,opts.vp,opts.trait].join("/");
  const sameOptions=(a,b)=>optionKey(a)===optionKey(b);
  const draftKey=(opts,key)=>optionKey(opts)+":"+key;

  function intel() {
    const {current:c,report,result}=state;
    const host=$("intel"), heading=el("h3","","侦察报告");
    heading.append(el("b","",headline(report)));
    host.replaceChildren(heading);
    for (const clue of result.seen) {
      const line=el("div","ip-clue");
      const ids=c?.matches.get(clue) || [];
      const label=clue.leader?.personal ? clue.leader.personal+" · "+clue.name : clue.name;
      const who=clue.confirmed ? unit(clue.id,clue.name) : ids.length===1 ? unit(ids[0]) : Codex.unit(null,clue.name);
      if (clue.leader?.personal) who.append(note(clue.leader.personal));
      if (ids.length>1) who.append(note(ids.map(id=>"#"+id).join(" / ")));
      const tag=el("span",ids.length ? "ip-hit":"ip-miss",!ids.length ? "未匹配" : clue.confirmed ? "编号" : "同名");
      tag.title=!ids.length ? "此编制中没有对应单位" : clue.confirmed ? "回合中记录的兵种编号" :
        "按报告名称匹配候选编号 "+ids.map(id=>"#"+id).join("、");
      line.append(tag,who,el("b","",clue.known ? fmt(clue.count) : "≈ "+fmt(clue.count)));
      line.title=label;
      host.append(line);
    }
    if (result.unmatched.length) host.append(note("未识别 · "+result.unmatched.join("、"),"ip-alert"));
    const confirmed=result.seen.reduce((a,x)=>a+(x.known ? x.count : 0),0);
    if (report.total && confirmed>report.total) host.append(note("已记录 "+confirmed+" 人，超过侦察总数。保留记录值。","ip-alert"));
    if (report.text) {
      const d=el("details","ip-dispatch");
      const txt=el("p","",report.text);
      txt.lang="en";
      d.append(el("summary","","查看报告原文"),txt);
      host.append(d);
    }
  }

  function filter() {
    const {result}=state, token=$("search").value.trim().toLowerCase();
    state.filtered=result.list.filter(c=>{
      if (!token) return true;
      if (/^#\d+$/.test(token)) return c.types.has(+token.slice(1));
      return [title(c),code(c),leaders(c),...c.types.keys()].some(word=>
        (typeof word==="number" ? data.units[word]+" #"+word : word).toLowerCase().includes(token));
    });
    const i=state.filtered.indexOf(state.current);
    state.page=i<0 ? 0 : Math.floor(i/16);
    candidates();
  }
  function candidates() {
    const list=$("list"), st=state;
    list.replaceChildren();
    $("found").textContent=st.filtered.length+" / "+st.result.list.length;
    if (!st.filtered.length) {
      list.append(note(st.result.list.length ? "无匹配结果，请修改检索词。" : "请检查地形、人口类型与强度。"));
      return;
    }
    const pages=Math.ceil(st.filtered.length/16);
    for (const c of st.filtered.slice(st.page*16,(st.page+1)*16)) {
      const label=el("div","ip-card-label");
      const top=el("span","ip-card-id",code(c));
      const hit=matchText(c);
      top.append(note(hit,c.missing.length ? "ip-alert" : "ip-ok"));
      label.append(top,el("b","",leaders(c)));
      const estimate=S.estimate(c);
      const sums=el("span","ip-card-size",(estimate.anchored ? "据报 " : "开局 ")+S.range(estimate)+" 人");
      sums.append(note(title(c)));
      sums.title=title(c)+" · 开局常见 "+S.range(S.totals(c))+" 人";
      label.append(sums);
      const choose=button("",()=>{
        st.current=c;
        for (const b of list.querySelectorAll(".ip-card")) b.setAttribute("aria-pressed",String(b===choose));
        desk();
        if ($("panels").scrollHeight>$("panels").clientHeight)
          $("desk").scrollIntoView({block:"start",behavior:"instant"});
      },"ip-card");
      choose.setAttribute("aria-pressed",String(st.current===c));
      choose.append(badge(lead(S.rows(c).at(-1))),label);
      list.append(choose);
    }
    if (pages>1) {
      const bar=el("div","ip-pages");
      const prev=button("上一页",()=>{st.page--;candidates();});
      const next=button("下一页",()=>{st.page++;candidates();});
      prev.disabled=!st.page;
      next.disabled=st.page+1===pages;
      bar.append(prev,note((st.page+1)+" / "+pages),next);
      list.append(bar);
    }
    list.scrollTop=0;
  }

  function amount(record,max,label,change) {
    const box=el("input","ip-qty");
    box.type="number";
    box.inputMode="numeric";
    box.min=0;
    box.max=max;
    box.step=1;
    box.required=true;
    box.value=record.count;
    box.setAttribute("aria-label",label+"人数");
    box.onfocus=()=>box.select();
    box.oninput=()=>{
      record.count=box.valueAsNumber;
      change?.();
      update();
    };
    return box;
  }
  function gear(template) {
    const box=el("div","ip-gear");
    for (const a of template.gear || []) {
      if (Array.isArray(a)) {
        const [num,prob]=a;
        const item=Codex.link("relic",num,data.items[num]);
        item.prepend(Codex.miniature("item",num));
        item.append(note("#"+num+(prob===100 ? " · 已配" : " · "+prob+"% 未配")));
        box.append(item);
      } else {
        const random=note("随机配装 · 未模拟");
        random.title=R.itemRolls(a).map(([n,q])=>n+" 级装备 "+q+"%").join(" · ");
        box.append(random);
      }
    }
    return box;
  }
  function groupCard(g,row,n) {
    const template=row.groups[g.index], card=el("article","ip-group");
    const head=el("div","ip-leader"), handlers=[];
    const who=el("div","ip-person");
    if (template.name) who.append(el("strong","",template.name));
    who.append(unit(g.id));
    const title=el("span","ip-rank","指挥官");
    const total=note("","ip-group-total");
    const number=el("span","ip-order",String(n).padStart(2,"0"));
    const redraw=()=>{
      const disabled=!g.count;
      card.classList.toggle("ip-off",disabled);
      total.textContent=disabled ? "未出阵" : "带兵 "+fmt(g.troops.reduce((s,t)=>s+(t.count || 0),0));
      for (const fn of handlers) fn(disabled);
    };
    const copies=amount(g,row.mages ? 6 : 64,data.units[g.id]+" 指挥官",redraw);
    head.append(number,who,title,total,copies);
    card.append(head);
    if (template.gear) card.append(gear(template));
    for (const squad of S.active(template,state.current.s)) {
      const entries=g.troops.filter(t=>t.line===squad.line);
      const stat=S.distribution(squad);
      const mixed=squad.type==="individual";
      const guard=squad.role==="g";
      const box=mixed ? el("details","ip-mixed") : card;
      if (mixed) {
        const label=el("summary");
        handlers.push(()=>{label.textContent=role[squad.role]+" · 逐人混编　"+
          entries.reduce((s,t)=>s+(t.count || 0),0)+" 人 · 每队常见 "+S.range(stat)+" 人";});
        box.append(label,note("各兵种人数可独立调整。常见组 97%，稀有组 3%。"));
        card.append(box);
      }
      for (const entry of entries) {
        const line=el("div","ip-line");
        const label=el("div","ip-name");
        const value=amount(entry,guard ? 5*g.count : 10000,data.units[entry.id]+" "+role[squad.role],redraw);
        if (squad.type==="batch") {
          const select=el("select","ip-batch");
          select.setAttribute("aria-label","本批兵种");
          for (const id of R.randomUnits.batch[0]) select.add(new Option(data.units[id]+" #"+id,id));
          select.value=entry.id;
          select.onchange=()=>{
            entry.id=+select.value;
            label.replaceChildren(unit(entry.id),select);
            value.setAttribute("aria-label",data.units[entry.id]+" "+role[squad.role]+"人数");
            update();
          };
          handlers.push(disabled=>{select.disabled=disabled;});
          label.append(unit(entry.id),select);
        } else label.append(unit(entry.id));
        const bounds=el("span","ip-bounds");
        if (mixed) bounds.append(note(R.randomUnits.individual[0].includes(entry.id) ? "常见" : "稀有"));
        else {
          const amountText=el("b");
          bounds.append(note(squad.amount.text),amountText);
          bounds.title="原式 "+squad.formula+(guard ? " · 每名指挥官最多 5 名护卫" : "");
          handlers.push(()=>{
            amountText.textContent=(g.count>1 ? "每队 " : "")+S.range(stat)+" 人";
          });
        }
        handlers.push(disabled=>{
          value.disabled=disabled;
          if (guard) value.max=5*(g.count||1);
        });
        line.append(el("span","ip-role",role[squad.role]),label,bounds,value);
        box.append(line);
      }
    }
    redraw();
    return card;
  }

  function composition(mode) {
    const s=state, c=s.current, slot=draftKey(s.opts,S.key(c));
    const host=$("groups");
    const saved=s.drafts.get(slot);
    const plan=mode || !saved ? S.draft(c,s.opts,s.report,mode) : saved;
    s.drafts.set(slot,plan);
    s.plan=plan;
    host.replaceChildren();
    let ordinal=0;
    for (const row of S.rows(c)) {
      const title=el("div","ip-section");
      const base=typeof row.pool==="number";
      title.append(el("b","",base ? "基础野兵" : "额外守卫"),note(row.id+" · "+pool(row)),note("常见范围　/　实配"));
      host.append(title);
      if (row.site) {
        const site=note("关联地点 · ","ip-site"), name=data.sites[row.site];
        site.append(Codex.link("site",row.site,name,name+" #"+row.site),
          c.site===row.site ? " · 本省有记录" : " · 仅供参考");
        host.append(site);
      }
      if (row.quarter) host.append(note("此编制会让人口降至开局的四分之一，请核对开局人口。","ip-alert"));
      if (row.mages) host.append(note("法师团可从七种模板中重复选取，合计最多 6 名。","ip-site"));
      for (const g of plan.groups.filter(g=>g.row===row.id)) host.append(groupCard(g,row,++ordinal));
    }
    const below=note("每栏为该组总人数。多名同组指挥官均分兵力，设为 0 时整组退出。固定必得道具随队，随机装备、宝石与关联地点不生成。","ip-caption");
    host.append(below);
    if (s.pick?.selection || s.pick?.formation) host.append(note("改动编制会重置本省的参战筛选与关键单位。","ip-alert"));
    update();
  }

  function desk() {
    const st=state, {current:c,result}=st;
    const host=$("desk");
    intel();
    host.replaceChildren();
    host.scrollTop=0;
    $("error").hidden=true;
    $("atlas").disabled=!c;
    if (!c) {
      st.plan=null;
      const empty=el("div","ip-blank");
      empty.append(el("h3","","当前条件没有可用编制"),el("p","",
        !st.opts.strength ? "全局强度为 0 时，常规基础野兵不会生成。可调整强度或胜利点。" :
          "可能来自事件、地图指定驻军或模组。可在上方调整条件。"),
        button("调整条件",()=>{$("context").open=true;}));
      if (st.opts.poptype!=="") empty.append(button("不限人口类型",()=>recalculate({...st.opts,poptype:""})));
      host.append(empty);
      update();
      return;
    }
    const hero=el("div","ip-profile");
    const name=el("div");
    name.append(note(code(c)+"　·　"+matchText(c)),el("h3","",title(c)));
    const count=el("div","ip-range");
    const forecast=S.estimate(c);
    count.append(note(forecast.anchored ? "据报推测人数" : "开局常见人数"),el("strong","",S.range(forecast)));
    count.title="开局常见 "+S.range(S.totals(c))+" 人";
    const chance=el("div","ip-odds");
    chance.append(note("生成概率"),el("strong","",R.percent(c.p)));
    chance.title="当前条件下的原版生成概率 "+R.exact(c.p)+"，与侦察匹配程度分开计算。";
    hero.append(name,count,chance);
    host.append(hero);
    if (c.missing.length || !result.seen.length || result.unmatched.length) {
      const warning=el("div","ip-warning");
      const miss=[...c.missing.map(m=>m.name),...result.unmatched];
      warning.append(miss.length ? "此编制未覆盖 "+miss.join("、")+"。这些兵种不会额外加入。" :
        "没有可辨识的兵种，主要按省情与侦察总数排序。");
      if (st.opts.poptype!=="") warning.append(button("放宽人口类型",()=>recalculate({...st.opts,poptype:""})));
      host.append(warning);
    }
    const guide=el("details","ip-guide");
    guide.append(el("summary","",forecast.anchored ?
      "据报填入 "+fmt(forecast.anchored)+" 名士兵 · 开局常见 "+S.range(S.totals(c))+" 人 · 推测依据" : "推测依据与人数范围"),
      el("p","","先按原版 "+data.version+" 的开局条件筛选，再按兵种编号、名称、人数差异、已知指挥官和关联地点排序。生成概率只反映军谱规则，不表示本次猜中的概率。"),
      el("p","","开局范围取原版生成总人数的第 5–95 百分位，含指挥官。开口骰可以超过上沿。据报推测会固定已知人数，再估算其他部队，随机兵种和法师按推荐组合计算。"),
      el("p","","按侦察填入时，其他部队参考军谱均值与侦察总数。分项和总数冲突时优先保留分项，护卫仍受带队上限约束。改人数不会改变原推测。"),
      el("p","","归属未确认的省份按独立军推演。战损、事件、地图指定守军和模组都可能让驻军偏离军谱。"));
    host.append(guide);
    const tools=el("div","ip-tools");
    tools.append(el("b","","调整人数"));
    for (const [mode,label] of [["report","按侦察"],["mean","按均值"],["low","各队下沿"],["high","各队上沿"]]) {
      const btn=button(label,()=>composition(mode));
      btn.title="重新填入各队人数，覆盖当前编制的手动修改";
      tools.append(btn);
    }
    const groups=el("div");
    groups.id="ip-groups";
    host.append(tools,groups);
    composition();
  }

  function commit(side) {
    const st=state;
    if (!st.plan || S.validate(st.plan) || $("groups").querySelector("input:invalid")) return;
    const formation=structuredClone(st.plan);
    for (const g of formation.groups) if (!g.count) {
      for (const t of g.troops) if (!Number.isInteger(t.count) || t.count<0 || t.count>10000) t.count=0;
    }
    const title="独立军谱 · "+code(st.current)+" · "+fmt(S.counts(formation).total)+" 人";
    const choice={kind:"scout",copy:"scout",nation:0,province:st.num,title,formation};
    const previous=st.pick?.formation;
    if (previous && JSON.stringify(previous.groups)===JSON.stringify(formation.groups)) {
      // A change to the search conditions alone leaves all identities intact.
      st.pick.formation=formation;
      dialog.close();
      return;
    }
    if (addPick(side,choice,"before",st.pick,st.source)) dialog.close();
    else update();
  }

  function update() {
    const st=state, host=$("actions"), summary=$("summary"), error=$("error");
    summary.replaceChildren();
    host.replaceChildren();
    error.hidden=true;
    if (!st.plan) return;
    const size=S.counts(st.plan);
    let message=S.validate(st.plan);
    if (!message && $("groups").querySelector("input:invalid"))
      message="每位指挥官最多带 5 名护卫，请检查人数。";
    summary.append(el("b","",Number.isFinite(size.total) ? "实配 "+fmt(size.total)+" 人" : "人数待填"),
      note("指挥官 "+fmt(size.leaders)+" · 士兵 "+(Number.isFinite(size.troops) ? fmt(size.troops) : "—")+
        "　/　侦察"+headline(st.report)));
    const sides=st.side ? [st.side] : visibleSides(st.source);
    const problems=[];
    for (const side of sides) {
      const reason=pickProblem(side,{nation:0,province:st.num},st.pick);
      const label=armies[side].label;
      const action=st.pick?.formation ? "更新"+label : st.pick ? "替换"+label+"侦察估计" : "加入"+label;
      const btn=button(action,()=>commit(side),side);
      btn.disabled=!!(reason || message || changingSource || OrderRefresh.busy);
      if (reason) problems.push(label+" · "+reason);
      btn.title=reason || message || "将该独立军编制用于战斗测试";
      host.append(btn);
    }
    if (!message && problems.length===sides.length) message=problems.join("　") || "来源已变化，请重新选择";
    error.hidden=!message;
    error.textContent=message;
  }

  form.onsubmit=e=>{
    e.preventDefault();
    recalculate(readOptions());
  };
  input("terrain").onchange=input("vp").onchange=syncForm;
  $("reset").onclick=()=>{
    const ref=automatic(state.p);
    recalculate(ref.opts,ref.relaxed,false);
  };
  $("search").oninput=filter;
  $("atlas").onclick=()=>IndependentAtlas.locate(state.opts,S.key(state.current));
  $("close").onclick=()=>dialog.close();
  dialog.addEventListener("close",()=>{if (!dialog.open) state=null;});
  return {hint,open};
})();
