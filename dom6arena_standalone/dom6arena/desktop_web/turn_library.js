"use strict";

const TurnLibrary = (() => {
  const shelf=id("snapshot-shelf"), query=id("snapshot-query"), page=id("snapshot-page");
  const form=id("snapshot-form"), name=id("snapshot-name"), copy=id("snapshot-copy"), play=id("snapshot-open");
  const calendar=new Intl.DateTimeFormat("zh-CN",{dateStyle:"medium",timeStyle:"short"});
  let output, entries=[], current, revision=0, view, waiting=false, target=null;

  function destination(province) {
    target=province;
    const label=id("snapshot-target-province");
    label.textContent=province ? "定位到省 "+province : "从本回合选军";
    for (const btn of id("snapshot-reports").querySelectorAll("button"))
      btn.setAttribute("aria-pressed",String(Number(btn.value)===province));
  }

  for (const side of ["player","enemy"]) {
    id("snapshot-"+side).onclick=()=>{
      if (waiting || !view) return;
      if (output!==paths.output) return note("请先切换至该档案的输出目录",true);
      if (side==="enemy" && !primary) return note("请先选择我方存档",true);
      id("archive-dialog").close();
      useBackup(side,current,view.file,target).catch(error=>status(error.message));
    };
  }

  function note(text, error=false) {
    const el=id("snapshot-status");
    el.textContent=text;
    el.hidden=!text;
    el.classList.toggle("error",error);
  }

  function flag(node, n) {
    const image=nationFlag(n);
    if (image) node.prepend(image.cloneNode());
    return node;
  }

  function drawShelf() {
    const groups=new Map(), term=query.value.trim().toLowerCase();
    for (const row of entries) {
      if (!(row.game+" 第 "+row.turn+" 回合").toLowerCase().includes(term)) continue;
      if (!groups.has(row.campaign)) groups.set(row.campaign,[]);
      groups.get(row.campaign).push(row);
    }
    shelf.replaceChildren();
    for (const rows of groups.values()) {
      const group=element("details"), title=element("summary",rows[0].game);
      title.append(element("small",rows.length+" 回合"));
      group.append(title);
      group.open=!!term || rows.includes(current) || groups.size<8;
      for (const row of rows.sort((a,b)=>b.turn-a.turn)) {
        const button=element("button","第 "+row.turn+" 回合");
        button.append(element("small",calendar.format(row.time*1000)));
        button.setAttribute("aria-pressed",String(row===current));
        button.onclick=()=>select(row,button);
        group.append(button);
      }
      shelf.append(group);
    }
    if (!groups.size) shelf.append(element("small",entries.length?"没有匹配的回合":"尚无备份"));
  }

  function reports(data) {
    view=data;
    const body=id("snapshot-reports"), table=element("table");
    body.replaceChildren();
    destination(null);
    id("snapshot-enemy").disabled=!primary;
    id("snapshot-enemy").title=primary ? "保留我方名单，切换敌方地图" : "请先选择我方存档";
    id("snapshot-player").title="切换我方地图";
    for (const btn of id("snapshot-views").children)
      btn.setAttribute("aria-pressed",String(btn.value===view.file));
    if (!view.reports.length) {
      body.append(element("p","该视角没有战报"));
      return;
    }
    table.className="archive-table";
    cells(table.createTHead().insertRow(),["省份","进攻方","战前 → 战后","防守方","战前 → 战后"],true);
    const list=table.createTBody();
    for (const report of view.reports) {
      const tr=list.insertRow();
      const jump=element("button",report.province);
      jump.value=report.province;
      jump.title="选军时定位到省 "+report.province;
      jump.setAttribute("aria-pressed","false");
      jump.onclick=()=>destination(target===report.province ? null : report.province);
      tr.insertCell().append(jump);
      for (const side of [report.attacker,report.defender]) {
        tr.insertCell().append(flag(element("span",side.name),side.nation));
        tr.insertCell().textContent=side.before ? side.before+" → "+side.after : "—";
      }
    }
    body.append(table);
  }

  async function select(row,button) {
    const ticket=++revision;
    current=row;
    view=null;
    form.hidden=page.hidden=true;
    if (button) {
      shelf.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed","false");
      button.setAttribute("aria-pressed","true");
    } else {
      drawShelf();
      shelf.querySelector('[aria-pressed="true"]')?.scrollIntoView({block:"nearest"});
    }
    note("正在读取回合…");
    try {
      const data=await api("turn-backup",{output,snapshot:row.id});
      if (ticket!==revision) return;
      if (!data.views.length) throw new Error("没有可用的国家回合文件");
      id("snapshot-title").textContent=row.game+" · 第 "+row.turn+" 回合";
      id("snapshot-date").textContent="备份于 "+calendar.format(row.time*1000);
      id("snapshot-path").textContent=data.path;
      id("snapshot-path").parentElement.open=false;
      const tabs=id("snapshot-views");
      tabs.replaceChildren();
      for (const v of data.views) {
        const btn=flag(element("button",v.name+" · "+v.reports.length),v.nation);
        btn.value=btn.title=v.file;
        btn.onclick=()=>reports(v);
        tabs.append(btn);
      }
      reports(data.views.find(v=>v.file===primary?.filename) || data.views[0]);
      page.hidden=false;
      id("snapshot-content").scrollTop=0;
      note("");
    } catch (error) { if (ticket===revision) note(error.message,true); }
  }

  async function open(folder) {
    const ticket=++revision, old=output===folder && current?.id;
    output=folder;
    entries=[];
    shelf.replaceChildren();
    query.value="";
    view=null;
    form.hidden=page.hidden=true;
    note("正在读取备份目录…");
    try {
      const data=await api("turn-backups",{output});
      if (ticket!==revision) return;
      entries=data.entries;
      backupOptions(entries,output);
      id("snapshot-query").title=data.path;
      if (!id("turn-library").hidden)
        id("archive-status").textContent=entries.length+" 份回合备份"+(data.skipped?" · "+data.skipped+" 份索引异常":"");
      if (!entries.length) {
        drawShelf();
        note("备份目录　"+data.path);
        return;
      }
      await select(entries.find(r=>r.id===old) || entries.find(r=>r.id===primary?.snapshot) ||
        entries.find(r=>r.game===primary?.game) || entries[0]);
    } catch(error) { if(ticket===revision) note(error.message,true); }
  }

  async function action(fn) {
    if (waiting || !view) return;
    waiting=true;
    const ticket=revision;
    const controls=[copy,play,...form.querySelectorAll("button,input")];
    controls.forEach(e=>e.disabled=true);
    try { await fn(ticket); }
    catch(error) { if (ticket===revision) note(error.message,true); }
    finally {
      controls.forEach(e=>e.disabled=false);
      waiting=false;
      if (!form.hidden && ticket===revision) name.select();
    }
  }
  query.oninput=drawShelf;
  id("snapshot-reload").onclick=()=>open(output);
  play.onclick=()=>action(async ticket=>{
    const observer=view;
    note("正在打开 "+observer.name+" 的临时副本…");
    await api("open-turn",null,{output,snapshot:current.id,turn:observer.file,engine:paths.engine});
    if (ticket===revision) note("已在 Dominions 6 中打开 "+observer.name+" 的临时副本");
  });
  copy.onclick=()=>action(async ticket=>{
    const taken=await api("games",{root:defaultRoot});
    if (ticket!==revision) return;
    const prefix=current.game.replace(/[^A-Za-z0-9_-]/g,"").replace(/^[-_]+/,"").slice(0,18) || "Turn";
    name.value=nextBackupName(prefix+"_T"+current.turn,new Set(Object.keys(taken).map(n=>n.toLowerCase())));
    id("snapshot-target").textContent="保存到 "+defaultRoot+"　";
    note("");
    form.hidden=false;
  });
  id("snapshot-cancel").onclick=()=>{form.hidden=true;note("");};
  form.onsubmit=event=>{
    event.preventDefault();
    action(async ticket=>{
      note("正在复制完整回合…");
      const result=await api("copy-turn",null,{output,snapshot:current.id,name:name.value});
      registerMainCopy(result);
      if (ticket===revision) {
        form.hidden=true;
        note("已创建 "+result.path);
      }
      status("已创建回合副本 "+result.name);
    });
  };
  return {open};
})();
