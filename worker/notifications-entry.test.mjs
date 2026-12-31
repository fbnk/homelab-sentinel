import test from "node:test";
import assert from "node:assert/strict";
import {register} from "node:module";

// Import the real entrypoint, substituting only the Cloudflare base class.
// This models instance reconstruction, not Cloudflare process eviction/restart.
register("./test-support/cloudflare-workers-loader.mjs",import.meta.url);
const {default:worker,AlertCoordinator} = await import("./notifications-entry.mjs");

const start=1800000000, stateKey="alert-state-v1", instanceName="sentinel-alerts-v1";
const read="a".repeat(64), write="b".repeat(64), other="c".repeat(64);
const app="d".repeat(30), user="e".repeat(30);
const endpoint="https://api.pushover.net/1/messages.json";
const cronError=/^Error: Sentinel alert cycle failed$/;

function fixture(t) {
  let now=start;
  t.mock.method(Date,"now",()=>now*1000);
  const kv=new Map(), persisted=new Map(), instances=new Map();
  const dispatch=[], lookups=[], reads=[], writes=[], sent=[], logs=[], kvReads=[];
  const f={
    at:offset=>{now=start+offset;},
    kv, dispatch, lookups, reads, writes, sent, logs, kvReads,
    response:()=>Response.json({status:1}),
    rejectPut:false,
    restart:()=>{instances.delete(instanceName);},
    saved:()=>JSON.parse(persisted.get(instanceName)?.get(stateKey)??"null"),
    replaceSaved:value=>{
      const backing=persisted.get(instanceName)??new Map();
      persisted.set(instanceName,backing);
      if(value===undefined) backing.delete(stateKey);
      else backing.set(stateKey,JSON.stringify(value));
    }
  };
  t.mock.method(console,"log",(...args)=>{logs.push(args.join(" "));});
  // No network access, even if the implementation tries an unexpected URL.
  t.mock.method(globalThis,"fetch",async(url,options)=>{
    const form=new URLSearchParams(options.body);
    sent.push({url,method:options.method,redirect:options.redirect,
      form:Object.fromEntries(form),saved:f.saved()});
    if (url!==endpoint) throw Error("Unexpected external request");
    return f.response();
  });
  const env=f.env={
    READ_TOKEN:read, WRITE_TOKENS:JSON.stringify({"node-a":write,"node-b":other}),
    DNS_HOSTS:"[]", ALERTS_ENABLED:"true", PUSHOVER_APP_TOKEN:app, PUSHOVER_USER_KEY:user,
    STATUS_KV:{get:async k=>{kvReads.push(k);return kv.get(k)??null;},put:async(k,v)=>{kv.set(k,v);}},
    ALERT_COORDINATOR:{
      idFromName:name=>{lookups.push(name);return name;},
      get:id=>({fetch:async(url,options)=>{
        const result=await coordinator(id).fetch(new Request(url,options));
        dispatch.push({id,path:new URL(url).pathname,method:options.method,status:result.status});
        return result;
      }})
    }
  };
  function coordinator(id=instanceName) {
    if (!persisted.has(id)) persisted.set(id,new Map());
    if (!instances.has(id)) {
      const backing=persisted.get(id);
      // A new object and storage wrapper are built on restart. The serialized
      // values remain in the backing store; no incident object is shared.
      instances.set(id,new AlertCoordinator({storage:{
        get:async k=>{
          reads.push([id,k]);return backing.has(k)?JSON.parse(backing.get(k)):undefined;
        },
        put:async(k,v)=>{
          if (f.rejectPut) throw Error("private storage details");
          writes.push([id,k]);backing.set(k,JSON.stringify(v));
        }
      }},env));
    }
    return instances.get(id);
  }
  f.coordinator=coordinator;
  f.run=async(status=204,path="/tick")=>{
    const count=dispatch.length;
    if (status===204) await worker.scheduled({},env);
    else await assert.rejects(worker.scheduled({},env),cronError);
    assert.deepEqual(dispatch.slice(count),[{id:instanceName,path,method:"POST",status}]);
  };
  f.upload=async(container=true)=>{
    const data={schema_version:1,agent_version:"0.1.0-alpha.2",host:"node-a",generated_at:now,
      metrics:{cpu_pct:0,ram_pct:0,disk_pct:0,ram_total_bytes:100,disk_free_bytes:100,uptime_seconds:1},
      history:{cpu:[],ram:[]},containers:{"synthetic-private-container":container},
      targets:{docker:true},infrastructure:{}};
    const result=await worker.fetch(new Request("https://example.invalid/v1/status/node-a",{
      method:"POST",headers:{Authorization:"Bearer "+write,"Content-Type":"application/json"},
      body:JSON.stringify(data)
    }),env);
    assert.equal(result.status,204);
  };
  f.messages=()=>sent.map(({url,method,redirect,form})=>{
    assert.equal(url,endpoint);
    assert.equal(method,"POST");assert.equal(redirect,"manual");
    assert.deepEqual(form,{token:app,user,title:"Homelab Sentinel",message:form.message,priority:"0"});
    return form.message;
  });
  return f;
}

test("notification entrypoint: disabled and private coordinator routes",async t=>{
  const f=fixture(t);
  f.env.ALERTS_ENABLED="false";
  await worker.scheduled({},f.env);
  assert.deepEqual(f.lookups,[]);
  const request=(path,method="POST")=>new Request("https://example.invalid"+path,{method,
    headers:{Authorization:"Bearer "+read}});
  for(const path of ["/tick","/probe"]){
    assert.equal((await worker.fetch(request(path),f.env)).status,404);
    assert.equal((await f.coordinator().fetch(request(path))).status,204);
  }
  assert.equal((await f.coordinator().fetch(request("/tick","GET"))).status,404);
  assert.equal((await f.coordinator().fetch(request("/other"))).status,404);
  f.env.ALERTS_ENABLED="true";
  f.env.ALERT_DIAGNOSTICS="true";
  assert.equal((await f.coordinator().fetch(request("/probe"))).status,204);
  assert.deepEqual([f.kvReads,f.reads,f.writes,f.sent],[[],[],[],[]]);
  assert.equal(f.saved(),null);
});

test("notification entrypoint: diagnostic probe reads but does not advance or send",async t=>{
  const f=fixture(t);
  await f.upload();await f.run();
  const saved=f.saved(), writeCount=f.writes.length, readCount=f.reads.length;
  f.at(600); // A real tick would open the newly stale heartbeat incident.
  f.env.ALERTS_ENABLED="false";f.env.ALERT_DIAGNOSTICS="true";
  f.restart();
  const kvReadCount=f.kvReads.length;
  await f.run(204,"/probe");
  assert.equal(f.kvReads.length,kvReadCount+2);
  assert.equal(f.reads.length,readCount+1);
  assert.deepEqual(f.reads.at(-1),[instanceName,stateKey]);
  assert.equal(f.writes.length,writeCount);
  assert.deepEqual(f.saved(),saved);
  assert.deepEqual(f.sent,[]);
  assert.ok(f.logs.includes("sentinel-alert coordinator constructed"));
  assert.ok(f.logs.includes("sentinel-alert coordinator probe_state_inactive"));
  assert.ok(f.logs.includes("sentinel-alert coordinator probe_ok"));
  f.env.PUSHOVER_USER_KEY="invalid";
  await f.run(503,"/probe");
  assert.equal(f.reads.length,readCount+1); // Failed before touching incident storage.
  assert.deepEqual(f.saved(),saved);
  assert.equal(f.writes.length,writeCount);
  assert.deepEqual(f.sent,[]);
  assert.ok(f.logs.includes("sentinel-alert coordinator failed_at_credentials_check"));
});

test("notification entrypoint: stale/unknown/never-seen heartbeat and reconstructed coordinator",async t=>{
  const f=fixture(t);
  f.env.ALERT_DIAGNOSTICS="true";
  await f.upload();await f.run();
  assert.deepEqual(f.messages(),[]);
  assert.deepEqual(f.saved().rows["node-b:heartbeat"],{active:false,pending:0,stamp:0,value:"unknown"});
  f.at(540);await f.run(); // Exactly 540s is still fresh.
  assert.deepEqual(f.messages(),[]);
  f.at(600);await f.run();
  assert.deepEqual(f.messages(),["ALERT | node-a | Heartbeat"]);
  assert.equal(f.sent[0].saved.rows["node-a:heartbeat"].active,true);
  const original=f.coordinator(), saved=f.saved(), writeCount=f.writes.length;
  assert.equal(f.logs.filter(x=>x==="sentinel-alert coordinator constructed").length,1);
  f.restart();
  assert.notEqual(f.coordinator(),original);
  f.env.ALERTS_ENABLED="false";
  f.at(601);await f.run(204,"/probe");
  assert.equal(f.logs.filter(x=>x==="sentinel-alert coordinator constructed").length,2);
  assert.ok(f.logs.includes("sentinel-alert coordinator probe_state_active"));
  assert.deepEqual(f.saved(),saved);
  assert.equal(f.writes.length,writeCount);
  assert.equal(f.sent.length,1); // Probe neither writes nor delivers.
  for(const privateValue of ["node-a","node-b","alert-state-v1","sentinel:v1:node-a",read,write,app,user])
    assert.ok(!f.logs.join("\\n").includes(privateValue));
  f.env.ALERTS_ENABLED="true";
  f.at(660);await f.run(); // Same stale snapshot, outside the interval.
  assert.equal(f.saved().lastCycle,start+660);
  assert.equal(f.saved().rows["node-a:heartbeat"].active,true);
  assert.deepEqual(f.messages(),["ALERT | node-a | Heartbeat"]);
  f.kv.delete("sentinel:v1:node-a"); // Missing backend observation is unknown, not recovery.
  f.at(720);await f.run();
  assert.equal(f.saved().rows["node-a:heartbeat"].active,true);
  assert.deepEqual(f.messages(),["ALERT | node-a | Heartbeat"]);
  f.at(780);await f.upload();await f.run();
  const expected=["ALERT | node-a | Heartbeat","RECOVERY | node-a | Heartbeat"];
  assert.deepEqual(f.messages(),expected);
  assert.equal(f.saved().rows["node-a:heartbeat"].active,false);
  f.restart();f.at(840);await f.run();
  assert.deepEqual(f.messages(),expected);
  assert.deepEqual(f.saved().rows["node-b:heartbeat"],{active:false,pending:0,stamp:0,value:"unknown"});
  assert.ok(f.lookups.every(name=>name===instanceName));
});

test("notification entrypoint: distinct bad observations and unknown container state",async t=>{
  const f=fixture(t);
  await f.upload(false);await f.run();
  assert.equal(f.saved().rows["node-a:containers"].pending,1);
  f.restart();f.at(60);await f.run();
  assert.equal(f.saved().rows["node-a:containers"].pending,1);
  assert.deepEqual(f.messages(),[]);
  f.at(120);await f.upload(false);await f.run();
  assert.deepEqual(f.messages(),["ALERT | node-a | Containers"]);
  f.at(180);await f.upload(null);await f.run();
  assert.equal(f.saved().rows["node-a:containers"].active,true);
  f.at(240);await f.upload(false);await f.run();
  assert.deepEqual(f.messages(),["ALERT | node-a | Containers"]);
  f.at(300);await f.upload(true);await f.run();
  f.restart();f.at(360);await f.run();
  assert.deepEqual(f.messages(),["ALERT | node-a | Containers","RECOVERY | node-a | Containers"]);
});

for(const [failure,respond,diagnostic] of [
  ["HTTP failure",()=>new Response("private provider body",{status:503}),"delivery_http_503"],
  ["ambiguous failure",()=>{throw Error("private provider transport details");},"delivery_unconfirmed"]
]) test(`notification entrypoint: ${failure}, persistence before send, no retry`,async t=>{
  const f=fixture(t);
  f.env.ALERT_DIAGNOSTICS="true";
  await f.upload();await f.run();
  f.at(600);f.rejectPut=true;
  await f.run(503);
  assert.equal(f.saved().rows["node-a:heartbeat"].active,false);
  assert.deepEqual(f.sent,[]);
  f.rejectPut=false;
  f.response=respond;
  await f.run(502); // Delivery failure surfaces through coordinator to Cron.
  assert.deepEqual(f.messages(),["ALERT | node-a | Heartbeat"]);
  assert.equal(f.sent[0].saved.rows["node-a:heartbeat"].active,true);
  assert.equal(f.saved().lastCycle,start+600);
  assert.ok(f.logs.includes("sentinel-alert coordinator failed_at_state_write"));
  assert.ok(f.logs.includes("sentinel-alert coordinator "+diagnostic));
  assert.ok(f.logs.includes("sentinel-alert cron coordinator_http_502"));
  f.restart();f.at(660);await f.run();
  assert.deepEqual(f.messages(),["ALERT | node-a | Heartbeat"]); // No storm, even after restart.
  f.response=()=>Response.json({status:1});
  f.at(720);await f.upload();await f.run();
  assert.deepEqual(f.messages(),["ALERT | node-a | Heartbeat","RECOVERY | node-a | Heartbeat"]);
  for(const privateValue of ["private storage details","private provider body","private provider transport details",read,write,app,user])
    assert.ok(!f.logs.join("\n").includes(privateValue));
});


test("notification entrypoint: an overlapping tick is quiet while delivery is in flight",async t=>{
  const f=fixture(t);
  await f.upload();await f.run();
  f.at(600);
  let arrived,release;
  const started=new Promise(resolve=>{arrived=resolve;});
  const gate=new Promise(resolve=>{release=resolve;});
  f.response=async()=>{arrived();await gate;return Response.json({status:1});};
  const first=worker.scheduled({},f.env);
  try {
    await Promise.race([started,first.then(()=>{throw Error("No delivery attempted");})]);
    const writeCount=f.writes.length, readCount=f.reads.length, kvReadCount=f.kvReads.length;
    await f.run();
    assert.equal(f.writes.length,writeCount);
    assert.equal(f.reads.length,readCount);
    assert.equal(f.kvReads.length,kvReadCount);
    assert.deepEqual(f.messages(),["ALERT | node-a | Heartbeat"]);
  } finally {release();await first;}
  assert.deepEqual(f.messages(),["ALERT | node-a | Heartbeat"]);
  assert.equal(f.dispatch.length,3); // Initial, overlapping, original tick.
  assert.ok(f.dispatch.every(call=>call.status===204));
});


test("notification entrypoint: probe rejects absent and malformed persisted state without mutation or delivery",async t=>{
  const invalidStates=[
    ["absent",undefined],
    ["null",null],
    ["bad signature",state=>({...state,signature:"[]"})],
    ["unexpected row",state=>({...state,rows:{...state.rows,bogus:{active:true}}})],
    ["wrong active semantics",state=>({...state,rows:{
      ...state.rows,
      "node-a:containers":{...state.rows["node-a:containers"],active:true,pending:0,value:"bad"}
    }})]
  ];
  for(const [label,makeInvalid] of invalidStates){
    const f=fixture(t);
    await f.upload();await f.run();
    f.at(600);await f.run();
    const before=f.saved();
    const invalid=typeof makeInvalid==="function"?makeInvalid(structuredClone(before)):makeInvalid;
    f.replaceSaved(invalid);
    const persistedBefore=JSON.stringify(f.saved());
    const writeCount=f.writes.length, sentCount=f.sent.length;
    f.env.ALERTS_ENABLED="false";f.env.ALERT_DIAGNOSTICS="true";
    f.restart();
    await f.run(503,"/probe");
    assert.equal(f.logs.filter(x=>x==="sentinel-alert coordinator probe_state_invalid").length,1,label);
    assert.ok(f.logs.includes("sentinel-alert coordinator failed_at_probe_state_invalid"),label);
    assert.equal(f.writes.length,writeCount,label);
    assert.equal(f.sent.length,sentCount,label);
    assert.equal(JSON.stringify(f.saved()),persistedBefore,label);
  }
});
