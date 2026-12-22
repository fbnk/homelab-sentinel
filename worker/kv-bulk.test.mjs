import test from "node:test";
import assert from "node:assert/strict";
import {handle} from "./index.mjs";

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
});

test("auth and failing optional bulk stay fail-closed and do not retry",async()=>{
  const {calls,env,fetch}=make(2,"true");
  assert.equal((await fetch("f".repeat(64))).status,401);assert.equal(calls.length,0);
  env.STATUS_KV.get=async k=>{calls.push(k);throw Error("synthetic quota");};
  const result=await fetch();
  assert.equal(result.status,503);assert.equal(calls.length,1);
  assert.deepEqual(await result.json(),{error:"service_unavailable"});
});
