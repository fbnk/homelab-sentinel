// Offline only: real entry, scheduler, coordinator, storage and delivery policy.
// Node >=22: node --test worker/notification-capacity.test.mjs
import assert from "node:assert/strict";
import {test} from "node:test";
import {register} from "node:module";
import {DatabaseSync} from "node:sqlite";
import {readFileSync} from "node:fs";

register("./test-support/cloudflare-workers-loader.mjs",import.meta.url);
const {default:entry,AlertCoordinator}=await import("./notifications-entry.mjs");
const t=1800000000;
const keys=["cron","ids","stubs","ticks","reads","keys","writes","deletes","lists","selects","upserts","gets","puts","pushes"];
const zero=()=>Object.fromEntries(keys.map(k=>[k,0]));
const token=i=>(i+2).toString(16).padStart(64,"0");
const read="a".repeat(64);
for(const n of [1,2,5,10]) for(const mode of ["direct","bulk","d1"]) {
  test(n+" hosts / "+mode,{timeout:10000},async ctx=>{
    let now=t, c=zero(), saved, coordinator, fail=false, gate, entered;
    const cache=new Map(), sizes={}, messages=[];
    const hosts=Array.from({length:n},(_,i)=>"node-"+i);
    const db=mode==="d1"?new DatabaseSync(":memory:"):null;
    if(db)db.exec(readFileSync(new URL("./d1-migrations/0001_status.sql",import.meta.url),"utf8"));
    ctx.after(()=>db?.close());
    ctx.mock.method(Date,"now",()=>now*1000);
    ctx.mock.method(console,"log",()=>{});
    ctx.mock.method(globalThis,"fetch",async(url,options)=>{
      assert.equal(url,"https://api.pushover.net/1/messages.json");
      assert.equal(options.method,"POST");assert.equal(options.redirect,"manual");
      c.pushes++;messages.push(options.body.get("message"));
      return Response.json({status:1});
    });
    const storage={async get(k){assert.equal(k,"alert-state-v1");c.gets++;return structuredClone(saved);},
      async put(k,v){assert.equal(k,"alert-state-v1");c.puts++;saved=structuredClone(v);}};
    const env={READ_TOKEN:read,WRITE_TOKENS:JSON.stringify(Object.fromEntries(hosts.map((h,i)=>[h,token(i)]))),
      DNS_HOSTS:JSON.stringify(n>1?hosts.slice(0,2):[]),ALERTS_ENABLED:"false",ALERT_DIAGNOSTICS:"false",
      PUSHOVER_APP_TOKEN:"1".repeat(30),PUSHOVER_USER_KEY:"2".repeat(30),
      STATUS_KV:{async get(k){c.reads++;c.keys+=Array.isArray(k)?k.length:1;
        if(gate){entered();await gate;}if(fail)throw Error("synthetic failure");
        return Array.isArray(k)?new Map(k.map(x=>[x,cache.get(x)??null])):cache.get(k)??null;},
        async put(k,v){c.writes++;cache.set(k,v);},
        async delete(){c.deletes++;throw Error("unexpected delete");},
        async list(){c.lists++;throw Error("unexpected list");}},
      ALERT_COORDINATOR:{idFromName(name){c.ids++;assert.equal(name,"sentinel-alerts-v1");return name;},
        get(id){c.stubs++;assert.equal(id,"sentinel-alerts-v1");return {fetch(url,options){c.ticks++;return coordinator.fetch(new Request(url,options));}};}}};
    if(mode==="bulk")env.KV_BULK_READS="true";
    if(db){delete env.STATUS_KV;env.STATUS_BACKEND="d1";env.STATUS_D1={prepare(sql){return {bind(...args){return {
      async all(){c.selects++;if(gate){entered();await gate;}if(fail)throw Error("synthetic failure");return {success:true,results:db.prepare(sql).all(...args)};},
      async run(){c.upserts++;return {success:true,meta:{changes:db.prepare(sql).run(...args).changes}};}
    };}};}};}
    coordinator=new AlertCoordinator({storage},env);
    const tick=()=>{c.cron++;return entry.scheduled({},env);};
    const upload=async()=>{for(const [i,host] of hosts.entries()){
      const snapshot={schema_version:1,agent_version:"0.1.0-alpha.1",host,generated_at:now,
        metrics:{cpu_pct:1,ram_pct:25,disk_pct:50,ram_total_bytes:100,disk_free_bytes:200,uptime_seconds:300},
        history:{cpu:[],ram:[]},containers:{web:true},targets:{docker:true},
        infrastructure:{vip_present:i===0,keepalived:true,dns_local:true}};
      const res=await entry.fetch(new Request("https://sentinel.invalid/v1/status/"+host,{method:"POST",
        headers:{Authorization:"Bearer "+token(i),"Content-Type":"application/json"},body:JSON.stringify(snapshot)}),env);
      assert.equal(res.status,204);
    }};
    const load=mode==="d1"?{selects:1}:{reads:mode==="bulk"?1:n,keys:n};
    const route={cron:1,ids:1,stubs:1,ticks:1};
    const rows={};
    const measure=async(name,expected,fn)=>{
      c=zero();await fn();assert.deepEqual(c,{...zero(),...expected},name);rows[name]={...c};
      sizes[name]=saved===undefined?0:Buffer.byteLength(JSON.stringify(saved),"utf8");
    };
    await measure("upload",mode==="d1"?{upserts:n}:{reads:n,keys:n,writes:n},upload);
    await measure("disabled",{cron:1},tick);
    assert.equal(saved,undefined);
    env.ALERT_DIAGNOSTICS="true";
    await measure("diagnostic",{...route,...load,gets:1},tick);
    assert.equal(saved,undefined);
    env.ALERT_DIAGNOSTICS="false";env.ALERTS_ENABLED="true";
    await measure("quiet",{...route,...load,gets:1,puts:1},tick);
    assert.equal(Object.keys(saved.rows).length,4*n+(n>1?1:0));
    now=t+1;
    await measure("interval",{...route,...load,gets:1},tick);
    now=t+60;
    await measure("busy",{cron:2,ids:2,stubs:2,ticks:2,...load,gets:1,puts:1},async()=>{
      let release;gate=new Promise(r=>{release=r;});
      const started=new Promise(r=>{entered=r;});
      const first=tick();
      let timer;
      const deadline=new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error("busy gate timeout")),2000);});
      try{await Promise.race([started,first.then(()=>{throw Error("first tick completed before gate");}),deadline]);
        await Promise.race([tick(),deadline]);
      }finally{clearTimeout(timer);release();gate=undefined;await first;}
    });
    now=t+600;
    await measure("stale",{...route,...load,gets:1,puts:1,pushes:1},tick);
    assert.equal(Object.values(saved.rows).filter(r=>r.active).length,n);
    coordinator=new AlertCoordinator({storage},env);
    now=t+660;
    await measure("dedup_after_local_reconstruction",{...route,...load,gets:1,puts:1},tick);
    now=t+720;
    await measure("fresh_upload",mode==="d1"?{upserts:n}:{reads:n,keys:n,writes:n},upload);
    await measure("recovery",{...route,...load,gets:1,puts:1,pushes:1},tick);
    assert.equal(Object.values(saved.rows).filter(r=>r.active).length,0);
    assert.equal(messages.length,2);
    assert.equal(messages[0].split("\n").length,n);
    assert.equal(messages[1].split("\n").length,n);
    now=t+780;fail=true;
    await measure("failed_status",{...route,...load},()=>assert.rejects(tick(),/Sentinel alert cycle failed/));
    assert.ok(sizes.quiet>0);
    ctx.diagnostic(JSON.stringify({hosts:n,mode,operations:rows,serializedStateBytes:sizes}));
  });
}
