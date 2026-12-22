# D1 storage validation

## Scope

Validation performed from 19 to 22 December 2026
for the v0.1.0-alpha.2 release candidate.

KV remains the default storage backend.
D1 is an optional experimental alternative.

## Validation environment

- Ubuntu Server 24.04.5 LTS, x86-64
- Intel Celeron J4105, 8 GB RAM
- Python 3.12.3 on Linux
- Node.js 22.16.0 for local integration tests
- Cloudflare Workers and D1, Free plan
- Dedicated D1 database with EU jurisdiction
- One real Linux collector
- Existing v0.1.0-alpha.1 collector and Scriptable widget
- Three-minute completion-relative heartbeat timer
- Notifications and privileged helper disabled

The live deployment used the candidate D1 Worker
with the existing alpha.1 wire contract.
The final alpha.2 version metadata was tested separately.

## 72-hour continuous operation

| Metric | Observed result |
| --- | ---: |
| Test duration | 72 hours |
| Collector runs started | 1,403 |
| Collector runs completed | 1,403 |
| Accepted heartbeats | 1,403 |
| Observed upload success rate | 100% |
| Potential error messages | 0 |
| Heartbeat intervals measured | 1,402 |
| Minimum interval | 181.67 s |
| Median interval | 184.70 s |
| Mean interval | 184.74 s |
| Maximum interval | 191.98 s |
| Intervals exceeding 240 s | 0 |
| Intervals exceeding stale threshold (540 s) | 0 |

Counts and intervals were derived from the systemd
journal within the defined 72-hour test window.

The existing monitoring service remained active
throughout the test.

## Storage efficiency

A Cloudflare dashboard observation covering 24 hours
during the deployment reported:

| Metric | Observed result |
| --- | ---: |
| SQL queries | 474 |
| Heartbeat UPSERTs | 467 |
| Rows written by UPSERTs | 467 |
| Rows read by UPSERTs | 0 |
| Read queries | 7 |
| Rows read | 7 |
| UPSERT latency P50 | 0.2 ms |
| UPSERT latency P99 | 0.9 ms |

The current database size remained 28.67 kB.
Exactly one current status envelope was stored
for the configured host.

The measured write volume represents 0.467% of
the D1 Free daily allowance of 100,000 written rows.
The same number of KV writes would represent 46.7%
of the KV Free daily allowance of 1,000 writes.

These figures exclude other account workloads.
Platform allowances may change.

## Isolated staging validation

The following scenarios were exercised separately
using synthetic hosts and dedicated D1 resources:

- Authenticated reads and host-specific writes
- Rejection of invalid and cross-host credentials
- Rejection of duplicate and older snapshots
- Concurrent writes preserving the newest snapshot
- Missing, stale and invalid stored data
- Storage failure handling without KV fallback
- Targeted administrative recovery of a blocked
  timestamp watermark
- Preservation of unrelated host data during recovery

Local SQLite regression tests and offline benchmarks
supplemented the live staging tests.

## Compatibility

The existing alpha.1 Linux collector successfully
uploaded snapshots to the D1-backed Worker.

The existing alpha.1 Scriptable widget rendered live
single-host status data on iOS.

A home-screen observation showed a fresh snapshot.
This does not establish a guaranteed refresh interval.

Wire schema v1 remains unchanged.

## Release candidate regression tests

After updating the agent and widget version metadata
to alpha.2, local macOS regression tests reported:

- Python: 113 passed, zero failures
- JavaScript: 58 passed, zero failures, one skipped

The skipped test requires a real Linux collector fixture.
Final Linux and CI validation are separate release gates.

## Limitations

This validation is not a production-readiness guarantee.

- Continuous live operation covered one host.
- Sustained multi-host operation remains unverified.
- D1-backed live notifications were not exercised.
- Controlled network interruption and restart tests
  remain outstanding.
- System resource observations were point-in-time
  measurements, not continuous profiling.
- SQL execution latency excludes HTTPS transport
  and Worker execution overhead.
- Detailed Worker CPU measurements remain outstanding.
- Dashboard aggregation windows differ from the exact
  journal-based test window.
- Current database size does not describe historical
  storage retained through D1 Time Travel.
- iOS controls widget refresh scheduling.

Existing KV snapshots are not migrated automatically.
D1 does not dual-write or silently fall back to KV.

See the Worker README for configuration, recovery,
privacy and retention guidance.
