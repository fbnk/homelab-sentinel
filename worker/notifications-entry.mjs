// Optional Cloudflare-specific entrypoint. The default status-only module
// remains usable without Durable Objects or scheduled notifications.
import {DurableObject} from "cloudflare:workers";
import {handle} from "./index.mjs";
import {runAlertCycle} from "./alert-cycle.mjs";

export class AlertCoordinator extends DurableObject {
  constructor(ctx,env) {
    super(ctx,env);
    this.storage=ctx.storage;
    this.env=env;
    this.busy=false;
  }
  async fetch(request) {
    if (request.method!=="POST" || new URL(request.url).pathname!=="/tick")
      return new Response(null,{status:404});
    if (this.env.ALERTS_ENABLED!=="true") return new Response(null,{status:204});
    if (this.busy) return new Response(null,{status:204});
    this.busy=true;
    try {
      const now=Math.floor(Date.now()/1000);
      // Call the existing validated read handler in-process; no public HTTP
      // request, no secrets in URL, no additional unauthenticated route.
      const result=await handle(new Request("https://sentinel.internal/v1/status",{
        headers:{Authorization:"Bearer "+this.env.READ_TOKEN}
      }),this.env,now);
      if (result.status!==200) throw Error("Status unavailable");
      const status=await result.json();
      const outcome=await runAlertCycle({env:this.env,storage:this.storage,status,
        members:JSON.parse(this.env.DNS_HOSTS??"[]"),now});
      if (outcome.code==="delivery_failed") return new Response(null,{status:502});
      return new Response(null,{status:204});
    } catch {
      return new Response(null,{status:503});
    } finally {this.busy=false;}
  }
}

export default {
  fetch:(request,env)=>handle(request,env),
  async scheduled(_controller,env) {
    if (env.ALERTS_ENABLED!=="true") return;
    const stub=env.ALERT_COORDINATOR.get(env.ALERT_COORDINATOR.idFromName("sentinel-alerts-v1"));
    const response=await stub.fetch("https://sentinel.internal/tick",{method:"POST"});
    if (response.status!==204) throw Error("Sentinel alert cycle failed");
  }
};
