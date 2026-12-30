# Homelab Sentinel

Your homelab. At a glance.

Lightweight, privacy-first infrastructure monitoring for self-hosters. Start with one Linux server and grow with your homelab. Optional external heartbeat monitoring, Pushover notifications and read-only iOS widgets use your own Cloudflare account. No second local server or inbound port forwarding is required for the default setup. Remote monitoring sends selected metrics and check results to Cloudflare; notification messages include host identifiers and incident categories.

## 0.1.0-alpha.2 | Optional D1 storage and stability validation

Python 3.11+ and the standard library only for the agent; Node.js 22+ for Worker tests. This is an early alpha, not a production replacement. Ubuntu 24.04 with systemd is the initial tested Linux installation target.

[![Homelab Sentinel: five genuine iOS demo widget layouts with synthetic single-host and dual-host data](docs/images/widget-showcase.png)](widget/README.md#widget-gallery)

*Actual Scriptable demo previews, cropped and arranged for presentation. All displayed monitoring data are synthetic.*

## At a glance

| Local monitoring | Remote monitoring | Mobile access |
| --- | --- | --- |
| CPU, RAM, storage and uptime | Heartbeats and stale-host detection | Small, Medium and Large iOS widgets |
| Optional Docker, DNS and TCP checks | Authenticated status API | Single-host and multi-host views |
| Optional metrics history and recovery observations | Optional Pushover incident and recovery alerts | Read-only connection and offline demos |

Start small: one Linux host, no cloud account and no credentials. Add remote access and notifications only when you need them.

## Widget showcase

The standalone Scriptable widget offers single-host and multi-host demos with synthetic data. Try all three widget sizes without installing the collector or creating a Cloudflare account. See the [full-size screenshot gallery](widget/README.md#widget-gallery) and [widget demo guide](widget/README.md#try-without-any-server).

## How it works

```mermaid
flowchart LR
    subgraph HOME["Your homelab"]
        direction TB
        A["Linux host · Python collector"]
        B["Optional local checks / providers"]
        C["Optional second host"]
        B --> A
    end
    subgraph CLOUD["Your Cloudflare account · optional"]
        direction TB
        W["Worker · authenticated status API"]
        K[("KV or D1 · snapshots")]
        D["Optional scheduled alert coordinator"]
        W <-->|"Read / store"| K
        D -->|"Read status"| W
    end
    subgraph MOBILE["Your devices"]
        direction TB
        I["Scriptable · read-only iOS widget"]
        P["Pushover · optional alerts"]
    end
    A -->|"Outbound HTTPS · write token"| W
    C -->|"Outbound HTTPS · own write token"| W
    I -->|"HTTPS GET · separate read token"| W
    D -->|"Incident / recovery notification"| P
```

Local-only mode stops at the collector; no status leaves your host. In remote mode the collector sends selected metrics and check results, not raw logs. The remote API does not provide commands or control of your servers. The optional helper has privileged local access, including root-equivalent Docker access when configured. See the [security review](docs/alpha-security-review.md) for trust boundaries and limitations.

## D1 validation

The optional experimental D1 backend completed a 72-hour single-host deployment with 1,403 accepted heartbeats and no observed upload failures. See the [D1 validation report](docs/d1-validation.md) for measured storage consumption, test coverage and remaining limitations. The [extended alpha.2 operational report](docs/alpha2-operational-validation.md) adds two-host status-only observations, selected reboot and network-interruption recovery evidence, and the remaining limitations. These historical observations do not constitute acceptance of the unreleased candidate.

## Release scope and roadmap

**Released alpha.2:** local collection, optional metrics providers and health checks, managed systemd installation and uninstall, authenticated remote snapshots with KV or experimental D1 storage, optional scheduled alerts and the Scriptable widget with offline demos.

**Unreleased alpha.3 candidate:** explicit retained-configuration reinstall, clearer upload failure exit codes, optional recovery-monitor disabled-state semantics, per-host widget accents, onboarding documentation and expanded offline tests for notifications, storage and DNS/VIP behavior. See [Unreleased changes](CHANGELOG.md#unreleased) and the [remaining acceptance checks](docs/alpha3-acceptance.md). Version metadata remains alpha.2 until a separate release decision; offline evidence is not a production-readiness guarantee.

**Still separate work:** layout migration, crash-durable rollback, broader Linux compatibility and expanded live validation of optional integrations and notification persistence. These are development directions, not release commitments or dates.

### Quick start

Start with the [first-run and onboarding guide](docs/first-run-and-onboarding.md) or a [local-only dry run](#run). No cloud account, Docker or second host is needed. See the [installation guide](deploy/README.md) for managed systemd setup, then optionally configure the [remote status API](worker/README.md) and [iOS widget](widget/README.md). You can also try the widget demos without a server.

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
- --local-only disables Prometheus and DNS/TCP network probes even when configured. Host VIP observation is also skipped (unknown), because an isolated network namespace cannot establish the host's VIP ownership. Local Sysstat and mount checks remain available.

### Optional container providers

Set [containers] provider to "cadvisor" or "helper", and list expected Docker names.
The default is disabled. The collector does not run Docker commands or access its socket.

- cAdvisor uses a single fresh Prometheus up target selected by job and optional instance, and container_last_seen metrics. It reports unknown when the target or data cannot be identified; if at least one expected name is observed, absent names are false. Customize the job and instance to match a single host. The last-seen threshold is 120 seconds. --local-only skips cAdvisor.
- The separate Linux helper runs a fixed read-only Docker container listing using the local Unix socket. Successful listing distinguishes missing/stopped from running; an unsuccessful listing does not mark containers down. Docker socket access is root-equivalent: do not grant it to the collector or treat the helper as a security boundary on its own.
- The helper publishes a small atomic containers.json in a pre-created trusted directory (default /run/homelab-sentinel-oss). The directory and file must be owned by the configured UID (default 0), not group/world writable, and not symbolic links. Use a trusted parent directory and root-controlled config/code for privileged use. The reader checks host, exact container list, schema, file type, owner, size and freshness. --local-only can still read the local helper snapshot.
- For an isolated manual test under an existing Docker-authorized account, create a private temporary directory and set helper_directory and helper_owner_uid to its path and the account UID in the test config. Then run python3 -m sentinel.helper --config PATH --write and the usual dry-run with that config. Do not run privileged code from an untrusted checkout. Optional installed helper units and their security constraints are described in [Installation and hardening](deploy/README.md).

### Optional DNS and recovery helper modules

Both modules are disabled by default. Enable [dns_monitor] to observe Keepalived via systemd, optionally parse an existing watchdog journal (configure both units and expected owner identifiers), and optionally read a local AdGuard synchronization container's INFO "Sync done" log messages. The existing [dns] VIP and DNS checks remain independent. The optional status API evaluates cross-host VIP consistency; scheduled notifications can report group degradation. The journal and log adapters intentionally support the existing message formats only; absent or incompatible observations are unknown.

Enable [recovery] to observe an existing backup job. Set the source host, state directory, backup service and timer; optionally specify a monitor service and timer. The adapter expects small UTF-8 files named last-success, last-full-check, last-maintenance-success (timezone-aware ISO timestamps) and repository-bytes (nonnegative decimal bytes). It does not execute backups, check repository integrity itself, or perform restores. The state directory and files must be owned by root or the helper account, not group/world writable, and not symbolic links; the parent chain must be administrator-controlled. Freshness and integrity ages are configurable; storage warns at 80% of budget and exceeds budget at 100%.

Both modules use the same helper_directory, helper_owner_uid and helper_max_age_seconds settings in [containers], even when the container provider is disabled or cAdvisor. Run the separate helper with --write; it publishes health.json atomically. The collector reads and validates that snapshot without journal or Docker access, including in --local-only mode. Stale or missing snapshots report unknown; sync and recovery ages are re-evaluated at collection time. Use a trusted parent directory and root-controlled config/code for future privileged deployment. Do not copy private state directories into the repository. Optional OSS units are separate from existing production services; see the installation guide.

### Optional remote status API

The new Worker exposes POST /v1/status/{host} (host-specific write credential, 204 on acceptance) and GET /v1/status (separate read credential, all configured hosts). Both use Authorization: Bearer <64 lowercase hex characters>. The JSON response includes schema_version, generated_at, hosts (fresh/stale/unknown, age_seconds, received_at, data), and optional DNS redundancy summary. No public routes expose status. All responses are no-store. No credentials or raw response bodies are printed by the uploader.

Configure a separate preview Worker with either a dedicated KV namespace (default, using worker/wrangler.example.toml and STATUS_KV) or a dedicated experimental D1 database (using worker/wrangler.d1.example.toml, STATUS_BACKEND = "d1", STATUS_D1 and the supplied SQL migration). Select exactly one status backend; set READ_TOKEN and WRITE_TOKENS as encrypted secrets (the latter is a JSON object mapping 1–32 host identifiers to distinct random 32-byte hexadecimal tokens). Optionally set DNS_HOSTS to a JSON array of at least two configured hosts in one redundancy group, or [] to disable. Never reuse production tokens or production storage resources. No deployment is performed by tests. See [Worker setup](worker/README.md).

Agent transport is disabled by default; set [transport] enabled, url (HTTPS origin only), token_file (absolute path to a regular owner-only file). Explicit --send is required and mutually exclusive with --dry-run; --local-only never uploads. Redirects and automatic proxies are disabled. The API accepts a maximum 64 KiB, checks schema and host identity, rejects timestamps more than 300 seconds old or 30 seconds in the future, and reports heartbeats stale after 540 seconds. DNS redundancy requires fresh observations, working DNS and Keepalived on each group member, and exactly one VIP owner. This is observation-based, not a distributed consensus protocol.

KV remains the default and is eventually consistent. Its ordering check is best effort. The optional experimental D1 backend uses an atomic conditional SQL UPSERT to reject duplicate and older snapshots without a preceding storage read. Both backends retain one current status envelope per host at the application level. D1 has no automatic KV fallback or migration of existing snapshots. Use one sequential writer per host. The optional alert coordinator persists incident transitions separately in a SQLite-backed Durable Object. See [Worker setup](worker/README.md) for backend selection, recovery and retention details.

### Optional notifications and iOS widget

One host is sufficient. Set DNS_HOSTS to '[]' unless redundant DNS is configured. The status-only Worker remains the default. For optional scheduled Pushover alerts, use the separate notification entrypoint and disabled-by-default configuration described in [Worker setup](worker/README.md). Publish a fresh heartbeat before enabling alerts. A previously observed heartbeat older than 540 seconds can trigger an alert; never-seen hosts remain silent. Other incident categories require two distinct newer observations. Unknown observations cannot clear incidents. Notification attempts are not automatically retried, so delivery is not guaranteed. Do not rely on this preview as the only source of critical alerts.

The [Scriptable widget](widget/README.md) provides Small, Medium and Large layouts, standalone single- and dual-host demos, and a read-only HTTPS connection configured through an in-app dialog. The dedicated read token is stored in Scriptable Keychain. Host labels use locally embedded outlines derived from Orbitron Bold, with the original SIL OFL 1.1 notice included. No runtime font requests.

### Installation and lifecycle

See [Installation and hardening](deploy/README.md) for the local-only installer, optional helper and HTTPS upload configuration, managed inventory, adoption, updates and uninstall. Installation never starts or enables services automatically. Existing configuration and credentials are preserved by uninstall. Review the documented limitations before deploying.

### Test

```sh
python3 -m unittest discover -s tests -v
node --test worker/test.mjs worker/kv-bulk.test.mjs worker/d1-status.test.mjs
```

### Status semantics

true = observed healthy/present, false = observed failed/absent, null = unavailable, indeterminate or skipped. Disabled checks are omitted. TCP reachability does not imply application health. DNS checks only test whether an IPv4 answer is returned.

### License and security

Application code: [MIT](LICENSE). Embedded wordmark outlines: SIL OFL 1.1; see [third-party notices](THIRD_PARTY_NOTICES.md). Please follow [SECURITY.md](SECURITY.md) for vulnerability reports and [CONTRIBUTING.md](CONTRIBUTING.md) for contributions.

### Development & maintenance

Founded and maintained by [fbnk](https://github.com/fbnk). Development is AI-assisted using ChatGPT for architecture, implementation, testing, security review and documentation. The human maintainer is responsible for technical decisions, code quality, security and releases.

### Alpha limitations

State/layout migration, adding helper units to an existing installation, and crash-durable rollback remain unsupported. The unreleased explicit reinstall requires a fully uninstalled managed layout and separate target-system acceptance. Optional recovery observations remain conservative; the new `monitor_status: disabled` value is neutral only for an intentionally unconfigured monitor. Follow the [compatibility and rollout order](docs/recovery-monitor-disabled.md) before mixing versions.

The released alpha.2 status-only D1 evidence includes a 72-hour single-host run and the [extended two-host operational observations](docs/alpha2-operational-validation.md), including selected reboot and network interruption recovery. These observations do not establish general crash recovery, Cloudflare coordinator restart persistence, live D1-backed notifications, real DNS/VIP failover, or comprehensive iOS widget acceptance. The released single-host iOS widget rendered a fresh home-screen snapshot; iOS still controls refresh scheduling. See the [candidate acceptance checks](docs/alpha3-acceptance.md), the [security review](docs/alpha-security-review.md) and [release notes](CHANGELOG.md). Do not deploy in place of an existing collector or rely on this alpha as the sole source of critical alerts.
