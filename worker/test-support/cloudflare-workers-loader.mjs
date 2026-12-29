// Test only: Node cannot import Cloudflare's built-in module. Stub the base
// class, not the coordinator or its logic. All other imports are untouched.
const durableObject = 'data:text/javascript,' + encodeURIComponent(`
  export class DurableObject {
    constructor(ctx, env) { this.ctx = ctx; this.env = env; }
  }
`);

export function resolve(specifier, context, nextResolve) {
  if (specifier === "cloudflare:workers") return {url:durableObject,shortCircuit:true};
  return nextResolve(specifier, context);
}
