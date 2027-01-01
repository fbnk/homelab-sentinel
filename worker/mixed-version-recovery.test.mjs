import test from "node:test";
import assert from "node:assert/strict";
import {resolve} from "node:path";
import {pathToFileURL} from "node:url";
import {handle as current} from "./index.mjs";

// ALPHA2_WORKER_DIR must point to the exact alpha.2 worker/ checkout
// (f60b76dd41563d9fc1a35a7136da172cd5dceb80).
assert.ok(process.env.ALPHA2_WORKER_DIR, "Set ALPHA2_WORKER_DIR to the pinned alpha.2 worker directory");
const {handle: legacy} = await import(pathToFileURL(resolve(process.env.ALPHA2_WORKER_DIR, "index.mjs")));
const now = 1800000000;
const read = "a".repeat(64), tokens = {"node-a":"b".repeat(64), "node-b":"c".repeat(64)};
const hosts = Object.keys(tokens);
function snapshot(host, at, monitor_status, agent_version) {
  return {schema_version:1, agent_version, host, generated_at:at,
    metrics:{cpu_pct:0,ram_pct:25,disk_pct:50,ram_total_bytes:100,disk_free_bytes:200,uptime_seconds:300},
    history:{cpu:[],ram:[]},containers:{web:true},targets:{docker:true},
    infrastructure:{},
    recovery:{source_host:"peer",repository_host:host,last_success:null,last_full_check:null,
      last_maintenance_success:null,repository_bytes:null,budget_bytes:100,
      storage_status:"unknown",backup_status:"ok",timer_status:"ok",monitor_status,
      freshness_status:"unknown",integrity_status:"unknown"}};
}
function request(path, token, body) {
  return new Request("https://example.invalid"+path,{method:body===undefined?"GET":"POST",
    headers:{Authorization:"Bearer "+token,"Content-Type":"application/json"},
    ...(body===undefined?{}:{body:JSON.stringify(body)})});
}

test("all mixed-version hosts need a compatible fresh replacement before alpha.2 downgrade",async()=>{
  const store = new Map();
  const env = {READ_TOKEN:read,WRITE_TOKENS:JSON.stringify(tokens),DNS_HOSTS:"[]",
    STATUS_KV:{get:async k=>store.get(k)??null,put:async(k,v)=>{store.set(k,v);}}};
  async function post(worker,data,expected=204) {
    assert.equal((await worker(request("/v1/status/"+data.host,tokens[data.host],data),env,data.generated_at)).status,expected);
  }
  async function rows(worker,at) {
    const before = [...store];
    const response = await worker(request("/v1/status",read),env,at);
    assert.equal(response.status,200);
    const data = (await response.json()).hosts;
    assert.deepEqual([...store],before,"GET must not mutate KV");
    assert.deepEqual(Object.keys(data).sort(),hosts);
    return data;
  }
  function fresh(row,sample) {
    assert.equal(row.state,"fresh");
    assert.deepEqual(row.data,sample);
  }
  const unknown = {state:"unknown",received_at:null,age_seconds:null,data:null};
  const old = hosts.map(h=>snapshot(h,now,"unknown","0.1.0-alpha.2"));
  for (const sample of old) await post(current,sample);
  let view = await rows(current,now);
  for (const sample of old) fresh(view[sample.host],sample);

  const disabled = hosts.map(h=>snapshot(h,now+1,"disabled","0.1.0-alpha.3"));
  for (const sample of disabled) await post(current,sample);
  view = await rows(current,now+1);
  for (const sample of disabled) fresh(view[sample.host],sample);
  const before = [...store];
  await post(legacy,snapshot(hosts[0],now+2,"disabled","0.1.0-alpha.3"),400);
  assert.deepEqual([...store],before,"rejected POST must not mutate KV");
  view = await rows(legacy,now+2);
  for (const host of hosts) assert.deepEqual(view[host],unknown);

  const replacements = hosts.map(h=>snapshot(h,now+3,"unknown","0.1.0-alpha.2"));
  await post(current,replacements[0]);
  fresh((await rows(current,now+3))[hosts[0]],replacements[0]);
  view = await rows(legacy,now+3);
  fresh(view[hosts[0]],replacements[0]);
  assert.deepEqual(view[hosts[1]],unknown,"one remaining incompatible record blocks complete downgrade");

  await post(current,replacements[1]);
  view = await rows(current,now+3); // verify actual POST acceptance and fresh GET for every host
  for (const sample of replacements) fresh(view[sample.host],sample);
  view = await rows(legacy,now+3); // same KV, exact old handler, no migration or repair
  for (const sample of replacements) fresh(view[sample.host],sample);
  assert.equal(store.size,hosts.length);
});
