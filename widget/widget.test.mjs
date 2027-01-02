// Node tests exercise the standalone Scriptable source via a mocked host API.
// They do not prove iOS layout, refresh timing, or native API behavior.
import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const source=readFileSync(new URL("./Homelab-Sentinel.js",import.meta.url),"utf8");
assert.match(source,/\nawait main\(\);\s*$/);
function context(extra={},outlines=false){
  const tree=()=>({
    children:[],addText(value){const t={value};this.children.push(t);return t;},
    addStack(){const t=tree();this.children.push(t);return t;},
    addImage(image){const t={image};this.children.push(t);return t;},
    addSpacer(length){this.children.push({spacer:true,length});},setPadding(){},layoutHorizontally(){},layoutVertically(){},centerAlignContent(){}
  });
  const noop=()=>{};
  const ctx=vm.createContext({
    ListWidget:function(){return tree();},
    Color:function(value){this.value=value;},Size:function(w,h){this.width=w;this.height=h;},
    Point:function(){},Rect:function(){},Path:function(){this.move=noop;this.addLine=noop;if(outlines){this.addQuadCurve=noop;this.closeSubpath=noop;}},
    DrawContext:function(){
      const fills=[],strokes=[],paths=[];
      let fill,stroke;
      this.setFillColor=c=>{fill=c.value;};this.setStrokeColor=c=>{stroke=c.value;};
      for(const k of ["setLineWidth","addPath"])this[k]=noop;
      this.strokePath=()=>strokes.push(stroke);
      this.fillEllipse=this.fillRect=()=>fills.push(fill);
      if(outlines)this.fillPath=()=>paths.push(fill);
      this.getImage=()=>({fills,strokes,paths});
    },
    Font:{systemFont:noop,semiboldSystemFont:noop},...extra
  });
  vm.runInContext(source.replace(/\nawait main\(\);\s*$/,"")+
    "\nglobalThis.api={origin,settings,model,counts,recoveryState,health,graphPoints,render,demoModel,fetchModel,wordmark,clockTime,WORDMARK_GLYPHS,parseHostColors,hostAccent,loadPrefs,main};",ctx);
  return ctx.api;
}
const p={color:"#00FFFF",lang:"en"};
const texts=w=>w.children.flatMap(x=>x.children?texts(x):typeof x.value==="string"?[x.value]:[]);
const plain=x=>JSON.parse(JSON.stringify(x));
const now=1800000000;
function payload(state="fresh"){
  return {schema_version:1,generated_at:now,hosts:{server:{state,received_at:now-5,
    age_seconds:5,data:{schema_version:1,host:"server",generated_at:now-5,
    metrics:{cpu_pct:0,ram_pct:null,disk_pct:29,ram_total_bytes:null,disk_free_bytes:0,uptime_seconds:0},
    history:{cpu:[],ram:[]},containers:{web:true,dns:null},targets:{http:true}}}},dns:null};
}
test("widget: HTTPS origin rejects credentials, path, query and URL escapes",()=>{
  const a=context();
  assert.equal(a.origin("https://example.com/"),"https://example.com");
  for(const x of ["http://example.com","https://user@example.com","https://example.com/path",
    "https://example.com?x=1","https://example.com#x","https://example.com:99999",
    "https://example.com%2fother","https://127.0.0.1","https://-bad.com"])
    assert.equal(a.origin(x),null);
  assert.throws(()=>a.settings({origin:"https://example.com",token:"bad",color:"#00FFFF"}));
});
test("widget: preserves zero and unknown metrics, partial checks are not green",()=>{
  const a=context(),m=a.model(payload(),now),h=m.hosts[0];
  assert.equal(h.data.metrics.cpu_pct,0);
  assert.equal(h.data.metrics.ram_pct,null);
  assert.equal(a.health(h),"partial");
  const t=texts(a.render(m,"large",p));
  assert.ok(t.includes("0%"));assert.ok(t.includes("—"));assert.ok(t.includes("PARTIAL")||t.includes("● PARTIAL"));
});
test("widget: absent optional recovery stays neutral; malformed present recovery stays partial",()=>{
  const a=context();
  for(const multi of [false,true]){
    const m=a.demoModel(multi);
    assert.ok(m.hosts.every(host=>host.data.recovery===null));
    assert.ok(m.hosts.every(host=>a.health(host)==="fresh"),
      "hosts without configured recovery retain baseline health");
    const baseline=texts(a.render(m,"large",p));
    assert.ok(!baseline.includes("PARTIAL"),"absent recovery must not degrade health");
    assert.ok(!baseline.includes("RECOVERY"));
    for(const host of m.hosts)host.data.recovery={};
    assert.ok(m.hosts.every(host=>a.health(host)==="partial"),
      "present but incomplete recovery remains conservative");
    assert.ok(texts(a.render(m,"large",p)).includes("UNKNOWN"),
      "malformed present recovery is shown as unknown, not healthy");
    for(const host of m.hosts)host.data.recovery={monitor_status:"disabled"};
    assert.ok(m.hosts.every(host=>a.health(host)==="partial"),
      "disabled monitor does not hide missing required recovery fields");
  }
});

test("widget: wire model distinguishes absent recovery from every invalid present type",()=>{
  const a=context();
  for(const multi of [false,true]){
    const d=payload();
    d.hosts.server.data.containers={web:true};d.hosts.server.data.targets={http:true};
    if(multi){
      d.hosts.second=structuredClone(d.hosts.server);
      d.hosts.second.data.host="second";
    }
    const absent=a.model(d,now);
    assert.ok(absent.hosts.every(h=>a.health(h)==="fresh"));
    assert.ok(!texts(a.render(absent,"large",p)).includes("RECOVERY"));
    for(const value of [null,[],"disabled",false,0,{}, {monitor_status:"disabled"}]){
      const malformed=structuredClone(d);
      for(const row of Object.values(malformed.hosts))row.data.recovery=value;
      const m=a.model(malformed,now);
      assert.ok(m.hosts.every(h=>a.health(h)==="partial"),JSON.stringify(value));
      const rendered=texts(a.render(m,"large",p));
      assert.equal(rendered.filter(t=>t==="UNKNOWN").length,m.hosts.length);
      assert.ok(!rendered.includes("HEALTHY"));
    }
  }
});

test("widget: disabled is neutral only for optional recovery monitor",()=>{
  const a=context(),good={storage_status:"ok",backup_status:"ok",timer_status:"ok",
    monitor_status:"disabled",freshness_status:"ok",integrity_status:"ok"};
  const d=payload();d.hosts.server.data.containers={web:true};d.hosts.server.data.targets={http:true};
  d.hosts.server.data.recovery=good;
  assert.equal(a.health(a.model(d,now).hosts[0]),"fresh");
  for(const key of Object.keys(good)){
    const changed=payload();changed.hosts.server.data.containers={web:true};changed.hosts.server.data.targets={http:true};
    changed.hosts.server.data.recovery={...good,[key]:"unknown"};
    assert.equal(a.health(a.model(changed,now).hosts[0]),"partial",key+" unknown");
    const failedValue={
      storage_status:"warning",backup_status:"error",timer_status:"error",
      monitor_status:"error",freshness_status:"warning",integrity_status:"warning"
    }[key];
    const failed=payload();failed.hosts.server.data.containers={web:true};failed.hosts.server.data.targets={http:true};
    failed.hosts.server.data.recovery={...good,[key]:failedValue};
    assert.equal(a.health(a.model(failed,now).hosts[0]),"degraded",key+" failure");
    if(key!=="monitor_status"){
      const disabled=payload();disabled.hosts.server.data.containers={web:true};disabled.hosts.server.data.targets={http:true};
      disabled.hosts.server.data.recovery={...good,[key]:"disabled"};
      assert.equal(a.health(a.model(disabled,now).hosts[0]),"partial",key+" disabled");
    }
  }
  const missing=payload();missing.hosts.server.data.recovery={...good};
  delete missing.hosts.server.data.recovery.integrity_status;
  assert.equal(a.health(a.model(missing,now).hosts[0]),"partial");
});

test("widget: recovery aggregation is consistent in large single and multi-host renders",()=>{
  const a=context(),good={storage_status:"ok",backup_status:"ok",timer_status:"ok",
    monitor_status:"disabled",freshness_status:"ok",integrity_status:"ok"};
  for(const multi of [false,true]){
    const m=a.demoModel(multi);
    for(const host of m.hosts)host.data.recovery={...good};
    const rendered=texts(a.render(m,"large",p));
    assert.ok(rendered.includes("RECOVERY"));
    assert.ok(rendered.includes("HEALTHY"));
    for(const host of m.hosts){
      host.data.recovery={...good,monitor_status:"unknown"};
    }
    assert.ok(texts(a.render(m,"large",p)).includes("UNKNOWN"));
    for(const host of m.hosts)host.data.recovery={...good,monitor_status:"running"};
    assert.ok(texts(a.render(m,"large",p)).includes("UNKNOWN"),
      "running is not valid for monitor_status");
    for(const host of m.hosts)host.data.recovery={...good,backup_status:"running"};
    assert.ok(texts(a.render(m,"large",p)).includes("HEALTHY"),
      "running is accepted only for backup_status by widget semantics");
    for(const host of m.hosts)host.data.recovery={...good,backup_status:"disabled"};
    assert.ok(texts(a.render(m,"large",p)).includes("UNKNOWN"));
    for(const host of m.hosts){
      host.data.recovery={...good};delete host.data.recovery.integrity_status;
    }
    assert.ok(texts(a.render(m,"large",p)).includes("UNKNOWN"));
  }
});

test("widget: recovery rejects unknown enum values and every required field",()=>{
  const a=context(),good={storage_status:"ok",backup_status:"ok",timer_status:"ok",
    monitor_status:"disabled",freshness_status:"ok",integrity_status:"ok"};
  assert.equal(a.recoveryState(good),"good");
  assert.equal(a.recoveryState({...good,backup_status:"running"}),"good");
  for(const key of Object.keys(good)){
    assert.equal(a.recoveryState({...good,[key]:"unknown"}),"unknown",key+" unknown");
    assert.equal(a.recoveryState({...good,[key]:"invalid"}),"unknown",key+" invalid");
    if(key!=="monitor_status"){
      assert.equal(a.recoveryState({...good,[key]:"disabled"}),"unknown",key+" disabled");
    }
  }
  assert.equal(a.recoveryState({...good,monitor_status:"running"}),"unknown");
  assert.equal(a.recoveryState({...good,timer_status:"running"}),"unknown");
  const missing={...good};delete missing.backup_status;
  assert.equal(a.recoveryState(missing),"unknown");
  assert.equal(a.recoveryState(null),"unknown");
});

test("widget: freshness is independently checked and stale data not labeled online",()=>{
  const a=context(),d=payload();d.hosts.server.data.generated_at=now-600;
  const m=a.model(d,now);
  assert.equal(m.hosts[0].state,"stale");
  assert.ok(texts(a.render(m,"large",p)).includes("● STALE"));
  assert.throws(()=>a.model({...d,generated_at:now-121},now));
});
test("widget: missing history produces no fabricated chart, gaps split paths",()=>{
  const a=context();
  assert.deepEqual(plain(a.graphPoints([],100,30)),[]);
  const groups=a.graphPoints([0,5,null,2,2],100,30);
  assert.equal(groups.length,2);assert.equal(groups[0].length,2);
  assert.ok(groups.flat().every(([x,y])=>Number.isFinite(x)&&Number.isFinite(y)));
});
test("widget: DNS group states and VIP owner render without inventing an owner",()=>{
  const a=context(),m=a.demoModel(true);
  for(const [state,owner,label] of [
    ["healthy","node-a","HEALTHY"],
    ["degraded",null,"DEGRADED"],
    ["unknown",null,"UNKNOWN"]
  ]){
    m.dns={state,owner,reason:null};
    const rendered=texts(a.render(m,"large",p));
    assert.ok(rendered.includes(label),state);
    assert.equal(rendered.some(t=>t.startsWith("VIP · ")),owner!==null,state);
    if(owner)assert.ok(rendered.includes("VIP · "+owner));
  }
});

test("widget: single and multi demo render all sizes without network or Keychain",()=>{
  const a=context();
  for(const multi of [false,true])for(const family of ["small","medium","large"]){
    const t=texts(a.render(a.demoModel(multi),family,p,"",true));
    assert.ok(t.includes("DEMO"));assert.ok(t.includes("node-a"));
    if(multi&&family!=="small")assert.ok(t.includes("node-b"));
    if(!multi)assert.ok(!t.includes("DNS"));
  }
});
test("widget: explicit host selector, no silent fallback to another host",()=>{
  const a=context(),m=a.demoModel(true);
  assert.ok(texts(a.render(m,"large",p,"node-b")).includes("node-b"));
  const t=texts(a.render(m,"large",p,"missing"));
  assert.ok(t.includes("No snapshot"));assert.ok(!t.includes("node-a"));
});
test("widget: unknown host and unhealthy services render safely",()=>{
  const a=context(),d=payload();
  d.hosts.server={state:"unknown",data:null,received_at:null,age_seconds:null};
  assert.ok(texts(a.render(a.model(d,now),"large",p)).includes("No snapshot"));
  const bad=payload();bad.hosts.server.data.containers.web=false;
  assert.equal(a.health(a.model(bad,now).hosts[0]),"degraded");
});
test("widget: GET only, TLS required, redirects blocked, non-200 fails",async()=>{
  let request;const payloadNow=payload();const ts=Math.floor(Date.now()/1000);
  payloadNow.generated_at=ts;payloadNow.hosts.server.received_at=ts-5;
  payloadNow.hosts.server.data.generated_at=ts-5;
  const a=context({Request:function(url){request=this;this.url=url;
    this.response={statusCode:200};this.loadString=async()=>JSON.stringify(payloadNow);}});
  const prefs={origin:"https://example.com",token:"a".repeat(64),color:"#00FFFF"};
  await a.fetchModel(prefs);
  assert.equal(request.url,"https://example.com/v1/status");
  assert.equal(request.method,"GET");assert.equal(request.allowInsecureRequest,false);
  assert.equal(request.onRedirect(),null);assert.equal(request.headers.Authorization,"Bearer "+prefs.token);
  const b=context({Request:function(){this.response={statusCode:401};this.loadString=async()=>"";}});
  await assert.rejects(b.fetchModel(prefs),/API unavailable/);
});

test("widget: successful API update time appears in both layouts and all sizes",()=>{
  const a=context();
  for(const multi of [false,true])for(const family of ["small","medium","large"]){
    const m=a.demoModel(multi);
    const t=texts(a.render(m,family,p,"",true));
    assert.ok(t.includes(a.clockTime(m.at)));
  }
  assert.match(a.clockTime(now),/^\d{2}:\d{2}:\d{2}$/);
});
test("widget: local wordmark covers host identifier alphabet and has native fallback",()=>{
  const a=context({},true),m=a.demoModel(false);
  assert.equal(Object.keys(a.WORDMARK_GLYPHS).length,65);
  const w=a.render(m,"large",p);
  assert.ok(!texts(w).includes("node-a"),"short host is rendered as outline image");
  m.hosts[0].name="a-very-long-hostname-that-must-fall-back";
  assert.ok(texts(a.render(m,"large",p)).includes(m.hosts[0].name));
});
test("widget: service rows retain fixed columns and a trailing cell spacer",()=>{
  const a=context(),m=a.demoModel(false);
  const w=a.render(m,"large",p);
  const flatten=n=>[n,...(n.children||[]).flatMap(flatten)];
  const cells=flatten(w).filter(n=>n.size?.width===130&&n.size?.height===15);
  assert.equal(cells.length,6);
  assert.ok(cells.every(n=>n.children[0].value==="●"&&n.children.at(-1).spacer===true&&n.children.at(-1).length===undefined));
  assert.ok(texts(w).includes("http (check)"));
});

test("widget: missing history reserves the same chart footprint",()=>{
  const a=context(),m=a.demoModel(false);
  m.hosts[0].data.ram=[];
  const flatten=n=>[n,...(n.children||[]).flatMap(flatten)];
  for(const [family,height] of [["large",34],["medium",24]]){
    const nodes=flatten(a.render(m,family,p));
    const empty=nodes.find(n=>n.size?.width===126&&n.size?.height===height);
    assert.ok(empty);
    assert.ok(texts(empty).includes("No history"));
    assert.ok(nodes.some(n=>n.imageSize?.width===126&&n.imageSize?.height===height));
  }
});

test("widget: free capacity has a fixed gap below SSD usage bar",()=>{
  const a=context(),m=a.demoModel(false),w=a.render(m,"large",p);
  const flatten=n=>[n,...(n.children||[]).flatMap(flatten)];
  const disk=flatten(w).find(n=>n.children?.[0]?.value==="SSD");
  assert.ok(disk);
  const barIndex=disk.children.findIndex(n=>n.imageSize?.width===66&&n.imageSize?.height===4);
  assert.ok(barIndex>=0);
  assert.equal(disk.children[barIndex+1].spacer,true);
  assert.equal(disk.children[barIndex+1].length,3);
  assert.match(disk.children[barIndex+2].value,/GiB free$/);
});

const savedConnection={origin:"https://example.com",token:"a".repeat(64),color:"#123456",lang:"de"};
const nodes=n=>[n,...(n.children||[]).flatMap(nodes)];
const coloredText=(w,name)=>nodes(w).find(n=>n.value===name)?.textColor?.value;
const outlineColors=w=>nodes(w).filter(n=>n.image?.paths.length).map(n=>n.image.paths[0]);

test("widget: bounded own-entry host color maps with legacy settings compatibility",()=>{
  const a=context();
  const legacy=a.settings(savedConnection);
  assert.deepEqual(plain(legacy),{...savedConnection,hostColors:{}});
  assert.equal(Object.getPrototypeOf(legacy.hostColors),null);
  const map=a.parseHostColors('{"constructor":"#FFB000","toString":"#00FFFF","node-a":"#Ab1234"}');
  const prefs=a.settings({...savedConnection,hostColors:map});
  assert.equal(a.hostAccent(prefs,"constructor","#111111"),"#FFB000");
  assert.equal(a.hostAccent(prefs,"toString","#111111"),"#00FFFF");
  assert.equal(a.hostAccent(prefs,"node-a","#111111"),"#Ab1234");
  assert.equal(a.hostAccent(prefs,"Node-a","#111111"),"#111111");
  assert.equal(a.hostAccent(prefs,"hasOwnProperty","#111111"),"#111111");
  assert.equal(a.hostAccent({hostColors:Object.create({inherited:"#00FFFF"})},"inherited","#111111"),"#111111");
  assert.equal(a.hostAccent(Object.create({hostColors:map}),"node-a","#111111"),"#111111");
  const max=Object.fromEntries(Array.from({length:32},(_,i)=>["node-"+i,"#000000"]));
  assert.equal(Object.keys(a.parseHostColors(JSON.stringify(max))).length,32);
  assert.equal(a.parseHostColors(JSON.stringify({["n".repeat(63)]:"#123456"}))["n".repeat(63)],"#123456");
  assert.deepEqual(plain(a.parseHostColors("  ")),{});
  assert.deepEqual(plain(a.parseHostColors("{}")),{});
  for(const raw of ["null","[]","false","1",'"#00FFFF"',"{",'{ "node-a": "#123" }',
    '{"node-a":"#ABCDEF00"}','{"node-a":123}', '{"node-a":["#00FFFF"]}',
    '{"node-a":"#00FFFF "}','{"node-a ":"#00FFFF"}',
    '{"node-a/b":"#00FFFF"}','{"":"#00FFFF"}','{"__proto__":"#00FFFF"}',
    JSON.stringify({["n".repeat(64)]:"#123456"}),JSON.stringify({...max,extra:"#000000"}),
    " ".repeat(8193)]){
    assert.throws(()=>a.parseHostColors(raw),undefined,"invalid JSON map");
  }
  for(const hostColors of [null,[],{"node-a":"bad"},JSON.parse('{"__proto__":"#00FFFF"}')])
    assert.throws(()=>a.settings({...savedConnection,hostColors}),/Invalid host colors/);
  const roundtrip=a.settings(JSON.parse(JSON.stringify(prefs)));
  assert.equal(a.hostAccent(roundtrip,"constructor","#111111"),"#FFB000");
  assert.equal(a.hostAccent(roundtrip,"hasOwnProperty","#111111"),"#111111");
});

test("widget: host accents follow exact identifier across all sizes, host positions and selection",()=>{
  const a=context(),m=a.demoModel(true);
  const custom=a.settings({...savedConnection,lang:"en",hostColors:{"node-a":"#DE1234","node-b":"#ABCDEF"}});
  for(const family of ["small","medium","large"]){
    for(const [name,tone] of [["node-a","#DE1234"],["node-b","#ABCDEF"]]){
      assert.equal(coloredText(a.render(m,family,custom,name),name),tone,"selected "+family);
      assert.equal(coloredText(a.render({...m,hosts:m.hosts.filter(h=>h.name===name)},family,custom),name),tone);
    }
    let w=a.render(m,family,custom);
    assert.equal(coloredText(w,"node-a"),"#DE1234");
    assert.equal(coloredText(w,"node-b"),family==="small"?undefined:"#ABCDEF");
    const reversed={...m,hosts:[...m.hosts].reverse()};
    w=a.render(reversed,family,custom);
    assert.equal(coloredText(w,"node-a"),"#DE1234");
    assert.equal(coloredText(w,"node-b"),family==="small"?undefined:"#ABCDEF");
    if(family!=="small")assert.ok(texts(w).indexOf("node-a")<texts(w).indexOf("node-b"));
    assert.deepEqual(plain(reversed.hosts.map(h=>h.name)),["node-b","node-a"]);
    assert.equal(coloredText(a.render(reversed,family,custom,"node-b"),"node-b"),"#ABCDEF");
  }
  // Existing vector wordmark code must receive the same accents, not just
  // the fallback text rendering used by the other tests.
  const native=context({},true),view=native.demoModel(true);
  for(const family of ["small","medium","large"]){
    assert.deepEqual(outlineColors(native.render(view,family,custom)),
      family==="small"?["#DE1234"]:["#DE1234","#ABCDEF"]);
    assert.deepEqual(outlineColors(native.render(view,family,custom,"node-b")),["#ABCDEF"]);
    assert.deepEqual(outlineColors(native.render({...view,hosts:[...view.hosts].reverse()},family,custom)),
      family==="small"?["#DE1234"]:["#DE1234","#ABCDEF"]);
  }
});

test("widget: unmapped hosts retain positional fallback and healthy/stale/status styles stay independent",()=>{
  const a=context(),m=a.demoModel(true);
  const legacy=a.settings({...savedConnection,lang:"en"});
  const one=a.settings({...savedConnection,lang:"en",hostColors:{"node-b":"#13579B"}});
  for(const family of ["small","medium","large"]){
    const w=a.render(m,family,legacy);
    assert.equal(coloredText(w,"node-a"),"#123456");
    assert.equal(coloredText(w,"node-b"),family==="small"?undefined:"#FFB000");
    assert.equal(coloredText(a.render(m,family,legacy,"node-b"),"node-b"),"#123456");
    assert.equal(coloredText(a.render(m,family,one),"node-a"),"#123456");
  }
  const compact=a.render(m,"medium",one);
  assert.ok(nodes(compact).some(n=>n.imageSize?.width===38&&n.image?.fills.includes("#13579B")));
  assert.ok(nodes(compact).some(n=>n.imageSize?.width===112&&n.image?.strokes.includes("#13579B")));
  assert.ok(nodes(compact).filter(n=>n.value==="●").every(n=>n.textColor.value==="#78DB8A"));
  const stale={...m.hosts[1],state:"stale"};
  const staleView={...m,hosts:[m.hosts[0],stale]};
  const w=a.render(staleView,"large",one);
  assert.equal(coloredText(w,"node-b"),"#13579B");
  assert.ok(nodes(w).some(n=>n.value==="●"&&n.textColor.value==="#FF727D"));
  assert.ok(nodes(w).some(n=>n.imageSize?.width===38&&n.image?.fills.includes("#98A5B9")));
  assert.ok(nodes(w).some(n=>n.imageSize?.width===112&&n.image?.strokes.includes("#98A5B9")));
  for(const family of ["small","medium","large"]){
    const single=a.render(staleView,family,one,"node-b");
    assert.equal(coloredText(single,"● STALE"),"#FF727D");
  }
  assert.equal(coloredText(a.render(m,"large",one,"node-b"),"● ONLINE"),"#78DB8A");
  const chosen=a.render(m,"large",one,"node-b");
  assert.ok(nodes(chosen).some(n=>n.imageSize?.width===126&&n.image?.strokes.includes("#72A5FF")));
  assert.ok(nodes(chosen).some(n=>n.imageSize?.width===126&&n.image?.strokes.includes("#AA91FF")));
  const hostile=m.hosts[1].data.containers;m.hosts[1].data.containers=[...hostile,["failed",false]];
  assert.equal(coloredText(a.render(m,"large",one,"node-b"),"● DEGRADED"),"#FFB000");
});

function localSettingsUI(initial,replies){
  let saved=initial===null?null:JSON.stringify(initial);
  const calls={get:0,set:0,remove:0,complete:0,request:0},dialogs=[];
  const a=context({
    config:{runsInWidget:false},
    Script:{complete(){calls.complete++;}},
    Keychain:{contains(){return saved!==null;},get(){calls.get++;return saved;},
      set(key,value){assert.equal(key,"homelab-sentinel-oss.widget.v1");saved=value;calls.set++;},
      remove(){saved=null;calls.remove++;}},
    Request:function(){calls.request++;throw Error("No network allowed for colors");},
    Alert:function(){
      const reply=replies.shift(), dialog={titles:[],fields:[]};dialogs.push(dialog);
      assert.ok(reply,"unexpected alert");
      Object.defineProperty(this,"title",{set:v=>{dialog.title=v;}});
      Object.defineProperty(this,"message",{set:v=>{dialog.message=v;}});
      this.addAction=this.addDestructiveAction=this.addCancelAction=v=>dialog.titles.push(v);
      this.addTextField=(label,value)=>dialog.fields.push({label,value});
      this.addSecureTextField=()=>assert.fail("Color editor must not prompt for credentials");
      this.textFieldValue=i=>reply.fields?.[i];
      this.presentAlert=this.presentSheet=async()=>reply.choice;
    }});
  return {a,dialogs,calls,raw:()=>saved};
}
test("widget: color editor updates Keychain via app menu without network or token display",async()=>{
  const f=localSettingsUI(savedConnection,[
    {choice:4},{choice:0,fields:["#010203",'{"node-a":"#00FFFF","node-b":"#FFB000"}']},{choice:0}]);
  await f.a.main();
  assert.equal(f.dialogs[0].titles[4],"Configure host colors");
  assert.deepEqual(f.dialogs[1].fields.map(x=>x.value),["#123456","{}"]);
  assert.deepEqual(JSON.parse(f.raw()),{...savedConnection,color:"#010203",
    hostColors:{"node-a":"#00FFFF","node-b":"#FFB000"}});
  assert.equal(f.calls.set,1);assert.equal(f.calls.request,0);assert.equal(f.calls.complete,1);
  assert.ok(!JSON.stringify(f.dialogs).includes(savedConnection.token));
  const clear=localSettingsUI(JSON.parse(f.raw()),[{choice:4},{choice:0,fields:["#010203",""]},{choice:0}]);
  await clear.a.main();
  assert.deepEqual(JSON.parse(clear.raw()).hostColors,{});
});
test("widget: invalid/cancelled host-color editor does not overwrite existing connection",async()=>{
  const initial={...savedConnection,hostColors:{"node-a":"#00FFFF"}};
  for(const replies of [
    [{choice:4},{choice:-1}],
    [{choice:4},{choice:0,fields:["#123456","bad JSON"]},{choice:0}],
    [{choice:4},{choice:0,fields:["red","{}"]},{choice:0}],
    [{choice:4},{choice:0,fields:["#123456",'{"node-a":"bad"}']},{choice:0}]
  ]){
    const f=localSettingsUI(initial,replies),before=f.raw();await f.a.main();
    assert.equal(f.raw(),before);assert.equal(f.calls.set,0);assert.equal(f.calls.request,0);
    assert.equal(f.calls.complete,1);assert.ok(!JSON.stringify(f.dialogs).includes(savedConnection.token));
  }
  const missing=localSettingsUI(null,[{choice:4},{choice:0}]);await missing.a.main();
  assert.equal(missing.dialogs[1].title,"No saved connection");
  assert.equal(missing.raw(),null);assert.equal(missing.calls.set,0);assert.equal(missing.calls.request,0);
  // New menu item must not intercept the existing remove-confirmation action.
  const remove=localSettingsUI(initial,[{choice:5},{choice:0}]);await remove.a.main();
  assert.equal(remove.raw(),null);assert.equal(remove.calls.remove,1);
});

test("widget: connection reconfiguration retains accents and still verifies with read-token GET",async()=>{
  const initial={...savedConnection,hostColors:{"node-b":"#ABCDEF"}};
  const fields=[], actions=[], writes=[], requests=[];
  const now=Math.floor(Date.now()/1000),response=payload();
  response.generated_at=now;response.hosts.server.received_at=now-5;
  response.hosts.server.data.generated_at=now-5;
  const replies=[0,0,0];
  const a=context({
    config:{runsInWidget:false},Script:{complete(){}},
    Keychain:{contains:()=>true,get:()=>JSON.stringify(initial),
      set(key,value){assert.equal(key,"homelab-sentinel-oss.widget.v1");writes.push(JSON.parse(value));}},
    Alert:function(){
      this.addAction=this.addDestructiveAction=this.addCancelAction=x=>actions.push(x);
      this.addTextField=(label,value)=>fields.push({label,value,secure:false});
      this.addSecureTextField=(label,value)=>fields.push({label,value,secure:true});
      this.presentAlert=this.presentSheet=async()=>replies.shift();
      this.textFieldValue=i=>["https://other.example.com","b".repeat(64),initial.color,initial.lang][i];
    },
    Request:function(url){requests.push(this);this.url=url;
      this.response={statusCode:200};this.loadString=async()=>JSON.stringify(response);}
  });
  await a.main();
  assert.equal(fields[1].secure,true);
  assert.equal(fields[1].value,"","never prefill a saved token");
  assert.equal(fields[2].value,initial.color);
  assert.equal(fields[3].value,initial.lang);
  assert.equal(writes.length,1);assert.deepEqual(writes[0],{...initial,origin:"https://other.example.com",token:"b".repeat(64)});
  assert.equal(requests.length,1);assert.equal(requests[0].method,"GET");
  assert.equal(requests[0].onRedirect(),null);assert.equal(requests[0].allowInsecureRequest,false);
  assert.equal(requests[0].headers.Authorization,"Bearer "+"b".repeat(64));
});
