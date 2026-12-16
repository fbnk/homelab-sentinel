// Pushover delivery adapter. No network activity until explicitly invoked.
const ENDPOINT = "https://api.pushover.net/1/messages.json";
const KEY = /^[A-Za-z0-9]{30}$/;
const LABEL = /^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$/;
const categories = new Map([
  ["heartbeat","Heartbeat"], ["containers","Containers"], ["targets","Targets"],
  ["recovery","Recovery"], ["dns","DNS redundancy"]
]);

export function pushoverSettings(env) {
  if (!KEY.test(env.PUSHOVER_APP_TOKEN ?? "") || !KEY.test(env.PUSHOVER_USER_KEY ?? "") ||
      typeof env.PUSHOVER_APP_TOKEN !== "string" || typeof env.PUSHOVER_USER_KEY !== "string")
    throw new Error("Invalid Pushover configuration");
  return {token:env.PUSHOVER_APP_TOKEN,user:env.PUSHOVER_USER_KEY};
}

// A single bounded notification per batch. Do not send raw snapshots,
// container names, endpoint URLs or other diagnostic payloads.
export function formatEvents(events) {
  if (!Array.isArray(events) || !events.length || events.length > 129)
    throw new Error("Invalid incident batch");
  const lines = events.map(e => {
    if (!categories.has(e.kind) || !["opened","resolved"].includes(e.transition) ||
        (e.kind === "dns" ? e.host !== null : typeof e.host !== "string" || !LABEL.test(e.host)))
      throw new Error("Invalid incident event");
    return (e.transition === "opened" ? "ALERT" : "RECOVERY") + " | " +
      (e.host === null ? "" : e.host + " | ") + categories.get(e.kind);
  });
  const selected = [];
  let length = 0;
  for (const line of lines) {
    if (length + line.length + 1 > 970) break;
    selected.push(line);
    length += line.length + 1;
  }
  if (selected.length < lines.length)
    selected.push("+" + (lines.length - selected.length) + " additional transitions");
  return {title:"Homelab Sentinel",message:selected.join("\n")};
}

export async function sendPushover(env, events, fetcher = fetch) {
  const {token,user} = pushoverSettings(env);
  const {title,message} = formatEvents(events);
  const body = new URLSearchParams({token,user,title,message,priority:"0"});
  try {
    const response = await fetcher(ENDPOINT,{
      // Cloudflare compatibility dates before 2026-12-22 may reject "error"
      // before sending. Manual mode never follows redirects; non-200 fails below.
      method:"POST",body,redirect:"manual",signal:AbortSignal.timeout(10000),
      headers:{"Content-Type":"application/x-www-form-urlencoded","Accept":"application/json"}
    });
    if (response.status !== 200) {
      await response.body?.cancel();
      return {accepted:false,retryable:response.status >= 500,code:"http_"+response.status};
    }
    // The provider returns a small JSON acknowledgement. Never log its body.
    const reader = response.body?.getReader();
    if (!reader) return {accepted:false,retryable:false,code:"invalid_ack"};
    let size=0;
    const decoder=new TextDecoder("utf-8",{fatal:true});
    let raw="";
    try {
      while (true) {
        const {done,value}=await reader.read();
        if (done) break;
        size+=value.byteLength;
        if (size>8192) {
          await reader.cancel();
          return {accepted:false,retryable:false,code:"invalid_ack"};
        }
        raw+=decoder.decode(value,{stream:true});
      }
      raw+=decoder.decode();
    } finally {reader.releaseLock();}
    const ack=JSON.parse(raw);
    return ack?.status===1 ? {accepted:true,retryable:false,code:"accepted"} :
      {accepted:false,retryable:false,code:"rejected"};
  } catch {
    // Network failure or malformed acknowledgement can be ambiguous:
    // delivery may already have occurred. The adapter never retries itself.
    return {accepted:false,retryable:false,code:"unconfirmed"};
  }
}
