import test from "node:test";
import assert from "node:assert/strict";
import {runScheduled} from "./scheduler.mjs";

function fixture(response=204){
  const calls=[];
  const binding={
    idFromName:name=>{calls.push(name);return name;},
    get:id=>({fetch:async(url,options)=>{
      calls.push([id,url,options.method]);return new Response(null,{status:response});
    }})
  };
  return {calls,env:{ALERT_COORDINATOR:binding}};
}
test("scheduler: disabled does not touch coordinator",async()=>{
  const f=fixture();
  await runScheduled(f.env);
  assert.deepEqual(f.calls,[]);
});
test("scheduler: explicit diagnostic mode calls only read-only probe",async()=>{
  const f=fixture();
  await runScheduled({...f.env,ALERT_DIAGNOSTICS:"true",ALERT_STATE_INSTANCE:"single-host-preview-v1"});
  assert.deepEqual(f.calls,["single-host-preview-v1",["single-host-preview-v1","https://sentinel.internal/probe","POST"]]);
});
test("scheduler: enabled uses existing instance by default and invokes tick",async()=>{
  const f=fixture();
  await runScheduled({...f.env,ALERTS_ENABLED:"true"});
  assert.deepEqual(f.calls,["sentinel-alerts-v1",["sentinel-alerts-v1","https://sentinel.internal/tick","POST"]]);
});
test("scheduler: failed coordinator propagates sanitized error",async()=>{
  const f=fixture(503);
  await assert.rejects(runScheduled({...f.env,ALERTS_ENABLED:"true"}),/^Error: Sentinel alert cycle failed$/);
});
test("scheduler: invalid state instance fails before binding access",async()=>{
  const f=fixture();
  await assert.rejects(runScheduled({...f.env,ALERTS_ENABLED:"true",ALERT_STATE_INSTANCE:"private value"}),/Sentinel alert cycle failed/);
  assert.deepEqual(f.calls,[]);
});
