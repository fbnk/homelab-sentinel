// Variables used by Scriptable.
// These must be at the very top of the file. Do not edit.
// icon-color: cyan; icon-glyph: server;
// Homelab Sentinel OSS — Scriptable preview, API schema v1.
// No third-party fonts, dependencies, hard-coded deployment URLs or tokens.

const KEY = "homelab-sentinel-oss.widget.v1";
const VERSION = "dev6";
const C = {bg:"#101521",panel:"#181F2B",line:"#283343",text:"#EEF2F8",
  muted:"#98A5B9",good:"#78DB8A",bad:"#FF727D",warn:"#FFB000",unknown:"#8993A3",
  cpu:"#72A5FF",ram:"#AA91FF"};
const PALETTE = ["#00FFFF","#FFB000","#A78BFA","#74D99A"];
const HOST = /^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$/;
const HEX = /^#[a-fA-F0-9]{6}$/;
const TOKEN = /^[a-f0-9]{64}$/;
const obj = x => x !== null && typeof x === "object" && !Array.isArray(x);
const own = (x,k) => Object.prototype.hasOwnProperty.call(x,k);
const pct = x => typeof x === "number" && Number.isFinite(x) && x>=0 && x<=100;
const uint = x => Number.isSafeInteger(x) && x>=0;

function origin(value) {
  // Restrict to a DNS hostname and optional port; no credentials, paths,
  // query, fragment, IP literal, URL escapes or redirects.
  if (typeof value !== "string") return null;
  const match=/^https:\/\/([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?::([0-9]{1,5}))?\/?$/i.exec(value.trim());
  if (!match || match[1].length>253 || match[1].split(".").some(
    p=>p.length>63||p.startsWith("-")||p.endsWith("-")) ||
    !/[a-z]/i.test(match[1].split(".").pop()) ||
    (match[2] && (+match[2]<1||+match[2]>65535))) return null;
  return "https://"+match[1].toLowerCase()+(match[2]?":"+Number(match[2]):"");
}
function settings(value) {
  if (!obj(value) || !origin(value.origin) || typeof value.token!=="string" ||
      !TOKEN.test(value.token) || typeof value.color!=="string" || !HEX.test(value.color))
    throw Error("Invalid configuration");
  return {origin:origin(value.origin),token:value.token,color:value.color,
    lang:value.lang==="de"?"de":"en"};
}
function mapChecks(value,limit) {
  if (!obj(value) || Object.keys(value).length>limit) throw Error("Invalid response");
  const entries=Object.entries(value);
  if (!entries.every(([k,v])=>/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(k) &&
      (v===null||typeof v==="boolean"))) throw Error("Invalid response");
  return entries;
}
function history(value) {
  if (!Array.isArray(value)||![0,49].includes(value.length)) throw Error("Invalid history");
  if (!value.every((p,i)=>Array.isArray(p)&&p.length===2&&uint(p[0])&&
    p[0]%1800===0&&(i===0||p[0]===value[i-1][0]+1800)&&(p[1]===null||pct(p[1]))))
    throw Error("Invalid history");
  return value.map(p=>p[1]);
}
function model(payload,now=Math.floor(Date.now()/1000)) {
  if (!obj(payload)||payload.schema_version!==1||!uint(payload.generated_at)||
      payload.generated_at>now+30||now-payload.generated_at>120||!obj(payload.hosts))
    throw Error("Invalid or outdated response");
  const pairs=Object.entries(payload.hosts);
  if (!pairs.length||pairs.length>32) throw Error("Invalid host list");
  const hosts=pairs.map(([name,r])=>{
    if (!HOST.test(name)||!obj(r)||!["fresh","stale","unknown"].includes(r.state))
      throw Error("Invalid response");
    if (r.state==="unknown") return {name,state:"unknown",data:null,age:null};
    const d=r.data;
    if (!obj(d)||d.schema_version!==1||d.host!==name||!uint(d.generated_at)||
        !uint(r.received_at)||!uint(r.age_seconds)||!obj(d.metrics)||!obj(d.history)||
        d.generated_at>now+30||r.received_at>now+30) throw Error("Invalid snapshot");
    const m=d.metrics;
    for(const k of ["cpu_pct","ram_pct","disk_pct"])
      if(m[k]!==null&&!pct(m[k])) throw Error("Invalid metric");
    for(const k of ["ram_total_bytes","disk_free_bytes","uptime_seconds"])
      if(m[k]!==null&&!uint(m[k])) throw Error("Invalid metric");
    const age=Math.max(r.age_seconds,now-d.generated_at,now-r.received_at,0);
    return {name,state:r.state==="stale"||age>540?"stale":"fresh",age,
      data:{metrics:m,cpu:history(d.history.cpu),ram:history(d.history.ram),
        containers:mapChecks(d.containers,256),targets:mapChecks(d.targets,64),
        recovery:obj(d.recovery)?d.recovery:null}};
  });
  const dns=payload.dns;
  if (dns!==null&&(!obj(dns)||!["healthy","degraded","unknown"].includes(dns.state)||
    (dns.owner!==null&&!hosts.some(h=>h.name===dns.owner)))) throw Error("Invalid DNS");
  return {hosts,dns,at:payload.generated_at};
}
function counts(entries) {
  return {ok:entries.filter(e=>e[1]===true).length,total:entries.length,
    bad:entries.filter(e=>e[1]===false).length,unknown:entries.filter(e=>e[1]===null).length};
}
function health(host) {
  if(host.state!=="fresh") return host.state;
  const all=counts([...host.data.containers,...host.data.targets]);
  const r=host.data.recovery;
  const rs=r?["storage_status","backup_status","timer_status","monitor_status",
    "freshness_status","integrity_status"].map(k=>r[k]):[];
  return all.bad||rs.some(v=>["error","warning","budget-exceeded"].includes(v))?"degraded":
    all.unknown||rs.some(v=>v!=="ok"&&v!=="running")?"partial":"fresh";
}
function graphPoints(values,w,h) {
  const valid=values.filter(pct);
  if(!valid.length)return [];
  const min=Math.min(...valid),max=Math.max(...valid);
  const span=Math.max(1,max-min),mid=(max+min)/2;
  const groups=[];let group=[];
  values.forEach((v,i)=>{
    if(!pct(v)){if(group.length)groups.push(group);group=[];return;}
    group.push([2+i/Math.max(1,values.length-1)*(w-4),
      h/2-(v-mid)/span*(h-5)]);
  });
  if(group.length)groups.push(group);
  return groups;
}
const de={ONLINE:"ONLINE",STALE:"VERALTET",UNKNOWN:"UNBEKANNT",DEGRADED:"STÖRUNG",
  PARTIAL:"TEILWEISE",OFFLINE:"KEINE API",CONTAINERS:"CONTAINER",TARGETS:"PRÜFUNGEN",
  SERVICES:"DIENSTE",RECOVERY:"BACKUP",HEALTHY:"GESUND",DNS:"DNS",
  "Read only":"Nur Lesen","No history":"Kein Verlauf","No snapshot":"Keine Daten",
  "Last snapshot":"Letzte Meldung","API unavailable":"API nicht erreichbar",
  "Run setup in Scriptable":"In Scriptable einrichten","free":"frei","more":"weitere",
  "Select host via widget parameter":"Host per Widget-Parameter wählen"};
const tr=(s,l)=>l==="de"?(de[s]||s):s;
function stateInfo(state,l) {
  const x={fresh:["ONLINE",C.good],stale:["STALE",C.bad],unknown:["UNKNOWN",C.unknown],
    degraded:["DEGRADED",C.warn],partial:["PARTIAL",C.warn],offline:["OFFLINE",C.bad]}[state];
  return {label:tr(x[0],l),color:x[1]};
}
const formatPct=x=>pct(x)?Math.round(x)+"%":"—";
const duration=x=>!uint(x)?"—":x<60?x+"s":x<3600?Math.floor(x/60)+"m":
  x<86400?Math.floor(x/3600)+"h "+Math.floor(x%3600/60)+"m":
  Math.floor(x/86400)+"d "+Math.floor(x%86400/3600)+"h";
const gib=x=>uint(x)?(x/1073741824).toFixed(x<10737418240?1:0)+" GiB":"—";
const color=v=>new Color(v);
function txt(parent,value,size=12,tone=C.text,bold=false) {
  const t=parent.addText(String(value));
  t.font=bold?Font.semiboldSystemFont(size):Font.systemFont(size);
  t.textColor=color(tone);t.lineLimit=1;t.minimumScaleFactor=0.65;return t;
}
function stack(parent,horizontal=false) {
  const s=parent.addStack();horizontal?s.layoutHorizontally():s.layoutVertically();
  if(horizontal)s.centerAlignContent();s.spacing=0;return s;
}
function line(parent,left,right,tone=C.muted,size=11) {
  const r=stack(parent,true);txt(r,left,size,C.muted);r.addSpacer();txt(r,right,size,tone,true);return r;
}
function badge(parent,state,l) {
  const s=stateInfo(state,l);txt(parent,"● "+s.label,10,s.color,true);
}
function graph(parent,values,tone,w,h,l) {
  const groups=graphPoints(values,w,h);
  if(!groups.length){txt(parent,tr("No history",l),10,C.muted);return;}
  const d=new DrawContext();d.size=new Size(w,h);d.opaque=false;d.respectScreenScale=true;
  d.setStrokeColor(color(C.line));d.setLineWidth(0.6);
  for(const y of [2,h/2,h-2]){
    const p=new Path();p.move(new Point(0,y));p.addLine(new Point(w,y));d.addPath(p);d.strokePath();
  }
  d.setStrokeColor(color(tone));d.setFillColor(color(tone));d.setLineWidth(1.7);
  for(const group of groups){
    if(group.length===1){d.fillEllipse(new Rect(group[0][0]-1.5,group[0][1]-1.5,3,3));continue;}
    const p=new Path();p.move(new Point(...group[0]));
    for(const xy of group.slice(1))p.addLine(new Point(...xy));
    d.addPath(p);d.strokePath();
  }
  const image=parent.addImage(d.getImage());image.imageSize=new Size(w,h);
}
function bar(parent,value,tone,width=60) {
  const d=new DrawContext();d.size=new Size(width,4);d.opaque=false;d.respectScreenScale=true;
  d.setFillColor(color(C.line));d.fillRect(new Rect(0,0,width,4));
  if(pct(value)){d.setFillColor(color(tone));d.fillRect(new Rect(0,0,width*value/100,4));}
  const i=parent.addImage(d.getImage());i.imageSize=new Size(width,4);
}
function countBlock(parent,label,entries,l,stale) {
  const c=counts(entries),s=stack(parent);
  txt(s,tr(label,l),9,C.muted,true);
  txt(s,c.total?c.ok+"/"+c.total:"—",15,stale?C.muted:c.bad?C.bad:c.unknown?C.warn:c.total?C.good:C.muted,true);
  return s;
}
function hostHead(parent,host,tone,l) {
  const r=stack(parent,true);txt(r,host.name,17,tone,true);r.addSpacer();badge(r,health(host),l);
  parent.addSpacer(3);txt(parent,tr("Last snapshot",l)+" · "+duration(host.age),10,C.muted);
}
function serviceList(parent,host,l,max=8) {
  const entries=[...host.data.containers,...host.data.targets.map(([k,v])=>["• "+k,v])];
  if(!entries.length)return;
  parent.addSpacer(7);
  const c=counts(entries);line(parent,tr("SERVICES",l),c.ok+"/"+c.total,
    host.state!=="fresh"?C.muted:c.bad?C.bad:c.unknown?C.warn:C.good,10);
  const sorted=entries.slice().sort((a,b)=>(a[1]===false?0:a[1]===null?1:2)-(b[1]===false?0:b[1]===null?1:2));
  for(let i=0;i<Math.min(sorted.length,max);i+=2){
    const row=stack(parent,true);
    for(const [name,value] of sorted.slice(i,i+2)){
      const cell=stack(row,true);
      // Fixed conservative column widths for a large phone widget.
      cell.size=new Size(130,15);
      txt(cell,"●",10,host.state!=="fresh"?C.muted:value===true?C.good:value===false?C.bad:C.unknown);
      cell.addSpacer(4);txt(cell,name,10,host.state!=="fresh"?C.muted:C.text);
      row.addSpacer();
    }
  }
  if(sorted.length>max)txt(parent,"+"+(sorted.length-max)+" "+tr("more",l),10,C.muted);
}
function recoveryLine(parent,host,l) {
  const r=host.data?.recovery;if(!r)return;
  const fields=["storage_status","backup_status","timer_status","monitor_status","freshness_status","integrity_status"];
  const bad=fields.some(k=>["error","warning","budget-exceeded"].includes(r[k]));
  const known=fields.every(k=>r[k]==="ok"||r[k]==="running");
  parent.addSpacer(5);
  line(parent,tr("RECOVERY",l),tr(bad?"DEGRADED":known?"HEALTHY":"UNKNOWN",l),
    host.state!=="fresh"?C.muted:bad?C.warn:known?C.good:C.unknown);
}
function single(parent,host,family,tone,l) {
  hostHead(parent,host,tone,l);
  if(!host.data){parent.addSpacer(8);txt(parent,tr("No snapshot",l),12,C.muted);return;}
  const d=host.data,m=d.metrics,stale=host.state!=="fresh";
  const v=stale?C.muted:C.text;
  parent.addSpacer(7);
  if(family==="small"){
    for(const [label,value] of [["CPU",m.cpu_pct],["RAM",m.ram_pct],["SSD",m.disk_pct]])
      line(parent,label,formatPct(value),v,11);
    return;
  }
  const row=stack(parent,true);
  for(const [name,value,series,c] of [["CPU",m.cpu_pct,d.cpu,C.cpu],["RAM",m.ram_pct,d.ram,C.ram]]){
    const cell=stack(row);
    txt(cell,name+" · 24H",10,C.muted,true);
    txt(cell,formatPct(value),22,v,true);
    cell.addSpacer(3);graph(cell,series,stale?C.muted:c,126,family==="large"?34:24,l);
    row.addSpacer();
  }
  if(family!=="large")return;
  parent.addSpacer(8);
  const summary=stack(parent,true),disk=stack(summary);
  txt(disk,"SSD",9,C.muted,true);txt(disk,formatPct(m.disk_pct),17,v,true);
  disk.addSpacer(3);bar(disk,m.disk_pct,stale?C.muted:C.cpu,66);
  txt(disk,gib(m.disk_free_bytes)+" "+tr("free",l),9,C.muted);
  summary.addSpacer();countBlock(summary,"CONTAINERS",d.containers,l,stale);
  summary.addSpacer();countBlock(summary,"TARGETS",d.targets,l,stale);
  serviceList(parent,host,l,8);recoveryLine(parent,host,l);
}
function compactCard(parent,host,tone,l) {
  const p=stack(parent);p.backgroundColor=color(C.panel);p.cornerRadius=9;p.setPadding(7,8,7,8);
  const head=stack(p,true);txt(head,host.name,15,tone,true);head.addSpacer();
  txt(head,"●",11,stateInfo(health(host),l).color);
  p.addSpacer(3);
  if(!host.data){txt(p,tr("No snapshot",l),10,C.muted);return;}
  const m=host.data.metrics,stale=host.state!=="fresh";
  for(const [label,value] of [["CPU",m.cpu_pct],["RAM",m.ram_pct],["SSD",m.disk_pct]]){
    const r=stack(p,true);txt(r,label,10,C.muted);r.addSpacer(4);
    bar(r,value,stale?C.muted:tone,38);r.addSpacer();txt(r,formatPct(value),11,stale?C.muted:C.text,true);
  }
  p.addSpacer(4);graph(p,host.data.cpu,stale?C.muted:tone,112,25,l);
  line(p,"↑ "+duration(m.uptime_seconds),duration(host.age),C.muted,9);
}
function render(view,family,prefs,selector="",demo=false) {
  const w=new ListWidget();w.backgroundColor=color(C.bg);w.setPadding(12,13,11,13);w.spacing=0;
  w.refreshAfterDate=new Date(Date.now()+300000);
  const lang=prefs.lang||"en";
  const hosts=selector?view.hosts.filter(h=>h.name===selector):view.hosts;
  const head=stack(w,true);txt(head,"HOMELAB SENTINEL",family==="small"?10:12,C.text,true);
  head.addSpacer();if(demo)txt(head,"DEMO",9,C.warn,true);
  w.addSpacer(7);
  if(!hosts.length){txt(w,tr("No snapshot",lang),12,C.muted);return w;}
  const multi=hosts.length>1&&family!=="small";
  if(!multi){
    single(w,hosts[0],family,prefs.color,lang);
    if(hosts.length>1)txt(w,"+"+(hosts.length-1)+" "+tr("more",lang),9,C.muted);
  } else {
    const row=stack(w,true);
    compactCard(row,hosts[0],prefs.color,lang);row.addSpacer(7);
    compactCard(row,hosts[1],PALETTE[1],lang);
    if(hosts.length>2){w.addSpacer(5);txt(w,"+"+(hosts.length-2)+" "+tr("more",lang),10,C.muted);}
    if(family==="large"){
      if(view.dns){w.addSpacer(7);const dns=view.dns;
        line(w,"DNS",tr(dns.state==="healthy"?"HEALTHY":dns.state==="degraded"?"DEGRADED":"UNKNOWN",lang),
          dns.state==="healthy"?C.good:dns.state==="degraded"?C.warn:C.unknown);
        if(dns.owner)txt(w,"VIP · "+dns.owner,10,C.muted);}
      for(const h of hosts.slice(0,2))if(h.data){
        w.addSpacer(5);const c=counts(h.data.containers);
        line(w,h.name+" · "+tr("CONTAINERS",lang),c.total?c.ok+"/"+c.total:"—",
          h.state!=="fresh"?C.muted:c.bad?C.bad:c.unknown?C.warn:c.total?C.good:C.muted);
        recoveryLine(w,h,lang);
      }
    }
  }
  w.addSpacer();
  const footer=stack(w,true);
  txt(footer,tr("Read only",lang)+" · "+VERSION,9,C.muted);footer.addSpacer();
  if(!multi&&hosts[0].data&&family==="large")txt(footer,"↑ "+duration(hosts[0].data.metrics.uptime_seconds),9,C.muted);
  return w;
}
function errorWidget(message,l="en") {
  const w=new ListWidget();w.backgroundColor=color(C.bg);w.setPadding(12,12,12,12);
  txt(w,"HOMELAB SENTINEL",11,C.text,true);w.addSpacer(8);
  badge(w,"offline",l);w.addSpacer(5);txt(w,tr(message,l),11,C.muted);
  w.refreshAfterDate=new Date(Date.now()+300000);return w;
}
function loadPrefs(){
  return Keychain.contains(KEY)?settings(JSON.parse(Keychain.get(KEY))):null;
}
async function fetchModel(prefs){
  const r=new Request(prefs.origin+"/v1/status");
  r.method="GET";r.timeoutInterval=10;r.allowInsecureRequest=false;r.onRedirect=()=>null;
  r.headers={Authorization:"Bearer "+prefs.token,"Accept":"application/json",
    "User-Agent":"Homelab-Sentinel-Scriptable/dev6","Cache-Control":"no-cache"};
  const raw=await r.loadString();
  if(r.response?.statusCode!==200||typeof raw!=="string"||raw.length>2300000)
    throw Error("API unavailable");
  return model(JSON.parse(raw));
}
async function setup(){
  const a=new Alert();a.title="Homelab Sentinel OSS";
  a.message="Enter your own HTTPS Worker origin and its dedicated READ_TOKEN. No write token. The settings stay in Scriptable Keychain.";
  a.addTextField("https://your-worker.example.com","");
  a.addSecureTextField("Read token (64 hex characters)","");
  a.addTextField("Host color (#RRGGBB)","#00FFFF");
  a.addTextField("Language (en/de)","en");a.addAction("Verify and save");a.addCancelAction("Cancel");
  if(await a.presentAlert()!==0)return;
  try{
    const p=settings({origin:a.textFieldValue(0),token:a.textFieldValue(1).trim(),
      color:a.textFieldValue(2).trim(),lang:a.textFieldValue(3).trim().toLowerCase()});
    await fetchModel(p);Keychain.set(KEY,JSON.stringify(p));
    const ok=new Alert();ok.title="Connected";ok.message="Read-only API verified. Settings saved.";ok.addAction("OK");await ok.presentAlert();
  }catch{
    const fail=new Alert();fail.title="Setup failed";fail.message="Check HTTPS origin, read token and API availability. Previous settings were not changed.";fail.addAction("OK");await fail.presentAlert();
  }
}
function demoModel(multi=false){
  const now=Math.floor(Date.now()/1000),end=Math.floor(now/1800)*1800;
  const series=(base,amp)=>Array.from({length:49},(_,i)=>[end-(48-i)*1800,
    i===21?null:Math.round((base+amp*Math.sin(i*1.3)+amp/2*Math.sin(i*0.4))*10)/10]);
  const mk=(name,cpu,ram,disk)=>({state:"fresh",received_at:now-24,age_seconds:24,data:{
    schema_version:1,host:name,generated_at:now-24,metrics:{cpu_pct:cpu,ram_pct:ram,disk_pct:disk,
    ram_total_bytes:17179869184,disk_free_bytes:344671125504,uptime_seconds:155000},
    history:{cpu:series(cpu,3),ram:series(ram,2)},containers:{web:true,dns:true,media:true,backup:true},
    targets:{http:true,dns:true},infrastructure:{}}});
  return model({schema_version:1,generated_at:now,hosts:multi?{"node-a":mk("node-a",12,33,29),
    "node-b":mk("node-b",5,16,13)}:{"node-a":mk("node-a",12,33,29)},
    dns:multi?{state:"healthy",owner:"node-a",reason:null}:null},now);
}
async function preview(w,family){
  if(family==="small")await w.presentSmall();
  else if(family==="medium")await w.presentMedium();else await w.presentLarge();
}
async function main(){
  if(config.runsInWidget){
    let w;let p;
    try{p=loadPrefs();w=p?render(await fetchModel(p),config.widgetFamily||"large",p,
      String(args.widgetParameter||"").trim()):errorWidget("Run setup in Scriptable");}
    catch{w=errorWidget("API unavailable",p?.lang);}
    Script.setWidget(w);Script.complete();return;
  }
  const menu=new Alert();menu.title="Homelab Sentinel OSS";
  menu.addAction("Configure connection");menu.addAction("Live preview");
  menu.addAction("Demo · Single host");menu.addAction("Demo · Multi host");
  menu.addDestructiveAction("Remove saved connection");menu.addCancelAction("Cancel");
  const choice=await menu.presentSheet();
  if(choice===0)await setup();
  if(choice===4){
    const confirm=new Alert();confirm.title="Remove OSS connection?";confirm.addDestructiveAction("Remove");confirm.addCancelAction("Cancel");
    if(await confirm.presentAlert()===0&&Keychain.contains(KEY))Keychain.remove(KEY);
  }
  if([1,2,3].includes(choice)){
    const size=new Alert();size.title="Widget size";size.addAction("Large");size.addAction("Medium");size.addAction("Small");size.addCancelAction("Cancel");
    const i=await size.presentSheet();if(i<0){Script.complete();return;}
    const family=["large","medium","small"][i];let p,w;
    try{
      p=choice===1?loadPrefs():{color:PALETTE[0],lang:"en"};
      w=p?render(choice===1?await fetchModel(p):demoModel(choice===3),family,p,"",choice!==1):
        errorWidget("Run setup in Scriptable");
    }catch{w=errorWidget("API unavailable",p?.lang);}
    await preview(w,family);
  }
  Script.complete();
}

await main();
