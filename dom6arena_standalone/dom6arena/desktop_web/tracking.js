"use strict";

window.KeyUnits = (() => {
  const sides = ["player","enemy"], roles = {all:"所选单位",slave:"实际共鸣奴隶",master:"实际共鸣主导",cast:"实际施法者"};
  const titles = {alive:"存活",retreated:"逃跑",dead:"阵亡",lost:"战后损失",unknown:"结局不明",unmatched:"身份待核"};
  const {spellName, communion, lost, alive, hasRound, win, net, avg, fmt, signed, ratio, rate, spellMatch, roleCast, observe, stats, test} = TrackMetrics;
  const node = (tag,cls,text) => {
    const el=element(tag,text);
    if (cls) el.className=cls;
    return el;
  };
  function button(text,fn,cls) {
    const b=node("button",cls,text);
    b.type="button";
    on(b,"click",fn);
    return b;
  }
  function menu(title,items,value) {
    const select=element("select");
    select.setAttribute("aria-label",title);
    for (const [v,label] of items) select.add(new Option(label,v));
    if (value!=null) select.value=value;
    return select;
  }
  function input(title,initial="") {
    const field=element("input");
    field.placeholder=title;
    field.setAttribute("aria-label",title);
    field.value=initial;
    return field;
  }
  function labeled(title,child) {
    const l=element("label",title);
    l.append(child);
    return l;
  }
  const label = u => (u.name && u.name!==u.unit ? u.name+" · " : "")+u.unit;
  const count = g => g.sources.reduce((n,p)=>n+p.ids.length,0);
  const caption = g => armies[g.side].label+" · "+g.name;
  const same = (a,b)=>a.length===b.length && a.every((v,i)=>v===b[i]);
  let groups=[];
  const configure=id("track-config"), dialog=id("track-dialog"), editor=id("track-editor");
  function refresh() {
    groups=groups.filter(g=>{
      g.sources=g.sources.filter(s=>selections[g.side].includes(s.pick));
      return g.sources.length;
    });
    configure.disabled=id("preview").disabled;
    configure.textContent=groups.length ? "★ 关键单位 "+groups.length : "☆ 关键单位";
  }
  function settings() {
    refresh();
    return groups.map(g=>({...g,sources:g.sources.map(({pick,key,ids})=>({province:pick.province,key,ids:[...ids]}))}));
  }
  function uniqueName(side,base,except) {
    const text=base.trim().slice(0,58);
    let name=text, n=1;
    while (groups.some(g=>g!==except && g.side===side && g.name===name)) name=text+" · "+(++n);
    return name;
  }
  function star(pick,key,members) {
    const side=selections.player.includes(pick)?"player":"enemy";
    const ids=members.map(u=>u.id).sort((a,b)=>a-b), u=members[0];
    const find=()=>groups.find(g=>g.side===side && g.role==="all" && g.sources.length===1 &&
      g.sources[0].pick===pick && g.sources[0].key===key && same(g.sources[0].ids,ids));
    const b=button("",()=>{
      const current=find();
      if (current) groups=groups.filter(g=>g!==current);
      else {
        const title=ids.length===1?label(u):u.unit+" × "+ids.length;
        groups.push({name:uniqueName(side,title),side,role:"all",spell:"",sources:[{pick,key,ids}]});
      }
      refresh();
      for (const el of id("roster-list").querySelectorAll(".track-star")) el.sync();
    },"track-star");
    b.sync=()=>{
      const active=!!find();
      b.textContent=active?"★":"☆";
      b.setAttribute("aria-pressed",String(active));
      b.title=(active?"取消追踪":"追踪")+" "+label(u)+(ids.length>1?" × "+ids.length:"");
      b.setAttribute("aria-label",b.title);
    };
    b.sync();
    return b;
  }

  id("close-tracks").onclick=()=>dialog.close();
  on(configure,"click",async()=>{
    const msg=id("track-status");
    editor.hidden=true;
    msg.textContent="正在读取部队与脚本…";
    dialog.showModal();
    try {
      const data=await api("preview",null,{...sourceIds(),attacker:id("attacker").value,roster:true,...selections});
      if (!dialog.open) return;
      msg.textContent=data.stale_orders?"命令已过期，使用回合初编队。":"";
      edit(data);
    } catch (e) {msg.textContent=e.message;}
  });

  function edit(data) {
    const pool={};
    const available=sides.filter(side=>data[side].length);
    for (const side of available) {
      pool[side]=data[side].flatMap((src,i)=>{
        const pick=selections[side][i], chosen=pick.selection && new Set(pick.selection.ids);
        return src.units.map(u=>{
          const active=chosen?chosen.has(u.id):side!==id("attacker").value || u.formed || u.pretender;
          return {...u,pick,key:src.key,active,
            squad:u.leader==null?null:src.province+"/"+u.leader+"/"+u.slot,
            captain:u.leader==null?"":src.units[u.leader].name || src.units[u.leader].unit};
        });
      });
    }
    editor.hidden=false;
    const shelf=node("aside","track-shelf"), form=node("section","track-form");
    editor.replaceChildren(shelf,form);
    function build(current,preferred=available[0]) {
      const side=current?.side || preferred;
      const people=pool[side], selected=new Set();
      const faction=menu("阵营",available.map(s=>[s,armies[s].label+" · "+info.nations[selections[s][0].nation]]),side);
      const role=menu("纳入统计",Object.entries(roles),current?.role);
      const name=input("追踪组名称",current?.name), spell=input("关注法术名或 #编号",current?.spell);
      name.maxLength=64;
      const phrase=input("姓名、兵种、脚本或编号");
      phrase.type="search";
      const choices=[["all","全部单位"],["god","神祇"],["leaders","全部指挥官"],["script","有指定法术"],
        ["slave","脚本 · 共鸣奴隶"],["master","脚本 · 共鸣主导"],["selected","仅看已选"]];
      const more=new Map();
      for (const u of people) {
        more.set("t"+u.type,"兵种 · "+u.unit);
        if (u.squad) more.set("q"+u.squad,"省 "+u.pick.province+" · "+u.captain+" 第 "+u.slot+" 队");
        for (const s of u.script) more.set("s"+s,"脚本 · "+spellName(s));
        if (current?.sources.some(src=>src.pick===u.pick && src.key===u.key && src.ids.includes(u.id))) selected.add(u);
      }
      const preset=menu("按兵种、小队或脚本筛选",choices.concat([...more].sort((a,b)=>a[1].localeCompare(b[1]))));
      const list=node("div","track-people"), total=element("strong"), warning=node("small","error");
      const sideRow=node("div","bar"), filters=node("div","bar"), meta=node("div","bar"), foot=node("div","bar");
      const save=button(current?"保存修改":"添加追踪",commit,"primary");
      const checks=new Map();
      let visible=[];
      function update() {
        for (const [u,box] of checks) box.checked=selected.has(u);
        const held=[...selected].filter(u=>!u.active).length;
        total.textContent="已选 "+selected.size+(held?" · 预计未参战 "+held:"");
        warning.textContent=role.value==="cast" && !spell.value.trim()?"请指定法术":"";
        save.disabled=!selected.size || !!warning.textContent;
      }
      function draw() {
        list.replaceChildren();
        checks.clear();
        const text=phrase.value.toLowerCase().trim(), val=preset.value;
        visible=people.filter(u=>{
          const match=val==="all" || (val==="god" && u.pretender) || (val==="leaders" && u.commander) ||
            (val==="script" && u.spells) || (val==="selected" && selected.has(u)) ||
            val==="t"+u.type || val==="q"+u.squad || u.script.some(s=>"s"+s===val ||
              (["master","slave"].includes(val) && communion(spellName(s),val)));
          return match && [label(u),u.uid,"#"+u.uid,u.captain,...u.script.map(s=>spellName(s)),...u.script.map(s=>"#"+s)]
            .join(" ").toLowerCase().includes(text);
        });
        for (const u of visible) {
          const line=node("label",u.active?"":"track-idle"), box=element("input");
          checks.set(u,box);
          box.type="checkbox";
          box.onchange=()=>{ if (box.checked) selected.add(u); else selected.delete(u); update(); };
          const sub=u.pretender?"神祇":u.commander?"指挥官":u.squad?u.captain+" · "+u.slot+" 队":"未编队";
          const badge=u.uid==null?"序 "+(u.id+1):"#"+u.uid;
          line.append(box,element("small", "省 "+u.pick.province+" · "+badge),
            Codex.unit(u.type,u.unit,label(u)),element("small",(!u.active?"预计未参战 · ":"")+sub));
          if (u.script.length) {
            const script=node("small","track-script");
            script.append(Codex.orders(u.script));
            line.append(script);
          }
          list.append(line);
        }
        if (!visible.length) list.append(node("p","hint","没有匹配的单位"));
        add.textContent="选中列表 "+visible.length;
        update();
      }
      function commit() {
        if (save.disabled) return;
        const sources=[];
        for (const pick of selections[side]) {
          const subset=people.filter(u=>u.pick===pick && selected.has(u));
          if (subset.length) sources.push({pick,key:subset[0].key,ids:subset.map(u=>u.id)});
        }
        const base=role.value!=="all" ? (role.value==="cast"?spell.value.trim():roles[role.value]) :
          selected.size===1?label([...selected][0]):preset.value==="all"?"自选部队":preset.selectedOptions[0].text;
        const group={name:uniqueName(side,name.value.trim()||base,current),side,sources,role:role.value,spell:spell.value.trim()};
        if (current) groups[groups.indexOf(current)]=group; else groups.push(group);
        refresh();
        build(null,side);
      }
      const add=button("",()=>{ visible.forEach(u=>selected.add(u));update(); });
      faction.onchange=()=>build(null,faction.value);
      phrase.oninput=preset.onchange=draw;
      role.onchange=()=>{
        if (role.value!=="all" && !selected.size) people.filter(u=>u.commander).forEach(u=>selected.add(u));
        update();
      };
      spell.oninput=update;
      sideRow.append(faction,name);
      filters.append(preset,phrase);
      meta.append(labeled("统计",role),spell);
      foot.append(total,warning,add,button("清空",()=>{selected.clear();draw();}),save);
      form.replaceChildren(sideRow,filters,list,meta,foot);
      shelf.replaceChildren(button("＋ 新建追踪组",()=>build(null,side)));
      if (!groups.length) shelf.append(node("p","hint","可在参战名单中点 ☆ 快速追踪。"));
      for (const g of groups) {
        const row=node("div","track-entry "+g.side);
        const b=button(g.name,()=>build(g));
        b.setAttribute("aria-pressed",String(g===current));
        b.append(element("small",armies[g.side].label+" · "+count(g)+(g.role==="all"?" 人":" 名候选")));
        const remove=button("×",()=>{groups=groups.filter(x=>g!==x);refresh();build(g===current?null:current,side);});
        remove.setAttribute("aria-label","移除 "+g.name);
        row.append(b,remove);
        shelf.append(row);
      }
      draw();
      if (current && selected.size!==count(current)) warning.textContent="名单已变化，请重新选择";
    }
    build(null);
  }

  function table(headers,parent) {
    const wrap=node("div","track-scroll"), t=element("table");
    const head=t.createTHead().insertRow();
    for (const title of headers) head.append(element("th",title));
    wrap.append(t);
    parent.append(wrap);
    const body=t.createTBody();
    return values=>{
      const tr=body.insertRow();
      for (const value of values) tr.insertCell().append(value??"—");
      return tr;
    };
  }
  function metric(parent,title,value,note) {
    const box=element("div");
    box.append(element("small",title),element("strong",value),element("small",note));
    parent.append(box);
  }
  const enemyExit=u=>u.ref.startsWith("enemy:") && (u.state==="retreated" || u.death?.cause==="retreat_loss" || u.escaped);
  const cause=u=>enemyExit(u)?"逃跑":u.death && u.death.cause!=="unknown"?
    (u.death.evidence_kind==="context"?"推定 · ":"明确 · ")+(causeLabels[u.death.cause]||u.death.cause):"死因未确认";
  function distribution(parent,items) {
    const counts=new Map();
    for (const value of items) counts.set(value,(counts.get(value)||0)+1);
    for (const [name,n] of [...counts].sort((a,b)=>b[1]-a[1])) {
      const line=node("div","track-dist");
      line.style.setProperty("--share",100*n/items.length+"%");
      line.append(element("span",name),element("b",n+" · "+ratio(n,items.length)));
      parent.append(line);
    }
  }
  function individuals(parent,sample) {
    if (sample.length<2) return;
    const members=new Map();
    for (const d of sample) for (const u of d.members) {
      if (!members.has(u.ref)) members.set(u.ref,[]);
      members.get(u.ref).push(u);
    }
    if (members.size<2) return;
    const detail=element("details");
    detail.append(element("summary","逐人统计 · "+members.size+" 个单位"));
    const add=table(["省份 · 名单序号","单位","参战","生还率","阵亡回合均值","累计损金","施法次数","推定疲劳致死"],detail);
    const sorted=[...members.values()].sort((a,b)=>b.filter(lost).length-a.filter(lost).length);
    for (const units of sorted) {
      const u=units[0], [,province,pos]=u.ref.split(":"), losses=units.filter(lost);
      const n=units.filter(alive).length;
      const price=losses.some(u=>u.gold==null)?"未计全":fmt(losses.reduce((v,u)=>v+u.gold,0));
      add([province+" · "+(+pos+1),u.name,units.length,rate(n,n+losses.length),
        fmt(avg(units.filter(hasRound).map(u=>u.death.round))),price,
        units.some(u=>u.log)?units.reduce((v,u)=>v+u.list.length,0):"—",losses.filter(u=>u.death?.cause==="fatigue").length]);
    }
    parent.append(detail);
  }
  function curve(box,s) {
    const r=s.rounds;
    if (!r.length) return;
    const bars=node("div","track-curve");
    const end=r.at(-1), freq=new Map();
    for (const n of r) freq.set(n,(freq.get(n)||0)+1);
    const width=Math.max(1,Math.ceil((end+1)/64));
    let remaining=s.saved+r.length;
    for (let i=0;i<=end;i+=width) {
      let deaths=0;
      for (let j=i;j<i+width;j++) deaths+=freq.get(j)||0;
      remaining-=deaths;
      const bar=element("i");
      bar.style.setProperty("--height",ratio(remaining,s.saved+r.length));
      bar.title="R"+i+(width>1?"–"+Math.min(end,i+width-1):"")+" · 阵亡 "+deaths+" · 尚存 "+remaining;
      bars.append(bar);
    }
    const deaths=element("div");
    deaths.append(element("h4","战中存活 · R0 – R"+end),bars,
      element("small","按可定位的战中阵亡和生还记录 · 回合为日志近似值"));
    box.append(deaths);
  }
  function overview(parent,sample,g) {
    const s=stats(sample), cards=node("div","track-metrics"), n=s.members.length;
    const missing=sample.reduce((a,d)=>a+d.missing,0), mismatches=sample.reduce((a,d)=>a+d.mismatch,0);
    const after=s.members.filter(u=>u.death?.after && !enemyExit(u)).length;
    const uncertain=n-s.known;
    metric(cards,"生还率",ratio(s.saved,s.known),s.saved+" / "+s.known+" 人次 · 撤退 "+s.members.filter(u=>u.state==="retreated").length);
    metric(cards,"场均损失",fmt(s.meanLoss),"全灭 "+s.wiped.length+" / "+s.complete.length+" 场");
    metric(cards,"场均金币损失",fmt(s.gold),s.priceMissing?"未计价 "+s.priceMissing+" 人次":"按已确认战损估计");
    const r=s.rounds;
    metric(cards,"阵亡回合 · 中位数",s.median==null?"—":"R"+fmt(s.median),r.length?"平均 "+fmt(avg(r))+" · R"+r[0]+"–"+r.at(-1):"无战中阵亡时间");
    const note=[s.present.length+" / "+sample.length+" 场有记录",n+" 人次",missing && "未参战 "+missing,
      mismatches && "身份待核 "+mismatches,uncertain && "结局不明 "+uncertain,
      after && "战后阵亡 "+after,s.losses.length-r.length-after && "损失时间不明 "+(s.losses.length-r.length-after),
      sample.some(d=>!d.log) && "部分日志缺失",sample.some(d=>d.row.tracking.unlinked) && "部分施法归属不明"];
    parent.append(cards,node("p","track-note",note.filter(Boolean).join("　")));
    if (!n) {
      parent.append(node("p","hint",g.role==="all"?"本组未找到参战记录":"未找到符合条件的施法记录"));
      if (g.role==="all") return;
    }
    const panels=node("div","track-panels");
    if (s.losses.length) {
      const reasons=element("div");
      reasons.append(element("h4","死因 · "+s.losses.length+" 人次"));
      distribution(reasons,s.losses.filter(u=>!enemyExit(u)).map(cause));
      panels.append(reasons);
      curve(panels,s);
      parent.append(panels);
      if (r.length) parent.append(node("p","track-note","累计阵亡　"+[5,10,20].map(k=>"R"+k+" 以内 "+rate(r.filter(v=>v<=k).length,s.saved+r.length)).join("　")));
    }
    if (!s.members.some(u=>u.orders || u.list.length) && g.role==="all") return;
    const logged=s.members.filter(u=>u.log), casts=logged.flatMap(u=>u.list);
    const spells=new Map();
    for (const u of logged) {
      for (const name of new Set([...u.script,...u.list.map(x=>x.name)])) {
        if (!spells.has(name)) spells.set(name,{planned:0,seen:0,matches:0,times:0,rounds:[]});
        const a=spells.get(name), hits=u.list.filter(c=>c.name===name);
        if (u.script.includes(name)) {a.planned++;if (hits.length) a.matches++;}
        if (hits.length) {a.seen++;a.times+=hits.length;a.rounds.push(hits[0].r);}
      }
    }
    const m=node("div","track-metrics");
    const seen=logged.filter(u=>u.list.length);
    metric(m,"有施法记录",seen.length+" 人次",casts.length?casts.length+" 次 · 平均首次 R"+fmt(avg(seen.map(u=>u.list[0].r))):"未见施放");
    const joined=logged.filter(u=>u.execution==="已施放共鸣").length;
    if (joined && !s.scripts.length) metric(m,"共鸣奴隶",joined+" 人次","重复指令按入阵计");
    else metric(m,"指定法术顺序吻合",rate(s.scripts.filter(u=>u.execution==="吻合").length,s.scripts.length),
      "偏离 "+s.scripts.filter(u=>u.execution==="偏离").length+" · 阵亡前未完成 "+s.scripts.filter(u=>u.execution==="阵亡前未完成").length);
    metric(m,"疲劳峰值",fmt(s.peak),"有记录 "+logged.filter(u=>u.fatigue).length+" 人次");
    const candidates=sample.flatMap(d=>d.units).filter(u=>u.log);
    const monitored=g.role==="cast"?candidates:logged;
    if (g.spell) metric(m,g.spell,rate(monitored.filter(u=>spellMatch(u,g.spell)).length,monitored.length),"施法记录 / 有日志人次");
    else metric(m,"推定疲劳致死",fmt(s.losses.filter(u=>u.death?.cause==="fatigue").length),"疲劳 ≥ 200　"+logged.filter(u=>u.fatigue?.some(p=>p[1]>=200)).length+" 人次");
    parent.append(m);
    const pool=candidates;
    const teams=["master","slave"].map(role=>{
      const planned=pool.filter(u=>u.script.some(s=>communion(s,role))), actual=pool.filter(u=>roleCast(u,role));
      return {role,planned,actual};
    });
    if (teams.some(t=>t.planned.length || t.actual.length)) {
      const box=node("div","track-communion");
      box.append(element("h4","共鸣 · 全组候选人次"));
      const add=table(["身份","脚本指定","指定且施放","实际施放","首次回合均值","损失","推定疲劳致死","疲劳峰值"],box);
      for (const {role,planned,actual} of teams) {
        const peaks=actual.flatMap(u=>u.fatigue||[]).map(x=>x[1]);
        add([role==="master"?"主导":"奴隶",planned.length,planned.filter(u=>roleCast(u,role)).length,actual.length,
          fmt(avg(actual.map(u=>u.list.find(c=>communion(c.name,role)).r))),actual.filter(lost).length,
          actual.filter(u=>u.death?.cause==="fatigue").length,fmt(peaks.length?peaks.reduce((a,b)=>Math.max(a,b)):null)]);
      }
      parent.append(box);
    }
    if (spells.size) {
      const detail=element("details");
      detail.append(element("summary","施法明细 · "+spells.size+" 种法术"));
      const add=table(["法术","脚本指定","指定且施放","实际施法者","施放次数","平均首次回合"],detail);
      for (const [name,a] of [...spells].sort((a,b)=>b[1].times-a[1].times))
        add([Codex.spell(null,name),a.planned,a.matches,a.seen,a.times,fmt(avg(a.rounds))]);
      detail.append(node("p","hint","按日志比对指定法术的顺序，重复的共鸣奴隶指令单列。施放不代表命中或生效。"));
      parent.append(detail);
    }
  }

  function associations(parent,sample,g,apply) {
    const events=[["loss","有损失"],["wipe","全灭"],["early","R10 内阵亡",10],["retreat","有撤退生还"],
      ["fatigue","推定疲劳致死"],["script","指定法术顺序吻合"],["slave","施放共鸣奴隶"],["master","施放共鸣主导"]];
    if (g.spell) events.push(["cast","施放 "+g.spell,g.spell]);
    const details=element("details");
    details.open=true;
    details.append(element("summary","胜负关联 · 我方视角"));
    const add=table(["事件","发生 · 胜率","净差 / 场","未发生 · 胜率","净差 / 场","未判定"],details);
    let count=0;
    for (const [op,name,arg] of events) {
      const halves=[true,false].map(v=>sample.filter(d=>test(d,op,arg)===v));
      if (!halves[0].length || (op==="wipe" && sample.every(d=>d.members.length<=1))) continue;
      const cells=[name];
      halves.forEach((rows,i)=>{
        const b=button(rate(rows.filter(d=>win(d.row)).length,rows.length),()=>apply(op,arg,i===1),"track-link");
        b.disabled=!rows.length;
        cells.push(b,signed(avg(rows.map(d=>net(d.row)))));
      });
      add([...cells,sample.length-halves[0].length-halves[1].length]);
      count++;
    }
    details.append(node("p","hint","胜场 / 可判定场次　·　净差 = 敌方金币损失 − 我方金币损失　·　仅表示相关性"));
    if (count) parent.append(details);
  }
  function detail(parent,d,nations,location,single) {
    const r=d.row, items=d.members;
    const sub=element("details");
    sub.open=single;
    const reason=u=>{
      if (enemyExit(u)) return "逃跑";
      if (u.death?.cause==="retreat_loss" || (u.escaped && u.death?.after)) return "逃跑后阵亡";
      if (u.escaped || u.state==="retreated") return "逃跑";
      return titles[u.state]+(u.death?(u.death.after?" · 战后":" · R"+u.death.round):"");
    };
    const bar=node("div","bar track-row");
    const label=element("summary");
    label.append(element("b","第 "+r.battle+" 场"),node("span",win(r)?"track-good":"track-bad",win(r)?"我方胜":"我方负"),
      element("span","净差 "+signed(net(r))),element("span",items.length===1?reason(items[0]):
        items.length?"损失 "+d.losses.length+" / "+items.length:"无记录"));
    sub.append(label);
    function expand() {
      if (bar.parentNode || !sub.open) return;
      if (r.save!==false) bar.append(button("游戏打开",()=>api("open",null,{game:r.game,...location,engine:paths.engine})));
      if (!single && r.detail!==false) bar.append(button("战斗详情",()=>showBattle(r,nations,r.battle,location)));
      bar.append(element("small","种子 "+r.seed+" · 组内损失 "+fmt(d.gold)+" 金"+(d.losses.some(u=>u.gold==null)?"（部分未计价）":"")));
      sub.append(bar);
      for (const u of [...items].sort((a,b)=>Number(lost(b))-Number(lost(a)))) {
        const person=node("div","track-person"), top=node("div","bar"), entry=u.death;
        const [,province,position]=u.ref.split(":");
        const unitName=element("strong");
        unitName.append(u.type_id?Codex.unit(u.type_id,u.type,u.name):u.name);
        top.append(unitName,element("small","省 "+province+" · 序 "+(+position+1)+" → #"+u.uid),
          node("span",lost(u) && !enemyExit(u)?"track-bad":"",reason(u)));
        if (lost(u) && !enemyExit(u)) top.append(element("span",cause(u)+(entry?.source?" · "+entry.source:"")),element("small",u.gold==null?"未计价":u.gold+" 金"));
        if (r.detail!==false && r.log!==false && u.log) {
          const jump=button("单位日志",()=>showBattle(r,nations,r.battle,location,u.id),"track-link");
          if (entry && !enemyExit(u)) jump.title="阵亡记录 · 第 "+entry.line+" 行";
          top.append(jump);
        }
        person.append(top);
        if (u.script.length) {
          const order=node("p","track-orders","脚本 · "+(u.execution||"无日志")+"　");
          order.append(Codex.orders(u.orders||[],u.script));
          person.append(order);
        }
        if (u.list.length) {
          const casts=node("p","track-casts");
          for (const c of u.list) casts.append("R"+c.r+" ",Codex.spell(c.id,c.name),"　");
          person.append(casts);
        }
        if (u.fatigue) {
          const peaks=node("div","track-fatigue");
          peaks.append(element("small","回合疲劳峰值"));
          for (const [round,n] of u.fatigue) {
            const peak=node("span",n>=200?"track-bad":"","R"+round+" · "+n);
            peak.style.setProperty("--level",Math.min(100,n/2)+"%");
            peaks.append(peak);
          }
          person.append(peaks);
        }
        sub.append(person);
      }
    }
    sub.ontoggle=expand;
    expand();
    parent.append(sub);
  }
  const rules=[["loss","有损失"],["alive","有生还"],["wipe","全灭"],["early","阵亡回合 ≤"],["fraction","损失占比 ≥ %"],
    ["cast","施放法术"],["script","指定法术顺序吻合"],["retreat","有撤退生还"],["fatigue","推定疲劳致死"],
    ["slave","施放共鸣奴隶"],["master","施放共鸣主导"],["present","有参战记录"],["won","我方胜"],["net","我方净赚金币"]];
  const groupIndex=new WeakMap();
  function register(rows,tracks) {
    if (tracks?.length) for (const row of rows) groupIndex.set(row,tracks);
  }
  function report(parent,rows,nations,location,tracks,single=false) {
    parent.replaceChildren();
    if (!tracks?.length) return;
    register(rows,tracks);
    const host=node("section","track-report"), nav=node("div","bar track-nav"), filters=node("div","track-filters");
    const body=element("div"), conditions=[], cache=new Map();
    const cases=rows.filter(r=>r.tracking);
    if (!cases.length) return;
    const lookup=(i,r)=>{
      if (!cache.has(i)) cache.set(i,new Map());
      const group=cache.get(i);
      if (!group.has(r)) group.set(r,observe(r,tracks[i]));
      return group.get(r);
    };
    const choices=tracks.map((g,i)=>[i,caption(g)]);
    const group=menu("追踪组",choices), description=element("small");
    group.onchange=render;
    nav.append(group,description);
    if (cases.length>1) nav.append(button("＋ 筛选",()=>addRule()));
    host.append(nav,filters,body);
    parent.append(host);
    function addRule(op="loss",arg,negate=false) {
      const field=node("div","bar track-rule");
      const target=menu("条件分组",choices,group.value), type=menu("事件",rules,op);
      const direction=menu("是否发生",[["yes","符合"],["no","不符合"]],negate?"no":"yes");
      const value=input("法术名或 #编号");
      const rule={field,target,type,direction,value};
      conditions.push(rule);
      const remove=button("×",()=>{
        conditions.splice(conditions.indexOf(rule),1);
        field.remove();render();
      });
      remove.setAttribute("aria-label","删除筛选条件");
      field.append(element("small","且"),target,direction,type,value,remove);
      filters.append(field);
      function change(initial) {
        const numeric=["early","fraction"].includes(type.value);
        target.hidden=["won","net"].includes(type.value);
        value.hidden=!numeric && type.value!=="cast";
        value.type=numeric?"number":"text";
        value.min=0;value.max=type.value==="fraction"?100:999;
        value.value=initial??(numeric?(type.value==="early"?10:50):tracks[+target.value].spell||"");
        render();
      }
      type.onchange=()=>change();
      target.onchange=direction.onchange=value.oninput=render;
      change(arg);
      if (!value.hidden && !value.value) value.focus();
    }
    function render() {
      body.replaceChildren();
      const g=tracks[+group.value];
      description.textContent=roles[g.role]+" · "+count(g)+" 名候选";
      host.classList.toggle("enemy",g.side==="enemy");
      const subset=cases.filter(r=>conditions.every(({target,type,direction,value})=>{
        if (!value.hidden && (!value.value.trim() || !value.validity.valid)) return false;
        return test(lookup(+target.value,r),type.value,value.value)===(direction.value==="yes");
      }));
      const sample=subset.map(r=>lookup(+group.value,r));
      if (conditions.length) {
        const head=node("div","bar track-subset");
        head.append(element("strong",sample.length+" / "+cases.length+" 场"),
          element("span","我方胜率 "+rate(subset.filter(win).length,subset.length)),
          element("span","场均净差 "+signed(avg(subset.map(net)))),
          button("清除筛选",()=>{conditions.length=0;filters.replaceChildren();render();}));
        body.append(head);
      }
      if (!sample.length) {body.append(node("p","hint","没有可判定且符合全部条件的场次"));return;}
      overview(body,sample,g);
      individuals(body,sample);
      if (sample.length>1) associations(body,sample,g,addRule);
      const list=node("div","track-trials");
      list.append(element("h4","逐场记录 · "+sample.length));
      sample.forEach(d=>detail(list,d,nations,location,single || sample.length===1));
      body.append(list);
    }
    render();
    return latest=>{
      cases.splice(0,cases.length,...latest.filter(r=>r.tracking));
      if (cases.length>1 && !nav.querySelector("button")) nav.append(button("＋ 筛选",()=>addRule()));
      render();
    };
  }
  let updateLive;
  function live(rows,nations,location,tracks) {
    const tabs=id("report-tabs"), target=id("track-live");
    const active=id("report-tracks"), overview=id("report-overview");
    const available=!!tracks?.length && rows.some(r=>r.tracking);
    tabs.hidden=!available;
    const ordered=[...rows].sort((a,b)=>a.attempt-b.attempt);
    ordered.forEach((r,i)=>{r.battle=i+1;});
    register(ordered,tracks);
    function switchTo(show) {
      id("reports").classList.toggle("tracking-view",show);
      target.hidden=!show;
      overview.setAttribute("aria-pressed",String(!show));
      active.setAttribute("aria-pressed",String(show));
      if (show) {
        if (updateLive) updateLive(ordered);
        else updateLive=report(target,ordered,nations,location,tracks);
      } else if (available && !id("loss-chart").hidden) paintChart();
    }
    overview.onclick=()=>switchTo(false);
    active.onclick=()=>switchTo(true);
    if (!available) {updateLive=null;target.replaceChildren();switchTo(false);}
    else if (!target.hidden) switchTo(true);
  }
  function battle(row,nations,index,location) {
    const b=id("view-tracks"), panel=id("track-details"), tracks=groupIndex.get(row);
    panel.replaceChildren();
    b.hidden=!tracks || !row.tracking;
    b.onclick=()=>{
      openBattlePanel("tracks");
      if (!panel.childElementCount) report(panel,[row],nations,location,tracks,true);
    };
  }
  function compare(parent,items,go) {
    const wrapper=node("section","track-report");
    wrapper.append(element("h4","关键单位对比"));
    const add=table(["方案 / 追踪组","有记录场次","生还率","全灭","场均损失","场均损金","阵亡中位","脚本吻合","疲劳致死","有损失时我方胜率"],wrapper);
    for (const item of items) for (const group of item.tracks||[]) {
      const rows=item.rows.filter(r=>r.tracking).map(r=>observe(r,group)), s=stats(rows);
      const losses=rows.filter(d=>test(d,"loss")===true);
      const title=button((item.title||item.id)+" · "+caption(group),()=>go(item,group),"track-link");
      title.title=group.sources.map(p=>"省 "+p.province+" × "+p.ids.length).join(" · ")+" · "+roles[group.role];
      add([title,s.present.length+" / "+rows.length,rate(s.saved,s.known),rate(s.wiped.length,s.complete.length),
        fmt(s.meanLoss),fmt(s.gold)+(s.priceMissing?"*":""),fmt(s.median),
        rate(s.scripts.filter(u=>u.execution==="吻合").length,s.scripts.length),
        s.losses.filter(u=>u.death?.cause==="fatigue").length,rate(losses.filter(d=>win(d.row)).length,losses.length)]);
    }
    wrapper.append(node("p","hint","按各方案的原始分组统计　·　* 含未计价损失"));
    parent.append(wrapper);
  }
  refresh();
  function restore(list, sides) {
    groups=groups.filter(g=>!sides.includes(g.side));
    for(const g of list.filter(g=>sides.includes(g.side))) {
      const sources=g.sources.map(s=>({...s,pick:selections[g.side].find(p=>p.province===s.province)})).filter(s=>s.pick);
      if (sources.length) groups.push({...g,sources});
    }
    refresh();
  }
  return {refresh,settings,star,register,report,battle,live,compare,restore};
})();
