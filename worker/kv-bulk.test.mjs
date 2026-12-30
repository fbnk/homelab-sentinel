import test from "node:test";
import assert from "node:assert/strict";
import {handle} from "./index.mjs";
import {fileURLToPath} from "node:url";
import {compare} from "./bench-storage.mjs";

const now=1800000000;
const read="a".repeat(64);
function make(n, mode) {
  const calls=[];
  const names=Array.from({length:n},(_,i)=>"host-"+i);
  const env={READ_TOKEN:read,WRITE_TOKENS:JSON.stringify(Object.fromEntries(
    names.map((name,i)=>[name,String(i+1).padStart(64,"0")]))), KV_BULK_READS:mode,
    STATUS_KV:{get:async k=>{
      calls.push(k);
      return Array.isArray(k)?new Map(k.map(x=>[x,null])):null;
    },put:async()=>assert.fail("GET must not write")}};
  const fetch=(bearer=read)=>handle(new Request("https://sentinel.invalid/v1/status",
    {headers:{Authorization:"Bearer "+bearer}}),env,now);
  return {calls,names,env,fetch};
}

test("opt-in multi-key GET preserves v1 response and per-key count",async()=>{
  const direct=make(8,"false"),batch=make(8,"true");
  const a=await direct.fetch(),b=await batch.fetch();
  assert.equal(a.status,200);assert.equal(b.status,200);
  assert.deepEqual(await a.json(),await b.json());
  assert.equal(direct.calls.length,8);
  assert.equal(batch.calls.length,1);
  assert.deepEqual(batch.calls[0],direct.calls);
  const single=make(1,"true");assert.equal((await single.fetch()).status,200);
  assert.equal(typeof single.calls[0],"string");
  assert.equal(single.calls.length,1);
});

test("auth and failing optional bulk stay fail-closed and do not retry",async()=>{
  const {calls,env,fetch}=make(2,"true");
  assert.equal((await fetch("f".repeat(64))).status,401);assert.equal(calls.length,0);
  env.STATUS_KV.get=async k=>{calls.push(k);throw Error("synthetic quota");};
  const result=await fetch();
  assert.equal(result.status,503);assert.equal(calls.length,1);
  assert.deepEqual(await result.json(),{error:"service_unavailable"});
});

// Reuse the storage benchmark's existing authenticated route and alert-cycle
// scenarios. Operation attempts are local binding calls, not billing receipts.
for(const mode of ["kv","bulk"])test(`storage operation budgets: ${mode}`,async()=>{
  const {rows}=await compare(fileURLToPath(new URL("..",import.meta.url)),mode);
  const row=name=>rows.find(r=>r.name===name);
  const counts=x=>[x.kvGetCalls,x.kvKeysRead,x.kvPutAttempts,x.kvPuts];
  for(const r of rows){
    assert.equal(r.kvDeleteAttempts,0,r.name);
    assert.equal(r.kvListAttempts,0,r.name);
  }
  const ops=row("duplicate older invalid window unauthorized").operations;
  assert.deepEqual(counts(ops.accepted),[1,1,1,1]);
  for(const label of ["duplicate","older"])assert.deepEqual(counts(ops[label]),[1,1,0,0],label);
  for(const label of ["outside_window","malformed","unauthorized_upload","unauthorized_status",
    "invalid_schema","cross_host_write_token"])
    assert.deepEqual(counts(ops[label]),[0,0,0,0],label);
  // New generated_at values must still be written even without health changes.
  assert.deepEqual(counts(row("heartbeats identical fields and changed fields")),
    [mode==="bulk"?4:5,5,3,3]);
  // Eight uploads + five views across eight configured hosts: bulk saves
  // binding calls, not per-key reads or heartbeat writes.
  assert.deepEqual(counts(row("eight hosts and five widget polls")),
    [mode==="bulk"?13:48,48,8,8]);
  const err=row("storage error quota and no success on failed put").operations;
  const twoKeyRead=[mode==="bulk"?1:2,2,0,0];
  for(const label of ["failed_read","failed_alert_read","read_after_failed_write"])
    assert.deepEqual(counts(err[label]),twoKeyRead,label);
  assert.deepEqual(counts(err.failed_ordering_read),[1,1,0,0]);
  assert.deepEqual(counts(err.failed_write),[1,1,1,0]);
  assert.deepEqual([err.failed_alert_read.doGets,err.failed_alert_read.doPuts,
    err.failed_alert_read.pushBatches],[0,0,0]);
  const cycle=row("incident confirmation dedup restart recovery and failed state write");
  // Three uploads and seven attempts at a two-host status read. The internal
  // rate-limited cycle reads status before checking the persisted cycle clock.
  assert.deepEqual(counts(cycle),[mode==="bulk"?10:17,17,3,3]);
  assert.deepEqual(counts(cycle.operations.quiet_tick),twoKeyRead);
  assert.deepEqual(counts(cycle.operations.rate_limited_tick),twoKeyRead);
  assert.deepEqual([cycle.operations.quiet_tick.doGets,cycle.operations.quiet_tick.doPuts],[1,1]);
  assert.deepEqual([cycle.operations.rate_limited_tick.doGets,cycle.operations.rate_limited_tick.doPuts],[1,0]);
  assert.deepEqual([cycle.doGets,cycle.doPuts,cycle.pushBatches,cycle.pushEvents],[7,6,2,2]);
});
