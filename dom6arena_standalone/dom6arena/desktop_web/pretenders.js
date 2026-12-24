"use strict";

const openGods = (() => {
  const dialog=id("gods-dialog"), list=id("gods-list"), detail=id("gods-detail");
  const search=id("gods-search"), shortcuts=id("gods-shortcuts");
  const pathNames={F:"火",A:"气",W:"水",E:"土",S:"星",D:"死亡",N:"自然",G:"幻",B:"血"};
  const states={"-1":"已陨落",0:"已苏醒",1:"沉睡中",2:"囚禁中"};
  // Short Chinese search labels, keyed by the same ids as blesses.BLESS_IDS.
  const labels=[
    "士气提升","卓越士气","荒地生存","火焰抗性","攻击技巧","鼓舞人心","正义之怒","死亡爆炸","灼热光环","火焰护盾","烈焰武器","炫目辉光",
    "精准","闪电抗性","远射","迅捷","风暴飞行","御风而行","失重","空气护盾","雷霆武器","带电之躯","飞行",
    "严冬之赐","沼泽生存","寒冷抗性","游泳","防御技巧","寒冷光环","迟缓武器","酸蚀武器","水下呼吸","霜雾武器","加速",
    "山地生存","疲劳恢复","重构","大地之力","坚不可摧","大地韧性","巨大化","硬皮","坚韧",
    "奥术统御","魔法抗性","灵视","太阳武器","远距施法","奥术精通","魔法武器","扭转命运","命运编织","虚体",
    "不死","亡灵统御","半死之躯","骸骨修复","凋零武器","冥河之躯","血肉重塑","唤尸者","死亡武器","恐惧",
    "强健","微光视觉","毒素抗性","森林生存","不老","淬毒武器","自愈","狂暴","树皮术","再生",
    "无梦","静步","真视","模糊","隐匿","威仪","移位","惊惧","幸运",
    "旺盛生命","血肉之力","强韧血脉","魔化之血","血涌","血契","亵渎武器","鲜血复仇","吸血武器","警觉","英雄气概"
  ];
  const orb=Object.fromEntries([...document.querySelectorAll("#constellations .path-star")].map(o=>[o.dataset.path,o]));
  const nationName=n=>info.nations[n] || "国家 "+n;
  const total=d=>(d.blessings||[]).reduce((n,b)=>n+b.count,0);
  const el=(tag,cls,text)=>{
    const node=element(tag,text);
    if (cls) node.className=cls;
    return node;
  };
  function flag(n) {
    const icon=element("img");
    icon.alt="";
    icon.hidden=!flagNations.has(n);
    if (!icon.hidden) icon.src="flags/"+n+".png";
    return icon;
  }
  function rune(key) {
    const node=el("span","god-rune");
    if (orb[key]) {
      node.style.setProperty("--stone",getComputedStyle(orb[key]).getPropertyValue("--stone"));
      node.append(orb[key].querySelector("svg").cloneNode(true));
      node.title=pathNames[key];
    }
    return node;
  }
  function heading(title,note) {
    const h=el("h4","god-caption",title);
    if (note) h.append(element("small",note));
    return h;
  }
  function paths(values) {
    const row=el("div","god-paths");
    for (const [key,text] of Object.entries(pathNames)) {
      const level=values[key], item=rune(key);
      item.append(element("b",key+level));
      item.classList.toggle("untrained",level===0);
      item.title=text+" "+level;
      row.append(item);
    }
    return row;
  }
  function blessing(b) {
    const card=el("details","god-bless"), head=element("summary");
    const token=rune(b.path);
    const name=element("strong",b.name);
    if (b.count>1) name.append(element("b"," ×"+b.count));
    const sub=[labels[b.id]];
    if (b.tags?.includes("incarnate")) sub.push("需神祇苏醒");
    if (b.tags?.includes("innate")) sub.push("固有");
    name.append(element("small",sub.filter(Boolean).join(" · ")));
    const req=element("small",b.path && b.id!==0 ? b.path+b.level : "#"+b.id);
    if (b.path && b.id!==0) req.title="基础魔法道需求（本地资料）";
    head.append(token,name,req);
    card.append(head,element("p","#"+b.id+(b.effect?"　图鉴 · "+b.effect:"")));
    return card;
  }
  function sheet(n) {
    const d=info.designs[n], u=d?.entity;
    const pane=el("article","god-page"), hero=el("div","god-header");
    if (!d) {
      pane.append(element("h3",nationName(n)+" · #"+n),el("p","hint","未发现这国的神祇设计记录"));
      return pane;
    }
    const names=element("div");
    const state=el("span","god-state",states[d.state] || "状态未知");
    if (d.state!==0) state.classList.add("asleep");
    const country=el("div","bar",nationName(n)+" · #"+n);
    if (!d.conflict) country.append(state);
    names.append(country,element("h3",d.conflict?"设计记录不一致":d.god || "神名未知"));
    if (u) {
      const body=element("strong");
      body.append(Codex.unit(u.base||u.type,u.chassis||u.name)," · #"+(u.base||u.type));
      names.append(body);
    }
    hero.append(flag(n),names);
    pane.append(hero);
    if (d.conflict) {pane.append(element("p",d.files.join(" · ")));return pane;}
    if (d.title) pane.append(el("p","god-title",d.title));
    pane.append(heading("设计天平"));
    const scales=el("div","god-scales");
    const extent=Math.max(3,...Object.values(d.scales).map(Math.abs).filter(v=>v<=5));
    for (const [key,[left]] of Object.entries(scalePoles)) {
      const value=d.scales[key], item=element("div");
      item.title=scalePoles[key].join(" / ")+" · "+scaleText(key,value);
      item.append(element("small",value?scalePoles[key][Number(value>0)]:left),
        element("strong",Math.abs(value)));
      const meter=el("span","god-scale");
      for (let i=-extent;i<=extent;i++) {
        const mark=element("i");
        if (!i) mark.className="center";
        if (i && Math.sign(i)===Math.sign(value) && Math.abs(i)<=Math.abs(value)) mark.className="filled";
        meter.append(mark);
      }
      item.append(meter);
      if (!value) item.className="neutral";
      scales.append(item);
    }
    pane.append(scales,heading("神祇魔法道","本回合实体"));
    if (u?.paths) pane.append(paths(u.paths));
    else pane.append(el("p","hint",d.ambiguous?"神祇身份未能唯一确认":u?"魔法道记录全零，无法核实":"未找到匹配的神祇实体"));
    if (u?.chassis && u.type!==u.base) pane.append(el("p","hint","当前形态　"+u.name+" · #"+u.type));
    if (d.private_paths && !Object.keys(pathNames).every(k=>u?.paths?.[k]===d.private_paths[k])) {
      pane.append(heading("本国档案魔法道"),paths(d.private_paths));
    }
    pane.append(heading("祝福",d.blessings.length ? d.blessings.length+" 种 · "+total(d)+" 项":""));
    const gifts=el("div","god-gifts");
    for (const b of d.blessings) gifts.append(blessing(b));
    if (!total(d)) gifts.append(el("small","","未记录祝福条目"));
    pane.append(gifts);
    if (d.attributes.length) {
      const block=el("details","god-attributes");
      block.append(element("summary","附加属性 · "+d.attributes.length+" 条"));
      for (const [attr,value] of d.attributes) block.append(element("span","#"+attr+"　"+value));
      pane.append(block);
    }
    const source=el("div","god-source");
    source.append(element("span",d.file),element("span",u?"神祇单位 #"+u.uid:""));
    if (d.entity_file) source.append(element("span",d.entity_file));
    pane.append(source);
    return pane;
  }

  const partner=id("god-partner");
  let records=[], selected=[], visible=[], lastWorld=null;
  function world() {
    const table=el("table","god-world");
    const header=table.createTHead().insertRow();
    for (const title of ["国家","神祇与神躯","本回合魔法道","设计天平","祝福"]) header.append(element("th",title));
    const body=table.createTBody();
    for (const n of visible) {
      const d=info.designs[n], u=d?.entity, row=body.insertRow();
      const select=element("button");
      const name=element("span",nationName(n));
      name.append(element("small","#"+n));
      select.append(flag(n),name);
      row.insertCell().append(select);
      row.onclick=()=>{
        lastWorld={filter:search.value,top:detail.scrollTop,left:detail.scrollLeft};
        show([n],true);
      };
      if (!d || d.conflict) {
        const message=row.insertCell();
        message.colSpan=4;
        message.textContent=d?"设计记录不一致":"未发现神祇设计记录";
        continue;
      }
      const god=row.insertCell();
      const bodyName=element("small");
      bodyName.append(u?Codex.unit(u.base||u.type,u.chassis||u.name):"神躯未知");
      god.append(element("strong",d.god || "—"),bodyName);
      if (d.state) god.append(el("small","asleep",states[d.state] || "状态未知"));
      const magic=el("div","world-magic");
      for (const [key,level] of Object.entries(u?.paths || {})) if (level) {
        const mark=element("span",key+level);
        mark.title=pathNames[key]+" "+level;
        if (orb[key]) mark.style.color=getComputedStyle(orb[key]).getPropertyValue("--stone");
        magic.append(mark);
      }
      row.insertCell().append(magic.childElementCount?magic:"—");
      const scales=el("div","world-scales");
      for (const [key,value] of Object.entries(d.scales)) {
        if (value) scales.append(element("span",scaleText(key,value)));
      }
      row.insertCell().append(scales.childElementCount?scales:"中性");
      const gifts=el("div","world-blesses");
      for (const b of d.blessings) {
        const badge=element("span",(labels[b.id] || b.name)+(b.count>1?" ×"+b.count:""));
        badge.title=b.name+" · #"+b.id;
        if (orb[b.path]) badge.style.setProperty("--stone",getComputedStyle(orb[b.path]).getPropertyValue("--stone"));
        gifts.append(badge);
      }
      row.insertCell().append(gifts.childElementCount?gifts:"—");
    }
    return table;
  }
  function show(nations,locate=false) {
    selected=nations;
    dialog.classList.toggle("show-world",!selected.length);
    if (selected.length) {
      options(partner,records.filter(n=>n!==selected[0]).map(n=>[n,nationName(n)+" · #"+n]),"选择另一国对照");
      if (selected.length>1) partner.value=selected[1];
    }
    id("god-count").textContent=visible.length+" / "+records.length+" 国";
    detail.classList.toggle("paired",selected.length>1);
    detail.replaceChildren(...(selected.length?selected.map(sheet):[world()]));
    detail.scrollTop=0;
    detail.scrollLeft=0;
    for (const b of shortcuts.children) b.setAttribute("aria-pressed",String(b.value===selected.join(",")));
    for (const b of list.querySelectorAll("button")) {
      const active=selected.includes(+b.value);
      b.setAttribute("aria-pressed",String(active));
      if (active && locate && selected.length===1) b.scrollIntoView({block:"nearest"});
    }
  }
  function draw(locate=false) {
    const filter=search.value.trim().toLowerCase();
    list.replaceChildren();
    visible=[];
    for (const n of records) {
      const d=info.designs[n] || {}, u=d.entity;
      const text=[nationName(n),"#"+n,d.god,d.title,u?.name,u?.chassis,
        ...(d.blessings||[]).flatMap(b=>[b.name,labels[b.id],"#"+b.id])];
      if (/^#\d+$/.test(filter) ? "#"+n!==filter : !text.join(" ").toLowerCase().includes(filter)) continue;
      const b=element("button");
      b.value=n;
      const label=element("span",nationName(n));
      label.append(element("small",d.god || "—"));
      b.append(flag(n),label,element("small","#"+n));
      b.onclick=()=>show([n]);
      list.append(b);
      visible.push(n);
    }
    if (!visible.length) {
      detail.replaceChildren(el("p","hint","没有匹配的记录"));
      id("god-count").textContent="0 / "+records.length+" 国";
      return;
    }
    show(selected.every(n=>visible.includes(n))?selected:[visible[0]],locate);
  }
  id("close-gods").onclick=()=>dialog.close();
  partner.onchange=()=>{
    search.value="";
    selected=partner.value?[selected[0],+partner.value]:[selected[0]];
    draw(true);
  };
  search.oninput=()=>draw();
  function open(nation) {
    if (!info || dialog.open) return;
    records=info.participants;
    if (!records.length) return;
    selected=records.includes(nation)?[nation]:[];
    lastWorld=null;
    search.value="";
    id("gods-turn").textContent=info.game+" · 第 "+info.turn+" 回合 · "+records.length+" 国";
    shortcuts.replaceChildren();
    const both=[];
    function shortcut(label,nations,cls) {
      const b=el("button",cls,label);
      b.value=nations.join(",");
      b.onclick=()=>{
        const back=!nations.length && selected.length && lastWorld;
        search.value=back?.filter || "";
        selected=nations;
        draw(true);
        if (back) {
          detail.scrollTop=back.top;
          detail.scrollLeft=back.left;
        }
        lastWorld=null;
      };
      shortcuts.append(b);
    }
    shortcut("诸国一览",[]);
    for (const [side,army] of Object.entries(armies)) {
      if (sideInfo(side)!==info) continue;
      const n=+army.nation.value;
      if (!records.includes(n) || both.includes(n)) continue;
      both.push(n);
      shortcut(army.label+" · "+nationName(n),[n],side);
    }
    if (both.length===2) shortcut("双方对照",both);
    dialog.showModal();
    draw(true);
  }
  id("open-gods").onclick=()=>open();
  return open;
})();
