import test from "node:test";
import assert from "node:assert/strict";
import {runAlertCycle} from "./alert-cycle.mjs";

const env={ALERTS_ENABLED:"true",PUSHOVER_APP_TOKEN:"a".repeat(30),PUSHOVER_USER_KEY:"b".repeat(30)};
function fixture(){
  const map=new Map(), sent=[];
  const storage={get:async k=>structuredClone(map.get(k)),
    put:async(k,v)=>{map.set(k,structuredClone(v));}};
  const deliver=async(_env,events)=>{sent.push(events);return {accepted:true};};
  const run=(status,now,opts={})=>runAlertCycle({env,storage,status,now,deliver,...opts});
  return {map,storage,sent,run};
}
function view(stamp=1000,state="fresh",bad=false) {
  return {hosts:{a:{state,data:{generated_at:stamp,containers:{web:!bad},targets:{http:true}}}},dns:null};
}

test("alert cycle: disabled performs no storage or delivery",async()=>{
  const result=await runAlertCycle({env:{},storage:null,status:null});
  assert.deepEqual(result,{code:"disabled",count:0});
});

test("alert cycle: persistence prevents repeats and rate limits overlapping ticks",async()=>{
  const f=fixture();
  assert.equal((await f.run(view(),1000)).code,"quiet");
  assert.equal((await f.run(view(1000,"stale"),1541)).code,"accepted");
  assert.equal((await f.run(view(1000,"stale"),1542)).code,"interval");
  // A fresh run using the same storage simulates a coordinator restart.
  assert.equal((await f.run(view(1000,"stale"),1601)).code,"quiet");
  assert.equal((await f.run(view(1661),1661)).code,"accepted");
  assert.equal(f.sent.length,2);
  assert.equal(f.sent[0][0].transition,"opened");
  assert.equal(f.sent[1][0].transition,"resolved");
});

test("alert cycle: repeated failures aggregate and require distinct samples",async()=>{
  const f=fixture();
  assert.equal((await f.run(view(1000,"fresh",true),1000)).code,"quiet");
  assert.equal((await f.run(view(1000,"fresh",true),1060)).code,"quiet");
  assert.equal((await f.run(view(1120,"fresh",true),1120)).code,"accepted");
  assert.equal(f.sent.length,1);
});

test("alert cycle: storage failure prevents any external send",async()=>{
  const f=fixture();
  await assert.rejects(f.run(view(1000,"stale"),1600,{storage:{
    get:async()=>undefined,put:async()=>{throw Error("disk");}
  }}),/disk/);
  assert.equal(f.sent.length,0);
});

test("alert cycle: failed or ambiguous send is not retried automatically",async()=>{
  const f=fixture();let calls=0;
  const deliver=async()=>{calls++;return {accepted:false};};
  assert.equal((await f.run(view(1000,"stale"),1600,{deliver})).code,"delivery_failed");
  assert.equal((await f.run(view(1000,"stale"),1660,{deliver})).code,"quiet");
  assert.equal(calls,1);
});

test("alert cycle: malformed or mismatched persisted state fails closed",async()=>{
  const f=fixture();
  await f.run(view(),1000);
  const changed=view(1060);changed.hosts.b=changed.hosts.a;
  await assert.rejects(f.run(changed,1060),/alert state/);
  const [key]=f.map.keys();
  const state=f.map.get(key);state.rows["a:heartbeat"].active="bad";
  await assert.rejects(f.run(view(1060),1060),/alert state/);
  assert.equal(f.sent.length,0);
});

test("alert cycle: credentials validated before storage mutation",async()=>{
  const f=fixture();
  await assert.rejects(f.run(view(1000,"stale"),1600,{env:{ALERTS_ENABLED:"true"}}),/configuration/);
  assert.equal(f.map.size,0);
});

test("alert cycle: internally inconsistent incident rows fail closed",async()=>{
  for(const [key,patch] of [
    ["a:heartbeat",{active:true,value:"good"}],
    ["a:heartbeat",{pending:1,value:"bad"}],
    ["a:containers",{pending:1,value:"good"}]
  ]){
    const f=fixture();await f.run(view(),1000);
    const saved=[...f.map.values()][0];
    Object.assign(saved.rows[key],patch);
    await assert.rejects(f.run(view(1060),1060),/alert state/);
    assert.equal(f.sent.length,0);
  }
});
