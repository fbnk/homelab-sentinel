# Status API (0.1.0-alpha.1)

The Worker uses standard Web APIs and the STATUS_KV binding. No runtime npm package is required. Tests run on Node.js 22+ with in-memory KV, not the Cloudflare runtime.

## Setup (separate staging resources only)

1. Create a new, empty KV namespace and a separate Worker using your own Cloudflare account. Do not select an existing production namespace.
2. Copy wrangler.example.toml to wrangler.toml locally in this directory, choose a unique preview name and enter the new namespace ID. Configure DNS_HOSTS if desired.
3. Configure encrypted Worker secrets READ_TOKEN and WRITE_TOKENS. Generate independent random 32-byte hex values using a trusted generator. WRITE_TOKENS is a JSON object keyed by host identifiers. Do not put secret values in configuration, commands, test fixtures or git.
4. Use the Cloudflare dashboard or Wrangler to deploy the preview only after review. No deployment commands are automated in this repository. For account-specific setup, consult the official [KV binding](https://developers.cloudflare.com/kv/concepts/kv-bindings/) and [secrets](https://developers.cloudflare.com/workers/configuration/secrets/) documentation.
5. On each test agent, create a private configuration outside the checkout and store its unique write token in an owner-only file. Use --dry-run before explicitly selecting --send. The default example never sends.

## Contract

Wire schema remains v1. The Worker accepts historical development agent version labels, stable numeric releases and numbered alpha/beta/rc prereleases. When upgrading from a development preview, update the Worker before starting the alpha agent; older Worker code rejects the new version label.

POST /v1/status/{host}: JSON snapshot schema v1, authenticated using that host's write token. Returns 204 on success, 401 for invalid authorization, 400 for invalid snapshot/time, 409 for non-newer snapshots visible in KV, 413 for oversized body, 415 for incorrect media type and 503 for backend failure.

GET /v1/status: read token only. Each configured host has state fresh, stale or unknown. Missing or corrupt data is unknown. A stored observation older than 540 seconds is stale, based on the greater of collection and receipt age. Stale data remains available to authenticated clients but is excluded from DNS evaluation. No public cache, no CORS, no notification sending from HTTP requests.

The DNS summary is optional and currently supports one redundancy group. It is not authoritative network state; timestamps from different hosts need not be simultaneous. KV has eventual consistency and a per-key write rate limit. Ordering checks are best effort and do not provide atomic replay rejection. See [KV consistency](https://developers.cloudflare.com/kv/concepts/how-kv-works/) and [write limits](https://developers.cloudflare.com/kv/api/write-key-value-pairs/). One sequential writer per host is assumed. Do not use this preview as the sole source of critical alerts.

## Offline tests

Run from the repository root:

    node --test worker/test.mjs

On Linux, optionally test a real local collector snapshot against the Worker:

    work=$(mktemp -d)
    python3 -m sentinel --config examples/agent.toml --dry-run --local-only > "$work/snapshot.json"
    SENTINEL_FIXTURE="$work/snapshot.json" node --test worker/test.mjs
    rm -rf "$work"

The mock KV tests exercise authentication, input validation, status aggregation, stale observations and DNS evaluation. They do not prove actual Cloudflare deployment behavior or consistency.

For an actual local HTTPS round trip (Node.js 22+, Python 3.11+, OpenSSL), run:

    PYTHONPATH=. python3 tests/e2e_transport.py /path/to/snapshot.json

Pass additional fresh snapshots from distinct hosts to exercise host isolation. The test starts a temporary loopback-only Node HTTPS bridge to the real Worker handler, uses generated test credentials and a temporary certificate, verifies TLS rejection and acceptance without disabling verification, checks authorization, storage and rejected uploads, then cleans up. Snapshots must be collected within the API's 300-second freshness window. The KV binding remains an in-memory simulation; no external service is contacted.

## Optional scheduled notifications

The status-only entrypoint remains unchanged. The separate notifications-entry.mjs entrypoint adds a scheduled handler and a singleton SQLite-backed AlertCoordinator Durable Object. Use wrangler.notifications.example.toml as a separate template for a reviewed test deployment; never overwrite existing production resources. Durable Object storage and invocations may incur charges. See the official [storage documentation](https://developers.cloudflare.com/durable-objects/best-practices/access-durable-objects-storage/) and [Cron Triggers documentation](https://developers.cloudflare.com/workers/configuration/cron-triggers/).

Alerts require explicit ALERTS_ENABLED = "true", the ALERT_COORDINATOR binding and a cron trigger. The example disables alerts and does not configure a trigger. Set PUSHOVER_APP_TOKEN and PUSHOVER_USER_KEY as Worker secrets in addition to the existing status credentials. Use a separate Pushover application for testing. The normal-priority message contains host identifiers and category transitions only. At most one bounded batch is attempted per processed 60-second interval; multiple transitions are summarized when necessary. The first stale stored snapshot may raise a heartbeat alarm; publish fresh test snapshots before enabling. Never-seen hosts remain silent.

The coordinator persists incident transitions before attempting delivery, favoring fewer duplicate pushes over delivery guarantees. A crash or failed/ambiguous request can lose an alert; no automatic resend is attempted. A later recovery can therefore arrive without an earlier alert. Non-successful sends fail the scheduled invocation without exposing secrets or provider bodies. The status API's underlying KV snapshots remain eventually consistent; this is not an authoritative or exactly-once alerting service. Do not rely on it as the sole source of critical alerts.

Disable alerts before changing host membership or DNS group configuration. A mismatched or malformed saved state fails closed; do not silently reset it. State migration/reset tooling is not implemented. The v1 recovery schema cannot distinguish a disabled optional monitor from an unavailable monitor; all six recovery status fields must report OK to clear an active recovery incident. A running backup is not an all-clear. This conservative policy can retain an incident indefinitely when an optional check remains unknown. Alerting is category-level, not per-container. To stop notification processing set ALERTS_ENABLED to false and remove the cron trigger while retaining the Durable Object binding and migration history. An isolated single-host preview has successfully delivered an automatic heartbeat alarm and recovery to a real device. Extended live deduplication and restart persistence remain unverified. Offline tests mock persistence and delivery.

### Single-host first

One Linux server is sufficient. Configure WRITE_TOKENS with one host and DNS_HOSTS = '[]'. DNS redundancy and additional hosts are optional. A single host can report metrics, services and heartbeats; a second local server is not required for external heartbeat alerts.

### Opt-in diagnostics

ALERT_DIAGNOSTICS = "true" emits fixed stage names and HTTP status codes, never tokens, provider response bodies or snapshots. When alerts are disabled and a cron exists, it performs a read-only probe of the status API, Pushover credential format and Durable Object storage. The probe does not send notifications or advance state. Configure Workers Logs if needed; disable invocation logging and traces to minimize metadata collection. Disable diagnostics and remove cron when finished.

ALERT_STATE_INSTANCE is optional (default sentinel-alerts-v1). Changing it explicitly selects a different persistent incident history; use a distinct name for isolated test configurations. Never change it automatically on errors or to conceal previous incidents. The original state is not deleted. Changing the host configuration under the same instance still fails closed.

The Pushover adapter uses manual redirect handling for compatibility with older Workers compatibility dates; any non-200 response is rejected, and no redirect is followed.
