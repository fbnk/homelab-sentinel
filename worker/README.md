# Status API development preview

The Worker uses standard Web APIs and the STATUS_KV binding. No runtime npm package is required. Tests run on Node.js 22+ with in-memory KV, not the Cloudflare runtime.

## Setup (separate staging resources only)

1. Create a new, empty KV namespace and a separate Worker using your own Cloudflare account. Do not select an existing production namespace.
2. Copy wrangler.example.toml to wrangler.toml locally in this directory, choose a unique preview name and enter the new namespace ID. Configure DNS_HOSTS if desired.
3. Configure encrypted Worker secrets READ_TOKEN and WRITE_TOKENS. Generate independent random 32-byte hex values using a trusted generator. WRITE_TOKENS is a JSON object keyed by host identifiers. Do not put secret values in configuration, commands, test fixtures or git.
4. Use the Cloudflare dashboard or Wrangler to deploy the preview only after review. No deployment commands are automated in this repository. For account-specific setup, consult the official [KV binding](https://developers.cloudflare.com/kv/concepts/kv-bindings/) and [secrets](https://developers.cloudflare.com/workers/configuration/secrets/) documentation.
5. On each test agent, create a private configuration outside the checkout and store its unique write token in an owner-only file. Use --dry-run before explicitly selecting --send. The default example never sends.

## Contract

POST /v1/status/{host}: JSON snapshot schema v1, authenticated using that host's write token. Returns 204 on success, 401 for invalid authorization, 400 for invalid snapshot/time, 409 for non-newer snapshots visible in KV, 413 for oversized body, 415 for incorrect media type and 503 for backend failure.

GET /v1/status: read token only. Each configured host has state fresh, stale or unknown. Missing or corrupt data is unknown. A stored observation older than 540 seconds is stale, based on the greater of collection and receipt age. Stale data remains available to authenticated clients but is excluded from DNS evaluation. No public cache, no CORS, no notification sending.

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
