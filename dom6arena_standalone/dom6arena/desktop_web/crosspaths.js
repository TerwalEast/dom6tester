"use strict";

// This ornament has no access to game orders or battle generation.
(() => {
  const root = document.getElementById("crosspaths");
  const get = name => root.querySelector("#" + name);
  const wheel = get("wheel");
  const names = {F:"火", A:"气", W:"水", E:"土", S:"星", D:"死", N:"自然", G:"幻", B:"血"};
  const paths = new Map();
  for (const [i,node] of [...wheel.querySelectorAll(".orb")].entries()) {
    const key = node.dataset.path;
    const r = key === "B" ? 0 : 146;
    const angle = i*Math.PI/4;
    const x = 200 + Math.sin(angle)*r, y = 200 - Math.cos(angle)*r;
    node.style.setProperty("--x", x/4 + "%");
    node.style.setProperty("--y", y/4 + "%");
    paths.set(key, { node, x, y, color:getComputedStyle(node).getPropertyValue("--stone").trim() });
  }

  // Unordered pairs. The sequence deliberately alternates the subject and palette.
  const themes = {
    ES:"陨铁", FN:"热病", EG:"水晶", FA:"无烟火", WD:"冥河", SG:"极光",
    BE:"渴血之土", AW:"暴雪", DG:"梦魇", EN:"盖亚", FS:"太阳", BG:"魅惑",
    WE:"水银", AD:"死风", NG:"仙径", FW:"强酸", BS:"虚空", AE:"白银",
    FD:"腐火", WG:"彩虹", BA:"疫风", SN:"疗愈", ED:"荒芜", FG:"炫光",
    WN:"植物", BD:"吸血鬼", AS:"天罚", FE:"熔岩", AG:"幻雾", DN:"尸藤",
    BW:"冰狱", SD:"灵视", AN:"毒雾", BF:"炼狱", WS:"深渊之眼", BN:"异种"
  };
  const designs = makeEngravings();
  const opening = ["FS","BA","WE","ED","FA","BE","BF","BW"];
  const order = opening.concat(Object.keys(themes).filter(key=>!opening.includes(key)));
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const play = get("path-play");
  let paused = reduced.matches, visible = true, inside = false, keyboard = false;
  let active = "", pinned = "", previous = "", timer, centerTimer;

  function highlight(a,b) {
    const pair = themes[a+b] ? a+b : b+a;
    if (!themes[pair] || pair === active) return;
    active = pair;
    root.dataset.pair = pair;
    const [first,last] = [...pair].map(key=>paths.get(key));
    root.style.setProperty("--first",first.color);
    root.style.setProperty("--last",last.color);
    const [light,shadow,particles,art] = designs[pair];
    root.style.setProperty("--aura",light);
    root.style.setProperty("--shade",shadow);
    // The SVG fragments come exclusively from the static drawings below.
    get("engraving").innerHTML = art;
    get("ether").setAttribute("class",particles);
    if (!reduced.matches) {
      get("engraving").getAnimations().forEach(anim=>anim.cancel());
      get("engraving").animate([{opacity:.25,scale:".85"},{opacity:1,scale:"1"}],{duration:360,easing:"ease-out"});
    }
    for (const [key,{node}] of paths) node.classList.toggle("active",pair.includes(key));
    const label = get("path-title-pair");
    label.firstElementChild.textContent = names[pair[0]];
    label.lastElementChild.textContent = names[pair[1]];
    get("aspect-name").textContent = themes[pair];
    // Bow diameters around Blood. Only a pairing with Blood touches the central node.
    const dx = last.x-first.x, dy = last.y-first.y;
    const length = Math.hypot(dx,dy);
    const bend = length>285 ? 142 : length>260 ? 0 : 17;
    const cx = (first.x+last.x)/2 - dy*bend/length;
    const cy = (first.y+last.y)/2 + dx*bend/length;
    get("link-curve").setAttribute("d",`M${first.x} ${first.y} Q${cx} ${cy} ${last.x} ${last.y}`);
    for (const [key,value] of Object.entries({x1:first.x,y1:first.y,x2:last.x,y2:last.y})) {
      get("thread").setAttribute(key,value);
    }
    if (!reduced.matches) {
      get("aspect-name").animate([{opacity:.35,translate:"0 4px"},{opacity:1,translate:"0"}],{duration:280});
    }
  }

  function step(direction) {
    const choices = pinned ? order.filter(pair=>pair.includes(pinned)) : order;
    highlight(...choices[(choices.indexOf(active)+direction+choices.length)%choices.length]);
  }
  function sync() {
    clearTimeout(timer);
    const held = inside || keyboard || !!pinned || !visible || document.hidden;
    root.classList.toggle("held",held);
    root.classList.toggle("paused",paused || !!pinned);
    const label = pinned ? "解除固定并继续轮播" : paused ? "继续轮播" : "暂停轮播";
    play.title = label;
    play.setAttribute("aria-label",label);
    for (const [key,{node}] of paths) node.setAttribute("aria-pressed",String(pinned===key));
    if (!held && !paused) timer = setTimeout(()=>{step(1);sync();},5600);
  }
  function preview(key) {
    const partner = pinned || previous || (active[0]===key ? active[1] : active[0]);
    if (partner!==key) highlight(partner,key);
    previous=key;
  }
  function resetPin() {
    previous = pinned = "";
    clearTimeout(centerTimer);
    sync();
  }
  wheel.addEventListener("pointerenter",e=>{
    if (e.pointerType==="touch") return;
    inside=true;
    sync();
  });
  wheel.addEventListener("pointerleave",()=>{
    inside=false;
    previous="";
    clearTimeout(centerTimer);
    sync();
  });
  wheel.addEventListener("focusout",()=>{
    keyboard=false;
    sync();
  });
  for (const [key,{node}] of paths) {
    node.addEventListener("pointerenter",e=>{
      if (e.pointerType==="touch") return;
      clearTimeout(centerTimer);
      // A quick pass through the center should still join opposite rim nodes.
      if (key==="B" && previous && !pinned) centerTimer=setTimeout(()=>preview(key),150);
      else preview(key);
    });
    node.addEventListener("pointerleave",()=>clearTimeout(centerTimer));
    node.addEventListener("focus",()=>{
      if (!node.matches(":focus-visible")) return;
      keyboard=true;
      preview(key);
      sync();
    });
    node.addEventListener("click",()=>{
      clearTimeout(centerTimer);
      if (pinned===key) return resetPin();
      preview(key);
      pinned ||= key;
      sync();
    });
  }
  root.addEventListener("keydown",e=>{
    if (e.key==="Escape") resetPin();
  });
  for (const [key,dir] of [["path-prev",-1],["path-next",1]]) {
    get(key).addEventListener("click",()=>{previous="";step(dir);sync();});
  }
  play.addEventListener("click",()=>{
    paused = pinned ? false : !paused;
    resetPin();
  });
  document.addEventListener("visibilitychange",sync);
  new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;sync();}).observe(wheel);
  reduced.addEventListener("change",()=>{paused=reduced.matches;sync();});
  // Keep the ambient sparks clear of the central silhouette.
  for (let i=0; i<10; i++) {
    const mote = document.createElementNS("http://www.w3.org/2000/svg","use");
    const angle = (i+.6)*Math.PI/5;
    mote.setAttribute("href","#spark");
    const position = document.createElementNS(mote.namespaceURI,"g");
    position.setAttribute("transform",`translate(${42*Math.sin(angle)} ${42*Math.cos(angle)}) scale(${i%2 ? .53 : .34})`);
    mote.style.animationDelay = (-i*.83)+"s";
    position.append(mote);
    get("ether").append(position);
  }
  highlight(...order[0]);
  sync();
})();

// Draw in a 100-unit disc. Each entry supplies two enamel colors, the motion
// of the surrounding points of light, and independently moving engraved layers.
function makeEngravings() {
  const group = (content,transform="",cls="") => `<g transform="${transform}" class="${cls}">${content}</g>`;
  const path = (d,cls="") => `<path d="${d}" class="${cls}"/>`;
  const gem = d=>path(d,"tinted");
  const detail = d=>path(d,"detail");
  const shine = d=>path(d,"shine");
  const disc = (x,y,r,cls="")=>`<circle cx="${x}" cy="${y}" r="${r}" class="${cls}"/>`;
  // An invisible bearing fixes the axis even for unevenly spaced orbiting beads.
  const move = (cls,body)=>{
    const bearing = cls==="turn" ? '<circle r="48" stroke="none"/>' : "";
    return group(bearing+body,"",cls);
  };
  const mirror = body=>body+group(body,"scale(-1 1)");
  const around = (n,body)=>Array.from({length:n},(_,i)=>group(body,`rotate(${i*360/n})`)).join("");
  const star = (x,y,size)=>group(shine("M0-10 2-2 9 0 2 2 0 10-2 2-9 0-2-2Z"),`translate(${x} ${y}) scale(${size})`);
  const drop = gem("M0-24C-7-10-16-2-16 7A16 16 0 0 0 16 7C16-2 7-10 0-24Z")+detail("M-10 9Q-12 4-6-3");
  const skull = gem("M-11 19V12C-32 6-24-23 0-23S32 6 11 12V19L5 23H-5Z")+
    mirror(shine("M-16-4Q-8-4-4 1Q-7 9-14 5Z")+detail("M-4 16V22"))+detail("M-2 11 0 7 2 11M0 17V22");
  const wave = path("M-35 19Q-27 13-18 19T0 19T18 19T35 19M-26 27Q-20 23-12 27T4 27T20 27");
  const eye = gem("M-33 0Q0-31 33 0Q0 31-33 0Z")+disc(0,0,14)+move("iris",shine("M0-11Q-8 0 0 11Q8 0 0-11Z"));
  const leaves = mirror(gem("M-1 14Q-28 19-34-6Q-10-7-1 14Z")+detail("M-26 0-4 13M-19 5-18 10"));
  const flame = gem("M0 36C-24 34-36 10-21-12Q-20-3-14-1C-19-19 4-24-4-42Q18-30 15-6Q23-11 21-20C39 6 26 31 0 36Z")+
    move("kindle",shine("M0 32Q-18 22-9 6L-6 14Q4 5 4-12Q23 15 0 32Z"));
  const bolt = shine("M4-34-17 3H-3L-13 35 20-8H4L17-34Z");
  const horn = mirror(gem("M-4 0Q-35-6-34-34Q-26-14-9-18Z")+detail("M-19-17-24-10M-11-16-17-7"));
  const ribs = mirror(detail("M0 0Q-26-7-20 8M0 6Q-27 0-18 15M0 13Q-24 9-14 21M0 20Q-14 17-9 26"));
  return {
    // The four elemental paths.
    FA:["#e0fd72","#55cc86","flame",
      move("sway",gem("M-3 27C-21 24-32 6-16-13Q-19 0-11 2C-16-17 9-24 1-43C26-27 4-13 13-2Q22-9 23-21C34 3 20 22 6 26Q25 5 4-16C7 2-14 6-3 27Z"))+
      move("kindle",shine("M1 26C-14 13 6 6 6-4C16 8 13 19 1 26Z"))+
      path("M-24 18C-48 17-44 33-12 32Q36 30 39 17M-18 37Q8 43 26 32")],
    FW:["#ccee70","#54a555","frost",
      move("drip",group(drop,"translate(0 -17) scale(.93)"))+
      gem("M-36 18L-20 12H-10Q-8 28 0 20T13 12H24L36 18 25 30 4 34-21 30Z")+
      detail("M-35 19-9 26 13 26 33 19M-6 26-7 32M14 26 17 31")+
      move("bubble",disc(-21,3,3)+disc(21,-4,4)+disc(26,6,2))],
    FE:["#ffac4e","#ed402f","flame",
      gem("M-39 25-21 7-11-15H10L20 6 41 25 11 33-18 31Z")+
      move("kindle",shine("M-10-14-4-3-14 11-8 10-22 26-3 13-8 12 1 2 8 7 7 14 20 28 12 12 15 6 7-4 10-14Z"))+
      detail("M-32 24-16 9M33 24 21 19M-9-20Q-8-33-23-33M4-20Q9-39 23-32M-2-24V-39")],
    AW:["#d5fbff","#69ace2","frost",
      move("turn",around(6,path("M0-40V-10L9-5 M-10-32 0-22 10-32M-8-21 0-14 8-21")+shine("M0-45 3-39 0-35-3-39Z"))+disc(0,0,6))],
    AE:["#e7f5ff","#8ba8d1","shard",
      mirror(move("wing",path("M-5 5Q-14-21-40-25Q-36-13-26-10L-37-12Q-33-2-21 1L-31 0Q-24 12-10 11L-19 14Q-14 21-5 18Z","silver")+
        detail("M-34-20Q-16-10-6 9M-27-10-11 1M-21 1-9 6M-5 12-16 8")))+
      disc(0,14,10,"chain")+disc(0,26,8,"chain")+disc(0,14,6,"detail")+
      move("glint",star(0,-20,1.12)+star(-27,-11,.54)+star(27,-11,.54))],
    WE:["#c1e7f9","#759bb4","wave",
      gem("M-40-12Q-29-32-10-36L0-41 10-36Q31-31 40-11L32-17 27 4 21-20 14-11 11-25 5-21 0-9-6-23-12-27-17-6-21-17-27 7-32-15Z")+
      detail("M-27-4-28-20-18-29M0-17-3-30 1-36M27-7 25-24 17-28")+
      path("M-9 20C-43 20-43 32-4 34C31 36 44 23 14 21Q8 24-9 20Z","silver")+
      move("pool",path("M-16 24C-35 31 34 32 17 24","detail"))+
      move("condense",path("M0-9C-2-3-10 3-10 9A10 10 0 0 0 10 9C10 3 2-3 0-9Z","mercury"))+
      disc(-23,14,3,"mercury")+disc(16,17,2,"mercury")],
    // Elements with sorcery.
    FS:["#ffdb69","#ff8e29","flame",
      move("turn",around(8,shine("M-3-23 0-46 3-23 0-26Z")+
        group(gem("M-4-23C-6-30 3-31 1-39C8-31 1-29 4-23Z"),"rotate(22.5)")))+
      disc(0,0,21,"detail")+disc(0,0,17,"sun")+
      move("glint",disc(0,0,13,"noon"))],
    FD:["#b1ed87","#43ae88","flame",
      group(flame,"translate(0 -8) scale(1.18 .92)")+group(skull,"translate(0 13) scale(.86)")],
    FN:["#ff9655","#ca4937","flame",
      gem("M-18 25Q-39 3-19-17Q-1-31 24-31Q39-1 15 21Q-2 33-18 25Z")+
      move("veins",path("M-29 36Q-6 6 19-22M-12 17-16-5M-12 17 11 12M-3 5-5-16M-3 5 21-3M7-6 8-23M7-6 22-15"))+
      move("beat",path("M-40 1H-22L-16-9-10 13 0-4 6 1H40","pulse-line"))],
    FG:["#ffe49a","#e59950","shard",
      move("turn",around(12,shine("M-2-29 0-42 2-29Z")))+
      gem("M0-27 23-19 21 7Q17 25 0 35Q-17 25-21 7L-23-19Z")+
      mirror(detail("M0 29Q-14 20-16 6L-17-15-5-20"))+move("glint",star(0,0,1.9))],
    AS:["#eff0ff","#99a5ff","comet",
      star(2,-33,1)+move("flash",group(bolt,"translate(0 6) scale(.82 1)")+
      detail("M-10 3-22 1-19 10-32 18M8 4 24-6 25 2 34 0"))+
      mirror(detail("M-28-22-22-18M-38-8-29-7M-25 27-20 20"))],
    AD:["#c8e2d8","#9ca7c0","wave",
      group(skull,"translate(6 -8) scale(.84)")+
      move("sway",path("M-39-8Q-22-14-5-2M-41 0Q-23-7 1 6T37 6M-35 10C-12 1 4 30 21 21S13 9 13 17M-22 20Q-6 32 5 31"))],
    AN:["#cade70","#6eac42","wave",
      gem("M-27 16C-44 15-42-6-29-7Q-29-24-13-20C-3-42 25-30 25-9C44-10 44 16 29 16Z")+
      move("bubble",disc(-13,-3,6)+disc(4,-15,4)+disc(12,2,6)+disc(25,-3,2))+
      path("M-29 24H1Q16 24 6 34M13 24H29")],
    AG:["#dcb5ff","#838cda","wave",
      mirror(move("phantom",path("M-6 12-6-24Q-28-25-27-9V-1Q-42 8-38 23Q-28 14-20 22Q-10 27-6 12Z")+
        detail("M-21-9Q-9-9-12-2Q-20 0-21-9Z")))+
      path("M-36 9Q-26 3 0 13T36 13M-28 23Q-12 17 0 24T24 26")],
    WS:["#98deff","#7760cd","wave",
      move("turn",around(5,path("M-18-20C-14-36 21-50 25-23Q9-37-3-21")))+group(eye,"scale(.78)")],
    WD:["#9cdbe7","#7a91b6","wave",
      group(flame,"translate(0 -12) scale(.54)")+
      gem("M-36 0Q0 20 36 0L20 19H-20Z")+move("sway",group(wave,"translate(0 6) scale(.9)"))],
    WN:["#8de59a","#39bdb4","wave",
      move("sprout",leaves+path("M0 19V-8")+
        mirror(gem("M0-8Q-20-9-22-24Q-6-25 0-8Z"))+
        gem("M0-9Q-16-23 0-41Q16-23 0-9Z")+detail("M0-10V-29"))+
      move("sway",wave)],
    WG:["#ffe69c","#bc8ade","frost",
      move("glint",["#ff9078","#fbd171","#ace791","#73ccff","#d19dfc"].map((c,i)=>{
        const r=35-i*5;
        return `<path d="M-${r} 8 A${r} ${r} 0 0 1 ${r} 8" stroke="${c}" stroke-width="3.1"/>`;
      }).join(""))+wave+star(0,3,.75)],
    ES:["#b9e2ff","#8396bb","comet",
      move("fall",gem("M-36 14-20-7 1-5 9 14-3 32-26 34Z")+
        detail("M-36 14-19 9-20-7M-19 9-3 32M-19 9 1-5M-19 9-26 34M9 14-19 9")+
        shine("M-30 13-22 0-21 8Z M-16 9-1-2 3 10Z")+
        path("M-26-5 6-38-10-12M0-11 30-35 6-6M11 2 33-17 12 11M13 17 23 10"))+
      move("glint",star(-20,9,.88))],
    ED:["#e1c289","#997960","wave",
      shine("M-17 20Q-2 13-6-2L-19-11-34-12-19-14-26-24-15-14-5-9-9-24-18-33-6-26-1-13 6-28 22-35 9-25 3-8 17-16 24-27 21-16 36-20 20-12 2-2Q-4 12 12 20L0 17Z")+
      detail("M-29-12-37-20M-18-14-16-24M-7-25-6-39M11-28 10-38M19-13 30-10 39-13M-5 1-16-3-23-1")+
      path("M-38 22-19 17-7 19-13 24 2 29-3 40M-12 24-23 26-28 31M5 20 22 17 38 21M22 18 16 24 24 30")+
      move("last-leaf",shine("M24-6Q36-7 33-1Q25 3 24-6Z"))],
    EN:["#bdde83","#8dba65","shard",
      disc(0,6,29,"tinted")+detail("M-24 10Q0-2 24 10M-22 18Q0 6 22 18")+
      move("sprout",group(leaves,"translate(0 -25) scale(.75)")+
        gem("M0-15Q-15-31 0-44Q15-31 0-15Z")+
        mirror(path("M0-19Q1 3-15 7L-21 17M-10 5Q-1 13-8 25L-15 28M0 4V36")))],
    EG:["#e6c8ff","#9287ff","shard",
      move("crystallize",mirror(gem("M-11 23-30 18-40-7-24-6-14 4Z")+
        detail("M-40-7-23 7-11 23M-23 7-30 18M-23 7-24-6"))+
        gem("M0-44 17-21 12 24 0 36-12 24-17-21Z")+
        detail("M0-44-5-16 0 36 6-15 0-44M-17-21-5-16 6-15 17-21M-12 24 0 17 12 24")+
        shine("M0-39 5-16-4-17Z M-13-18-8 15-6-14Z"))+
      move("glint",star(14,-18,1)+star(-26,9,.65))],
    // The six sorcery pairings.
    SD:["#dee1ff","#afa4da","shard",
      eye+mirror(detail("M-31-11-36-18M-21-18-26-28M-10-22-12-34M-31 11-36 18M-21 18-26 28M-10 22-12 34"))+
      star(0,-31,.9)+star(0,31,.9)],
    SN:["#ffe08c","#9cd99d","shard",
      mirror(move("sprout",gem("M-8 24Q-35 22-36-6Q-25 11-19 7Q-17 20-8 24Z")+
        detail("M-28 10Q-43 9-40-7M-22 17-32 14")))+
      gem("M-23-15H23Q20 8 4 12L3 24 8 29 18 31V35H-18V31L-8 29  -3 24-4 12Q-20 8-23-15Z")+
      path("M-21-9H21M-6 14H6M-15 30H15")+detail("M-15-6Q-13 4-5 6M15-6Q13 4 5 6")+
      move("bless",star(0,-29,1.46)+star(-19,-28,.5)+star(19,-28,.5))],
    SG:["#a2ffce","#a79aff","wave",
      move("sway",gem("M-39 11C-22-48 4 1 39-31Q27 6 13 18Q5 24-1 5T-39 11Z")+
        detail("M-33 6-24-10M-26 2-17-12M-20 0-10-13M-12-2-4-13M-6-1 3-13M1 5 10-13M5 13 18-16M10 18 25-19M15 15 32-23"))+
      path("M-33 23-20 12-9 22-3 17 9 28 24 15 34 24")+star(-12,-27,.9)],
    DN:["#bace81","#9c9061","flame",
      group(skull,"translate(0 -14) scale(.6)")+group(ribs,"translate(0 3)")+
      move("veins",path("M-34 18C-15 41 30 26 13 10S-36 15-26-11Q-21-20-16-16M-6 38Q-2 28 13 25C44 15 18-15 31-24")+
        gem("M19 5Q40 9 38-8Q23-9 19 5ZM-23 26Q-27 10-39 10Q-38 26-23 26Z"))],
    DG:["#d3a1ed","#8967ad","wave",
      mirror(gem("M0-20Q-25-33-36-20L-28 2Q-25 23 0 37L0-20Z")+
        detail("M-34-19-22-8M-26 4-14 5-8 16M-20 19-13 16-5 25")+
        move("iris",shine("M-26-10Q-10-7-5 2Q-21 4-26-10Z")))+
      path("M0-31 7-23-1-14 6-6-3 10 0 22")],
    NG:["#c9f493","#80c3bd","shard",
      mirror(gem("M-26 29Q-43-16 0-37Q-33-12-18 22L-26 29Z")+
        path("M-28 16Q-41 5-36-12M-26-12Q-16-16-16 1M-12-27Q-23-23-29-30"))+
      move("glint",star(0,-12,1.1)+star(-11,2,.47)+star(12,7,.52))+
      detail("M3 6Q-19 11-2 18T-14 36M8 11Q0 12 11 18T6 36")],
    // Blood touches the four lower realms and the four sorceries.
    BF:["#ff9d56","#e73326","flame",
      gem("M-32 25V-8Q-31-25 0-43Q31-25 32-8V25H26V-7Q26-19 0-35Q-26-19-26-7V25Z")+
      mirror(move("kindle",shine("M-8 25Q-28 17-21-6L-16 4Q-20-8-11-17C-16-5-8-4-13 11L-17 8Q-17 17-8 25Z")))+
      group(drop,"scale(.62)","ruby")+path("M-34 26H-7L0 38 7 26H34M-25 32H-10M10 32H25")],
    BA:["#ffd478","#c77639","wave",
      move("sway",detail("M-11-30Q-4-34 6-33M-6-26 1-28M10 29Q-3 34-21 30M1 36Q-8 39-14 37"))+
      path("M-27-4Q-33-20-43-19M-30-1Q-38-11-44-9")+
      shine("M-29-9-32-19-25-16-23-24-19-16-12-19-15-9Z")+
      gem("M-16-1Q8-4 39 12Q17 17-14 9Z")+
      detail("M4 0 1 11M13 4 10 12M22 7 20 13M31 10 29 13")+
      move("locust-wing",gem("M-11-3Q4-26 29-32Q24-9-11-3Z")+
        detail("M-8-4 24-27M6-14 17-15M12-19 16-26"))+
      path("M-16 7-22 17-33 18M-10 7-6 19-16 24M19-8 31 25 19 25M28 16 32 17M29 20 33 21")+
      path("M-22-6Q-9-12 0-1L-6 10-21 7Z","tinted")+path("M-17-6Q-28-13-33 3L-29 10-19 6Z","hollow")+
      disc(-26,0,2.9,"ruby")+
      path("M-3 9Q12-15 20-10Q24-4 1 12Z","hollow")+shine("M2 6 15-6 17-5Z")],
    BW:["#afe3ff","#6c89cf","frost",
      group(drop,"scale(.62)","ruby")+mirror(move("freeze",gem("M-14 2-31-20-26 12-6 28-13 9Z M-21-14-10-39-8-19-13-6Z")+
        detail("M-30-17-20 7-8 25M-20 7-14 4M-20 7-26 12M-14-28-15-12")))+
      path("M-8 29 0 41 8 29 0 19Z")],
    BE:["#ebb164","#a15a43","shard",
      move("libation",group(drop,"translate(0 -24) scale(.59)","ruby"))+
      gem("M-30 0-36-20-19-8-14-21-9-8 0-2 9-8 14-21 19-8 36-20 30 0 19 6H-19Z")+
      mirror(detail("M-30-12-23 0-14-4M-20 2-9-2M-40 5-24 12-13 11M-34 15-22 20-14 20M-27 24-12 30-6 29"))+
      move("imbibe",path("M0-2V12L-5 21 1 29-1 41M0 7-11 15-20 15-27 10M-5 21-14 25-17 33M0 11 13 16 23 12 33 12M13 16 12 24 21 29M12 24 7 35","ichor"))],
    BS:["#ca93ff","#ac3d72","shard",
      move("turn",around(6,gem("M0-17C-36-23 3-48 12-36Q-13-39 0-17Z")))+
      disc(0,0,19,"hollow")+move("iris",star(0,0,.85))],
    BD:["#fa908b","#a62f51","flame",
      disc(0,-11,24,"ruby")+
      mirror(move("wing",path("M0 6Q-16-19-43-10Q-23 0-33 16Q-12 9 0 34Z","hollow")+
        detail("M-29 11Q-15-1 0 21M-37-9Q-13-6 0 20")))+
      path("M-8 0-7-10 0-6 7-10 8 0")],
    BN:["#cfdf85","#c7574b","wave",
      mirror(move("sway",path("M-17 37C-6 21 9 28 20 13S-22-14-15-32M-23 18-34 15-24 10M19-14 33-21 31-8")+
        gem("M-14-20Q-33-14-34-29Q-24-36-14-20Z")))+
      group(eye,"scale(.68)")],
    BG:["#ffa7d3","#cb5268","wave",
      horn+move("beat",gem("M0-4C-19-26-43-2-15 14L0 26 15 14C43-2 19-26 0-4Z"))+
      path("M0-3V30Q1 40 11 33L13 24")+star(0,-6,.67)]
  };
}
