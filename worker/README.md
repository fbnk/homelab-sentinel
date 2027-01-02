# Status API (0.1.0-alpha.3)

The Worker uses standard Web APIs and defaults to the STATUS_KV binding. An optional experimental D1 backend has been validated in isolated staging and a 72-hour single-host deployment. No runtime npm package is required. Offline tests run on Node.js 22+ with in-memory KV and local SQLite, not the Cloudflare runtime.

## Setup (separate staging resources only)

1. Create a new, empty KV namespace and a separate Worker using your own Cloudflare account. Do not select an existing production namespace.
2. Copy wrangler.example.toml to wrangler.toml locally in this directory, choose a unique preview name and enter the new namespace ID. Configure DNS_HOSTS if desired.
3. Configure encrypted Worker secrets READ_TOKEN and WRITE_TOKENS. Generate independent random 32-byte hex values using a trusted generator. WRITE_TOKENS is a JSON object keyed by host identifiers. Do not put secret values in configuration, commands, test fixtures or git.
4. Use the Cloudflare dashboard or Wrangler to deploy the preview only after review. No deployment commands are automated in this repository. For account-specific setup, consult the official [KV binding](https://developers.cloudflare.com/kv/concepts/kv-bindings/) and [secrets](https://developers.cloudflare.com/workers/configuration/secrets/) documentation.
5. On each test agent, create a private configuration outside the checkout and store its unique write token in an owner-only file. Use --dry-run before explicitly selecting --send. The default example never sends.

## Contract

Wire schema remains v1. The Worker accepts historical development agent version labels, stable numeric releases and numbered alpha/beta/rc prereleases. When upgrading from a development preview, update the Worker before starting the alpha agent; older Worker code rejects the new version label.

POST /v1/status/{host}: JSON snapshot schema v1, authenticated using that host's write token. Returns 204 on success, 401 for invalid authorization, 400 for invalid snapshot/time, 409 for non-newer snapshots according to the selected backend, 413 for oversized body, 415 for incorrect media type and 503 for backend failure.

GET /v1/status: read token only. Each configured host has state fresh, stale or unknown. Missing or corrupt data is unknown. A stored observation older than 540 seconds is stale, based on the greater of collection and receipt age. Stale data remains available to authenticated clients but is excluded from DNS evaluation. No public cache, no CORS, no notification sending from HTTP requests.

The DNS summary is optional and currently supports one redundancy group. It is not authoritative network state; timestamps from different hosts need not be simultaneous. KV has eventual consistency and a per-key write rate limit. KV ordering checks are best effort and do not provide atomic replay rejection. The experimental D1 backend provides atomic ordering through a conditional SQL UPSERT. See [KV consistency](https://developers.cloudflare.com/kv/concepts/how-kv-works/) and [write limits](https://developers.cloudflare.com/kv/api/write-key-value-pairs/). One sequential writer per host is assumed. Do not use this preview as the sole source of critical alerts.

## Recovery monitor disabled-state compatibility

See [recovery monitor status semantics](../docs/recovery-monitor-disabled.md) for the exact enum scope, conservative alpha.2 helper upgrade behavior, widget compatibility, and Worker-first rollout/rollback order. The Worker accepts `disabled` only in `recovery.monitor_status`; all other required recovery fields retain their existing validation and alert semantics. Alpha.2 Worker code rejects the new value.

## Offline tests

Run from the repository root:

    node --test worker/test.mjs worker/kv-bulk.test.mjs worker/d1-status.test.mjs

On Linux, optionally test a real local collector snapshot against the Worker:

    work=$(mktemp -d)
    python3 -m sentinel --config examples/agent.toml --dry-run --local-only > "$work/snapshot.json"
    SENTINEL_FIXTURE="$work/snapshot.json" node --test worker/test.mjs worker/kv-bulk.test.mjs worker/d1-status.test.mjs
    rm -rf "$work"

The mock KV tests exercise authentication, input validation, status aggregation, stale observations and DNS evaluation. They do not prove actual Cloudflare deployment behavior or consistency.

The optional notification entrypoint is also exercised offline, through its actual scheduled handler, coordinator and authenticated status API. These tests cover disabled mode and read-only probes, stale and never-seen hosts, distinct bad observations, unknown observations, duplicate suppression, recovery, concurrent ticks and failed delivery. Only the Cloudflare base class, KV/incident storage bindings, clock and outbound HTTP are simulated. Coordinator reconstruction retains a serialized incident state in an in-memory backing store; it is not a verified Cloudflare runtime restart. No Pushover or Cloudflare requests are made. Extended live deduplication, runtime restart persistence and notification delivery remain separate acceptance checks.

For an actual local HTTPS round trip (Node.js 22+, Python 3.11+, OpenSSL), run:

    PYTHONPATH=. python3 tests/e2e_transport.py /path/to/snapshot.json

Pass additional fresh snapshots from distinct hosts to exercise host isolation. The test starts a temporary loopback-only Node HTTPS bridge to the real Worker handler, uses generated test credentials and a temporary certificate, verifies TLS rejection and acceptance without disabling verification, checks authorization, storage and rejected uploads, then cleans up. Snapshots must be collected within the API's 300-second freshness window. The KV binding remains an in-memory simulation; no external service is contacted.

## Optional scheduled notifications

The status-only entrypoint remains unchanged. The separate notifications-entry.mjs entrypoint adds a scheduled handler and a singleton SQLite-backed AlertCoordinator Durable Object. Use wrangler.notifications.example.toml as a separate template for a reviewed test deployment; never overwrite existing production resources. Durable Object storage and invocations may incur charges. See the official [storage documentation](https://developers.cloudflare.com/durable-objects/best-practices/access-durable-objects-storage/) and [Cron Triggers documentation](https://developers.cloudflare.com/workers/configuration/cron-triggers/).

Alerts require explicit ALERTS_ENABLED = "true", the ALERT_COORDINATOR binding and a cron trigger. The example disables alerts and does not configure a trigger. Set PUSHOVER_APP_TOKEN and PUSHOVER_USER_KEY as Worker secrets in addition to the existing status credentials. Use a separate Pushover application for testing. The normal-priority message contains host identifiers and category transitions only. At most one bounded batch is attempted per processed 60-second interval; multiple transitions are summarized when necessary. The first stale stored snapshot may raise a heartbeat alarm; publish fresh test snapshots before enabling. Never-seen hosts remain silent.

The coordinator persists incident transitions before attempting delivery, favoring fewer duplicate pushes over delivery guarantees. A crash or failed/ambiguous request can lose an alert; no automatic resend is attempted. A later recovery can therefore arrive without an earlier alert. Non-successful sends fail the scheduled invocation without exposing secrets or provider bodies. With the default KV backend, status snapshots remain eventually consistent; this is not an authoritative or exactly-once alerting service. Do not rely on it as the sole source of critical alerts.

Disable alerts before changing host membership or DNS group configuration. A mismatched or malformed saved state fails closed; do not silently reset it. State migration/reset tooling is not implemented. The v1 recovery schema represents an intentionally unconfigured optional monitor as `monitor_status: "disabled"`; only that field may use `disabled`. The Worker treats it as neutral, while every other required recovery status must be healthy (`backup_status: "running"` is not an all-clear) before an active recovery incident can resolve. Disabling the optional monitor is a configuration choice, not evidence that the monitor was repaired; the recovery category can therefore clear while that monitor remains intentionally inactive. Unknown or malformed required observations remain unknown and cannot resolve an incident. Alerting is category-level, not per-container. To stop notification processing set ALERTS_ENABLED to false and remove the cron trigger while retaining the Durable Object binding and migration history. An isolated single-host preview has successfully delivered an automatic heartbeat alarm and recovery to a real device. Extended live deduplication and restart persistence remain unverified. Offline tests mock persistence and delivery.

### Single-host first

One Linux server is sufficient. Configure WRITE_TOKENS with one host and DNS_HOSTS = '[]'. DNS redundancy and additional hosts are optional. A single host can report metrics, services and heartbeats; a second local server is not required for external heartbeat alerts.

### Opt-in diagnostics

ALERT_DIAGNOSTICS = "true" emits fixed stage names and HTTP status codes, never tokens, provider response bodies or snapshots. When alerts are disabled and a cron exists, it performs a read-only probe of the status API, Pushover credential format and Durable Object storage. The probe does not send notifications or advance state. Configure Workers Logs if needed; disable invocation logging and traces to minimize metadata collection. Disable diagnostics and remove cron when finished.

ALERT_STATE_INSTANCE is optional (default sentinel-alerts-v1). Changing it explicitly selects a different persistent incident history; use a distinct name for isolated test configurations. Never change it automatically on errors or to conceal previous incidents. The original state is not deleted. Changing the host configuration under the same instance still fails closed.

The Pushover adapter uses manual redirect handling for compatibility with older Workers compatibility dates; any non-200 response is rejected, and no redirect is followed.

## Capacity and optional bulk reads

See the [status storage operation budget](../docs/kv-capacity.md) for offline regression counts, normal and scheduled-read costs, daily Free plan estimates, and the isolated validation checklist.

KV is the default. Budget a write per accepted heartbeat, even if health fields
do not change, plus one ordering read before each valid upload and one read per
configured host for an authenticated status view. Use the complete UTC day and
the account total. New namespaces do not increase the account allowance.

The experimental option KV_BULK_READS = "true" opts into one multi-key binding call for a view with
multiple hosts. Cloudflare still counts each key read separately. No public
caching, stale data endorsement, or retry fallback is added. A bulk backend
failure is returned as 503. Leave this option unset for original behavior.

Keep the default freshness contract (540 seconds). Do not use a 10-minute
maximum upload interval without a deliberate protocol and Widget review.
Remove the optional alert cron when unused; changing its interval will also
trade off time to observe a failure or recovery.

## Optional experimental D1 status backend

KV remains the default. D1 is an explicit opt-in and does not require changes
to the collector or widget wire contract.

1. Create a dedicated, empty D1 database in your Cloudflare account.
2. Copy wrangler.d1.example.toml to a private local configuration. Set a unique
   Worker name, database name and database ID. Keep STATUS_BACKEND = "d1"
   and the STATUS_D1 binding.
3. Apply the supplied d1-migrations/0001_status.sql migration to the selected
   database. Verify the account, database ID and remote target before applying it.
4. Configure independent READ_TOKEN and WRITE_TOKENS secrets as described above.
5. Review the deployment and explicitly configure the intended HTTPS route.
   The example does not enable a public route.
6. Verify authentication, an initially unknown host, a fresh accepted heartbeat
   and rejection of duplicate or older snapshots before continuous operation.

Use separate test resources first. Existing KV snapshots are not migrated.
Do not dual-write to KV and D1. Retain the previous deployment and storage
until the new backend has been validated.

See the official [D1 documentation](https://developers.cloudflare.com/d1/)
for database creation, migrations, bindings and current platform limits.

The SQL backend takes one conditional UPSERT for a valid upload, without a
prior read, and one indexed query for a status view. The database atomically
keeps the greatest generated_at per host. A duplicate/older request gets 409.
No automatic fallback to KV is configured. Missing or invalid rows still
surface as unknown. A stored row with a newer watermark and invalid app data
is not replaced by an older observation; a newer valid snapshot can repair it.
No read-replica sessions are opted in. The v1 endpoint/response and incident
policy are shared with the KV deployment.

Status storage and the optional AlertCoordinator are separate. A reviewed
notification staging config must retain the existing incident binding design
and explicitly select just one status store; do not dual-send alerts. Local
Node SQLite tests measure functional SQL semantics, not Cloudflare row
charges, edge consistency, CPU duration, or production performance.

The status-only D1 backend completed a 72-hour single-host Linux test with
1,403 accepted heartbeats and no observed upload failures. Cloudflare metrics
for a subsequent 24-hour observation showed 467 UPSERTs, 467 written rows
and zero rows read by those UPSERTs. Database size remained 28.67 kB.
These observations are not general performance guarantees. D1-backed live
notifications and sustained multi-host operation remain unverified.


### Administrative recovery of a blocked host

A corrupted or incorrectly advanced stored timestamp can prevent
otherwise valid heartbeats from being accepted. The API may report
the host as unknown while rejecting current uploads with HTTP 409.
This is intentional: invalid application data must not silently
disable the ordering protection.

Recovery requires explicit administrative intervention. There is
no automatic watermark reset and no administrative HTTP endpoint.

1. Verify the Cloudflare account, Worker configuration, database
   name and database ID. Confirm that D1 is the selected backend.
2. Pause uploads for the affected host and disable scheduled
   notifications during maintenance. Verify the collector clock.
   Rule out credential misuse and other causes of HTTP 409.
3. Inspect the affected row and securely export its complete
   contents. Treat exported snapshots as sensitive data.
4. Confirm that the stored watermark is erroneous. Delete only
   the affected row, matching both its host and observed timestamp.
5. Verify that exactly one row was removed and that other hosts
   were not modified. If no row was removed, stop and investigate.
6. Submit a newly collected, valid snapshot through the normal
   authenticated API. Verify HTTP 204 and a fresh status.
7. Verify that duplicate and older snapshots are rejected with
   HTTP 409 before resuming normal operation and notifications.

Example diagnostic SQL using a synthetic host:

    SELECT host, generated_at,
           datetime(generated_at, 'unixepoch') AS collected_utc
    FROM sentinel_status
    WHERE host = 'node-a';

Example targeted deletion using a synthetic, previously verified
watermark:

    DELETE FROM sentinel_status
    WHERE host = 'node-a'
      AND generated_at = 1798286670;

Replace both example values with the independently verified host
and erroneous timestamp. Never execute an unrestricted DELETE.

Use the reviewed D1 configuration and an explicitly selected
remote database when executing administrative SQL. Inspect the
execution result, including the number of changed rows.

Deleting a row also removes its replay watermark. Until a new
snapshot is accepted, an authenticated older snapshot within the
normal acceptance window could be accepted. Control upload access
during recovery. If credential compromise is suspected, rotate
the affected write credential before allowing uploads again.

Do not restore an entire database merely to repair one host.
A database-wide restore may roll back unrelated hosts and their
ordering protection. Do not blindly reinsert the corrupted row.

This targeted recovery procedure was validated against an isolated
Cloudflare D1 staging database with two synthetic hosts, including
fault injection, HTTP 409 rejection, targeted deletion, successful
re-upload and restored replay protection.

### Data retention and privacy

The D1 application schema retains one current status envelope per
host. It does not maintain an application-level snapshot history.
However, the envelope may contain metric history supplied by the
collector.

Cloudflare D1 Time Travel can retain historical database states
beyond the current application rows. The documented recovery
windows are seven days on the Free plan and 30 days on the Paid
plan. Updating or deleting a row does not imply immediate removal
from provider-managed recovery history.

See the official
[D1 Time Travel documentation](https://developers.cloudflare.com/d1/reference/time-travel/)
and
[D1 limits](https://developers.cloudflare.com/d1/platform/limits/).
Verify current provider terms and retention limits before deployment.

A database created with the EU jurisdiction restricts database
storage and operation to that jurisdiction according to Cloudflare's
documented guarantees. This does not by itself establish that all
Worker execution, network processing, logging or other connected
services remain within the EU.

See
[D1 data location](https://developers.cloudflare.com/d1/configuration/data-location/).

Use non-sensitive host and service identifiers, minimize collected
data, restrict administrative access and avoid unnecessary logging.
Protect and remove temporary administrative exports according to
your own retention policy.
