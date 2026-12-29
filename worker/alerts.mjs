// Pure alert policy. Input is the validated status API view, never a raw upload.
// No I/O, credentials, timers or delivery side effects.
const aggregate = values => values.includes(false) ? "bad" :
  values.length && values.every(v => v === true) ? "good" : "unknown";

function recoveryState(r) {
  if (!r) return "unknown";
  const values = [r.storage_status, r.backup_status, r.timer_status,
    r.freshness_status, r.integrity_status];
  if (values.some(v => ["warning", "error", "budget-exceeded"].includes(v)) ||
      r.monitor_status === "error") return "bad";
  const monitorValid = r.monitor_status === "ok" || r.monitor_status === "disabled";
  return monitorValid && values.every(v => v === "ok") ? "good" : "unknown";
}

export function observations(status, dnsMembers = []) {
  const result = [];
  for (const [host, row] of Object.entries(status.hosts)) {
    const data = row.data;
    const stamp = data?.generated_at ?? null;
    const add = (kind, value) => result.push({key: host + ":" + kind, host, kind, value, stamp});
    add("heartbeat", row.state === "stale" ? "bad" : row.state === "fresh" ? "good" : "unknown");
    const fresh = row.state === "fresh" && data;
    add("containers", fresh ? aggregate(Object.values(data.containers)) : "unknown");
    add("targets", fresh ? aggregate(Object.values(data.targets)) : "unknown");
    add("recovery", fresh ? recoveryState(data.recovery) : "unknown");
  }
  if (dnsMembers.length && status.dns) {
    const rows = dnsMembers.map(h => status.hosts[h]);
    const fresh = rows.every(r => r?.state === "fresh" && r.data);
    result.push({key:"group:dns", host:null, kind:"dns",
      value: !fresh ? "unknown" : status.dns.state === "healthy" ? "good" :
        status.dns.state === "degraded" ? "bad" : "unknown",
      stamp: fresh ? Math.min(...rows.map(r => r.data.generated_at)) : null,
      stamps: fresh ? rows.map(r => r.data.generated_at) : null});
  }
  return result;
}

// Confirm health degradation with two distinct, newer observations.
// Heartbeat loss already has a time threshold in hostStatus and is immediate.
// Missing or indeterminate observations do not imply recovery. Cached older
// samples never reverse a confirmed state. Initial good observations are silent.
export function advanceAlerts(previous, status, dnsMembers = []) {
  const next = Object.create(null);
  const events = [];
  for (const obs of observations(status, dnsMembers)) {
    const old = Object.hasOwn(previous, obs.key) ? previous[obs.key] :
      {active:false, pending:0, stamp:0, value:"unknown"};
    const row = {...old};
    next[obs.key] = row;
    if (obs.stamp !== null && obs.stamp < old.stamp) continue;
    if (obs.stamps && old.stamps && obs.stamps.some((s,i) => s < old.stamps[i])) continue;
    if (obs.value === "unknown" || obs.stamp === null) {
      row.pending = 0;
      // Do not count this sample again if it later appears from a stale cache.
      if (obs.stamp !== null) row.stamp = Math.max(row.stamp, obs.stamp);
      if (obs.stamps) row.stamps = obs.stamps;
      continue;
    }
    const heartbeat = obs.kind === "heartbeat";
    const aged = heartbeat && obs.value === "bad" && old.value === "good";
    if (obs.stamps && old.stamps && !obs.stamps.every((s,i) => s > old.stamps[i])) continue;
    if (obs.stamp === old.stamp && !aged) continue;
    if (obs.stamps) row.stamps = obs.stamps;
    row.stamp = obs.stamp;
    row.value = obs.value;
    if (obs.value === "good") {
      row.pending = 0;
      if (row.active) {
        row.active = false;
        events.push({key:obs.key, host:obs.host, kind:obs.kind, transition:"resolved"});
      }
    } else if (!row.active) {
      row.pending = heartbeat ? 1 : Math.min(2, row.pending + 1);
      if (heartbeat || row.pending === 2) {
        row.active = true;
        row.pending = 0;
        events.push({key:obs.key, host:obs.host, kind:obs.kind, transition:"opened"});
      }
    }
  }
  return {state:next, events};
}
