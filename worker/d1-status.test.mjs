import test from "node:test";
import assert from "node:assert/strict";
import {fileURLToPath} from "node:url";
import {DatabaseSync} from "node:sqlite";
import {readFileSync} from "node:fs";
import {compare} from "./bench-storage.mjs";
import {d1Status} from "./d1-status.mjs";

test("D1 route regression scenarios with real local SQLite",async()=>{
  const result=await compare(fileURLToPath(new URL("..",import.meta.url)),"d1");
  assert.equal(result.rows.length,7);
  assert.equal(result.rows.every(row=>row.kvKeysRead===0&&row.kvPutAttempts===0&&
    row.kvDeleteAttempts===0&&row.kvListAttempts===0),true);
  const row=name=>result.rows.find(r=>r.name===name);
  const counts=x=>[x.d1SelectCalls,x.d1UpsertCalls,x.sqliteRowsChanged];
  assert.equal(row("concurrent late older write").sqliteRowsChanged,1);
  const ops=row("duplicate older invalid window unauthorized").operations;
  assert.deepEqual(counts(ops.accepted),[0,1,1]);
  for(const label of ["duplicate","older"])assert.deepEqual(counts(ops[label]),[0,1,0],label);
  for(const label of ["outside_window","malformed","unauthorized_upload","unauthorized_status",
    "invalid_schema","cross_host_write_token"])
    assert.deepEqual(counts(ops[label]),[0,0,0],label);
  assert.deepEqual(counts(row("eight hosts and five widget polls")),[5,8,8]);
  const cycle=row("incident confirmation dedup restart recovery and failed state write");
  assert.deepEqual(counts(cycle),[7,3,3]);
  assert.deepEqual([cycle.doGets,cycle.doPuts,cycle.pushBatches],[7,6,2]);
  const failure=row("storage error quota and no success on failed put").operations;
  assert.deepEqual(counts(failure.failed_read),[1,0,0]);
  assert.deepEqual(counts(failure.failed_alert_read),[1,0,0]);
  assert.deepEqual([failure.failed_alert_read.doGets,failure.failed_alert_read.doPuts,
    failure.failed_alert_read.pushBatches],[0,0,0]);
  assert.deepEqual(counts(failure.failed_write),[0,1,0]);
});

test("stored watermark persists across binding recreation, even if stored payload is unusable",async()=>{
  const local=new DatabaseSync(":memory:");
  try {
    local.exec(readFileSync(new URL("./d1-migrations/0001_status.sql",import.meta.url),"utf8"));
    const binding=()=>({prepare:sql=>({bind:(...args)=>({
      all:async()=>({success:true,results:local.prepare(sql).all(...args)}),
      run:async()=>({success:true,meta:{changes:local.prepare(sql).run(...args).changes}})
    })})});
    const host="node-a";
    const snapshot=g=>({host,generated_at:g});
    const first=d1Status(binding(),JSON.parse);
    assert.equal(await first.store(host,snapshot(1000),1000),true);
    const afterRestart=d1Status(binding(),JSON.parse);
    assert.equal(await afterRestart.store(host,snapshot(999),1001),false);
    assert.equal(await afterRestart.store(host,snapshot(1000),1001),false);
    assert.equal(await afterRestart.store(host,snapshot(1001),1001),true);
    assert.deepEqual((await afterRestart.load([host])).get(host).data,snapshot(1001));
  } finally { local.close(); }
});

test("explicit D1 selection never silently uses KV on binding errors",async()=>{
  const {handle}=await import("./index.mjs");
  const read="a".repeat(64), write="b".repeat(64);
  const env={READ_TOKEN:read,WRITE_TOKENS:JSON.stringify({a:write}),STATUS_BACKEND:"d1",
    STATUS_KV:{get:async()=>assert.fail("KV fallback"),put:async()=>assert.fail("KV fallback")}};
  const request=new Request("https://sentinel.invalid/v1/status",{headers:{Authorization:"Bearer "+read}});
  const response=await handle(request,env,1800000000);
  assert.equal(response.status,503);
  assert.deepEqual(await response.json(),{error:"service_unavailable"});
});
