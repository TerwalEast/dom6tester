"use strict";

const TrackMetrics = (() => {
  // Names observed locally. A spell reported in this battle always takes precedence.
  const known = {659:"Fireball",661:"Rain",773:"Quicken Self",794:"Personal Ironskin",815:"Curse of Stones",
    826:"Cold Resistant Warriors",831:"Gift of Formlessness",837:"Maws of the Earth",838:"Ironskin",
    938:"Phoenix Power",948:"Summon Earthpower",1000:"Summon Water Elemental",1090:"Soldiers of Steel",
    1109:"Strength of Giants",1128:"Gift of the Serpent",1131:"Fire Shield",1139:"Gift of Giant Strength",
    1144:"Regeneration",1147:"Shroud of Bewilderment",1263:"Communion Master",1264:"Communion Slave",
    1274:"Battle Fury",1279:"Mind Burn"};
  const spellName = (id, names=known) => names[id] || (typeof Codex==="undefined"?"#"+id:Codex.spellName(id));
  const communion = (spell,role) => ["Communion","Sabbath","Chorus"].some(s =>
    spell.toLowerCase() === (s+" "+role).toLowerCase());
  // Calculations below use unit appearances for individual rates, and accepted
  // battles for event splits. Unknown observations never become negative events.
  const lost=u=>["dead","lost"].includes(u.state);
  const alive=u=>["alive","retreated"].includes(u.state);
  const diedInBattle=u=>u.death && !u.death.after;
  const hasRound=u=>diedInBattle(u) && Number.isFinite(u.death.round);
  const win=r=>r.winner===r.player;
  const net=r=>r.sides[r.enemy].gold_loss-r.sides[r.player].gold_loss;
  const avg=xs=>xs.length?xs.reduce((a,b)=>a+b,0)/xs.length:null;
  const fmt=x=>x==null?"—":x.toLocaleString("zh-CN",{maximumFractionDigits:1});
  const signed=x=>x>0?"+"+fmt(x):fmt(x);
  const ratio=(a,b)=>b?fmt(a*100/b)+"%":"—";
  const rate=(a,b)=>b?ratio(a,b)+" · "+a+"/"+b:"—";
  const compareSpell=(name,id,text)=>text && [name.toLowerCase(),"#"+id,String(id)].includes(text.trim().toLowerCase());
  const spellMatch=(u,text)=>u.list.some(c=>compareSpell(c.name,c.id,text));
  const roleCast=(u,role)=>u.list.some(c=>communion(c.name,role));
  function scriptState(u) {
    if (!u.orders?.length || !u.log) return null;
    // Repeated slave orders can be a single entry into communion. Don't
    // classify the absence of extra cast lines as a death interrupt.
    if (u.orders.length>1 && u.orders.every(id=>id===u.orders[0]) &&
        communion(u.script[0],"slave") && u.list[0]?.id===u.orders[0] && u.list.length<u.orders.length)
      return "已施放共鸣";
    for (let i=0;i<u.orders.length;i++) {
      if (!u.list[i]) return u.incomplete?"不明":u.death?"阵亡前未完成":"未见后续";
      if (u.list[i].id!==u.orders[i]) return u.incomplete?"不明":"偏离";
    }
    return "吻合";
  }
  function observe(row,g) {
    const t=row.tracking;
    const names={...known,...t.spells}, units=[];
    let missing=0, mismatch=0;
    for (const src of g.sources) for (const i of src.ids) {
      const ref=[g.side,src.province,i].join(":"), u=t.units[ref];
      if (!u) {missing++;continue;}
      if (u.state==="unmatched") {mismatch++;continue;}
      const list=(u.casts||[]).map(([id,r])=>({id,name:spellName(id,names),r}));
      const member={...u,ref,list,log:t.log,incomplete:!!t.unlinked,script:(u.orders||[]).map(s=>spellName(s,names))};
      member.execution=scriptState(member);
      units.push(member);
    }
    const role=g.role || "all";
    const members=units.filter(u=>role==="all" || (role==="cast"?spellMatch(u,g.spell):roleCast(u,role)));
    const losses=members.filter(lost), saved=members.filter(alive), unknown=members.length-saved.length-losses.length;
    return {row,members,units,missing,mismatch,unknown,losses,saved,log:t.log,role,spell:g.spell,
      valid:!!members.length && !mismatch && (role==="all" || (t.log && !t.unlinked)),
      gold:losses.reduce((sum,u)=>sum+(u.gold??0),0)};
  }
  function stats(sample) {
    const members=sample.flatMap(d=>d.members), losses=members.filter(lost);
    const rounds=members.filter(hasRound).map(u=>u.death.round).sort((a,b)=>a-b);
    const n=rounds.length;
    const present=sample.filter(d=>d.members.length);
    const complete=sample.filter(d=>d.valid && !d.unknown);
    const wiped=complete.filter(d=>d.losses.length===d.members.length);
    const saved=members.filter(alive).length;
    const scripts=members.filter(u=>u.execution && !["不明","已施放共鸣"].includes(u.execution));
    const peaks=members.flatMap(u=>u.fatigue||[]).map(p=>p[1]);
    return {members,losses,rounds,scripts,complete,present,saved,wiped,known:saved+losses.length,
      median:n?avg([rounds[(n-1)>>1],rounds[n>>1]]):null,
      peak:peaks.length?peaks.reduce((a,b)=>Math.max(a,b)):null,
      priceMissing:losses.filter(u=>u.gold==null).length,
      gold:avg(complete.map(d=>d.gold)),meanLoss:avg(complete.map(d=>d.losses.length))};
  }
  function test(d,op,text) {
    if (!d) return null;
    if (op==="won") return win(d.row);
    if (op==="net") return net(d.row)>0;
    if (op==="present") return d.mismatch || (d.role!=="all" && (!d.log || d.row.tracking.unlinked))?null:!!d.members.length;
    // A negative spell test still has a denominator when a dynamic group
    // contains zero casters but its candidate commanders actually fought.
    if (op===d.role && ["cast","slave","master"].includes(op) &&
        (op!=="cast" || text.trim().toLowerCase()===d.spell.trim().toLowerCase())) {
      if (!d.units.length || !d.log) return null;
      return d.members.length?true:d.mismatch || d.row.tracking.unlinked?null:false;
    }
    if (!d.valid) return null;
    switch (op) {
      case "alive": return d.saved.length?true:d.unknown?null:false;
      case "loss": return d.losses.length?true:d.unknown?null:false;
      case "wipe": return d.saved.length?false:d.unknown?null:true;
      case "retreat": return d.saved.some(u=>u.state==="retreated")?true:d.unknown?null:false;
      case "fatigue":
        if (d.members.some(u=>u.death?.cause==="fatigue")) return true;
        return !d.log || d.unknown || d.losses.some(u=>!u.death || u.death.cause==="unknown")?null:false;
      case "early":
        if (d.members.some(u=>hasRound(u) && u.death.round<=Number(text))) return true;
        return d.unknown || d.losses.some(u=>!u.death || (!u.death.after && !hasRound(u)))?null:false;
      case "fraction": return d.unknown?null:100*d.losses.length>=Number(text)*d.members.length;
      case "script": return d.members.some(u=>u.execution==="吻合")?true:
        !d.log || !d.members.some(u=>u.execution) || d.members.some(u=>["不明","已施放共鸣"].includes(u.execution))?null:false;
      case "cast": case "slave": case "master":
        if (!d.log || (op==="cast" && !text.trim())) return null;
        if (d.members.some(u=>op==="cast"?spellMatch(u,text):roleCast(u,op))) return true;
        return d.row.tracking.unlinked?null:false;
      default: return null;
    }
  }
  return {spellName, communion, lost, alive, hasRound, win, net, avg, fmt, signed, ratio, rate, spellMatch, roleCast, observe, stats, test};
})();

if (typeof module !== "undefined") module.exports=TrackMetrics;
