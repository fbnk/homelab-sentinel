# Status storage operation budget

Offline measurements for the alpha.2 status protocol (base `f60b76dd41563d9fc1a35a7136da172cd5dceb80`). No runtime change or new cloud deployment is required for these tests. The default backend remains KV; bulk reads and the experimental D1 backend remain opt-in.

## Operation counts

Run from the root with Node.js 22+ (SQLite is used only by the offline test/benchmark):

```sh
node --test worker/kv-bulk.test.mjs worker/d1-status.test.mjs
node worker/bench-storage.mjs . kv
node worker/bench-storage.mjs . bulk
node worker/bench-storage.mjs . d1
```

The benchmark calls the real Worker handler with synthetic snapshots and credentials, in-memory KV and local SQLite. The counters below distinguish KV method calls, keys requested, attempted puts and successful puts. A null result still requests a key; failed calls are attempts, **not** evidence of billed or successful operations.

| Request (normal sequential behavior) | KV keys requested | get calls: direct / bulk | put attempts / successes | D1 calls: SELECT / UPSERT |
| --- | ---: | ---: | ---: | ---: |
| Accepted new heartbeat, including unchanged health fields | 1 | 1 / 1 | 1 / 1 | 0 / 1 |
| Valid equal/older timestamp (409) | 1 | 1 / 1 | 0 / 0 | 0 / 1 |
| Rejected authorization (including another host's write token), invalid schema/JSON or time window | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| Authorized status GET, one configured host | 1 | 1 / 1 | 0 / 0 | 1 / 0 |
| Authorized status GET, N configured hosts | N | N / 1 | 0 / 0 | 1 / 0 |

Every request in the suite attempts **zero KV deletes and lists**. Never-seen hosts still count toward GET reads. Eight accepted uploads followed by five eight-host views incur 48 keys requested and 8 successful puts in either KV mode. Bulk reduces 48 get calls to 13 (8 ordering reads + 5 bulk calls); it does not reduce the key-read charge. Local D1 executes eight UPSERTs affecting eight rows and five SELECTs, without KV calls. This is not a D1 billing simulation.

### Scheduled notifications

Status storage reads are separate from SQLite-backed Durable Object incident storage:

- Alerts and diagnostics off: the scheduler does not call the coordinator and adds no status storage reads. Remove unused cron triggers as well.
- Enabled, non-busy tick: the coordinator reads the entire status view before checking the persisted cycle clock. The benchmark mirrors that internal call (not a second public HTTP ingress) and uses the real incident policy with mock persistence/delivery. Each successful two-host status load requests two KV keys (two direct calls or one bulk call) or executes one D1 SELECT, even if the cycle later hits its 60-second limiter. A quiet processed tick performs one incident-state get and one put; a rate-limited tick gets state without putting it.
- Diagnostics-only (`ALERT_DIAGNOSTICS=true`, alerts off): by the coordinator code, its probe reads one status view and, after credential validation, reads incident state without writing or sending. The storage benchmark does **not** exercise the real Cloudflare scheduler, coordinator probe or restart runtime.
- In a benchmark scenario of three uploads and seven two-host tick attempts, direct KV incurred 17 get calls/keys and three puts; bulk incurred ten get calls for the same 17 keys and three puts. D1 executed seven SELECTs and three UPSERTs. In each, mock incident storage saw seven gets, six put attempts (one deliberately failed), and only two delivered transition batches. No repeated notification is needed just because the status view is read.

### Storage failures and ordering

The tests simulate quota failures. A failed KV ordering read prevents the put; a failed write returns 503 instead of 204. A failed status GET returns 503 in direct and bulk modes, with no retry or fallback; a failed alert status load does not touch incident state or send a notification. A real failure may be charged differently from local attempts. A successful read after the synthetic failed write still reports the host as unknown. Previously accepted data may become stale; a monitoring path with unavailable storage is not evidence that the infrastructure itself failed or recovered. KV remains eventually consistent, and its conditional read/write sequence is not CAS: the concurrent-write benchmark reproduces an older heartbeat overwriting a newer one. D1's conditional UPSERT atomically preserves the newer watermark in local SQLite; there is no silent KV fallback.

## Daily capacity model

Cloudflare [KV pricing](https://developers.cloudflare.com/kv/platform/pricing/) and [KV limits](https://developers.cloudflare.com/kv/platform/limits/) (checked 1 January 2027): Free plan budgets 100,000 key reads, 1,000 key writes, 1,000 deletions and 1,000 lists per UTC day. Keys, not binding calls, drive read charges, including bulk and missing-key reads. Other workloads and dashboard/CLI operations share the allowance; a new namespace does not create independent quota. Check current limits before deploying.

For one deployment with N registered hosts:

- W = accepted uploads per UTC day; V = valid attempted uploads that reach the KV ordering read (includes duplicates/older attempts); G = authorized status loads (external widget/API polls + coordinator ticks/probes reaching status storage).
- Normal no-error KV storage budget: writes = W; key reads = V + N × G. With bulk reads enabled, get calls = V + G. Failed write/read attempts and provider accounting require separate monitoring.
- Sum the same quantities for every parallel deployment and add other account usage. The rate-limiter on incident processing is not a rate-limiter on KV reads. Polling a selected widget host still fetches the status view of all configured hosts.

Example: the supplied timer is completion-relative (`OnUnitInactiveSec=3min`). Use 480 regular accepted heartbeats per host/day as a planning estimate (a successful three-minute cadence, excluding manual/repeated starts); measured completion time normally reduces this count. One widget that refreshes precisely every five minutes would load 288 views/day. Real iOS refresh timing is not guaranteed. One enabled one-minute cron adds 1,440 view attempts/day when non-busy. Assume all attempts succeed, no duplicates, and no unrelated usage.

| Deployment | Regular accepted writes/day | Reads/day, one widget | Reads/day, one widget + one-minute cron | Write headroom vs 1,000 |
| --- | ---: | ---: | ---: | ---: |
| One host | 480 | 768 | 2,208 | 520 |
| Two hosts | 960 | 1,536 | 4,416 | 40 |
| Three hosts | 1,440 | 2,304 | 6,624 | -440 |
| Two parallel two-host deployments (one widget and optional cron each) | 1,920 | 3,072 | 8,832 | -920 |

With mixed completion-relative heartbeat intervals, the same nominal accounting gives:

| Two hosts | Writes/day | Write headroom | Reads/day, one widget + one-minute cron |
| --- | ---: | ---: | ---: |
| 3 / 3 minutes | 960 | 40 (4%) | 4,416 |
| 3 / 4 minutes | 840 | 160 (16%) | 4,296 |
| 4 / 4 minutes | 720 | 280 (28%) | 4,176 |

These are hypothetical steady-state counts under the same assumptions, not a recommendation to increase the heartbeat interval. In practice manual runs, retries, other workloads and schedule timing require additional headroom.

Per day, Docker helper collection and Widget rendering do not add KV writes. Budget headroom for extras, not just normal cadence. For C regular writes/host and B additional daily writes, `floor((1000 - B)/C)` is the nominal number of hosts (clamp at zero); operate below that bound, not at it. If two hosts already take 960 writes/day, they leave only 40 for all other account activity and retries. Account-wide billing must be measured independently of namespace-level attribution. A change to heartbeat interval also changes outage detection; do not extend beyond the 540-second freshness threshold or disable notifications merely to fit quotas without considering monitoring needs.

### Other Free plan limits

The KV table is not a whole-account capacity guarantee. [Workers limits](https://developers.cloudflare.com/workers/platform/limits/) also specify 100,000 requests/account/day, 10 ms CPU per HTTP or cron invocation, and five cron triggers/account. A status request loads all configured hosts: the protocol permits 1–32 hosts; direct and bulk modes have identical per-key accounting. A separate offline regression checks the 32-host boundary (empty and mixed fresh/stale/missing data) and rejects 33 configured hosts without storage reads or writes.

[Durable Objects pricing](https://developers.cloudflare.com/durable-objects/platform/pricing/) specifies 100,000 DO requests/day and 13,000 GB-s/day; the SQLite-backed storage allowance is 5 million read rows, 100,000 written rows/day and 5 GB stored. A nominal one-minute active/diagnostic schedule attempts 1,440 coordinator requests/day per deployment, even though a busy or interval-limited coordinator may do less storage work. These are logical requests/operations, not Cloudflare-metered row counts or duration. Check provider metrics, other account workloads and current product limits separately; an exhausted Free allowance can result in failed operations. No actual provider-accounting conclusion follows from the offline tests.

### D1 alternative

[Cloudflare D1 pricing](https://developers.cloudflare.com/d1/platform/pricing/) states Free daily limits of 5 million read rows and 100,000 written rows. The above two-host, one-widget, one-minute-cron example executes 960 successful UPSERTs, logically updates 960 status rows and executes 1,728 SELECTs. If each SELECT reads exactly two rows, that part reads 3,456 rows. Rejected valid duplicate/old uploads still execute an UPSERT; local SQLite changes do not quantify provider row charges. Use D1 per-query `meta.rows_read`/`meta.rows_written` and account dashboard figures for actual accounting, including index effects. [Prior isolated D1 validation](d1-validation.md) recorded 467 UPSERTs and 467 written rows in one 24-hour observation; it is not a guarantee of other deployments. Limits/failures are account-wide, and Worker and [Durable Object](https://developers.cloudflare.com/durable-objects/platform/pricing/) usage remain separate dimensions. D1 is explicit and experimental, without migration, dual writes or fallback.

## Reduction choices and staging

- Keep the ordering read on KV: removing it regresses replay protection. Do not skip newer snapshots with identical metric/health values: their timestamps preserve heartbeat freshness and confirm incidents from distinct samples.
- The existing optional bulk setting saves binding calls only; it is not a Free plan key-read or write-quota optimization. Do not bundle unrelated hosts into one writable key or use a shared public cache that weakens host isolation/freshness.
- Avoid unused dashboard polling and cron/probes; choose a status polling frequency appropriate for detection requirements. If writes are the bottleneck, existing optional D1 is the stronger path to evaluate separately; no new default/backend behavior is proposed.
- Before claiming isolated cloud validation, compare direct KV and opt-in bulk using dedicated resources and synthetic hosts. Verify equal authenticated views, fresh/stale and duplicate/older behavior, quota/failure handling, and operation attribution with controlled known request counts. Use a separate diagnostic/enabled-notification test with dedicated state and delivery resources if relevant. Do not intentionally exhaust a shared account; record external limits and actual usage separately. These tests are offline and do not establish Cloudflare billing, live notification delivery or cross-region KV consistency. Approval and execution of any new targeted live checks remain separate.
