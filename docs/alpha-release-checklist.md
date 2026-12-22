# Public alpha release gate

> Historical document for v0.1.0-alpha.1. Retained for reference; not a complete assessment of later releases.


Target: v0.1.0-alpha.1. Keep the repository private until the maintainer explicitly authorizes publication. Passing tests alone does not authorize a release.

## Baseline

- [x] dev7 merged; installation, managed update and uninstall accepted on Ubuntu 24.04.
- [x] 111 Python tests passed on the dev7 candidate; final dev7 push and PR CI passed.
- [x] Functional candidate 1bff5fe: macOS 113 Python and 53 executed JavaScript tests passed (one Linux fixture test skipped locally); push and PR CI passed. Ubuntu fresh install with helper, local collector, active helper timer rejection, actual HTTPS upload, authenticated alpha version readback, iOS large live preview, uninstall and original configuration restoration accepted.
- [ ] Final exact release HEAD CI after documentation changes.

## Publication blockers

- [x] Maintainer confirmed MIT and Copyright (c) 2026 fbnk. LICENSE, THIRD_PARTY_NOTICES.md and separate OFL notice added; original embedded notice retained.
- [x] Verify upstream font and license blob identities, compare both retained OFL notices with upstream, and review reserved font name usage. Standalone widget includes MIT notice for application code. Exact contour regeneration has not been independently repeated.
- [x] Historical privacy scan of available Git objects, seven PR refs and 176 CI attempts; credential and email candidates classified. Maintainer accepts first-name visibility. No critical findings for the tested patterns.
- [x] Delta privacy scan through d34570f: 21 commits, 21 blobs, 207 CI attempts; one synthetic test fixture match, no critical findings or listed artifacts. Maintainer confirmed wiki and projects empty; releases/tags absent, discussions/pages disabled at inspection.
- [ ] Review final documentation/assets and remaining metadata/attachments, then scan final release delta. Git ignore rules are not evidence of clean history.
- [ ] Resolve any sensitive findings before changing visibility; revoke or rotate exposed credentials as necessary. Do not copy secret values into a report.
- [x] Maintainer confirmed original scripts were developed jointly with AI assistance; application imports, tracked inventory and external CI action licenses reviewed. Dependency and provenance scope recorded in THIRD_PARTY_NOTICES.md. No independent originality or transitive dependency audit claimed.
- [x] Internal trust-boundary review documented in [alpha-security-review.md](alpha-security-review.md); revised upload preflight passed offline and target regression tests. No independent penetration test claimed.
- [x] Add security reporting instructions, contribution guidance, release notes, and beginner-oriented setup with local-only defaults.
- [x] Add public-facing README showcase, authentic offline demo screenshots, architecture diagram and individual widget gallery. All six PNG blobs verified against the prepared metadata-free originals; no production screenshots included.
- [ ] Maintainer visual review of rendered README, gallery and public-facing links before visibility change; enable and verify private vulnerability reporting immediately after making the repository public (feature for public repositories).
- [x] Align agent/widget version metadata and documentation to 0.1.0-alpha.1; preserve legacy Worker version support and add version-contract regression tests.
- [x] Alpha version contract validated with real HTTPS upload and authenticated readback, plus backward compatibility regression tests.
- [ ] Verify release tag target and artifact contents.
- [ ] Maintainer review and explicit authorization before publication/tagging a public release.

## Known limitations to retain in release notes

Ubuntu is the initial tested systemd target. Optional watchdog/sync and redundant DNS combinations have not been fully live-tested under the final sandbox. Rollback is best effort for ordinary errors, not crash-durable. Layout migration, automatic reinstall with retained configuration and adding helper units to existing installations are not supported. The Docker helper's daemon access is root-equivalent. Source credentials are plaintext at rest, protected by file permissions. Remote mode is not an egress allowlist. KV is eventually consistent; notifications are not guaranteed and must not be the only critical alert channel. Long-duration notification deduplication, runtime restart persistence, live multi-host widget rendering and actual iOS home-screen refresh remain unverified. Recovery optional unknown values can prevent incident resolution.

This checklist is an internal release work item, not an assertion that the pending reviews have passed.
