# Alpha.2 operational validation — extended two-host run

## Scope

This follow-up to [the D1 validation report](d1-validation.md) covers the released
v0.1.0-alpha.2 collector (reference commit
[`f60b76d`](https://github.com/fbnk/homelab-sentinel/commit/f60b76dd41563d9fc1a35a7136da172cd5dceb80))
on two Ubuntu 24.04 LTS hosts with systemd. The observations were made from
22 to 29 December 2026; dashboard observations were collected on 30 December.
The existing monitoring installation remained separately enabled on both hosts.
The isolated OSS status-only deployment used the optional experimental D1
backend and separate host-specific write credentials, with one shared read
credential. No privileged OSS helper was active during this run.

This report contains anonymized operational evidence rather than private
snapshots, hostnames, network details, credentials or dashboard screenshots.
It is not a production-readiness or availability guarantee.

## Installation and authenticated collection

- A same-layout managed update from alpha.1 to alpha.2 was exercised on one
  host; existing configuration and credentials were retained and the checksums
  of all 15 managed files were checked after the update. A separate backup-to-
  installation comparison found 16 unchanged files, two expected changes
  (version metadata and manifest), and zero unexpected changes.
- A fresh local-only installation was exercised on the other host using the
  pinned release source. All 72 staged files matched the downloaded archive,
  two reference SHA-256 hashes were checked, and root ownership and permissions
  were verified. This is not an independent signature verification.
- The fresh installation did not start or enable units automatically.
  A subsequent local-only service execution returned exit status 0;
  `DynamicUser=yes`, `PrivateNetwork=yes`, `ProtectSystem=strict`,
  `NoNewPrivileges=yes`, `RestrictAddressFamilies=AF_UNIX`, and no unexpected
  drop-ins were observed. Its timer remained disabled until explicitly enabled.
- Authenticated HTTPS upload was explicitly configured and each host accepted
  snapshots. The write credential on the fresh installation was root-owned
  with mode 0600. A separate authenticated status API read returned HTTP 200,
  exactly two registered hosts, both fresh. Both OSS and existing monitoring
  timers were observed active and enabled after onboarding.

Live cross-host credential rejection was not repeated for this particular
deployment; the isolated staging tests described in the D1 report exercised
invalid and cross-host credentials. The exact deployed Worker version has not
been independently mapped to the release commit.

## Controlled restart and interruption recovery

| Scenario | Observed result |
| --- | --- |
| Host reboot | OSS timer started automatically; first accepted upload 27 s after boot; subsequent uploads succeeded |
| Deliberate temporary network interruption | Three failed uploads, 700 s between last accepted and next accepted heartbeat; automatic resumption without manual collector restart |
| Remote secret configuration incident during onboarding | Three HTTP 503 upload failures; 734 s between accepted heartbeats; auto-resumption after correcting remote secret configuration |

The journal confirmed subsequent successful service exits and no failed units
on the reboot-test host after recovery. The collector reports network and HTTP
errors with an argparse usage message and exit code 2; runtime exit-code
semantics are an improvement opportunity, not evidence that recovery failed.

The remote configuration incident preceded the extended observation window.
A validated JSON serialization and controlled secret replacement restored
HTTP 200 status reads and normal uploads. The precise cause of the original
secret configuration failure was not independently established.

Heartbeat gaps measure time between accepted uploads, **not** the exact
physical outage duration. The reboot observation establishes fresh-process
startup and recurrence; it does not establish recovery from every possible
process hang or signal.

## Extended continuous operation

Counts use retained systemd journal entries: `Status snapshot accepted`,
successful service-completion messages, and collector error messages.
The observation span and intervals are computed from the first and last
accepted journal timestamps. Counts can include a manually initiated run and
do not represent an independent accounting of every expected timer event.

| Metric | Host A | Host B |
| --- | ---: | ---: |
| Collector version | alpha.2 | alpha.2 |
| Accepted heartbeats | 3,350 | 3,346 |
| Successful service completions | 3,350 | 3,346 |
| Span (hours) | 171.47 | 171.50 |
| Median interval (s) | 184.01 | 184.04 |
| Mean interval (s) | 184.32 | 184.57 |
| Maximum interval (s) | 1,233.07 | 1,300.45 |
| Intervals exceeding 540 s | 1 | 1 |
| Longest other interval (s) | 188.06 | 191.14 |
| Collector error messages | 1 | 1 |

**6,696 accepted heartbeats** were observed over the two approximately
seven-day spans. One long gap and one API-unavailable error per host occurred
during a shared externally caused power/network interruption. Both recovered
automatically. No other gaps above 240 s appear in the retained journal.
Unrelated intentionally unavailable infrastructure was not counted as a
collector failure.

Point-in-time system-wide resource observations and service status checks were
reviewed. They did not identify a conspicuous resource regression attributable
to the collector. No isolated collector CPU/RSS time series or continuous
resource profiling was established; a resource budget cannot be inferred.
Neither the journal counts nor the observed errors establish uptime/SLA.

## Cloudflare observations (rolling seven days)

| Metric | Observed value |
| --- | ---: |
| D1 snapshot UPSERT queries | 6,517 |
| D1 status SELECT queries | 57 |
| D1 rows read | 228 |
| D1 rows written (rounded dashboard chart) | ~6,520 |
| D1 current storage | 28.67 kB |
| D1 write P50 / P99 | 0.2 / 0.7 ms |
| D1 read P50 / P99 | 0.2 / 0.8 ms |
| Worker invocations | ~6,630 |
| Worker HTTP 204 / HTTP 200 | ~6,570 / 57 |
| Worker displayed error rate | 0.0% |
| Worker CPU P50 / P99 (overview) | 1.2 / 3.4 ms |
| Worker request duration P99 (overview) | 514 ms |
| Worker cold starts | 91 |
| Worker RAM P50 / P99 | 1.36 / 1.46 MB |

The average of approximately 931 D1 written rows/day is about 0.93% of the
then-documented free daily allowance of 100,000 rows. This is a sample from
one deployment, not a capacity or billing guarantee. The previous single-host
baseline reported roughly 464 writes/day and write P99 of 0.9 ms; no material
degradation is apparent in the observed comparison, but the periods differ.

The dedicated OSS KV namespace showed no visible additional operations during
the seven-day window, and its reported monthly operation counts remained
unchanged. This is consistent with D1-only status storage; it is not attribution
of account-wide KV use. KV remains the default; D1 stays opt-in and experimental,
with no automatic migration, dual write or silent fallback.

Cloudflare metrics and journal periods are not identical. Individual accepted
heartbeats cannot be reconciled with SQL rows or Worker requests using these
dashboard aggregates. Rounded chart totals and the displayed error rate do not
prove absence of errors outside the dashboard window. Worker RAM is not
collector memory usage.

## Widget observations and boundaries

The existing alpha.1 Scriptable widget displayed two separate fresh hosts on
the actual iOS home screen and an automatic refresh was observed. Alpha.1
widget results do not constitute full alpha.2 widget acceptance; iOS controls
refresh scheduling. Complete small/medium/large, multi-host and error-state
coverage, individual host colors and adaptive layout remain tracked in
[#10](https://github.com/fbnk/homelab-sentinel/issues/10).
Do not infer historic time series from the last snapshot or invent data for
unconfigured optional sources.

## Issue #8 acceptance assessment

| Acceptance criterion | Assessment |
| --- | --- |
| Fresh Ubuntu 24.04 systemd install and local-only baseline | PASS: successful installation and sandboxed one-shot execution |
| Separate remote staging resources, authenticated snapshots, existing services unaffected | PASS for observed status-only operation: independent namespace/backend and credentials, both timers active, two fresh API entries; no claim of exhaustive interference testing |
| At least 72 hours recurring collection, investigate missed runs/errors and resource usage | PASS for duration, journal investigation and point-in-time resource review; continuous per-process profiling remains unverified |
| Recovery after collector restart and temporary network interruption | PASS for fresh collector processes after controlled host reboot and automatic succeeding oneshot timer runs after interruption; generic hang recovery not tested |
| Sanitized summary and unresolved failures tracked | This report; follow-up below |

The evidence supports closing the operational-validation scope once this
sanitized report has been reviewed and accepted. It does not certify all
feature behavior or require another unchanged endurance run.

Remaining work: explicit recovery/DNS status semantics
([#11](https://github.com/fbnk/homelab-sentinel/issues/11)),
isolated notification delivery/deduplication/restart persistence
([#9](https://github.com/fbnk/homelab-sentinel/issues/9)),
targeted widget validation ([#10](https://github.com/fbnk/homelab-sentinel/issues/10)),
KV operation counts and capacity ([#14](https://github.com/fbnk/homelab-sentinel/issues/14)),
installation lifecycle and safe credential onboarding
([#12](https://github.com/fbnk/homelab-sentinel/issues/12),
[#13](https://github.com/fbnk/homelab-sentinel/issues/13)).
Future deployment evidence should record an independently verifiable
Worker-to-commit mapping. Runtime error codes and isolated resource profiling
can be evaluated with targeted tests rather than repeating the entire run.

This operational follow-up supersedes only the corresponding single-host,
restart, network interruption and multi-host *observational* limitations in the
earlier D1 report. It does not modify the historical results of that report or
change the release designation.
