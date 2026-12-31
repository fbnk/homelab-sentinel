// Optional Cloudflare-specific entrypoint. The default status-only module
// remains usable without Durable Objects or scheduled notifications.
import {DurableObject} from "cloudflare:workers";
import {handle} from "./index.mjs";
import {runAlertCycle} from "./alert-cycle.mjs";
import {pushoverSettings} from "./pushover.mjs";
import {runScheduled, diagnostic} from "./scheduler.mjs";

export class AlertCoordinator extends DurableObject {
  constructor(ctx,env) {
    super(ctx,env);
    this.storage=ctx.storage;
    this.env=env;
    this.busy=false;
    // Opt-in evidence that this named Durable Object was reconstructed.
    diagnostic(env,"coordinator","constructed");
  }
  async fetch(request) {
    const path=new URL(request.url).pathname;
    if (request.method!=="POST" || !["/tick","/probe"].includes(path))
      return new Response(null,{status:404});
    const probe=path==="/probe";
    if (probe ? this.env.ALERT_DIAGNOSTICS!=="true" || this.env.ALERTS_ENABLED==="true" :
      this.env.ALERTS_ENABLED!=="true") return new Response(null,{status:204});
    const log=stage=>diagnostic(this.env,"coordinator",stage);
    if (this.busy) {log("busy");return new Response(null,{status:204});}
    this.busy=true;
    let stage="start";
    const mark=value=>{stage=value;log(value);};
    try {
      mark("start");
      const now=Math.floor(Date.now()/1000);
      mark("status_read");
      const result=await handle(new Request("https://sentinel.internal/v1/status",{
        headers:{Authorization:"Bearer "+this.env.READ_TOKEN}
      }),this.env,now);
      if (result.status!==200) {mark("status_http_"+result.status);throw Error("Status unavailable");}
      const status=await result.json();
      mark("status_ok");
      if (probe) {
        mark("credentials_check");
        pushoverSettings(this.env);
        mark("state_read");
        // Read-only: expose only whether a persisted incident is active.
        const saved=await this.storage.get("alert-state-v1");
        if (saved===undefined) {
          mark("probe_state_inactive");
        } else {
          const rows=saved && typeof saved==="object" && !Array.isArray(saved) ? saved.rows : null;
          if (saved.version!==1 || !rows || typeof rows!=="object" || Array.isArray(rows) ||
              !Object.values(rows).every(row=>row && typeof row==="object" &&
                !Array.isArray(row) && typeof row.active==="boolean")) {
            mark("probe_state_invalid");
            throw Error("Invalid alert state");
          }
          mark(Object.values(rows).some(row=>row.active) ?
            "probe_state_active" : "probe_state_inactive");
        }
        mark("probe_ok");
        return new Response(null,{status:204});
      }
      const outcome=await runAlertCycle({env:this.env,storage:this.storage,status,
        members:JSON.parse(this.env.DNS_HOSTS??"[]"),now,diagnostic:mark});
      mark("cycle_"+outcome.code);
      if (outcome.code==="delivery_failed") return new Response(null,{status:502});
      return new Response(null,{status:204});
    } catch {
      log("failed_at_"+stage);
      return new Response(null,{status:503});
    } finally {this.busy=false;}
  }
}

export default {
  fetch:(request,env)=>handle(request,env),
  scheduled:(_controller,env)=>runScheduled(env)
};
