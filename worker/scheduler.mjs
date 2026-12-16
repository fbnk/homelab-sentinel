// No public route reaches the coordinator. Diagnostics are explicitly opt-in.
export function diagnostic(env,component,stage) {
  if (env.ALERT_DIAGNOSTICS==="true") console.log("sentinel-alert "+component+" "+stage);
}

export async function runScheduled(env) {
  const active=env.ALERTS_ENABLED==="true";
  if (!active && env.ALERT_DIAGNOSTICS!=="true") return;
  const log=stage=>diagnostic(env,"cron",stage);
  log(active?"tick_start":"probe_start");
  try {
    // Changing this identifier starts a separate incident history. Never do so
    // automatically on an error; retain the old object for investigation.
    const name=env.ALERT_STATE_INSTANCE??"sentinel-alerts-v1";
    if (typeof name!=="string" || !/^[a-z0-9][a-z0-9-]{0,62}$/.test(name))
      throw Error("Invalid alert instance");
    const stub=env.ALERT_COORDINATOR.get(env.ALERT_COORDINATOR.idFromName(name));
    const response=await stub.fetch("https://sentinel.internal/"+(active?"tick":"probe"),{method:"POST"});
    log("coordinator_http_"+response.status);
    if (response.status!==204) throw Error("Coordinator failed");
  } catch {
    log("failed");
    throw Error("Sentinel alert cycle failed");
  }
}
