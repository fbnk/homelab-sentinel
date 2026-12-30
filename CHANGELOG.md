# Changelog

## Unreleased

Candidate work for alpha.3; version metadata remains alpha.2 until an explicit release decision. Existing alpha.2 results are historical, not candidate acceptance.

- Document the [extended alpha.2 two-host operational evidence](docs/alpha2-operational-validation.md) and [first-run and optional multi-host onboarding](docs/first-run-and-onboarding.md).
- In `--send` mode, return exit 1 with a concise, sanitized diagnostic for runtime upload failures; retain exit 2 for invalid usage/configuration and exit 0 for accepted uploads.
- Support explicit [configuration-preserving reinstall](deploy/README.md#configuration-preserving-reinstall) after a complete managed uninstall, with retained credentials and ordinary-failure rollback; never auto-start or enable units. Target-system reinstall acceptance remains open.
- Distinguish intentionally disabled recovery monitors from unknown observations, including Worker, helper and widget handling. Wire schema remains v1; [Worker-first upgrade and rollback order](docs/recovery-monitor-disabled.md) is required because the alpha.2 Worker rejects the new enum value.
- Add local [per-host widget accents](widget/README.md#per-host-accents) without changing health indicators, plus offline rendering/connection tests. Actual iOS/Scriptable acceptance remains open.
- Expand offline [notification entrypoint tests](worker/README.md#offline-tests), [storage operation accounting](docs/kv-capacity.md), and [DNS/VIP semantics regressions](docs/dns-vip-semantics.md). Simulated coordinator reconstruction, local SQLite operation counts and DNS status-policy tests are not proof of Cloudflare runtime restart, billing behavior or physical failover.

See the [remaining acceptance checks](docs/alpha3-acceptance.md). No release, live-candidate deployment or production-readiness claim follows from these changes.

## 0.1.0-alpha.2

Optional D1 storage backend and real-world stability validation.

See the [D1 validation report](docs/d1-validation.md) for detailed results.

### Added

- Storage abstraction with KV retained as the default backend.
- Experimental opt-in Cloudflare D1 status storage, configuration template and SQL migration.
- Atomic conditional UPSERT for duplicate and older snapshot rejection in D1.
- Experimental opt-in KV multi-key reads, reducing binding calls without reducing billed key reads.
- Storage regression tests and reproducible offline benchmarks.
- Administrative recovery guidance for blocked D1 timestamp watermarks.
- Documentation of D1 retention, privacy and backend selection.

### Validated

- 72-hour single-host Linux deployment using the live D1 status-only Worker.
- 1,403 accepted heartbeats, no observed upload failures and a maximum heartbeat interval of 191.98 seconds.
- One current stored status envelope and unchanged database size of 28.67 kB.
- A 24-hour Cloudflare observation with 467 UPSERTs, 467 written rows and no rows read by those UPSERTs.
- Existing alpha.1 collector and widget compatibility with the new backend.
- Live single-host iOS widget rendering, including a fresh snapshot observed on the home screen.
- Isolated D1 authentication, concurrent writes, replay rejection and targeted administrative recovery.

### Compatibility

- Wire schema remains v1.
- Existing KV deployments do not require migration.
- D1 requires explicit configuration and schema initialization.
- No automatic KV-to-D1 data migration, dual writes or fallback.
- Agent and widget version metadata updated to 0.1.0-alpha.2.

### Limitations

D1 remains experimental. Sustained multi-host operation, D1-backed live
notifications, controlled restart and network interruption tests, and
detailed Worker CPU and end-to-end latency measurements remain open.
System resource observations are point-in-time measurements.
iOS does not guarantee widget refresh intervals.
Existing alpha installation, notification and security limitations remain
applicable. Do not replace critical monitoring with this alpha.

## 0.1.0-alpha.1 (release candidate)

First intended public alpha. Start with one Linux host; every remote or privileged feature is optional.

### Included

- Local CPU, RAM, storage and uptime collection; optional Prometheus and Sysstat history.
- Optional cAdvisor and separate privileged Docker status helper; DNS and recovery observations.
- Authenticated v1 status API on your own Cloudflare Worker and KV namespace.
- Opt-in scheduled Pushover incident and recovery notifications.
- Standalone Scriptable widgets in three sizes, with offline demos and Keychain-based read-only setup.
- Managed systemd installation, optional helper and HTTPS configuration, inventory, adoption, same-layout updates and uninstall preserving configuration and credentials.
- Local-only isolation by default, explicit remote upload, and regression tests for upload setup with stopped helper units.
- Numbered alpha/beta/rc agent versions accepted by the updated Worker alongside historical development labels. Update the Worker before using the alpha agent with a development preview deployment.
- MIT application license, separate OFL notice for embedded glyph outlines.

### Limitations

Ubuntu 24.04 with systemd is the initial tested installation target. Full optional watchdog/sync and redundant DNS combinations, other distributions, long-running notification persistence, live multi-host widget rendering and actual iOS home-screen refresh remain unverified. Rollback is best effort; automatic reinstall with retained config, layout migrations and adding helper units to existing installations are not supported. Docker daemon access is root-equivalent. The API has no built-in rate limiter; KV is eventually consistent. Notification delivery is not guaranteed. Optional unknown recovery checks may prevent incident resolution. See [security review notes](docs/alpha-security-review.md).

The final release candidate acceptance and publication decision are tracked separately.
