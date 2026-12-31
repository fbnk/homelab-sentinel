// Persistent, bounded incident processing. The caller must serialize runs.
// Save the transition before sending: prefer a missed push over a retry storm.
import {advanceAlerts, observations} from "./alerts.mjs";
import {pushoverSettings, sendPushover} from "./pushover.mjs";

const STATE_KEY = "alert-state-v1";
const exact = (x, fields) => x !== null && typeof x === "object" &&
  !Array.isArray(x) && Object.keys(x).length === fields.length &&
  fields.every(k => Object.hasOwn(x,k));
const stamp = x => Number.isSafeInteger(x) && x >= 0;
const signature = (status,members) => JSON.stringify([Object.keys(status.hosts).sort(),members]);

export function validState(saved, status, members, now) {
  if (!exact(saved,["version","signature","lastCycle","rows"]) || saved.version !== 1 ||
      saved.signature !== signature(status,members) || !stamp(saved.lastCycle) ||
      saved.lastCycle > now + 30) return false;
  const expected=observations(status,members);
  if (!exact(saved.rows,expected.map(o=>o.key))) return false;
  return expected.every(o=>{
    const row=saved.rows[o.key];
    const fields=["active","pending","stamp","value"];
    if (o.kind==="dns" && row && Object.hasOwn(row,"stamps")) fields.push("stamps");
    return exact(row,fields) && typeof row.active==="boolean" &&
      [0,1].includes(row.pending) && stamp(row.stamp) && row.stamp<=now+30 &&
      ["unknown","good","bad"].includes(row.value) &&
      (!row.active || (row.pending===0 && row.value==="bad")) &&
      (row.pending===0 || (row.value==="bad" && o.kind!=="heartbeat")) &&
      (!Object.hasOwn(row,"stamps") || (Array.isArray(row.stamps) &&
        row.stamps.length===members.length && row.stamps.every(s=>stamp(s)&&s<=now+30) &&
        Math.min(...row.stamps)===row.stamp));
  });
}

export async function runAlertCycle({env,storage,status,members=[],now,deliver=sendPushover,diagnostic=()=>{}}) {
  if (env.ALERTS_ENABLED !== "true") return {code:"disabled",count:0};
  diagnostic("credentials_check");
  pushoverSettings(env);
  if (!stamp(now)) throw Error("Invalid alert clock");
  const dnsMembers=[...members].sort();
  diagnostic("state_read");
  const saved=await storage.get(STATE_KEY);
  if (saved!==undefined && !validState(saved,status,dnsMembers,now))
    throw Error("Invalid alert state or changed host configuration");
  if (saved && now-saved.lastCycle<60) return {code:"interval",count:0};
  diagnostic("state_valid");
  const {state,events}=advanceAlerts(saved?.rows??{},status,dnsMembers);
  // Persist before making the external call. This is intentionally not an
  // exactly-once outbox: a crash here can lose a notification.
  diagnostic("state_write");
  await storage.put(STATE_KEY,{
    version:1,signature:signature(status,dnsMembers),lastCycle:now,rows:state
  });
  if (!events.length) return {code:"quiet",count:0};
  diagnostic("delivery_start");
  const result=await deliver(env,events);
  diagnostic(/^(accepted|rejected|unconfirmed|invalid_ack|http_[1-5][0-9]{2})$/.test(result.code??"") ? "delivery_"+result.code : "delivery_unknown");
  return {code:result.accepted?"accepted":"delivery_failed",count:events.length};
}
