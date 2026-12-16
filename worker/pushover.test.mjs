import test from "node:test";
import assert from "node:assert/strict";
import {formatEvents,sendPushover} from "./pushover.mjs";

const env={PUSHOVER_APP_TOKEN:"a".repeat(30),PUSHOVER_USER_KEY:"b".repeat(30)};
const events=[{host:"node-a",kind:"heartbeat",transition:"opened"},
  {host:null,kind:"dns",transition:"resolved"}];

test("Pushover: fixed HTTPS endpoint, form credentials, bounded message and normal priority",async()=>{
  let calls=0;
  const result=await sendPushover(env,events,async(url,options)=>{
    calls++;
    assert.equal(url,"https://api.pushover.net/1/messages.json");
    assert.equal(options.method,"POST");
    assert.equal(options.redirect,"manual");
    assert.equal(options.body.get("token"),env.PUSHOVER_APP_TOKEN);
    assert.equal(options.body.get("user"),env.PUSHOVER_USER_KEY);
    assert.equal(options.body.get("priority"),"0");
    assert.equal(options.body.get("message"),"ALERT | node-a | Heartbeat\nRECOVERY | DNS redundancy");
    assert.ok(options.signal);
    return Response.json({status:1});
  });
  assert.equal(calls,1);
  assert.deepEqual(result,{accepted:true,retryable:false,code:"accepted"});
});

test("Pushover: invalid credentials or event fail before network",async()=>{
  let calls=0;
  const mock=async()=>{calls++;};
  await assert.rejects(sendPushover({},events,mock),/configuration/);
  await assert.rejects(sendPushover(env,[{host:"https://private.invalid",kind:"heartbeat",transition:"opened"}],mock),/event/);
  assert.equal(calls,0);
});

test("Pushover: limits message size for maximum batch and never includes arbitrary diagnostics",()=>{
  const batch=Array.from({length:129},()=>({host:"x".repeat(63),kind:"containers",transition:"opened",secret:"DO NOT SEND"}));
  const result=formatEvents(batch);
  assert.ok(result.message.length<=1024);
  assert.match(result.message,/additional transitions/);
  assert.doesNotMatch(result.message,/DO NOT SEND/);
});

test("Pushover: only HTTP 200 and numeric status 1 count as acceptance",async()=>{
  for(const [response,code,retryable] of [
    [Response.json({status:0,errors:["secret"]}),"rejected",false],
    [Response.json({status:"1"}),"rejected",false],
    [new Response(null,{status:302,headers:{Location:"https://other.invalid"}}),"http_302",false],
    [new Response("bad",{status:429}),"http_429",false],
    [new Response("bad",{status:503}),"http_503",true],
    [new Response("x".repeat(9000)),"invalid_ack",false],
    [new Response("not json"),"unconfirmed",false]
  ]){
    assert.deepEqual(await sendPushover(env,events,async()=>response),{accepted:false,retryable,code});
  }
});

test("Pushover: ambiguous network error is sanitized and never automatically retried",async()=>{
  let calls=0;
  const result=await sendPushover(env,events,async()=>{calls++;throw Error("private diagnostic");});
  assert.equal(calls,1);
  assert.deepEqual(result,{accepted:false,retryable:false,code:"unconfirmed"});
});

test("Pushover: redirect response is rejected without another request",async()=>{
  let calls=0;
  const result=await sendPushover(env,events,async(_url,options)=>{
    calls++;
    assert.equal(options.redirect,"manual");
    return new Response(null,{status:307,headers:{Location:"https://other.invalid"}});
  });
  assert.equal(calls,1);
  assert.deepEqual(result,{accepted:false,retryable:false,code:"http_307"});
});
