"use strict";

const SiteHistory=(()=>{
  const labels={known:"已发现",hidden:"隐藏",past:"仅旧报"};
  const title=s=>s.name || "魔法地点";
  const requirement=s=>s.path?s.path+s.level:"";
  const latest=s=>s.turns.length?"T"+s.turns.at(-1):"";
  const turns=s=>s.turns.map(n=>"T"+n).join("、");

  // A province can contain multiple copies of one site. Match occurrences by
  // ID and multiplicity rather than by name or by a possibly sparse slot.
  function merge(src) {
    const log=src.site_history || {}, result=new Map();
    const nums=new Set([...Object.keys(src.provinces),...Object.keys(log.provinces || {})]);
    for (const key of nums) {
      const current=src.provinces[key]?.sites || [], reports=log.provinces?.[key]?.reports || [];
      if (!current.length && !reports.length) continue;
      const places=new Map(), group={known:[],hidden:[],past:[]};
      function visit(ids,turn) {
        const copies=new Map();
        for (const num of ids) {
          const index=(copies.get(num) || 0)+1, slot=num+"."+index;
          copies.set(num,index);
          if (!places.has(slot)) places.set(slot,{id:num,...log.sites?.[num],turns:[],reports:0});
          const s=places.get(slot);
          if (turn==null) {
            // Keep the live slot order even after historical reports arrive.
            s.state="known";
            group.known.push(s);
          } else {
            s.state="hidden";
            if (s.turns.at(-1)!==turn) s.turns.push(turn);
            s.reports++;
          }
        }
      }
      for (const [turn,ids] of reports) {
        for (const s of places.values()) s.state="past";
        visit(ids,turn);
      }
      visit(current,null);
      for (const s of places.values()) if (s.state!=="known") group[s.state].push(s);
      if (places.size) result.set(+key,group);
    }
    return result;
  }

  async function start(src,output) {
    src.siteMap=merge(src);
    if (!src.site_history?.pending) return;
    try {
      src.site_history=await api("turn-sites",null,{id:src.id,output});
      src.siteMap=merge(src);
    } catch (error) {
      src.site_history.error=error.message;
    }
    // A different turn, enemy view or plane may have loaded during backfill.
    if (info!==src || !plane) return;
    populate(src,plane.fog!=="full");
    details(province);
    render();
  }

  function populate(src,reveal) {
    const select=id("site-location"), status=id("site-status"), log=src.site_history;
    select.replaceChildren(new Option("定位魔法地点",""));
    for (const [state,label] of Object.entries(labels)) {
      const group=document.createElement("optgroup");
      group.label=label;
      for (const [num,items] of src.siteMap || []) {
        const p=src.provinces[num];
        if (!reveal && (!p || p.hidden)) continue;
        const map=src.planes.find(v=>v.first<=num && num<=v.last);
        if (!map) continue;
        for (const s of items[state]) {
          const name=p?.name || p?.map_name || log?.provinces?.[num]?.name;
          const position=(map.first===1?"地表":"地下")+" #"+num+(name?" "+name:"");
          const text=[position,title(s)+" #"+s.id,requirement(s),latest(s)];
          group.append(new Option(text.filter(Boolean).join(" · "),state+"-"+num+"-"+s.id));
        }
      }
      if (state!=="past") id(state+"-site-count").textContent=group.childElementCount;
      if (group.childElementCount) select.append(group);
    }
    select.disabled=select.options.length<2;
    status.classList.toggle("partial",!log || !!log.error || !!log.failed?.length);
    status.textContent=!log?"地点索引不可用":log.error?"历史不完整":log.pending?"正在补录 "+log.pending+" 回合…":
      log.failed?.length?"跳过 "+log.failed.length+" 回合":"已整理 "+log.turns.length+" 回合";
    status.title=log?.error || (!log?"未能读取战报地点，仍可查看已发现地点":
      "当前国家视角 · "+log.battles+" 场战斗 · "+log.turns.map(n=>"T"+n).join("、")+
      (log.failed?.length?"。未能读取 "+log.failed.map(n=>"T"+n).join("、")+"，下次打开时重试。":""));
    id("site-tools").hidden=false;
  }

  function visible(num) {
    const list=info?.siteMap?.get(num);
    if (!list) return [];
    return [...(id("show-known-sites").checked?list.known:[]),
      ...(id("show-hidden-sites").checked?list.hidden:[])];
  }

  function details(num) {
    const host=id("province-sites"), items=info?.siteMap?.get(num);
    host.replaceChildren();
    host.hidden=!items;
    if (!items) return;
    const list=element("div");
    list.className="province-site-list";
    for (const s of [...visible(num),...items.past]) {
      if (s.state==="past" && !id("show-hidden-sites").checked) continue;
      const card=s.name?Codex.link("site",s.id,s.name,""):element("span");
      card.classList.add("site-card","site-"+s.state);
      const body=element("span"), head=element("span",title(s)+" ");
      head.append(element("small","#"+s.id));
      const note=element("small"), state=element("b",labels[s.state]);
      const history=s.turns.length?latest(s)+" 战报":"";
      note.append(state,...[requirement(s),history].filter(Boolean).map(v=>" · "+v));
      body.append(head,note);
      if (s.name) card.append(SiteBook.image(s.id));
      card.append(body);
      list.append(card);
    }
    host.hidden=!list.childElementCount;
    if (host.hidden) return;
    host.append(list);
    const old=[...visible(num),...(id("show-hidden-sites").checked?items.past:[])].filter(s=>s.reports);
    if (old.length) {
      const box=element("details");
      box.append(element("summary","战报记录 · 隐藏地点仅由战前快照推断"));
      for (const s of old) box.append(element("div",title(s)+" #"+s.id+" · "+turns(s)+" · "+s.reports+" 场"));
      box.append(element("small","已发现以本回合省份记录为准。隐藏地点仅见于最近战报，可能已变化。仅旧报表示最近的战场快照中已没有该地点。"));
      host.append(box);
    }
  }

  function tooltip(host,num) {
    const rows=visible(num);
    for (const s of rows.slice(0,6)) {
      const line=element("div");
      line.className="site-tip site-"+s.state;
      if (s.name) line.append(SiteBook.image(s.id));
      const label=[title(s)+" #"+s.id,requirement(s),s.state==="hidden"?latest(s):""];
      line.append(element("b",labels[s.state]),label.filter(Boolean).join(" · "));
      host.append(line);
    }
    if (rows.length>6) host.append(element("small","另有 "+(rows.length-6)+" 个地点"));
  }

  // The snapshot packs both symbols and all site portraits into one image.
  // Old snapshots use a small bundled strip and the existing codex pictures.
  let atlas, loading, redraw;
  const legacy=new Map();
  async function loadAtlas() {
    const image=new Image();
    image.src="map-sites.png";
    await image.decode();
    const {naturalWidth:w,naturalHeight:h}=image;
    if (w<192 || w%64 || !h || h%64) throw Error("地点图集尺寸不符");
    atlas={image,cols:w/64,count:w*h/4096};
  }

  function prepare() {
    loading ??= loadAtlas().catch(()=>console.warn("无法读取地图地点图集，改用图鉴图片")).then(keys);
    return loading;
  }

  function oldPicture(site) {
    if (!site.name) return null;
    if (!legacy.has(site.id)) {
      const image=SiteBook.image(site.id,true);
      legacy.set(site.id,image);
      image.decode().then(()=>{
        redraw ??= requestAnimationFrame(()=>{
          redraw=null;
          if (plane) render();
        });
      }).catch(()=>legacy.set(site.id,null));
    }
    const image=legacy.get(site.id);
    return image?.complete && image.naturalWidth ? image : null;
  }

  function portrait(ctx,site,x,y,d) {
    const pad=Math.max(1,Math.round(d*.055)), inner=d-2*pad;
    ctx.save();
    if (atlas) ctx.drawImage(atlas.image,0,0,32,32,x,y,d,d);
    else {
      ctx.fillStyle="#ae9874";
      ctx.fillRect(x,y,d,d);
    }
    ctx.shadowColor="transparent";
    const tile=site.map_tile;
    if (atlas && Number.isInteger(tile) && tile>=2 && tile<atlas.count) {
      const sx=tile%atlas.cols*64, sy=Math.floor(tile/atlas.cols)*64;
      ctx.drawImage(atlas.image,sx,sy,64,64,x+pad,y+pad,inner,inner);
    } else {
      const image=oldPicture(site);
      if (image) ctx.drawImage(image,x+pad,y+pad,inner,inner);
      else {
        ctx.fillStyle="#201b15";
        ctx.fillRect(x+pad,y+pad,inner,inner);
        ctx.fillStyle="#fce8b7";
        ctx.font="bold "+Math.floor(d*.74)+"px system-ui";
        ctx.fillText("?",x+d/2,y+d/2);
      }
    }
    ctx.restore();
  }

  function eye(ctx,x,y,w,h) {
    // res.trs #351 has transparent margins. Keep the visible eye's aspect ratio.
    if (atlas) ctx.drawImage(atlas.image,64+2,19,58,26,x,y,w,h);
    else {
      ctx.fillStyle="#d6b0ff";
      ctx.beginPath();
      ctx.ellipse(x+w/2,y+h/2,w/2,h/2,0,0,Math.PI*2);
      ctx.fill();
      ctx.fillStyle="#21182e";
      ctx.beginPath();
      ctx.arc(x+w/2,y+h/2,h*.4,0,Math.PI*2);
      ctx.fill();
    }
  }

  function keys() {
    const known=id("known-site-key"), hidden=id("hidden-site-key");
    const ctx=known.getContext("2d");
    ctx.textAlign="center";
    ctx.textBaseline="middle";
    portrait(ctx,{map_tile:2},0,0,known.width);
    eye(hidden.getContext("2d"),0,0,hidden.width,hidden.height);
  }

  function draw(ctx,project,num,x,y,size,items,occupied,viewport,height=Infinity) {
    const known=items.filter(s=>s.state==="known");
    const hidden=items.reduce((count,s)=>count+(s.state==="hidden"),0);
    const n=known.length;
    if (!n && !hidden) return null;
    // Retain every discovered slot, including repeated sites. Wrap large groups
    // so a capital with several sites doesn't spread across its neighbours.
    const cols=Math.max(1,Math.ceil(Math.sqrt(n))), rows=Math.ceil(n/cols);
    const d=Math.round(Math.min(21,Math.max(8,size*.53),Math.max(22,size*1.25)/cols));
    const step=d+1, artW=n ? cols*step-1 : 0, artH=n ? rows*step-1 : 0;
    const eyeW=Math.round(d*1.22), eyeH=Math.round(eyeW*26/58);
    const tag=hidden>1 && d>=13 ? (hidden>=10 ? 19 : 12) : 0;
    const hiddenW=hidden ? eyeW+(tag ? tag-1 : 0) : 0;
    const stacked=hidden && n>1;
    const w=stacked ? Math.max(artW,hiddenW) : artW+hiddenW+(n && hidden ? 2 : 0);
    const h=stacked ? artH+eyeH+3 : Math.max(artH,eyeH);
    const extra=tag ? Math.max(0,13-Math.ceil((stacked ? eyeH : h)/2)) : 0;
    let left=occupied ? occupied.right+2 : x-w/2;
    if (occupied && left+w+2>viewport && occupied.left>viewport-occupied.right)
      left=occupied.left-w-2;
    if (x>=0 && x<=viewport) left=Math.max(1,Math.min(left,viewport-w-1));
    let top=y-h/2;
    if (y>=0 && y<=height) top=Math.max(1,Math.min(top,height-h-extra-1));
    left=Math.round(left);
    top=Math.round(top);
    ctx.save();
    ctx.imageSmoothingEnabled=true;
    ctx.imageSmoothingQuality="high";
    ctx.shadowColor="#0c090ef2";
    ctx.shadowBlur=2.6;
    ctx.shadowOffsetY=1;
    ctx.textAlign="center";
    ctx.textBaseline="middle";
    for (const [i,site] of known.entries()) {
      const row=Math.floor(i/cols), rowWidth=Math.min(cols,n-row*cols)*step-1;
      const px=left+Math.floor(((stacked ? w : artW)-rowWidth)/2)+i%cols*step;
      const py=top+row*step;
      portrait(ctx,site,px,py,d);
      project.overlay(num,px,py,d,d);
    }
    if (hidden) {
      const px=left+(stacked ? Math.floor((w-hiddenW)/2) : w-hiddenW);
      const py=top+(stacked ? artH+3 : Math.round((h-eyeH)/2));
      eye(ctx,px,py,eyeW,eyeH);
      project.overlay(num,px-1,py-2,eyeW+2,eyeH+4);
      if (tag) {
        const tx=px+eyeW-1, ty=py+Math.floor(eyeH/2)-1;
        ctx.shadowColor="transparent";
        ctx.fillStyle="#11120ff2";
        if (ctx.roundRect) {
          ctx.beginPath();
          ctx.roundRect(tx,ty,tag,14,3);
          ctx.fill();
        } else ctx.fillRect(tx,ty,tag,14);
        ctx.font="bold 11px system-ui";
        ctx.fillStyle="#fff9e2";
        ctx.fillText(hidden,tx+tag/2,ty+7);
        project.overlay(num,tx,ty,tag,14);
      }
    }
    ctx.restore();
    return {left:left-1,right:left+w+1,top:top-1,bottom:top+h+extra+1};
  }
  return {merge,start,populate,details,tooltip,visible,prepare,draw};
})();
