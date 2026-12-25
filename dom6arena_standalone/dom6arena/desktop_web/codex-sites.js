"use strict";

// Read site effects in file order. The claim marker changes the scope of all
// following effects, and the same gem or unit can occur on both sides of it.
const SiteBook=(()=>{
  const paths="FAWESDNGBH", rank={0:"常见",1:"少见",2:"稀有",5:"非随机",11:"一级王座",12:"二级王座",13:"三级王座"};
  const terrain={1:"平原",2:"森林",4:"山地",8:"荒地",16:"农田",32:"海洋",64:"沿海",128:"沼泽",
    256:"深海",512:"洞穴",65536:"海藻林",131072:"浅海"};
  const scale=[["秩序","勤勉","炎热","生长","幸运","魔法"],["混乱","懒惰","寒冷","死亡","厄运","魔力衰竭"]];
  const troops={11:"可招募士兵",12:"可招募指挥官",29:"原属国士兵",30:"原属国指挥官",
    224:"省防士兵",231:"省防指挥官",374:"限定国家士兵",375:"限定国家指挥官"};
  const production={13:"省份收入",14:"资源",20:"补给",26:"招募点",383:"矿产金币",384:"矿产资源",659:"国库收入"};
  const percent={21:"疾病",24:"恐怖印记",57:"虚空之门",67:"神力打击亡灵",68:"圣火打击亡灵和恶魔",70:"治疗检定",
    71:"诅咒",192:"遗迹探险",382:"衰老减缓",711:"招募点加成",712:"指挥官招募点加成"};
  const bonuses={1000:"士气",1001:"攻击",1002:"防御",1003:"魔抗",1004:"濒死不倒（Undying）",1005:"生命",
    1006:"力量",1007:"抗火",1008:"抗寒",1009:"抗雷",1010:"抗毒",1011:"精力恢复",1012:"气盾",
    1013:"动物敬畏",1014:"敬畏",1015:"黑暗视觉",1016:"精准"};
  const categories={throne:"升天王座",home:"首都地点",unique:"唯一地点",gems:"宝石与血奴",
    recruit:"可招募单位",summon:"入内召唤",discount:"施法折扣",build:"建筑",income:"经济产出"};
  const pathName=p=>p==="B"?"血奴":Codex.elements[p]+"宝石";
  const signed=n=>n>0?"+"+n:String(n);
  const lands=u=>Object.keys(terrain).filter(k=>u.loc&k).map(k=>terrain[k]);
  const throne=u=>u.rarity>=11 && u.rarity<=13;
  const subject=u=>[u.nations.length?"首都地点":rank[u.rarity] || "魔法地点",
    (u.loc&16384) && !throne(u)?"唯一":"",u.level===0?"自动发现":u.path+u.level].filter(Boolean).join(" · ");
  function image(n,large=false) {
    const img=element("img");
    img.className="cx-pixel cx-site-pic";
    img.alt="";
    if (!large) img.loading="lazy";
    img.decoding="async";
    img.onerror=()=>img.remove();
    img.src="codex?kind=sitepic&id="+n;
    return img;
  }
  function filters(category,scope) {
    options(category,[...Object.entries(categories),...Object.entries(rank).filter(([k])=>+k<10)],"全部地点");
    options(scope,[[0,"自动发现"],[1,"搜索 1 级"],[2,"搜索 2 级"],[3,"搜索 3 级"],[4,"搜索 4 级"],
      [5,"等级 5 及以上"],...Object.entries(terrain).map(([k,v])=>["t"+k,v])],"等级或地形");
  }
  function matches(u,c,s) {
    if (s && !(s.startsWith("t") ? u.loc & +s.slice(1) : Math.min(5,u.level)===+s)) return false;
    if (!c) return true;
    if (c==="throne") return throne(u);
    if (c==="home") return !!u.nations.length;
    if (c==="unique") return !!(u.loc&16384);
    if (c in rank) return u.rarity===+c;
    return u.effects.some(([k])=>({gems:k>=1 && k<=9, recruit:[11,12,29,30,374,375].includes(k),
      summon:k>=550 && k<=559,discount:k>=60 && k<=66,build:k>=15 && k<=17,income:k in production})[c]);
  }
  function label(k,v,nations) {
    if (k in production) return production[k]+" "+signed(v);
    if (k in percent) return percent[k]+" "+v+"%";
    if (k in bonuses) return "祝福 · "+bonuses[k]+" "+signed(v)+([1012,1015].includes(k)?"%":"");
    if (k>=60 && k<=66) return Object.values(schools)[k-60]+"仪式"+(k===63?"与锻造":"")+"消耗降低 "+v+"%";
    if (k>=100 && k<=115 && scale[k%2][v])
      return scale[k%2][v]+" · 上限 "+(1+Math.floor((k-100)/2));
    if ((k===401 || k===402) && scale[k-401][v]) return scale[k-401][v]+" · 最低 3";
    if (k>=250 && k<=261) return (["元素","巫术","全系"][k-259] || Codex.elements[paths[k-250]])+
      "仪式范围 "+signed(v);
    if (k>=281 && k<=286) return "神域 · "+scale[+(v>0)][k-281]+" +"+Math.abs(v);
    return ({15:"发现时建造实验室",16:"发现时建造神庙",17:"发现时建造城堡 #"+v,
      19:"动乱 "+signed(-v),22:"入内经验 "+signed(v),27:"人口增长 "+signed(v)+"‰",
      42:"神域冲突 "+v,72:"远视 · "+v+" 回合",73:"远视范围 "+v,225:"省防倍率 "+v,
      262:"揭示"+({0:"世俗",3:"魔法",5:"神域",999:"全部"}[v] || "#"+v)+"得分图表",
      277:"每月神域检定 ×"+v,278:"王座组合 #"+v,291:"邪恶地点",292:"荒野守军",
      362:"仪式等级修正 "+signed(v),365:"神域内自动征召省防至 "+v,369:"每名祭司召回神祇等级 "+signed(v),
      373:"限定国家 · "+(nations[v] || "国家")+" #"+v,377:"限量招募 "+signed(v),
      397:"常春藤领主 "+signed(v),398:"尸人制造 "+signed(v),399:"巨龙大师 "+signed(v),
      630:"进出沙漠 · 无视护甲的火焰伤害 "+v,713:"衰老速度 "+signed(v)+"%",1020:"神圣单位 · 不老 "+v+"%"})[k];
  }
  const summon=k=>k>=550 && k<=559;
  function keywords(u,units,nations) {
    const fields=[Codex.elements[u.path],...lands(u),...u.nations.map(n=>nations[n])];
    for (const [k,v] of u.effects) {
      if (k>=1 && k<=9) fields.push(pathName(paths[k-1]));
      else if (troops[k] || summon(k)) fields.push(troops[k] || "入内召唤",units.get(v)?.name,"#"+v);
      else fields.push(label(k,v,nations));
    }
    return fields.join(" ").toLowerCase();
  }
  function details(page,u,compact,units,nations,section,chips) {
    const split=u.effects.findIndex(([k])=>k===276);
    const parts=split<0?[u.effects]:[u.effects.slice(0,split),u.effects.slice(split+1)];
    const body=element("div");
    body.className="cx-site-effects";
    for (const [index,part] of parts.entries()) {
      const benefits=[],recruits=[],extra=[];
      for (const [k,v] of part) {
        if (k>=1 && k<=9) {
          const p=paths[k-1], gem=element("span",pathName(p)+" "+signed(v)+" / 月");
          gem.className="cx-site-gem";
          gem.prepend(Codex.miniature("gem",p));
          benefits.push(gem);
        } else if (troops[k] || summon(k)) {
          const who=units.get(v), row=element("span");
          row.className="cx-site-troop";
          row.append(element("small",troops[k] || "入内召唤 ×"+(k===550?"1":"1–"+(k-549))),
            who?Codex.unit(v,who.name,who.name+" #"+v):"未收录单位 #"+v);
          recruits.push(row);
        } else {
          const effect=label(k,v,nations);
          if (effect) benefits.push(effect);
          else extra.push("未释义效果 #"+k+" · "+v);
        }
      }
      const results=[...benefits,...recruits,...extra];
      if (results.length) section(body,index?"宣称后生效":throne(u)?"基础效果":"产出与效果",chips(results));
    }
    if (!body.childElementCount) body.append(element("small","地点表没有列出固定效果。"));
    page.append(body);
    if (compact) return;
    const where=lands(u);
    if (u.loc&16384) where.unshift("唯一");
    section(page,"地形条件",chips(where.length?where:["未指定随机地形"]));
    if (u.nations.length)
      section(page,"开局所属国家",chips(u.nations.map(n=>(nations[n] || "国家")+" #"+n)));
    const raw=element("details");
    raw.className="cx-raw";
    raw.append(element("summary","原始字段 · 地点 #"+u.id),
      chips(["path "+u.path,"level "+u.level,"rarity "+u.rarity,"loc "+u.loc,
        "look "+u.look+(u.look<0?"（默认图样）":""),...u.effects.map(([k,v])=>"#"+k+" = "+v)]));
    page.append(raw);
  }
  return {subject,keywords,filters,matches,image,details};
})();
