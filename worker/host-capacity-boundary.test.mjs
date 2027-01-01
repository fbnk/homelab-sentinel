import test from 'node:test';
import assert from 'node:assert/strict';
import {handle} from './index.mjs';

const now=1800000000, read='a'.repeat(64);
function fixture(n,bulk,mixed=false) {
  const names=Array.from({length:n},(_,i)=>'host-'+i);
  const calls=[],writes=[];
  const records=new Map();
  if(mixed) for(const [i,host] of names.entries()) {
    if(i%3===2) continue;
    const generated_at=now-(i%3===1?600:0);
    const snapshot={schema_version:1,agent_version:'0.1.0-alpha.1',host,generated_at,
      metrics:{cpu_pct:1,ram_pct:25,disk_pct:50,ram_total_bytes:100,disk_free_bytes:200,uptime_seconds:300},
      history:{cpu:[],ram:[]},containers:{web:true},targets:{docker:true},
      infrastructure:{vip_present:i===0,keepalived:true,dns_local:true}};
    records.set('sentinel:v1:'+host,JSON.stringify({received_at:generated_at,data:snapshot}));
  }
  const env={READ_TOKEN:read,WRITE_TOKENS:JSON.stringify(Object.fromEntries(names.map((host,i)=>[host,(i+1).toString(16).padStart(64,'0')]))),KV_BULK_READS:bulk?'true':'false',STATUS_KV:{get:async k=>{calls.push(k);return Array.isArray(k)?new Map(k.map(x=>[x,records.get(x)??null])):records.get(k)??null;},put:async k=>{writes.push(k);assert.fail('GET cannot write');}}};
  return {names,calls,writes,fetch:()=>handle(new Request('https://sentinel.invalid/v1/status',{headers:{Authorization:'Bearer '+read}}),env,now)};
}
test('32 configured hosts: direct and bulk preserve response and per-key budget',async()=>{
  const direct=fixture(32,false),bulk=fixture(32,true);
  const a=await direct.fetch(),b=await bulk.fetch();
  assert.equal(a.status,200);assert.equal(b.status,200);
  const av=await a.json(),bv=await b.json();assert.deepEqual(av,bv);
  assert.equal(Object.keys(av.hosts).length,32);assert.deepEqual(Object.keys(av.hosts),direct.names);
  assert.equal(direct.calls.length,32);assert.equal(bulk.calls.length,1);assert.deepEqual(bulk.calls[0],direct.calls);assert.equal(direct.writes.length,0);assert.equal(bulk.writes.length,0);
});
test('33 configured hosts: both modes reject configuration without touching storage',async()=>{
  for(const mode of [false,true]){const f=fixture(33,mode),r=await f.fetch();assert.equal(r.status,503);assert.equal(f.calls.length,0);assert.equal(f.writes.length,0);assert.deepEqual(await r.json(),{error:'service_unavailable'});}
});

test('32 configured hosts: mixed fresh, stale and missing snapshots preserve response and per-key budget',async()=>{
  const direct=fixture(32,false,true),bulk=fixture(32,true,true);
  const a=await direct.fetch(),b=await bulk.fetch();
  assert.equal(a.status,200);assert.equal(b.status,200);
  const av=await a.json(),bv=await b.json();assert.deepEqual(av,bv);
  assert.equal(Object.keys(av.hosts).length,32);
  for(const [i,host] of direct.names.entries()) {
    const row=av.hosts[host];
    assert.equal(row.state,['fresh','stale','unknown'][i%3],host);
    if(i%3===2) assert.equal(row.data,null);
    else {assert.equal(row.data.host,host);assert.equal(row.age_seconds,i%3===1?600:0);}
  }
  assert.equal(direct.calls.length,32);assert.equal(bulk.calls.length,1);
  assert.deepEqual(bulk.calls[0],direct.calls);
  assert.equal(direct.writes.length,0);assert.equal(bulk.writes.length,0);
});
