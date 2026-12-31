import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {webcrypto} from "node:crypto";
import {handle} from "./index.mjs";
import {MAX_BODY, validSnapshot} from "./schema.mjs";

if (!globalThis.crypto) globalThis.crypto = webcrypto;
const now = 1800000000;
const read = "a".repeat(64), one = "b".repeat(64), two = "c".repeat(64);
function environment() {
  const store = new Map();
  return {READ_TOKEN: read, WRITE_TOKENS: JSON.stringify({"node-a":one,"node-b":two}),
    DNS_HOSTS: '["node-a","node-b"]', STATUS_KV: {
      get: async k => store.get(k) ?? null, put: async (k,v) => {store.set(k,v);}},
    store};
}
function snapshot(host = "node-a", vip = true) {
  return {schema_version:1, agent_version:"0.1.0.dev5", host, generated_at:now,
    metrics:{cpu_pct:0,ram_pct:25,disk_pct:50,ram_total_bytes:100,disk_free_bytes:200,uptime_seconds:300},
    history:{cpu:[],ram:[]},containers:{web:true, db:null},targets:{docker:true},
    infrastructure:{vip_present:vip,keepalived:true,dns_local:true}};
}
function req(path="/v1/status", token=read, data, method=data === undefined ? "GET" : "POST", headers={}) {
  return new Request("https://example.invalid"+path,{method,headers:{
    Authorization:"Bearer "+token,"Content-Type":"application/json",...headers},
    ...(data === undefined ? {} : {body:typeof data === "string" ? data : JSON.stringify(data)})});
}
const upload = (env, host="node-a", token=one, data=snapshot(host), at=now) =>
  handle(req("/v1/status/"+host,token,data),env,at);
const status = (env,at=now) => handle(req(),env,at);

test("authenticated roundtrip and private cache policy",async()=>{
  const env=environment();
  const written=await upload(env);
  assert.equal(written.status,204);
  const result=await status(env);
  assert.equal(result.status,200);
  assert.match(result.headers.get("Cache-Control"),/no-store/);
  const body=await result.json();
  assert.equal(body.hosts["node-a"].state,"fresh");
  assert.equal(body.hosts["node-b"].state,"unknown");
  assert.deepEqual(body.hosts["node-a"].data,snapshot());
  assert.equal(body.dns.state,"unknown");
});
test("read and per-host write authorization",async()=>{
  const env=environment();
  for(const token of [read,two,"bad"]) assert.equal((await upload(env,"node-a",token)).status,401);
  assert.equal((await status({...env,READ_TOKEN:one})).status,503);
  assert.equal((await handle(req("/v1/status",one),env,now)).status,401);
  assert.equal((await upload(env,"unknown",one)).status,401);
  assert.equal(env.store.size,0);
});
test("route and media restrictions",async()=>{
  const env=environment();
  assert.equal((await handle(req("/status"),env,now)).status,404);
  assert.equal((await handle(req("/v1/status","bad",{}),env,now)).status,405);
  assert.equal((await handle(req("/v1/status/node-a",one,{},"POST",{"Content-Type":"text/plain"}),env,now)).status,415);
});
test("bounded body and malformed JSON",async()=>{
  const env=environment();
  assert.equal((await upload(env,"node-a",one,"{")).status,400);
  assert.equal((await upload(env,"node-a",one,"x".repeat(MAX_BODY+1))).status,413);
  assert.equal(env.store.size,0);
});
test("strict schema, types, host identity and unknown fields",async()=>{
  const env=environment();
  for(const data of [{...snapshot(),host:"node-b"},{...snapshot(),secret:"not allowed"},
    {...snapshot(),metrics:{...snapshot().metrics,cpu_pct:101}},
    {...snapshot(),containers:{web:1}},
    {...snapshot(),infrastructure:{unexpected:true}},
    {...snapshot(),history:{cpu:[[now,1]],ram:[]}}])
    assert.equal((await upload(env,"node-a",one,data)).status,400);
});
test("version compatibility: legacy, stable and numbered prerelease snapshots",async()=>{
  const env=environment();
  const versions=["0.1.0.dev5","0.1.0.dev7","0.1.0-alpha.1","0.1.0-alpha.2","0.1.0-beta.2","0.1.0-rc.3","1.0.0"];
  for(const [i,agent_version] of versions.entries()){
    const data={...snapshot(),agent_version,generated_at:now+i};
    assert.equal((await upload(env,"node-a",one,data,now+i)).status,204);
    const body=await (await status(env,now+i)).json();
    assert.equal(body.hosts["node-a"].data.agent_version,agent_version);
  }
});
test("version compatibility: reject malformed and oversized version labels",async()=>{
  const env=environment();
  for(const agent_version of ["0.1","v0.1.0-alpha.1","0.1.0-alpha","0.1.0-alpha.01",
    "0.1.0-alpha.-1","0.1.0-alpha.1 extra","0.1.0-alpha.1\n","0.1.0-alpha."+"1".repeat(40),null]){
    assert.equal((await upload(env,"node-a",one,{...snapshot(),agent_version})).status,400);
  }
  assert.equal(env.store.size,0);
});
test("history and recovery wire format",()=>{
  const data=snapshot();
  const end=Math.floor(now/1800)*1800;
  data.history.cpu=Array.from({length:49},(_,i)=>[end-(48-i)*1800,i===0?0:null]);
  data.recovery={source_host:"node-b",repository_host:"node-a",
    last_success:new Date((now-60)*1000).toISOString(),last_full_check:null,
    last_maintenance_success:null,repository_bytes:90,budget_bytes:100,
    storage_status:"warning",backup_status:"ok",timer_status:"ok",monitor_status:"unknown",
    freshness_status:"ok",integrity_status:"unknown"};
  assert.equal(validSnapshot(data,"node-a"),true);
  const recoveryStatuses=["storage_status","backup_status","timer_status","monitor_status",
    "freshness_status","integrity_status"];
  for(const key of recoveryStatuses){
    const original=data.recovery[key];
    data.recovery[key]="disabled";
    assert.equal(validSnapshot(data,"node-a"),key==="monitor_status",key+" disabled enum scope");
    data.recovery[key]=original;
  }
  data.recovery.monitor_status="disabled";
  assert.equal(validSnapshot(data,"node-a"),true);
  data.recovery.monitor_status="unknown";
  data.recovery.repository_host="node-b";
  assert.equal(validSnapshot(data,"node-a"),false);
});
test("age limits, stale heartbeat and best-effort replay rejection",async()=>{
  const env=environment();
  for(const generated_at of [now-301,now+31])
    assert.equal((await upload(env,"node-a",one,{...snapshot(),generated_at})).status,400);
  assert.equal((await upload(env)).status,204);
  assert.equal((await upload(env)).status,409);
  const body=await (await status(env,now+541)).json();
  assert.equal(body.hosts["node-a"].state,"stale");
});
test("DNS/VIP: fresh owner, conflict, missing observations and stale members",async()=>{
  const cases=[
    {label:"one owner",a:snapshot("node-a",true),b:snapshot("node-b",false),
      state:"healthy",reason:null,owner:"node-a"},
    {label:"multiple owners",a:snapshot("node-a",true),b:snapshot("node-b",true),
      state:"degraded",reason:"vip_conflict",owner:null},
    {label:"no owner",a:snapshot("node-a",false),b:snapshot("node-b",false),
      state:"degraded",reason:"vip_conflict",owner:null},
    {label:"one owner but local DNS failed",a:snapshot("node-a",true),
      b:{...snapshot("node-b",false),infrastructure:{vip_present:false,dns_local:false,keepalived:true}},
      state:"degraded",reason:"dns_or_keepalived_failed",owner:"node-a"},
    {label:"one owner but keepalived failed",a:snapshot("node-a",true),
      b:{...snapshot("node-b",false),infrastructure:{vip_present:false,dns_local:true,keepalived:false}},
      state:"degraded",reason:"dns_or_keepalived_failed",owner:"node-a"},
    {label:"missing DNS probe with complete VIP evidence",a:snapshot("node-a",true),
      b:{...snapshot("node-b",false),infrastructure:{vip_present:false,keepalived:true}},
      state:"unknown",reason:"missing_observation",owner:"node-a"},
    {label:"missing Keepalived observation with complete VIP evidence",a:snapshot("node-a",true),
      b:{...snapshot("node-b",false),infrastructure:{vip_present:false,dns_local:true}},
      state:"unknown",reason:"missing_observation",owner:"node-a"},
    {label:"missing VIP observation",a:snapshot("node-a",true),
      b:{...snapshot("node-b",false),infrastructure:{dns_local:true,keepalived:true}},
      state:"unknown",reason:"missing_observation",owner:null},
    {label:"null VIP observation",a:snapshot("node-a",true),
      b:{...snapshot("node-b",false),infrastructure:{vip_present:null,dns_local:true,keepalived:true}},
      state:"unknown",reason:"missing_observation",owner:null}
  ];
  for(const item of cases){
    const env=environment();
    assert.equal((await upload(env,"node-a",one,item.a)).status,204,item.label);
    assert.equal((await upload(env,"node-b",two,item.b)).status,204,item.label);
    const body=await(await status(env)).json();
    assert.equal(body.dns.state,item.state,item.label);
    assert.equal(body.dns.reason,item.reason,item.label);
    assert.equal(body.dns.owner,item.owner,item.label);
  }
  const partialConflict=environment();
  const third="d".repeat(64);
  partialConflict.WRITE_TOKENS=JSON.stringify({"node-a":one,"node-b":two,"node-c":third});
  partialConflict.DNS_HOSTS='["node-a","node-b","node-c"]';
  assert.equal((await upload(partialConflict,"node-a",one,snapshot("node-a",true))).status,204);
  assert.equal((await upload(partialConflict,"node-b",two,snapshot("node-b",true))).status,204);
  const thirdData={...snapshot("node-c",null),infrastructure:{dns_local:true,keepalived:true}};
  assert.equal((await upload(partialConflict,"node-c",third,thirdData)).status,204);
  const conflict=await(await status(partialConflict)).json();
  assert.deepEqual(conflict.dns,{state:"degraded",owner:null,reason:"vip_conflict"});

  const env=environment();
  assert.equal((await upload(env,"node-a",one,snapshot("node-a",true))).status,204);
  assert.equal((await upload(env,"node-b",two,snapshot("node-b",true))).status,204);
  const stale=await(await status(env,now+541)).json();
  assert.equal(stale.hosts["node-a"].state,"stale");
  assert.deepEqual(stale.dns,{state:"unknown",owner:null,reason:"missing_or_stale_host"});
});
test("DNS/VIP: stale member suppresses an otherwise decisive fresh VIP conflict",async()=>{
  const env=environment();
  const third="d".repeat(64);
  env.WRITE_TOKENS=JSON.stringify({"node-a":one,"node-b":two,"node-c":third});
  env.DNS_HOSTS='["node-a","node-b","node-c"]';

  assert.equal((await upload(env,"node-a",one,snapshot("node-a",true))).status,204);
  assert.equal((await upload(env,"node-b",two,snapshot("node-b",true))).status,204);

  const stale={...snapshot("node-c",false),generated_at:now-541};
  assert.equal((await upload(env,"node-c",third,stale,now-541)).status,204);

  const body=await(await status(env)).json();
  assert.equal(body.hosts["node-a"].state,"fresh");
  assert.equal(body.hosts["node-b"].state,"fresh");
  assert.equal(body.hosts["node-c"].state,"stale");
  assert.deepEqual(body.dns,
    {state:"unknown",owner:null,reason:"missing_or_stale_host"});
});
test("malformed stored record and backend failure",async()=>{
  const env=environment();
  env.store.set("sentinel:v1:node-a","bad");
  assert.equal((await (await status(env)).json()).hosts["node-a"].state,"unknown");
  env.STATUS_KV.get=async()=>{throw Error("private diagnostic");};
  const result=await status(env);
  assert.equal(result.status,503);
  assert.deepEqual(await result.json(),{error:"service_unavailable"});
});
test("invalid deployment configuration fails closed",async()=>{
  const env=environment();
  for(const invalid of [{WRITE_TOKENS:JSON.stringify({"node-a":one,"node-b":one})},
    {DNS_HOSTS:'["node-a","missing"]'}, {READ_TOKEN:"bad"}])
    assert.equal((await status({...env,...invalid})).status,503);
});
test("real Python collector wire contract", {skip:!process.env.SENTINEL_FIXTURE}, async()=>{
  const data=JSON.parse(readFileSync(process.env.SENTINEL_FIXTURE,"utf8"));
  const env=environment();
  env.WRITE_TOKENS=JSON.stringify({[data.host]:one});
  env.DNS_HOSTS="[]";
  assert.equal((await upload(env,data.host,one,data,data.generated_at)).status,204);
  const result=await (await status(env,data.generated_at)).json();
  assert.deepEqual(result.hosts[data.host].data,data);
});

// Run the pure incident policy suite in the existing Worker CI entrypoint.
import "./alerts.test.mjs";

import "./pushover.test.mjs";

import "./alert-cycle.test.mjs";

import "./scheduler.test.mjs";

import "./notifications-entry.test.mjs";

test("single-host API: no second host or DNS redundancy required",async()=>{
  const env=environment();
  env.WRITE_TOKENS=JSON.stringify({"node-a":one});
  env.DNS_HOSTS="[]";
  assert.equal((await upload(env)).status,204);
  assert.equal((await upload(env,"node-b",two)).status,401);
  const fresh=await (await status(env)).json();
  assert.deepEqual(Object.keys(fresh.hosts),["node-a"]);
  assert.equal(fresh.dns,null);
  assert.equal(fresh.hosts["node-a"].state,"fresh");
  const stale=await (await status(env,now+541)).json();
  assert.equal(stale.hosts["node-a"].state,"stale");
});

import "../widget/widget.test.mjs";
