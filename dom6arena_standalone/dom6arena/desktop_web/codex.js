"use strict";

// A shared read-only catalogue. An id from a save is a type id, never a unit uid.
const Codex = (() => {
  const dlg=id("codex-dialog"), tip=id("cx-tip"), list=id("cx-list"), entry=id("cx-entry");
  const query=id("cx-query"), category=id("cx-category"), path=id("cx-path"), scope=id("cx-scope");
  const elements={F:"火",A:"气",W:"水",E:"土",S:"星",D:"死亡",N:"自然",G:"幻",B:"血",H:"神圣"};
  const categories={god:"神躯",sacred:"神圣单位",leader:"可招募指挥官",summoned:"召唤物",mage:"有固定魔法道",random:"有随机魔法道"};
  const oddsFormat=new Intl.NumberFormat("zh-CN",{style:"percent",maximumFractionDigits:4});
  const schoolNames={...Object.values(schools),7:"神术","-1":"特殊效果"};
  const colors=Object.fromEntries([...document.querySelectorAll("#constellations .path-star")].map(o=>
    [o.dataset.path,getComputedStyle(o).getPropertyValue("--stone")]));
  const aliases={"Myrmecoleon":"蚁狮 蚁狮神","Water Elemental":"水元素","Summon Water Elemental":"召唤水元素",
    "Rain":"下雨 降雨","Howl":"狼嚎 嚎叫","Communion Slave":"共鸣奴隶 奴隶法师","Communion Master":"共鸣主人 共鸣主导 大师",
    "Sabbath Slave":"巫宴奴隶","Sabbath Master":"巫宴主人","Chorus Slave":"合唱奴隶","Chorus Master":"合唱主人",
    "Dragon Helmet":"龙头盔 龙盔","Flame Helmet":"火焰盔 火头盔","Burning Pearl":"燃烧珍珠",
    "Armor of the Five Elements":"五行甲","Ring of Regeneration":"再生戒指","Starshine Skullcap":"星帽",
    "King of the Deep":"深海之王","Sea King":"海王","Fireball":"火球术","Frost Father":"霜父","Great Seer of the Deeps":"深海先知",
    "Brine Bull":"盐水公牛 海牛","Summon Brine Bulls":"召唤盐水公牛 召唤海牛"};
  const kinds=["unit","spell","relic","site"];
  const node=(tag,cls,text)=>{
    const e=element(tag,text);
    if (cls) e.className=cls;
    return e;
  };
  function icon(symbol) {
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
    const use=document.createElementNS(svg.namespaceURI,"use");
    use.setAttribute("href","#"+symbol);
    svg.classList.add("icon");
    svg.append(use);
    return svg;
  }
  const primary=u=>Object.keys(u.paths)[0];
  const tint=u=>colors[primary(u)] || "#e7c07b";
  const pathText=u=>Object.entries(u.paths).map(([k,v])=>k+v).join(" ");
  const school=u=>schoolNames[u.school]+(u.school>=0 && u.school<7?" "+u.level:"");
  const spellKind=u=>u.ritual?"仪式":u.school===-1?"特殊":"战斗法术";
  const subject=u=>u.kind==="site"?SiteBook.subject(u):u.kind==="relic"?Armory.subject(u):u.unknown?"存档记录 · 图鉴未收录":u.school==null ? [u.god?"神躯":"",u.sacred?"神圣":"",u.leader?"指挥官":"",
    u.summoned?"召唤物":""].filter(Boolean).join(" · ") || "单位" : school(u)+" · "+spellKind(u);
  const pic=(u,frame="1")=>"codex?kind=sprite&id="+u.id+"&frame="+frame;
  const makeMaps=()=>Object.fromEntries(kinds.map(k=>[k,new Map()]));
  const byId=makeMaps(), byName=makeMaps();
  const books={}, cache=new Map();
  let db, loading;
  async function load() {
    if (db) return db;
    if (!loading) loading=api("codex",{kind:"index"}).then(data=>{
      for (const kind of kinds) {
        for (const u of data[kind]) {
          u.kind=kind;
          const lower=u.name.toLowerCase();
          u.find=[lower,aliases[u.name],pathText(u),subject(u),Armory.traitSearch(u.fields)].join(" ").toLowerCase();
          if (kind==="site") u.find+=" "+SiteBook.keywords(u,byId.unit,data.nations);
          byId[kind].set(u.id,u);
          if (!byName[kind].has(lower)) byName[kind].set(lower,[]);
          byName[kind].get(lower).push(u);
        }
        books[kind]=data[kind].sort((a,b)=>a.name.localeCompare(b.name,"en")||a.id-b.id);
      }
      id("cx-version").textContent=data.snapshot ?
        "游戏快照 · "+new Date(data.snapshot).toLocaleDateString("zh-CN") :
        "Inspector "+data.version+(data.supplement?" · 本机补录":"");
      db=data;
      return data;
    }).finally(()=>loading=null);
    return loading;
  }
  const spellName=n=>byId.spell.get(+n)?.name || "#"+n;
  async function read(u) {
    if (u.unknown || u.kind==="site") return u;
    const key=u.kind+u.id;
    if (!cache.has(key)) {
      if (cache.size>100) cache.delete(cache.keys().next().value);
      cache.set(key,api("codex",{kind:u.kind,id:u.id}).then(detail=>({...detail,kind:u.kind}))
        .catch(e=>{cache.delete(key);throw e;}));
    }
    return cache.get(key);
  }
  function sigil(u,large=false) {
    if (u.kind==="site") return SiteBook.image(u.id,large);
    if (u.kind==="relic") {
      const img=miniature("item",u.id);
      img.className="cx-pixel cx-relic-pic";
      if (large) img.loading="eager";
      return img;
    }
    if (u.sprite) {
      const img=node("img","cx-pixel");
      img.alt=u.name;
      img.src=pic(u);
      if (!large) img.loading="lazy";
      return img;
    }
    const frame=Armory.pathFrame(primary(u));
    return frame>=0?Armory.emblem(frame):icon(u.school===7?"crown":"codex-seal");
  }
  function portrait(u,full=false) {
    const toggle=full && u.frames?.length>1;
    const ring=node(toggle?"button":"span","cx-portrait");
    ring.style.setProperty("--glow",tint(u));
    const image=sigil(u,full);
    ring.append(image);
    if (toggle) {
      const label=element("small");
      let i=0;
      const refresh=()=>{
        label.textContent=({1:"待机",2:"攻击",rider_1:"骑手",rider_2:"骑手攻击"})[u.frames[i]]+"　↻";
        image.src=pic(u,u.frames[i]);
      };
      ring.title="切换姿态";
      ring.append(label);
      ring.onclick=()=>{i=(i+1)%u.frames.length;refresh();};
      refresh();
    }
    return ring;
  }
  function unitPortrait(id,name) {
    const u = byId.unit.get(id);
    return u?.sprite && u.name === name ? portrait(u) : null;
  }
  function pathBadge(k,level) {
    const frame=Armory.pathFrame(k), name=elements[k]||k;
    const token=node(level==null?"span":"b","cx-path",level==null?name:frame>=0?String(level):k+level);
    token.style.color=colors[k]||"var(--pale)";
    token.title=level==null?name+" · "+k:name+" "+level+" 级 · "+k+level;
    if (level!=null) token.setAttribute("aria-label",token.title);
    if (frame>=0) token.prepend(Armory.emblem(frame));
    return token;
  }
  function paths(u) {
    const box=node("span","cx-runes");
    for (const [k,v] of Object.entries(u.paths)) box.append(pathBadge(k,v));
    return box;
  }
  function miniature(kind,key) {
    const img=node("img","cx-mini");
    img.alt="";
    img.loading="lazy";
    img.onerror=()=>img.remove();
    img.src="codex?kind="+kind+"&id="+(kind==="item"?key:Object.keys(elements).indexOf(key));
    return img;
  }
  function randomMagic(u,compact) {
    const box=node("div","cx-picks");
    for (const {paths:pool,rolls,chance,levels} of u.picks) {
      const row=node("div","cx-draw"), choices=node("div","cx-pool");
      for (const k of pool) choices.append(pathBadge(k));
      const times=rolls>1?"独立抽取 "+rolls+" 次":"";
      const probability=oddsFormat.format(chance/(100*pool.length));
      const result=(pool.length>1?"随机一道 ":"")+"+"+levels;
      const notes=[times,pool.length>1?(rolls>1?"每次各 ":"各 ")+probability:"",
        chance<100 && !compact?(rolls>1?"每次落空 ":"落空 ")+(100-chance)+"%":""].filter(Boolean);
      row.append(node("b","cx-chance",chance+"%"),choices,node("strong","cx-gain",result));
      if (notes.length) row.append(element("small",notes.join(" · ")));
      box.append(row);
    }
    if (!compact) {
      const more=node("details","cx-odds");
      more.append(element("summary","各道等级概率"));
      for (const [k,dist] of Object.entries(u.odds)) {
        const row=node("div","cx-levels");
        row.append(pathBadge(k));
        for (const [level,p] of Object.entries(dist)) {
          const value=element("span");
          value.append(element("b",k+level),document.createTextNode(oddsFormat.format(p)));
          row.append(value);
        }
        more.append(row);
      }
      box.append(more);
    }
    return box;
  }
  function known(u) {
    const rec=info?.research?.[info.nation];
    if (!rec?.spells || u.school===-1) return "";
    return info.game+" · 第 "+info.turn+" 回合 · "+(info.nations[info.nation]||"本国")+
      (rec.spells.includes(u.id)?" 已记录":" 法术表未列出");
  }
  function range(raw,key,level) {
    if (key==="area" && +raw.area_battlefield_pct) return raw.area_battlefield_pct+"% 战场";
    const step=+raw[key+"_per_level"]%10;
    return (+raw[key+"_base"]+step*level)+(step?" + "+step+"/级":"");
  }
  function stats(u,short) {
    const r=u.raw, grid=node("div","cx-stats");
    const fields=[["学派",school(u)],[u.school===6?"血奴":"宝石",r.gemcost]];
    if (!u.ritual) {
      const fatigue=+r.fatiguecost+100*(+r.gemcost);
      fields.push(["疲劳",fatigue],["精准",r.precision],
        ["射程",range(r,"range",+r.pathlevel1)],["范围",+r.effect_number===81?"全场":range(r,"area",+r.pathlevel1)]);
    }
    if (!short && +r.effects_count>0 && +r.effects_count<500) fields.push(["效果次数",+r.effects_count]);
    if (!short && +r.duration>0) fields.push(["持续",r.duration]);
    for (const [title,value] of fields) {
      const cell=element("div");
      cell.append(element("small",title),element("strong",value??"—"));
      grid.append(cell);
    }
    return grid;
  }
  function chips(items) {
    const box=node("div","cx-badges");
    for (const item of items) box.append(typeof item==="string"?element("span",item):item);
    return box;
  }
  function links(kind,ids) {
    const targets=ids.map(n=>byId[kind].get(+n)).filter(Boolean);
    return targets.map(u=>link(kind,u.id,u.name,u.name));
  }
  function section(page,title,content) {
    if (content && (content.textContent || content.children.length)) {
      page.append(node("h4","cx-label",title),content);
    }
  }
  function recruitment(u,brief=false) {
    const cost=u.recruitment;
    if (!cost) return null;
    const line=node("span","cx-recruit");
    const prices=Object.entries(cost.prices);
    function amount(cls,value,unit,hint) {
      const part=node("span",cls,value+(brief?"":" "+unit));
      part.prepend(element("i"));
      part.title=hint;
      part.setAttribute("aria-label",value+" "+unit+"，"+hint);
      line.append(part);
    }
    for (const [role,[gold,basis]] of prices) {
      const job=role==="commander"?"指挥官":"士兵";
      const automatic=basis==="automatic";
      const source=cost.inferred?"模板参考价":automatic?"自动定价":"固定价格";
      if (!brief && (cost.inferred || prices.length>1 || !u.leader))
        line.append(element("small",cost.inferred?"参考价 · "+job:job+"招募"));
      amount("cx-money",(automatic || cost.inferred?"≈":"")+gold,"金币",job+" · "+source);
    }
    if (cost.resources!=null) {
      const mount=cost.mount?"，含坐骑 "+cost.mount+" 资源":"";
      amount("cx-metal",cost.resources,"资源","按基础消耗、资源体型和默认装备估算"+mount);
    }
    return line;
  }
  function showDetails(u,compact=false) {
    const page=node("article","cx-page cx-"+u.kind+(compact?" cx-compact":""));
    page.style.setProperty("--glow",tint(u));
    const head=node("div","cx-head"), names=element("div");
    names.append(node("small","cx-eyebrow",subject(u)+"　·　#"+u.id+(u.local && !db.snapshot?"　·　本机校订":"")),element("h3",u.name));
    if (primary(u) && !(u.kind==="relic" && u.level>9)) names.append(paths(u));
    const r=u.raw;
    if (u.kind==="unit") {
      const cost=recruitment(u);
      if (cost) names.append(cost);
    } else if (u.kind==="spell" && known(u)) names.append(node("div","cx-cost",known(u)));
    head.append(portrait(u,!compact),names);
    page.append(head);
    if (u.unknown) return page;
    if (u.kind==="site") {
      SiteBook.details(page,u,compact,byId.unit,db.nations,section,chips);
      if (!compact) {
        const siblings=byName.site.get(u.name.toLowerCase()).filter(s=>s.id!==u.id);
        section(page,"同名地点",chips(siblings.map(s=>link("site",s.id,s.name,
          "#"+s.id+" · "+(s.nations.map(n=>db.nations[n]).join(" / ") || subject(s))))));
      }
      return page;
    }
    if (u.kind==="unit") page.append(Armory.stats(u,compact));
    else if (u.kind==="relic") page.append(Armory.forge(u,compact,db,byName.spell));
    else page.append(stats(u,compact));
    if (u.kind==="unit") {
      const modified=info?.modified_units?.[u.id];
      if (modified) {
        const line=node("p","cx-mod","当前 Mod · "+modified.name+"　生命 "+modified.hp);
        line.append(paths({paths:Object.fromEntries(Object.entries(modified.paths).filter(([,v])=>v))}));
        page.append(line);
      }
      const badges=Armory.tags(u,compact,byId);
      if (badges.childElementCount) page.append(badges);
      if (u.picks?.length) section(page,"随机魔法道",randomMagic(u,compact));
    }
    if (compact) {
      if (u.description) page.append(node("p","cx-lore",u.description));
      return page;
    }
    if (u.kind!=="spell") page.append(Armory.equipment(u));
    else if (u.effect) page.append(node("p","cx-effect",u.effect));
    if (u.description) section(page,({unit:"传记",relic:"物品说明",spell:"法术说明"})[u.kind],node("p","cx-lore",u.description));
    if (u.notes) page.append(node("p","cx-notes",u.notes));
    if (u.kind==="unit") {
      const gods=[];
      for (const [country,god] of Object.entries(info?.designs || {})) {
        const e=god.entity;
        if (!e || (e.base || e.type)!==u.id || (e.chassis || e.name)!==u.name) continue;
        const row=node("div","cx-incarnation");
        row.append(element("span",(info.nations[country]||"#"+country)+" · "+god.god));
        if (e.paths) row.append(paths({paths:Object.fromEntries(Object.entries(e.paths).filter(([,v])=>v))}));
        gods.push(row);
      }
      if (gods.length) {
        const live=element("div");
        live.append(...gods);
        section(page,info.game+" · 第 "+info.turn+" 回合神祇",live);
      }
      section(page,"召唤来源",chips(links("spell",u.summonedBy)));
      const forms=byName.unit.get(u.name.toLowerCase()).filter(d=>d.id!==u.id);
      if (forms.length) section(page,"同名形态",chips(forms.map(f=>link("unit",f.id,f.name,"#"+f.id+" · "+f.hp+" 生命"))));
    } else if (u.kind==="spell") {
      section(page,"召唤单位",chips(links("unit",u.summons)));
      if (+r.next_spell>0) section(page,"后续效果",chips(links("spell",[r.next_spell])));
    }
    if (u.nations.length) section(page,u.kind==="unit"?"招募国家":"限定国家",chips(u.nations.map(n=>{
      const badge=element("span",(db.nations[n] || "国家")+" · #"+n);
      if (flagNations.has(n)) {
        const img=element("img");img.alt="";img.src="flags/"+n+".png";badge.prepend(img);
      }
      return badge;
    })));
    const extra=node("details","cx-raw");
    extra.append(element("summary","原始字段　·　"+(db.snapshot?"游戏快照":u.local?"本机校订":"Inspector "+db.version)));
    extra.append(chips(Object.entries(r).filter(([,v])=>v).map(([k,v])=>k+"  "+v)));
    page.append(extra);
    return page;
  }

  const perPage=36, history=[];
  let kind="unit", selected, results=[], currentPage=0, sequence=0;
  // A newer save may include spells beyond this edition of Inspector.
  const missingSpells=new Map();
  function filters(k) {
    kind=k;
    for (const tab of kinds) id("cx-"+tab).setAttribute("aria-pressed",String(kind===tab));
    query.value="";
    query.placeholder=k==="site"?"搜索地点、编号、地形、产出或可招募单位":"搜索名称、编号、特质或魔法道";
    options(path,Object.entries(elements).map(([k,v])=>[k,v+" · "+k]),"全部魔法道");
    if (k==="unit") {
      options(category,Object.entries(categories),"单位分类");
      const countries=Object.entries(db.nations).map(([n,title])=>[n,title+" · #"+n]);
      if (info?.designs) countries.unshift(["gods","本局神躯"]);
      options(scope,countries,"招募国家");
    } else if (k==="site") {
      SiteBook.filters(category,scope);
    } else if (k==="relic") {
      options(category,Object.entries(Armory.slots),"物品类型");
      options(scope,[...[1,3,5,7,9].map(n=>[n,Armory.levelName(n)]),["rare","不可锻造"]],"锻造等级");
    } else {
      missingSpells.clear();
      for (const n of info?.research?.[info.nation]?.spells || []) {
        if (!byId.spell.has(n)) missingSpells.set(n,{kind:"spell",id:n,unknown:true,
          name:"法术 #"+n,paths:{},nations:[],find:"未收录 #"+n});
      }
      options(category,Object.entries(schoolNames),"全部学派");
      const modes=[["battle","战斗法术"],["ritual","仪式法术"],["national","国家法术"]];
      if (info?.research?.[info.nation]?.spells) modes.unshift(["known","本回合已记录"]);
      options(scope,modes,"全部法术");
    }
  }
  function matches(u) {
    const c=category.value, s=scope.value;
    if (u.unknown) return !c && !path.value && (!s || s==="known");
    const fixed=Object.hasOwn(u.paths,path.value);
    const random=u.picks?.some(group=>!path.value || group.paths.includes(path.value));
    if (path.value && !fixed && !random) return false;
    if (kind==="unit") {
      if (c==="mage" && !(path.value?fixed:primary(u))) return false;
      if (c==="random" && !random) return false;
      if (c && c!=="mage" && c!=="random" && !u[c]) return false;
      if (s==="gods") return Object.values(info.designs).some(d=>(d.entity?.base || d.entity?.type)===u.id);
      return !s || u.nations.includes(+s);
    }
    if (kind==="site") return SiteBook.matches(u,c,s);
    if (kind==="relic") return (!c || c===u.type) && (!s || (s==="rare"?u.level>9:+s===u.level));
    if (c && +c!==u.school) return false;
    if (s==="known") return info?.research?.[info.nation]?.spells?.includes(u.id);
    if (s==="battle") return !u.ritual && u.school!==-1;
    if (s==="ritual") return u.ritual;
    return s!=="national" || u.nations.length>0;
  }
  function renderList() {
    const start=currentPage*perPage;
    list.replaceChildren();
    for (const u of results.slice(start,start+perPage)) {
      const btn=node("button","cx-result");
      btn.value=u.id;
      const desc=element("span");
      const sub=element("small",u.kind==="unit"?"生命 "+u.hp+"　体型 "+u.size+(u.god?"　神躯":""):subject(u));
      if (u.picks?.length) sub.append(node("span","cx-random-mark","随机道系"));
      desc.append(element("strong",u.name),sub);
      const cost=recruitment(u,true);
      if (cost) desc.append(cost);
      const tail=node("span","cx-index");
      tail.append(element("small","#"+u.id));
      if (u.kind!=="relic" || u.level<=9) tail.append(paths(u));
      btn.append(portrait(u),desc,tail);
      btn.onclick=()=>choose(u);
      list.append(btn);
    }
    list.scrollTop=0;
    list.scrollLeft=0;
    id("cx-prev").disabled=!start;
    id("cx-next").disabled=start+perPage>=results.length;
    id("cx-count").textContent=results.length?(start+1)+"–"+Math.min(start+perPage,results.length)+" / "+number.format(results.length):"0 条";
  }
  async function choose(u) {
    dismiss();
    const seq=++sequence;
    selected=u;
    for (const b of list.children) b.setAttribute("aria-pressed",String(+b.value===u?.id));
    entry.scrollTop=0;
    if (!u) {
      entry.replaceChildren(node("p","cx-empty","没有符合条件的条目"));
      return;
    }
    try {
      const detail=await read(u);
      if (seq===sequence) entry.replaceChildren(showDetails(detail));
    } catch (err) {
      if (seq===sequence) entry.replaceChildren(node("p","cx-empty",err.message));
    }
  }
  function search(preferred=null) {
    const term=query.value.trim().toLowerCase(), numeric=/^#?\d+$/.test(term);
    const find=term.split(/\s+/);
    const records=kind==="spell" && missingSpells.size?[...books.spell,...missingSpells.values()]:books[kind];
    results=records.filter(u=>matches(u) && (numeric ? u.id===+term.replace("#","") :
      (term || !["...","xxx","Nothing",""].includes(u.name)) && find.every(word=>u.find.includes(word))));
    if (term && !numeric) {
      const score=u=>u.name.toLowerCase()===term?0:u.name.toLowerCase().startsWith(term)?1:2;
      results.sort((a,b)=>score(a)-score(b));
    }
    const index=results.indexOf(preferred);
    currentPage=Math.max(0,Math.floor(index/perPage));
    renderList();
    const ready=choose(index>=0?preferred:results[0]);
    if (index>=0) list.querySelector('[aria-pressed="true"]')?.scrollIntoView({block:"center",inline:"center"});
    return ready;
  }
  id("cx-back").onclick=async()=>{
    const prev=history.pop();
    if (!prev) return;
    filters(prev.kind);
    query.value=prev.q; category.value=prev.c; path.value=prev.p; scope.value=prev.s;
    const ready=search(prev.selected);
    list.scrollTop=prev.top;
    id("cx-back").disabled=!history.length;
    await ready;
    if (selected===prev.selected) entry.scrollTop=prev.detail;
  };
  function turn(by) {
    currentPage+=by;
    renderList();
    choose(results[currentPage*perPage]);
  }
  id("cx-prev").onclick=()=>turn(-1);
  id("cx-next").onclick=()=>turn(1);
  query.oninput=()=>search();
  for (const s of [category,scope,path]) s.onchange=()=>search();
  function reset(k) {
    if (!db) return;
    filters(k);
    search();
  }
  id("cx-reset").onclick=()=>reset(kind);
  for (const k of kinds) id("cx-"+k).onclick=()=>reset(k);
  id("cx-close").onclick=()=>dlg.close();
  id("open-codex").onclick=()=>open();
  async function open(ref=null) {
    dismiss();
    if (!dlg.open) {
      history.length=0;
      id("cx-back").disabled=true;
      dlg.showModal();
    } else if (selected) {
      history.push({kind,selected,q:query.value,c:category.value,p:path.value,s:scope.value,
        top:list.scrollTop,detail:entry.scrollTop});
      id("cx-back").disabled=false;
    }
    try {
      await load();
      if (!dlg.open) return;
      filters(ref?.kind || "unit");
      if (ref) {
        const found=resolve(ref);
        query.value=found.length===1?"#"+found[0].id:ref.name;
        search(found[0]);
        if (!found.length) {
          ++sequence;
          entry.replaceChildren(node("p","cx-empty",ref.name+" · 原版图鉴未收录或版本不符"));
        }
        entry.focus({preventScroll:true});
      } else {
        const own=info?.designs?.[info.nation]?.entity;
        const first=own && byId.unit.get(own.base || own.type);
        search(first?.name===(own?.chassis || own?.name)?first:null);
        query.focus();
      }
    } catch (error) {
      entry.replaceChildren(node("p","cx-empty",error.message));
    }
  }
  // Join by verified type or spell id. A name alone can describe several forms.
  function resolve(ref) {
    const key=ref.name?.trim().toLowerCase();
    if (ref.num!=null) {
      const u=byId[ref.kind].get(+ref.num) || (ref.kind==="spell" && missingSpells.get(+ref.num));
      if (!u || (!u.unknown && key && !key.startsWith("#") && u.name.toLowerCase()!==key)) return [];
      return [u];
    }
    return byName[ref.kind].get(key) || [];
  }
  function link(kind,num,name,text) {
    const a=node("span","cx-link",text ?? name);
    a.dataset.kind=kind;
    if (num!=null) a.dataset.num=num;
    a.dataset.name=name || "";
    a.setAttribute("role","button");
    a.setAttribute("aria-haspopup","dialog");
    a.tabIndex=0;
    return a;
  }
  // Never substitute a different unit if a mod reused its type number.
  function withUnitSprite(a,num,name) {
    if (!num || !name) return a;
    const draw=()=>{
      const u=byId.unit.get(+num);
      if (!u?.sprite || u.name !== name) return;
      const img=node("img","cx-unit-sprite");
      img.alt="";
      img.loading="lazy";
      img.decoding="async";
      img.onerror=()=>img.remove();
      img.src=pic(u);
      a.prepend(img);
    };
    if (db) draw();
    else load().then(draw).catch(()=>{});
    return a;
  }
  function unit(num,name,text) {
    return withUnitSprite(link("unit",num,name,text),num,name);
  }
  function spell(n,name) {
    if (name && /^#\d+$/.test(name)) n=+name.slice(1);
    const label=name && !name.startsWith("#")?name:spellName(n);
    const el=link("spell",n,label,label);
    if (label.startsWith("#")) load().then(()=>{
      if (el.isConnected) el.textContent=el.dataset.name=spellName(n);
    }).catch(()=>{});
    return el;
  }
  function orders(numbers,names=[]) {
    const runs=[];
    for (let i=0;i<Math.max(numbers.length,names.length);i++) {
      const n=numbers[i], name=names[i], last=runs.at(-1);
      if (last && last.n===n && last.name===name) last.count++;
      else runs.push({n,name,count:1});
    }
    const out=document.createDocumentFragment();
    runs.forEach(({n,name,count},i)=>{
      if (i) out.append(" › ");
      out.append(spell(n,name));
      if (count>1) out.append(" ×"+count);
    });
    return out;
  }
  let target=null,timer;
  function dismiss() {
    clearTimeout(timer);
    target=null;
    if (tip.hidePopover && tip.matches(":popover-open")) tip.hidePopover();
    tip.classList.remove("cx-visible");
  }
  function position(anchor) {
    const r=anchor.getBoundingClientRect(), w=tip.offsetWidth, h=tip.offsetHeight;
    const x=r.right+w+22<innerWidth?r.right+12:r.left>w+22?r.left-w-12:r.left;
    const y=x===r.left?(r.bottom+h+20<innerHeight?r.bottom+10:r.top-h-10):r.top-30;
    tip.style.left=Math.max(8,Math.min(x,innerWidth-w-12))+"px";
    tip.style.top=Math.max(8,Math.min(y,innerHeight-h-10))+"px";
  }
  function present(anchor,panel) {
    if (target!==anchor || !anchor.isConnected) return;
    tip.replaceChildren(panel);
    tip.classList.add("cx-visible");
    if (tip.showPopover) tip.showPopover();
    else (anchor.closest("dialog") || document.body).append(tip);
    position(anchor);
  }
  function traitCard(anchor) {
    const panel=node("article","cx-trait-card"), head=element("header");
    const symbol=anchor.querySelector(".cx-emblem"), title=element("div");
    if (symbol) head.append(symbol.cloneNode(false));
    title.append(element("strong",anchor.dataset.caption),element("span",anchor.dataset.name));
    head.append(title);
    const content=element("p",anchor.getAttribute("aria-description"));
    content.lang="en";
    panel.append(head,content,element("small",anchor.dataset.field));
    return panel;
  }
  function hover(anchor) {
    if (!anchor || target===anchor) return;
    dismiss();
    target=anchor;
    timer=setTimeout(async()=>{
      try {
        if (anchor.dataset.trait) {
          present(anchor,traitCard(anchor));
          return;
        }
        if (anchor.dataset.item) {
          const {item,slot,name}=anchor.dataset;
          const panel=node("article","cx-page cx-item-card"), head=node("div","bar");
          const title=element("div");
          title.append(node("small","cx-eyebrow",slot),element("h3",name));
          head.append(miniature("item",item),title);
          const note=anchor.getAttribute("aria-description");
          panel.append(head,node("p","cx-lore",note));
          present(anchor,panel);
          return;
        }
        await load();
        const found=resolve(anchor.dataset);
        if (!found.length) return;
        let panel;
        if (found.length===1) panel=showDetails(await read(found[0]),true);
        else {
          panel=node("div","cx-candidates");
          panel.append(element("h3",found[0].name),element("small","同名条目 · "+found.length));
          for (const u of found.slice(0,8)) {
            const row=node("div","bar");
            row.append(portrait(u),element("span","#"+u.id+"　"+(u.kind==="unit"?"生命 "+u.hp+" · 体型 "+u.size:subject(u))));
            panel.append(row);
          }
        }
        present(anchor,panel);
      } catch { dismiss(); }
    },anchor.dataset.trait?130:220);
  }
  const ref=e=>e.target.closest?.(".cx-link");
  // A preview within a result button should not intercept its selection click.
  const preview=e=>e.target.closest?.(".cx-link,.cx-preview,.kit-item[data-item],.cx-trait[data-trait]");
  document.addEventListener("pointerover",e=>{if (e.pointerType!=="touch") hover(preview(e));});
  document.addEventListener("pointerout",e=>{if (target && e.pointerType!=="touch" && !target.contains(e.relatedTarget)) dismiss();});
  let touchTrait=null;
  document.addEventListener("pointerdown",e=>{
    const trait=preview(e);
    touchTrait=e.pointerType==="touch" && trait?.dataset.trait?trait:null;
    if (target?.dataset.trait && target!==trait) dismiss();
  });
  document.addEventListener("pointercancel",()=>{touchTrait=null;});
  document.addEventListener("focusin",e=>{if (preview(e)?.matches(":focus-visible,.kit-item")) hover(preview(e));});
  document.addEventListener("focusout",dismiss);
  document.addEventListener("scroll",dismiss,true);
  document.addEventListener("close",dismiss,true);
  window.addEventListener("resize",dismiss);
  document.addEventListener("keydown",e=>{
    if (e.key==="Escape" && target) { e.preventDefault(); dismiss(); }
    if (ref(e) && ["Enter"," "].includes(e.key)) {e.preventDefault();ref(e).click();}
  });
  document.addEventListener("click",e=>{
    // Wait until the previous field has blurred before opening a touch tip.
    const touched=touchTrait;
    touchTrait=null;
    if (touched && touched===preview(e)) {
      if (target===touched) dismiss();
      else hover(touched);
      return;
    }
    const a=ref(e);
    if (!a) return;
    e.preventDefault();
    e.stopPropagation();
    open(a.dataset);
  },true);
  load().catch(()=>{});
  return {link,unit,withUnitSprite,unitPortrait,spell,orders,spellName,paths,elements,miniature};
})();
