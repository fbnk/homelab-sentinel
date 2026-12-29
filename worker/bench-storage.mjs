import assert from "node:assert/strict";
import {DatabaseSync} from "node:sqlite";
import {readFileSync} from "node:fs";
import {resolve} from "node:path";
import {pathToFileURL} from "node:url";

const t=1800000000;
const counters=()=>({kvGetCalls:0,kvKeysRead:0,kvPutAttempts:0,kvPuts:0,kvDeleteAttempts:0,kvListAttempts:0,
  d1SelectCalls:0,d1UpsertCalls:0,sqliteRowsChanged:0,doGets:0,doPuts:0,pushBatches:0,pushEvents:0,http:0});
const fixture=nm=>({schema_version:1,agent_version:"0.1.0-alpha.1",host:nm,generated_at:t,
  metrics:{cpu_pct:1,ram_pct:25,disk_pct:50,ram_total_bytes:100,disk_free_bytes:200,uptime_seconds:300},
  history:{cpu:[],ram:[]},containers:{web:true},targets:{docker:true},
  infrastructure:{vip_present:nm==="node-0",keepalived:true,dns_local:true}});
const writer=(i)=>(i+2).toString(16).padStart(64,"0");
const read="a".repeat(64);

export async function compare(root,mode) {
  const local=resolve(root,"worker");
  const source=pathToFileURL(resolve(local,"index.mjs")).href;
  let {handle}=await import(source);
  const {runAlertCycle}=await import(pathToFileURL(resolve(local,"alert-cycle.mjs")).href);
  const schema=mode==="d1"?readFileSync(resolve(local,"d1-migrations/0001_status.sql"),"utf8"):null;
  const rows=[];
  let c;
  const detail={};
  function setup(n=2) {
    c=counters();
    const cache=new Map(), doState=new Map();
    const options={};
    const db=schema===null?null:new DatabaseSync(":memory:");
    if(db) db.exec(schema);
    let resolveRead,resolveWrite;
    const twoReads=new Promise(r=>{resolveRead=r;}), newerWrites=new Promise(r=>{resolveWrite=r;});
    let paired=0, raced=false;
    const hosts=Array.from({length:n},(_,i)=>"node-"+i);
    const env={READ_TOKEN:read,WRITE_TOKENS:JSON.stringify(Object.fromEntries(hosts.map((h,i)=>[h,writer(i)]))),
      DNS_HOSTS:n>1?JSON.stringify(hosts.slice(0,2)):"[]",
      STATUS_KV:{
        async get(k){
          c.kvGetCalls++;c.kvKeysRead+=Array.isArray(k)?k.length:1;
          if(options.readFail)throw Error("synthetic storage unavailable");
          if(Array.isArray(k))return new Map(k.map(x=>[x,cache.get(x)??null]));
          const value=cache.get(k)??null;
          if(options.race&&!raced){
            if(++paired===2){raced=true;resolveRead();}
            await twoReads;
          }
          return value;
        },
        async put(k,v){
          c.kvPutAttempts++;
          if(options.writeFail)throw Error("synthetic quota");
          if(options.race && JSON.parse(v).data.generated_at===t) await newerWrites;
          cache.set(k,v);
          if(options.race && JSON.parse(v).data.generated_at>t) resolveWrite();
          c.kvPuts++;
        },
        async delete(){c.kvDeleteAttempts++;throw Error("Unexpected KV delete");},
        async list(){c.kvListAttempts++;throw Error("Unexpected KV list");}
      },
      ALERTS_ENABLED:"true",PUSHOVER_APP_TOKEN:"1".repeat(30),PUSHOVER_USER_KEY:"2".repeat(30)
    };
    if(mode==="bulk")env.KV_BULK_READS="true";
    if(mode==="d1"){
      env.STATUS_BACKEND="d1";
      // If the adapter accidentally talks to KV, fail instead of hiding it.
      delete env.STATUS_KV;
      env.STATUS_D1={
        prepare(sql){
          return {bind(...args){
            return {
              async all(){
                c.d1SelectCalls++;if(options.readFail)throw Error("synthetic quota");
                return {success:true,results:db.prepare(sql).all(...args)};
              },
              async run(){
                c.d1UpsertCalls++;
                if(options.writeFail)return {success:false,meta:{changes:0}};
                if(options.race&&args[1]===t)await newerWrites;
                const actual=db.prepare(sql).run(...args).changes;
                if(options.race&&args[1]>t)resolveWrite();
                c.sqliteRowsChanged+=actual;
                return {success:true,meta:{changes:actual}};
              }
            };
          }};
        }
      };
    }
    const status=(now=t,bearer=read)=>{
      c.http++;
      return handle(new Request("https://sentinel.invalid/v1/status",{headers:{Authorization:"Bearer "+bearer}}),env,now);
    };
    const put=(i=0,data=fixture(hosts[i]),now=t,bearer=writer(i))=>{
      c.http++;
      return handle(new Request("https://sentinel.invalid/v1/status/"+hosts[i],{method:"POST",
        headers:{Authorization:"Bearer "+bearer,"Content-Type":"application/json"},
        body:typeof data==="string"?data:JSON.stringify(data)}),env,now);
    };
    const alert=async now=>{
      // Direct invocation mirrors the coordinator's internal call, not a second Worker ingress.
      const res=await status(now);c.http--;
      if(res.status!==200)return {code:"status_unavailable"};
      const view=await res.json();
      return runAlertCycle({env,storage:{
        get:async k=>{c.doGets++;return structuredClone(doState.get(k));},
        put:async(k,v)=>{c.doPuts++;if(options.alertWriteFail)throw Error("synthetic DO storage failure");doState.set(k,structuredClone(v));}
      },status:view,members:JSON.parse(env.DNS_HOSTS),now,deliver:async(_env,events)=>{
        c.pushBatches++;c.pushEvents+=events.length;return {accepted:true};
      }});
    };
    const invalid=()=>{
      if(db)db.prepare("INSERT INTO sentinel_status VALUES(?,?,?)").run(hosts[0],t,
        JSON.stringify({received_at:t,data:{host:hosts[0],generated_at:t}})); // Valid SQL shape, invalid app snapshot.
      else cache.set("sentinel:v1:"+hosts[0],"{bad");
    };
    return {options,hosts,status,put,alert,invalid,db};
  }
  async function run(name,fn,n) {
    const env=setup(n);
    // Measure selected operations individually so equal aggregate totals cannot
    // conceal e.g. an unauthorized read plus a missing duplicate-ordering read.
    const operations={};
    const measure=async(label,action)=>{
      const before={...c};
      try {return await action();}
      finally {operations[label]=Object.fromEntries(Object.keys(c).map(k=>[k,c[k]-before[k]]));}
    };
    try {
      detail[name]=await fn({...env,measure});
      rows.push({name,...c,...detail[name],operations});
    } finally {env.db?.close();}
  }
  await run("heartbeats identical fields and changed fields",async e=>{
    let codes=[];
    for(const i of [0,1,2])codes.push((await e.put(0,{...fixture(e.hosts[0]),generated_at:t+i*60,
      ...(i===2?{containers:{web:false}}:{})},t+i*60)).status);
    assert.deepEqual(codes,[204,204,204]);
    // The identical fields at a new generated_at are a real new heartbeat.
    const host=(await (await e.status(t+120)).json()).hosts[e.hosts[0]];
    assert.equal(host.data.generated_at,t+120);return {codes,state:host.state};
  });
  await run("duplicate older invalid window unauthorized",async e=>{
    assert.equal((await e.measure("accepted",()=>e.put())).status,204);
    const a=await e.measure("duplicate",()=>e.put());
    const b=await e.measure("older",()=>e.put(0,{...fixture(e.hosts[0]),generated_at:t-1}));
    const old=await e.measure("outside_window",()=>e.put(0,{...fixture(e.hosts[0]),generated_at:t-301}));
    const bad=await e.measure("malformed",()=>e.put(0,"{"));
    const no=await e.measure("unauthorized_upload",()=>e.put(0,fixture(e.hosts[0]),t,read));
    const get=await e.measure("unauthorized_status",()=>e.status(t,writer(0)));
    const invalid=await e.measure("invalid_schema",()=>e.put(0,{...fixture(e.hosts[0]),schema_version:2}));
    const cross=await e.measure("cross_host_write_token",()=>e.put(0,fixture(e.hosts[0]),t,writer(1)));
    const codes=[a.status,b.status,old.status,bad.status,no.status,get.status,invalid.status,cross.status];
    assert.deepEqual(codes,[409,409,400,400,401,401,400,401]);return {codes};
  });
  await run("concurrent late older write",async e=>{
    e.options.race=true;
    const a=fixture(e.hosts[0]),b={...a,generated_at:t+1};
    const results=await Promise.all([e.put(0,a,t+1),e.put(0,b,t+1)]);
    const codes=results.map(x=>x.status);
    const chosen=(await (await e.status(t+1)).json()).hosts[e.hosts[0]].data.generated_at;
    assert.deepEqual(codes,mode==="d1"?[409,204]:[204,204]);
    assert.equal(chosen,mode==="d1"?t+1:t);return {codes,chosen};
  });
  await run("missing corrupt stale and worker reload",async e=>{
    const absent=await(await e.status()).json();assert.equal(absent.hosts[e.hosts[0]].state,"unknown");
    e.invalid();
    const corrupt=await(await e.status()).json();assert.equal(corrupt.hosts[e.hosts[0]].state,"unknown");
    assert.equal((await e.put(0,{...fixture(e.hosts[0]),generated_at:t+1},t+1)).status,204);
    ({handle}=await import(source+"?restart=true"));
    const stale=await(await e.status(t+542)).json();
    assert.equal(stale.hosts[e.hosts[0]].state,"stale");assert.equal(stale.dns.state,"unknown");
    return {afterReload:stale.hosts[e.hosts[0]].state,dns:stale.dns.state};
  });
  await run("storage error quota and no success on failed put",async e=>{
    e.options.readFail=true;
    const unavailable=await e.measure("failed_read",()=>e.status());assert.equal(unavailable.status,503);
    assert.equal((await e.measure("failed_alert_read",()=>e.alert(t))).code,"status_unavailable");
    if(mode!=="d1")assert.equal((await e.measure("failed_ordering_read",()=>e.put())).status,503);
    e.options.readFail=false;e.options.writeFail=true;
    assert.equal((await e.measure("failed_write",()=>e.put())).status,503);
    e.options.writeFail=false;
    const read=await(await e.measure("read_after_failed_write",()=>e.status())).json();assert.equal(read.hosts[e.hosts[0]].state,"unknown");
    return {readHttp:503,writeHttp:503,state:"unknown"};
  });
  await run("incident confirmation dedup restart recovery and failed state write",async e=>{
    const bad=(g)=>({...fixture(e.hosts[0]),generated_at:g,containers:{web:false}});
    assert.equal((await e.put(0,bad(t),t)).status,204);
    assert.equal((await e.measure("quiet_tick",()=>e.alert(t))).code,"quiet");
    assert.equal((await e.alert(t+60)).code,"quiet");
    assert.equal((await e.put(0,bad(t+120),t+120)).status,204);
    assert.equal((await e.alert(t+120)).code,"accepted");
    assert.equal((await e.measure("rate_limited_tick",()=>e.alert(t+121))).code,"interval");
    assert.equal((await e.alert(t+180)).code,"quiet");
    assert.equal((await e.put(0,{...fixture(e.hosts[0]),generated_at:t+240},t+240)).status,204);
    e.options.alertWriteFail=true;
    await assert.rejects(e.alert(t+240),/synthetic DO/);
    e.options.alertWriteFail=false;
    assert.equal((await e.alert(t+241)).code,"accepted");
    assert.equal(c.pushBatches,2);
    return {state:"resolved"};
  });
  await run("eight hosts and five widget polls",async e=>{
    for(const [i,h] of e.hosts.entries())assert.equal((await e.put(i,fixture(h))).status,204);
    for(let i=0;i<5;i++){
      const res=await e.status(t+i);
      assert.equal(res.headers.get("Cache-Control"),"private, no-store, max-age=0");
      const data=await res.json();assert.equal(data.dns.state,"healthy");
      assert.equal(Object.keys(data.hosts).length,8);
    }
    return {hosts:8,widgets:5};
  },8);
  return {mode,rows};
}

if(process.argv[1]&&pathToFileURL(resolve(process.argv[1])).href===import.meta.url&&process.argv[2])console.log(JSON.stringify(await compare(process.argv[2],process.argv[3]||"kv"),null,2));
