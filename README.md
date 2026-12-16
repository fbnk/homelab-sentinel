# Homelab Sentinel

Lightweight, privacy-first infrastructure monitoring for self-hosters.

## Development preview: status API (0.1.0.dev5)

Python 3.11+ and the standard library only for the agent; Node.js 22+ for Worker tests. This is a private development preview, not a production replacement.

### Run

From the project directory on Linux:

```sh
python3 -m sentinel --config examples/agent.toml --dry-run --local-only
```

The example performs no network probes. No status is uploaded, no system service is installed, and no credentials are needed. Linux /proc provides CPU, RAM and uptime; disk usage is read with statvfs. Optional DNS and VIP checks use dig and ip.

### Optional metrics providers

- Prometheus: enable the [prometheus] section and configure its URL. CPU uses a five-minute rate when available; local CPU sampling is the fallback. Current RAM and storage remain local. Customize cpu_query and ram_query to select exactly one series for the monitored host. Multiple series are rejected rather than silently mixed. HTTP(S) only; credentials in URLs, redirects and automatic proxy use are not supported. Prefer loopback or a trusted HTTPS endpoint.
- Sysstat: enable [sysstat] and install/enable your distribution's sysstat collection separately. The agent reads existing daily archives via sadf; it never enables collection itself.
- CPU history prefers Prometheus and falls back to Sysstat if no usable points exist. RAM history is optional and sourced from Prometheus only. The history covers 24 hours on a 30-minute grid (49 points when available). Missing points are null; unavailable history is an empty array. Sysstat averages observed samples within each bucket; Prometheus uses range-query evaluations, so histories are not identical measurement methods.
- --local-only disables Prometheus and DNS/TCP network probes even when configured. Local Sysstat, VIP and mount checks remain available.

### Optional container providers

Set [containers] provider to "cadvisor" or "helper", and list expected Docker names.
The default is disabled. The collector does not run Docker commands or access its socket.

- cAdvisor uses a single fresh Prometheus up target selected by job and optional instance, and container_last_seen metrics. It reports unknown when the target or data cannot be identified; if at least one expected name is observed, absent names are false. Customize the job and instance to match a single host. The last-seen threshold is 120 seconds. --local-only skips cAdvisor.
- The separate Linux helper runs a fixed read-only Docker container listing using the local Unix socket. Successful listing distinguishes missing/stopped from running; an unsuccessful listing does not mark containers down. Docker socket access is root-equivalent: do not grant it to the collector or treat the helper as a security boundary on its own.
- The helper publishes a small atomic containers.json in a pre-created trusted directory (default /run/homelab-sentinel-oss). The directory and file must be owned by the configured UID (default 0), not group/world writable, and not symbolic links. Use a trusted parent directory and root-controlled config/code for privileged use. The reader checks host, exact container list, schema, file type, owner, size and freshness. --local-only can still read the local helper snapshot.
- For an isolated manual test under an existing Docker-authorized account, create a private temporary directory and set helper_directory and helper_owner_uid to its path and the account UID in the test config. Then run python3 -m sentinel.helper --config PATH --write and the usual dry-run with that config. Do not run privileged code from an untrusted checkout. No systemd units or permissions are installed in this preview.

### Optional DNS and recovery helper modules

Both modules are disabled by default. Enable [dns_monitor] to observe Keepalived via systemd, optionally parse an existing watchdog journal (configure both units and expected owner identifiers), and optionally read a local AdGuard synchronization container's INFO "Sync done" log messages. The existing [dns] VIP and DNS checks remain independent. The optional status API evaluates cross-host VIP consistency; notification policy is deferred. The journal and log adapters intentionally support the existing message formats only; absent or incompatible observations are unknown.

Enable [recovery] to observe an existing backup job. Set the source host, state directory, backup service and timer; optionally specify a monitor service and timer. The adapter expects small UTF-8 files named last-success, last-full-check, last-maintenance-success (timezone-aware ISO timestamps) and repository-bytes (nonnegative decimal bytes). It does not execute backups, check repository integrity itself, or perform restores. The state directory and files must be owned by root or the helper account, not group/world writable, and not symbolic links; the parent chain must be administrator-controlled. Freshness and integrity ages are configurable; storage warns at 80% of budget and exceeds budget at 100%.

Both modules use the same helper_directory, helper_owner_uid and helper_max_age_seconds settings in [containers], even when the container provider is disabled or cAdvisor. Run the separate helper with --write; it publishes health.json atomically. The collector reads and validates that snapshot without journal or Docker access, including in --local-only mode. Stale or missing snapshots report unknown; sync and recovery ages are re-evaluated at collection time. Use a trusted parent directory and root-controlled config/code for future privileged deployment. Do not copy private state directories into the repository. No production service units or permissions are installed.

### Optional remote status API

The new Worker exposes POST /v1/status/{host} (host-specific write credential, 204 on acceptance) and GET /v1/status (separate read credential, all configured hosts). Both use Authorization: Bearer <64 lowercase hex characters>. The JSON response includes schema_version, generated_at, hosts (fresh/stale/unknown, age_seconds, received_at, data), and optional DNS redundancy summary. No public routes expose status. All responses are no-store. No credentials or raw response bodies are printed by the uploader.

Configure a separate preview Worker and separate KV namespace using worker/wrangler.example.toml as a template. Bind STATUS_KV; set READ_TOKEN and WRITE_TOKENS as encrypted secrets (the latter is a JSON object mapping 1–32 host identifiers to distinct random 32-byte hexadecimal tokens). Optionally set DNS_HOSTS to a JSON array of at least two configured hosts in one redundancy group, or [] to disable. Never reuse production tokens or the production namespace. No deployment is performed by tests. See [Worker setup](worker/README.md).

Agent transport is disabled by default; set [transport] enabled, url (HTTPS origin only), token_file (absolute path to a regular owner-only file). Explicit --send is required and mutually exclusive with --dry-run; --local-only never uploads. Redirects and automatic proxies are disabled. The API accepts a maximum 64 KiB, checks schema and host identity, rejects timestamps more than 300 seconds old or 30 seconds in the future, and reports heartbeats stale after 540 seconds. DNS redundancy requires fresh observations, working DNS and Keepalived on each group member, and exactly one VIP owner. This is observation-based, not a distributed consensus protocol.

KV is eventually consistent and may return older observations or miss a recent write. The ordering check is best effort, not atomic replay protection. Use one writer per host and avoid overlapping sends; strong ordering or immediate alert transitions would need a stronger coordination mechanism. Notifications are not implemented yet.

### Test

```sh
python3 -m unittest discover -s tests -v
node --test worker/test.mjs
```

### Status semantics

true = observed healthy/present, false = observed failed/absent, null = unavailable, indeterminate or skipped. Disabled checks are omitted. TCP reachability does not imply application health. DNS checks only test whether an IPv4 answer is returned.

### Development & maintenance

Founded and maintained by [fbnk](https://github.com/fbnk). Development is AI-assisted using ChatGPT for architecture, implementation, testing, security review and documentation. The human maintainer is responsible for technical decisions, code quality, security and releases.

### Not implemented in this snapshot

Production systemd helper isolation, live Cloudflare deployment validation, notifications, widgets and service installation. The draft JSON contract is deliberately not yet compatible with the existing Worker or widgets. Do not deploy in place of an existing collector. Licensing and provenance review is pending; do not publish this preview.
