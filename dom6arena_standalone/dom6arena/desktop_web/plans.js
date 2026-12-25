"use strict";

// The two selectors only pin the active special source. History and plans
// are fetched on demand, so a long campaign needn't populate either menu.
window.PlanLibrary = (() => {
  const picker=id("source-dialog"), naming=id("plan-name"), confirmBox=id("plan-confirm");
  const clock=new Intl.DateTimeFormat("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false});
  const when=time=>clock.format(new Date(time*1000));
  const origin=r=>r.campaign+" · "+(r.source_turn==null?"回合未知":"第 "+r.source_turn+" 回合");
  const bytes=n=>n<1048576 ? (n/1024).toFixed(1)+" KiB" : n<1073741824 ? (n/1048576).toFixed(1)+" MiB" : (n/1073741824).toFixed(2)+" GiB";
  let pane="plan", side="player", rows=[], ticket=0, editor=null;
  const showError=e=> {
    const notice=[["plan-manager","manager-summary"],["source-dialog","source-note"],["archive-dialog","archive-status"]]
      .find(([parent])=>id(parent).open);
    if(notice) {const v=id(notice[1]);v.textContent=e.message;v.classList.add("error");}
    else status(e.message);
  };
  const guard=fn=>async e=>{try{await fn(e);}catch(err){showError(err);}};
  const bind=(key,fn)=>id(key).addEventListener("click",guard(fn));
  function action(text,fn,style="") {
    const btn=element("button",text);
    btn.type="button";btn.className=style;btn.onclick=guard(fn);return btn;
  }
  for(const b of document.querySelectorAll(".plan-dialog [data-dismiss]")) b.onclick=()=>b.closest("dialog").close();

  function name(heading,description,suggest,tags="",notes="") {
    id("plan-name-heading").textContent=heading;
    id("plan-commit").textContent=heading;
    id("plan-description").textContent=description;
    id("plan-input").value=suggest.slice(0,80);
    id("plan-tags").value=tags;
    id("plan-notes").value=notes;
    id("plan-name-status").textContent="";
    let value=null;
    return new Promise(resolve=>{
      naming.onclose=()=>resolve(value);
      id("plan-form").onsubmit=e=>{
        e.preventDefault();
        const title=id("plan-input").value.trim();
        if(!title) {id("plan-name-status").textContent="请填写方案名称";return;}
        value={title,tags:id("plan-tags").value,notes:id("plan-notes").value};
        naming.close();
      };
      naming.showModal();
      id("plan-input").select();
    });
  }
  function confirm(heading,description,caution,verb) {
    id("confirm-heading").textContent=heading;
    id("confirm-info").textContent=description;
    id("confirm-caution").textContent=caution;
    id("confirm-go").textContent=verb;
    return new Promise(resolve=>{
      let go=false;
      id("confirm-go").onclick=()=>{go=true;confirmBox.close();};
      confirmBox.onclose=()=>resolve(go);
      confirmBox.showModal();
    });
  }
  function sync(){
    const plan=info?.plan;
    id("plan-ribbon").hidden=!plan;
    const frozen=!!editor || !!plan?.editing;
    if(plan){
      id("plan-path").textContent=["战术方案",origin(plan),
        frozen?"游戏内编辑中":plan.revision?"版本 "+plan.revision:"当前配置"].join(" · ");
      id("plan-title").textContent=plan.title;
      for (const key of ["plan-play","plan-fork","plan-reload"]) id(key).disabled=running||frozen;
    }
    const enabled=primary?.plan && !opponent && id("mode").value!=="prebattle";
    id("original-group").hidden=!enabled;
    id("original-hint").hidden=!enabled || !id("use-original").checked;
    id("original-hint").textContent="在世界副本中接管参战指挥官的战略行动，保留阵形和战斗脚本。改选军、科研、攻守或战场时请关闭原局测试。";
    id("create-from-report").disabled=running||frozen;
    if(frozen)id("start").disabled=true;
  }
  id("use-original").onchange=sync;
  function restore(src,sides) {
    const plan=src.plan, cfg=plan.config;
    const slot=archivedGames.get(src.sourceKey)?.slot;
    if(sides.length===2){
      id("attacker").value=cfg.attacker;
      id("mode").value="batch";
      id("use-original").checked=false;
      syncModes();
    }
    const tracks=[];
    for(const key of sides){
      const from=sides.length===1 && slot ? slot : key;
      const spec=cfg[from], panel=armies[key];
      panel.edits.clear();
      if(sides.length===1 && selections[key==="player"?"enemy":"player"].some(p=>p.nation===spec.nation)){
        selections[key]=[];panel.nation.value="";fillResearch(panel);
        continue;
      }
      selections[key]=structuredClone(spec.picks);
      panel.nation.value=spec.nation;
      panel.edits.set(String(spec.nation),spec.research);
      fillResearch(panel);
      for(const box of panel.state) box.checked=spec.inherit[box.dataset.state]!==false;
      for(const pick of selections[key]) {
        pick.planDefault=true;
        if(pick.kind==="own") OrderRefresh.remember(key,pick);
      }
      for(const group of cfg.tracks.filter(g=>g.side===from))tracks.push({...group,side:key});
    }
    KeyUnits.restore(tracks,sides);
  }

  async function load(row,target="player",slot=null,whole=false) {
    if(row.editing)throw Error("请先保存并退出方案编辑窗口");
    if(row.error)throw Error(row.error);
    if(target==="enemy" && !primary)throw Error("请先选择我方存档");
    if(id("archive-dialog").open)id("archive-dialog").close();
    if(picker.open)picker.close();
    const key="/plan/"+target+"/"+row.id;
    const value={...row,game:row.title,label:"方案 · "+row.title,key,output:paths.output,kind:"plan",slot};
    if(target==="player" && whole){
      opponent=null;selections.enemy=[];
      id("opponent-game").value="";opponentFiles("");
    }
    pinSource(value,target);
    if(target==="enemy") {
      opponentFiles(key,row.files[0]);await readOpponent();
    } else await chooseGame(row.files[0]);
    if(sideInfo(target)?.plan?.id!==row.id)return;
    id("workspace").scrollIntoView({block:"start",behavior:"instant"});
    if(!selections[target].length || (whole && !selections.enemy.length))
      status("请在地图上重新选择出战部队，或核对双方国家");
  }
  const state=(entry,output=paths.output)=>api("plan-status",{entry,output});
  async function open(entry,output=paths.output){
    if(output!==paths.output)throw Error("请先切换至此方案的输出目录");
    await load(await state(entry,output),"player",null,true);
  }

  function renderChoices(){
    const query=id("source-query").value.trim().toLowerCase(), host=id("source-choices");
    host.replaceChildren();
    let count=0;
    for(const r of rows) {
      if(query && ![r.label,r.subtitle,r.id,...(r.files||[])].join(" ").toLowerCase().includes(query))continue;
      const row=element("div"), label=element("div"), actions=element("div");
      row.className="source-choice";actions.className="bar";
      label.append(element("strong",r.label),element("small",r.subtitle));
      if(pane==="plan"){
        if(side==="player")actions.append(action("载入方案",()=>load(r,"player",null,true),"gilded"));
        if(side==="enemy" || selections.enemy.length) {
          for(const [k,n] of [["player","我军"],["enemy","敌军"]]) {
            const b=action("取"+n,()=>load(r,side,k));
            b.title="取方案中的"+n+"作为"+(side==="enemy"?"敌方":"我方");
            actions.append(b);
          }
        }
        if(r.editing)actions.replaceChildren(element("small","编辑中"));
      } else {
        actions.append(action("选用",async()=>{
          picker.close();
          if(pane==="backup")return useBackup(side,r,r.file,null);
          if(pane==="copy")pinSource({...r,key:"/copy/"+r.game,kind:"copy"},side);
          const key=pane==="copy"?"/copy/"+r.game:r.game;
          if(side==="enemy"){id("opponent-game").value=key;opponentFiles(key);await readOpponent();}
          else {id("game").value=key;await chooseGame();}
        },"gilded"));
      }
      row.append(label,actions);
      host.append(row);count++;
    }
    id("source-note").textContent=count ? "共 "+count+" 项 · 仅所选来源会显示在存档栏" : query?"没有匹配的来源":"这里暂时没有记录";
    id("source-note").classList.remove("error");
  }
  async function showPane(kind) {
    const stamp=++ticket, output=paths.output;
    pane=kind;
    for(const btn of picker.querySelectorAll("[data-source]"))btn.setAttribute("aria-pressed",String(btn.dataset.source===kind));
    id("source-query").value="";
    rows=[];
    id("source-choices").replaceChildren();
    id("source-note").textContent="正在读取…";
    let items;
    if(kind==="plan"){
      const data=await api("plans",{output});
      items=data.entries.map(r=>({...r,label:r.title,subtitle:[origin(r),r.versus,r.revision?"版本 "+r.revision:"当前配置",when(r.time)].filter(Boolean).join("　")}));
    }else if(kind==="backup"){
      const data=await api("turn-backups",{output});
      items=data.entries.map(r=>({...r,label:r.game+" · 第 "+r.turn+" 回合",subtitle:r.file+"　"+when(r.time)}));
    }else{
      const data=kind==="live"?games:await api("games",{root:paths.root,copies:1});
      items=Object.entries(data).map(([game,files])=>({game,files,label:game,subtitle:files.join(" · ")}));
    }
    if(stamp===ticket){rows=items;renderChoices();}
  }
  async function choose(which) {
    if(!paths) return;
    side=which;
    id("source-heading").textContent=side==="player"?"我方存档来源":"敌方存档来源";
    picker.showModal();
    await showPane("plan");
    id("source-query").focus();
  }
  for(const b of picker.querySelectorAll("[data-source]"))b.onclick=guard(()=>showPane(b.dataset.source));
  id("source-query").oninput=renderChoices;
  bind("more-games",()=>choose("player"));
  bind("more-opponents",()=>choose("enemy"));
  bind("plan-archive",()=>openArchive(info.plan.id));
  async function refresh(entry) {
    const row=await state(entry);
    if (primary?.plan?.id===entry && !opponent) return load(row,"player",null,true);
    for(const target of ["player","enemy"]){
      const active=sideInfo(target);
      if(active?.plan?.id===entry)await load(row,target,archivedGames.get(active.sourceKey)?.slot);
    }
  }
  function renamed(entry,title,output){
    if(paths.output!==output)return;
    for(const src of [primary,opponent]){
      if(src?.plan?.id!==entry)continue;
      src.plan.title=title;
      const old=archivedGames.get(src.sourceKey);
      if(old)Object.assign(old,{title,game:title,label:"方案 · "+title});
      for(const key of ["game","opponent-game"]){
        const option=[...id(key).options].find(o=>o.value===src.sourceKey);
        if(option)option.textContent="方案 · "+title;
      }
    }
    sync();
    syncCampaigns();
  }
  async function branch(row,output=paths.output,version=null) {
    const note=await name("派生方案","完整复制「"+row.title+"」的"+(version?"版本 "+version:"当前状态")+"，保留游戏内修改。两份方案独立保存。",row.title+" · 分支");
    if(!note)return;
    const result=await api("branch-plan",null,{entry:row.id,output,version,...note});
    await openArchive(result.entry,output);
  }
  function report(text){
    status(text);
    if(id("archive-dialog").open) {id("archive-status").classList.remove("error");id("archive-status").textContent=text;}
  }
  async function edit(entry,output=paths.output) {
    if(editor||running)throw Error("请先完成当前操作");
    editor=entry; sync();
    report("正在打开独立方案…");
    try {
      await api("edit-plan",null,{entry,output,engine:paths.engine});
      report("正在游戏中编辑 · 保存后请退出该游戏窗口，测试机会自动刷新");
      if(id("archive-dialog").open) id("archive-dialog").classList.add("plan-editing");
      let row;
      do {
        await new Promise(r=>setTimeout(r,1250));
        row=await state(entry,output);
      } while(row.editing);
      editor=null;
      if(row.error)throw Error(row.error);
      if(paths.output===output && (primary?.plan?.id===entry||opponent?.plan?.id===entry))await refresh(entry);
      if(id("archive-dialog").open) await openArchive(entry,output);
      report("已读取方案的最新状态 · "+row.title);
    } finally {
      editor=null;id("archive-dialog").classList.remove("plan-editing");
      refreshArmies();
    }
  }
  async function undo(row,output=paths.output){
    if(!await confirm("撤销上次编辑","将「"+row.title+"」恢复至上次游戏内编辑之前。","已保存的版本、分支及测试结果都会保留。","恢复编辑前状态"))return;
    await api("undo-plan",null,{entry:row.id,output});
    if(output===paths.output && (primary?.plan?.id===row.id||opponent?.plan?.id===row.id))await refresh(row.id);
    if(id("archive-dialog").open)await openArchive(row.id,output);
  }
  async function fromResult(entry,output=paths.output){
    if(!entry){
      if(!id("start").disabled){
        id("mode").value="prebattle";syncModes();return run();
      }
      await openArchive(null,output,true);
      return;
    }
    const item=await api("archive-detail",{entry,output});
    const base=item.title||item.game+" · 第 "+item.turn+" 回合";
    const description=item.kind==="prebattle"?"导入选中的旧战前存档。":
      item.original?"恢复这批原局测试共用的完整开战前存档。":
      item.opening?"使用本批第 "+item.opening+" 场实际开战前的存档，包含当时的军队和命令。":
      "旧记录仅保留交战配置，将据此重新生成测试局。";
    const note=await name("创建战术方案",description,base+" · 方案",item.tags,item.notes);
    if(!note)return;
    let created;
    if(item.kind==="prebattle" || item.original || item.opening) {
      created=(await api("import-plan",null,{entry,output,...note})).entry;
    } else {
      if(running)throw Error("已有测试正在运行");
      running=true;refreshArmies();report("正在从开战前快照创建方案…");
      try {
        const task=await TestTask.start("series",{entries:[entry],count:1,output,engine:paths.engine,create:note});
        for await(const updates of task.updates())for(const event of updates){
          if(event.message)report(event.message);
          if(event.error)throw Error(event.error);
          if(event.plan)created=event.plan;
        }
        if(!created)throw Error("未能从所选记录创建方案");
      }finally{running=false;refreshArmies();}
    }
    await openArchive(created,output);
  }
  bind("plan-fork",()=>branch(info.plan));
  bind("plan-play",()=>edit(info.plan.id));
  bind("plan-reload",()=>refresh(info.plan.id));
  bind("create-from-report",e=>fromResult(e.currentTarget.dataset.entry,e.currentTarget.dataset.output||paths.output));

  const manager=id("plan-manager"), selected=new Set();
  const kinds={auto:"测试记录",prebattle:"旧战前档",incomplete:"未完成",plan:"战术方案"};
  let all=[], shown=[], location="", reload, skipped=0;
  function protectedRow(row){return row.stars>0 && !id("manager-stars").checked;}
  function selection() {
    const active=all.filter(r=>selected.has(r.id)), total=active.reduce((n,r)=>n+r.size,0);
    const pickable=shown.filter(r=>!protectedRow(r));
    const count=pickable.filter(r=>selected.has(r.id)).length;
    id("manager-all").checked=!!pickable.length && count===pickable.length;
    id("manager-all").indeterminate=count>0 && count<pickable.length;
    id("manager-all").disabled=!pickable.length;
    id("manager-tree-label").hidden=!active.some(r=>r.kind==="plan");
    if(id("manager-tree-label").hidden)id("manager-tree").checked=false;
    id("manager-trim").disabled=!active.length || active.some(r=>r.kind!=="auto") || !active.some(r=>r.replay);
    id("manager-delete").disabled=!active.length;
    id("manager-summary").classList.remove("error");
    id("manager-summary").textContent="当前 "+shown.length+" 项 · 已选 "+active.length+" 项 · "+bytes(total)+
      (skipped?" · 跳过 "+skipped+" 项不可用档案":"");
  }
  function drawManager(){
    const host=id("manager-list"), query=id("manager-filter").value.trim().toLowerCase();
    const kind=id("manager-kind").value, age=id("manager-age").value;
    const cutoff=age==="0"?new Date().setHours(0,0,0,0):Date.now()-Math.abs(Number(age))*86400000;
    shown=all.filter(r=>(kind==="records"?r.kind!=="plan":!kind || r.kind===kind) &&
      (!age || (Number(age)<0?r.date*1000<cutoff:r.date*1000>=cutoff)) &&
      (!query || [r.title,r.campaign,r.id].join(" ").toLowerCase().includes(query)));
    const view=new Set(shown.map(r=>r.id));
    for(const key of selected)if(!view.has(key))selected.delete(key);
    host.replaceChildren();
    const frag=document.createDocumentFragment();
    for(const r of shown) {
      const label=element("label"), box=element("input"), body=element("span");
      label.className="manage-row";label.title=r.id;
      box.type="checkbox";box.disabled=protectedRow(r);
      if(box.disabled)selected.delete(r.id);
      box.checked=selected.has(r.id);
      box.onchange=()=>{box.checked?selected.add(r.id):selected.delete(r.id);selection();};
      body.append(element("strong",r.title+(r.stars?"  ★ "+r.stars:"")),
        element("small",[r.campaign,r.id,r.replay?"回放 "+bytes(r.replay):""].filter(Boolean).join(" · ")));
      label.append(box,element("small",kinds[r.kind]),body,element("small",when(r.date)),element("b",bytes(r.size)));
      frag.append(label);
    }
    host.append(frag);
    if(!shown.length)host.append(element("p","没有匹配的档案"));
    selection();
  }
  async function manage(output,callback,focus=[]){
    location=output;reload=callback;
    selected.clear(); for(const entry of focus)selected.add(entry);
    id("manager-filter").value="";id("manager-age").value="";
    id("manager-stars").checked=id("manager-tree").checked=false;
    id("manager-kind").value=focus.length?"":"records";
    id("manager-list").replaceChildren();
    if(!manager.open)manager.showModal();
    id("manager-summary").textContent="正在统计存储空间…";
    id("manager-delete").disabled=id("manager-trim").disabled=true;
    ({items:all,skipped}=await api("manage-list",{output}));drawManager();
    id("manager-list").querySelector(":checked")?.scrollIntoView({block:"nearest"});
  }
  for(const key of ["manager-filter","manager-kind","manager-age","manager-stars"])id(key).oninput=drawManager;
  id("manager-all").onchange=e=>{
    for(const r of shown)if(!protectedRow(r))e.target.checked?selected.add(r.id):selected.delete(r.id);
    drawManager();
  };
  async function remove(mode) {
    if(!selected.size)return;
    const args={output:location,mode,entries:[...selected],descendants:id("manager-tree").checked,
      include_stars:id("manager-stars").checked};
    const result=await api("manage-archive",null,args);
    const trim=mode==="trim";
    const description=Object.entries(result.counts).map(([kind,n])=>kinds[kind]+" "+n+" 份").join("、")+
      "。预计释放 "+bytes(result.bytes)+"。"+(result.moved?"保留并上移 "+result.moved+" 份子档案。":"");
    if(!await confirm(trim?"仅精简回放":"永久删除所选档案",description,
        trim?"保留统计、战损、已有分析和复测配置。清理后无法打开原版回放或补抓日志。":
        "此操作无法撤销。不会删除正式存档或回合备份。"+(args.include_stars?"本次允许删除含收藏的记录。":""),
        trim?"清理回放":"确认删除"))return;
    id("manager-delete").disabled=id("manager-trim").disabled=true;
    try{
      await api("manage-archive",null,{...args,confirm:result.token});
      manager.close();
      if(result.items.includes(id("create-from-report").dataset.entry)) {
        drawResults([],{}); id("batch-summary").hidden=id("loss-chart").hidden=true;
      }
      if(!trim && [primary,opponent].some(s=>s?.plan && result.items.includes(s.plan.id))) {
        await readGames("",paths);
      }
      await reload(result.items,trim);
      report((trim?"已精简回放":"已删除所选档案")+" · "+bytes(result.bytes));
    } finally {selection();}
  }
  bind("manager-trim",()=>remove("trim"));
  bind("manager-delete",()=>remove("delete"));
  return {sync,choose,load,restore,open,name,branch,edit,undo,manage,fromResult,renamed,when,bytes};
})();
