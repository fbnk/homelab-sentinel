# Alpha security review notes

> Historical document for v0.1.0-alpha.1. Retained for reference; not a complete assessment of later releases.


Scope: maintainer-reviewed development preview, not an independent penetration test or certification. The default installation is local-only; optional remote monitoring and the privileged helper expand the trust boundary.

| Boundary | Reviewed controls | Residual risk / verification |
| --- | --- | --- |
| Root installer | Dedicated paths, root-controlled source and ancestry, exclusive creation, manifest hashes, stopped unit checks, best-effort rollback. Upload preflight now checks all reserved units and repeats after token prompt. | Trusted source must be reviewed before root execution; exclude concurrent administrator changes. Manifest is not a signature. Revised upload preflight requires Linux acceptance. |
| Collector and helper | DynamicUser and no capabilities for collector, separate root helper, fixed Docker commands without shell, fixed installed configuration and runtime paths, atomic snapshots with type/owner/size/freshness checks. | Docker daemon access is root-equivalent. Local users can read snapshots and non-secret configuration. Subprocess capture has timeouts but not a strict output byte limit; unusually large local logs can exhaust memory. Review optional providers and local permissions. |
| Transport | Explicit opt-in, HTTPS certificate verification, no automatic proxy or redirect, bounded outgoing JSON, owner-only source token or narrowly scoped installed systemd credential exception. | Root-only source token remains plaintext at rest; remote mode is not an egress allowlist. Service timeout bounds installed executions, not every manual invocation. |
| Worker | Separate read and per-host write tokens, native HMAC verification, authenticated bounded upload, validated fields/host/time, no-store responses, sanitized errors. | KV ordering is best effort, not atomic. Public HTTP endpoint has no application-level request rate limiter; abusive requests can consume account resources. Use suitable account-side abuse controls and monitor usage. |
| Notification coordinator | Internal binding-only tick/probe paths, disabled by default, fixed Pushover endpoint, no redirects, bounded acknowledgement and sanitized diagnostics, persistent state before sending. | Notifications may be missed; never rely on them as the sole critical alert path. Optional unknown recovery observations may prevent resolution. Full persistence/restart and long-duration behavior not live-tested. |
| Widget | Read token only, HTTPS origin validation, redirects disabled, Keychain settings, sanitized failure UI, independent freshness check. | Trust the configured Worker and device; response limit applies after Scriptable loads the string. Client recovery validation is not as strict as server validation. Native iOS home-screen refresh remains unverified. |

Monitoring scope: per-host notifications and widget health primarily aggregate container and target checks and recovery; standalone infrastructure observations are not all independently surfaced as incident categories. DNS group alerts depend on explicit redundancy configuration. Do not equate an online heartbeat with every optional check passing.

Release compatibility gate: the current Worker version grammar accepts development versions such as 0.1.0.dev7, but not the proposed SemVer pre-release string 0.1.0-alpha.1. Align the wire version validator and regression tests before changing the agent version. Keep schema v1 and existing development-version compatibility during that transition.

Remaining work: final source/dependency and original-script rights confirmation, revised installer runtime acceptance, final version/contract tests and delta privacy review. This review does not assert absence of vulnerabilities.
