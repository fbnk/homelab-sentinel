// Wire contract v1. Keep the validation independent of storage and authentication.
export const MAX_BODY = 65536;
export const MAX_AGE = 540;
export const MAX_UPLOAD_AGE = 300;
export const FUTURE_SKEW = 30;
const identifier = /^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$/;
const containerName = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
// Preserve historical development versions and accept numbered release prereleases.
const version = /^[0-9]+\.[0-9]+\.[0-9]+(?:(?:\.[A-Za-z0-9]+)|(?:-(?:alpha|beta|rc)\.(?:0|[1-9][0-9]*)))?$/;
export const isHost = x => typeof x === "string" && identifier.test(x);
export const object = x => x !== null && typeof x === "object" && !Array.isArray(x);
const exact = (x, keys) => object(x) && Object.keys(x).length === keys.length &&
  keys.every(k => Object.hasOwn(x, k));
const optional = (x, keys) => object(x) && Object.keys(x).every(k => keys.includes(k));
const bool = x => x === null || typeof x === "boolean";
const uint = x => Number.isSafeInteger(x) && x >= 0;
const pct = x => typeof x === "number" && Number.isFinite(x) && x >= 0 && x <= 100;
const nullable = (x, test) => x === null || test(x);
const oneOf = (x, values) => typeof x === "string" && values.includes(x);
const stamp = x => Number.isSafeInteger(x) && x > 0;
const observed = (x, generated) => nullable(x, v => stamp(v) && v <= generated + FUTURE_SKEW);
const iso = (x, generated) => nullable(x, v => typeof v === "string" && v.length <= 40 &&
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(v) &&
  Number.isFinite(Date.parse(v)) && Date.parse(v) > 0 &&
  Date.parse(v) <= (generated + FUTURE_SKEW) * 1000);

function validMap(x, max, pattern) {
  return object(x) && Object.keys(x).length <= max &&
    Object.entries(x).every(([k, v]) => pattern.test(k) && bool(v));
}

function validHistory(x, generated) {
  if (!Array.isArray(x) || ![0, 49].includes(x.length)) return false;
  if (!x.length) return true;
  let previous = null;
  let valid = false;
  for (const point of x) {
    if (!Array.isArray(point) || point.length !== 2 || !stamp(point[0]) ||
        point[0] % 1800 !== 0 || (previous !== null && point[0] !== previous + 1800) ||
        !nullable(point[1], pct)) return false;
    previous = point[0];
    valid ||= point[1] !== null;
  }
  return valid && previous <= generated + FUTURE_SKEW && generated - previous <= 3600;
}

const METRICS = ["cpu_pct", "ram_pct", "disk_pct", "ram_total_bytes", "disk_free_bytes", "uptime_seconds"];
const INFRA = ["dns_local", "vip_present", "nfs_mounted", "nas_reachable", "keepalived",
  "dns_ipv4", "dns_ipv6", "filter_ipv4", "filter_ipv6", "dns_owner", "dns_observed_at",
  "sync_last_success", "sync_status"];
function validInfra(x, generated) {
  return optional(x, INFRA) && Object.entries(x).every(([k,v]) => {
    if (k === "dns_owner") return nullable(v, isHost);
    if (k === "dns_observed_at" || k === "sync_last_success") return observed(v, generated);
    if (k === "sync_status") return oneOf(v, ["ok", "warning", "error", "unknown"]);
    return bool(v);
  });
}

const RECOVERY = ["source_host", "repository_host", "last_success", "last_full_check",
  "last_maintenance_success", "repository_bytes", "budget_bytes", "storage_status",
  "backup_status", "timer_status", "monitor_status", "freshness_status", "integrity_status"];
function validRecovery(x, host, generated) {
  return exact(x, RECOVERY) && isHost(x.source_host) && x.repository_host === host &&
    ["last_success", "last_full_check", "last_maintenance_success"].every(k => iso(x[k], generated)) &&
    nullable(x.repository_bytes, uint) && uint(x.budget_bytes) && x.budget_bytes > 0 &&
    oneOf(x.storage_status, ["ok", "warning", "budget-exceeded", "unknown"]) &&
    oneOf(x.backup_status, ["ok", "running", "error", "unknown"]) &&
    oneOf(x.timer_status, ["ok", "error", "unknown"]) &&
    oneOf(x.monitor_status, ["ok", "error", "unknown", "disabled"]) &&
    ["freshness_status", "integrity_status"].every(k => oneOf(x[k], ["ok", "warning", "unknown"]));
}

export function validSnapshot(x, host) {
  const keys = ["schema_version", "agent_version", "host", "generated_at", "metrics",
    "history", "containers", "targets", "infrastructure"];
  if (!object(x)) return false;
  if (Object.hasOwn(x, "recovery")) keys.push("recovery");
  return exact(x, keys) && x.schema_version === 1 && x.host === host && isHost(host) &&
    typeof x.agent_version === "string" && x.agent_version.length <= 40 && version.test(x.agent_version) &&
    stamp(x.generated_at) && exact(x.metrics, METRICS) &&
    METRICS.every(k => nullable(x.metrics[k], k.endsWith("_pct") ? pct : uint)) &&
    exact(x.history, ["cpu", "ram"]) &&
    ["cpu", "ram"].every(k => validHistory(x.history[k], x.generated_at)) &&
    validMap(x.containers, 256, containerName) && validMap(x.targets, 64, identifier) &&
    validInfra(x.infrastructure, x.generated_at) &&
    (!Object.hasOwn(x, "recovery") || validRecovery(x.recovery, host, x.generated_at));
}

export function validEnvelope(record, host, now) {
  return exact(record, ["received_at", "data"]) && stamp(record.received_at) &&
    record.received_at <= now + FUTURE_SKEW && validSnapshot(record.data, host) &&
    record.data.generated_at <= record.received_at + FUTURE_SKEW &&
    record.received_at - record.data.generated_at <= MAX_UPLOAD_AGE;
}

export function hostStatus(record, host, now) {
  if (!validEnvelope(record, host, now)) return {state: "unknown", received_at: null, age_seconds: null, data: null};
  const age = Math.max(0, now - record.received_at, now - record.data.generated_at);
  return {state: age > MAX_AGE ? "stale" : "fresh", received_at: record.received_at,
    age_seconds: age, data: record.data};
}

export function dnsStatus(hosts, members) {
  if (!members.length) return null;
  const rows = members.map(name => hosts[name]);
  if (rows.some(row => !row || row.state !== "fresh"))
    return {state: "unknown", owner: null, reason: "missing_or_stale_host"};
  const infra = rows.map(row => row.data.infrastructure);
  const known = infra.every(i => typeof i.vip_present === "boolean");
  const count = infra.filter(i => i.vip_present === true).length;
  const owner = known && count === 1 ? members[infra.findIndex(i => i.vip_present === true)] : null;
  if ((known && count !== 1) || count > 1)
    return {state: "degraded", owner: null, reason: "vip_conflict"};
  if (infra.some(i => i.dns_local === false || i.keepalived === false))
    return {state: "degraded", owner, reason: "dns_or_keepalived_failed"};
  if (!known || infra.some(i => i.dns_local !== true || i.keepalived !== true))
    return {state: "unknown", owner, reason: "missing_observation"};
  return {state: "healthy", owner, reason: null};
}
