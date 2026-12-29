import test from "node:test";
import assert from "node:assert/strict";
import {advanceAlerts} from "./alerts.mjs";

function view(stamp=1000, changes={}, other={}) {
  const data = {generated_at:stamp, containers:{web:true}, targets:{http:true}, ...changes};
  return {hosts:{a:{state:"fresh",data},...other},dns:null};
}
const step = (previous, input, members=[]) => advanceAlerts(previous,input,members);
const keys = result => result.events.map(e => [e.key,e.transition]);

test("alert policy: initial healthy, unknown and absent data are silent",()=>{
  assert.deepEqual(keys(step({},view())),[]);
  assert.deepEqual(keys(step({},{hosts:{a:{state:"unknown",data:null}},dns:null})),[]);
  assert.deepEqual(keys(step({},view(1000,{containers:{},targets:{http:null}}))),[]);
});

test("alert policy: heartbeat becomes stale without new snapshot and resolves once",()=>{
  const base = step({},view());
  const stale = view(); stale.hosts.a.state = "stale";
  const down = step(base.state,stale);
  assert.deepEqual(keys(down),[["a:heartbeat","opened"]]);
  assert.deepEqual(keys(step(down.state,stale)),[]);
  assert.deepEqual(keys(step(down.state,view())),[]);
  const up = step(down.state,view(1001));
  assert.deepEqual(keys(up),[["a:heartbeat","resolved"]]);
  assert.deepEqual(keys(step(up.state,view(1002))),[]);
});

test("alert policy: first stale observation alerts, never-seen host does not",()=>{
  const stale=view(); stale.hosts.a.state="stale";
  assert.deepEqual(keys(step({},stale)),[["a:heartbeat","opened"]]);
  const missing={hosts:{a:{state:"unknown",data:null}},dns:null};
  assert.deepEqual(keys(step({},missing)),[]);
});

test("alert policy: failures need distinct increasing observations, no repeated push",()=>{
  const bad = stamp => view(stamp,{containers:{web:false,db:false}});
  const first=step({},bad(1000));
  assert.deepEqual(keys(first),[]);
  assert.deepEqual(keys(step(first.state,bad(1000))),[]);
  assert.deepEqual(keys(step(first.state,bad(999))),[]);
  const confirmed=step(first.state,bad(1001));
  assert.deepEqual(keys(confirmed),[["a:containers","opened"]]);
  assert.deepEqual(keys(step(confirmed.state,bad(1002))),[]);
  assert.deepEqual(keys(step(confirmed.state,view(999))),[]);
  assert.deepEqual(keys(step(confirmed.state,view(1002))),[["a:containers","resolved"]]);
});

test("alert policy: unknown interrupts confirmation and never clears active incident",()=>{
  const bad=stamp=>view(stamp,{targets:{http:false}});
  const first=step({},bad(1000));
  const unknown=step(first.state,view(1001,{targets:{http:null}}));
  const again=step(unknown.state,bad(1002));
  assert.deepEqual(keys(again),[]);
  const confirmed=step(again.state,bad(1003));
  assert.deepEqual(keys(confirmed),[["a:targets","opened"]]);
  const missing=step(confirmed.state,{hosts:{a:{state:"unknown",data:null}},dns:null});
  assert.deepEqual(keys(missing),[]);
  assert.equal(missing.state["a:targets"].active,true);
  assert.deepEqual(keys(step(missing.state,view(1004))),[["a:targets","resolved"]]);
});

test("alert policy: recovery warning aggregates and running is not recovery",()=>{
  const good={storage_status:"ok",backup_status:"ok",timer_status:"ok",monitor_status:"ok",
    freshness_status:"ok",integrity_status:"ok"};
  const bad=stamp=>view(stamp,{recovery:{...good,storage_status:"warning"}});
  const first=step({},bad(1000));
  const confirmed=step(first.state,bad(1001));
  assert.deepEqual(keys(confirmed),[["a:recovery","opened"]]);
  const running=step(confirmed.state,view(1002,{recovery:{...good,backup_status:"running"}}));
  assert.deepEqual(keys(running),[]);
  assert.deepEqual(keys(step(running.state,view(1003,{recovery:good}))),[["a:recovery","resolved"]]);
});

test("alert policy: DNS group requires new observations from both hosts",()=>{
  const dns=(a,b,state)=>{
    const result=view(a,{}, {b:{state:"fresh",data:{...view(b).hosts.a.data}}});
    result.dns={state};return result;
  };
  const members=["a","b"];
  const first=step({},dns(1000,1010,"degraded"),members);
  const repeated=step(first.state,dns(1001,1010,"degraded"),members);
  assert.deepEqual(keys(repeated),[]);
  const confirmed=step(repeated.state,dns(1001,1011,"degraded"),members);
  assert.deepEqual(keys(confirmed),[["group:dns","opened"]]);
  const unknown=step(confirmed.state,dns(1002,1012,"unknown"),members);
  assert.equal(unknown.state["group:dns"].active,true);
  assert.deepEqual(keys(step(unknown.state,dns(1003,1013,"healthy"),members)),
    [["group:dns","resolved"]]);
});

test("alert policy: each required recovery field remains authoritative",()=>{
  const good={storage_status:"ok",backup_status:"ok",timer_status:"ok",
    monitor_status:"ok",freshness_status:"ok",integrity_status:"ok"};
  for(const key of Object.keys(good)){
    const unknown=step({},view(1000,{recovery:{...good,[key]:"unknown"}}));
    assert.equal(unknown.state["a:recovery"].value,"unknown",key+" unknown must block good");
    const failed=stamp=>view(stamp,{recovery:{...good,[key]:"error"}});
    const first=step({},failed(1100));
    const opened=step(first.state,failed(1101));
    assert.deepEqual(keys(opened),[["a:recovery","opened"]],key+" error must degrade");
  }
});

test("alert policy: explicit disabled monitor resolves an active recovery incident exactly once",()=>{
  const good={storage_status:"ok",backup_status:"ok",timer_status:"ok",
    monitor_status:"ok",freshness_status:"ok",integrity_status:"ok"};
  const bad={...good,backup_status:"error"};
  const first=step({},view(1200,{recovery:bad}));
  const opened=step(first.state,view(1201,{recovery:bad}));
  assert.deepEqual(keys(opened),[["a:recovery","opened"]]);
  const disabled={...good,monitor_status:"disabled"};
  const resolved=step(opened.state,view(1202,{recovery:disabled}));
  assert.deepEqual(keys(resolved),[["a:recovery","resolved"]]);
  assert.deepEqual(keys(step(resolved.state,view(1203,{recovery:disabled}))),[]);
});

test("alert policy: stale or unknown VIP group cannot open or resolve DNS incidents",()=>{
  const members=["a","b"];
  const dns=(a,b,state)=>({
    hosts:{
      a:{state:a.state,data:{generated_at:a.stamp,containers:{web:true},targets:{http:true}}},
      b:{state:b.state,data:{generated_at:b.stamp,containers:{web:true},targets:{http:true}}}
    },
    dns:{state,owner:null,reason:state==="degraded"?"vip_conflict":state==="unknown"?"missing_or_stale_host":null}
  });
  const staleConflict=dns({state:"fresh",stamp:1000},{state:"stale",stamp:1001},"unknown");
  const dnsEvents=result=>keys(result).filter(([key])=>key==="group:dns");
  assert.deepEqual(dnsEvents(step({},staleConflict,members)),[],
    "a partial stale group must not open a conflict alert");
  const first=dns({state:"fresh",stamp:1000},{state:"fresh",stamp:2000},"degraded");
  const pending=step({},first,members);
  assert.deepEqual(dnsEvents(pending),[]);
  const oneHostOnly=dns({state:"fresh",stamp:1001},{state:"fresh",stamp:2000},"degraded");
  assert.deepEqual(dnsEvents(step(pending.state,oneHostOnly,members)),[],
    "both member snapshots must advance before confirmation");
  const bothAdvanced=dns({state:"fresh",stamp:1001},{state:"fresh",stamp:2001},"degraded");
  const opened=step(pending.state,bothAdvanced,members);
  assert.deepEqual(dnsEvents(opened),[["group:dns","opened"]]);
  const unavailable=dns({state:"fresh",stamp:1002},{state:"unknown",stamp:2002},"unknown");
  const held=step(opened.state,unavailable,members);
  assert.equal(held.state["group:dns"].active,true);
  assert.deepEqual(dnsEvents(held),[],"unknown DNS evidence must not resolve an active incident");
  const recovered=dns({state:"fresh",stamp:1003},{state:"fresh",stamp:2003},"healthy");
  assert.deepEqual(dnsEvents(step(held.state,recovered,members)),[["group:dns","resolved"]]);
});

test("alert policy: unknown optional recovery checks cannot clear an active incident",()=>{
  const good={storage_status:"ok",backup_status:"ok",timer_status:"ok",
    monitor_status:"ok",freshness_status:"ok",integrity_status:"ok"};
  const bad={...good,backup_status:"error",monitor_status:"unknown"};
  const first=step({},view(1000,{recovery:bad}));
  const opened=step(first.state,view(1001,{recovery:bad}));
  assert.deepEqual(keys(opened),[["a:recovery","opened"]]);
  const unknown=step(opened.state,view(1002,{recovery:{...good,monitor_status:"unknown"}}));
  assert.deepEqual(keys(unknown),[]);
  assert.equal(unknown.state["a:recovery"].active,true);
  assert.deepEqual(keys(step(unknown.state,view(1003,{recovery:good}))),[["a:recovery","resolved"]]);
});
