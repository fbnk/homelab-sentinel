# Public alpha release gate

Target: v0.1.0-alpha.1. Keep the repository private until the maintainer explicitly authorizes publication. Passing tests alone does not authorize a release.

## Baseline

- [x] dev7 merged; installation, managed update and uninstall accepted on Ubuntu 24.04.
- [x] 111 Python tests passed on the dev7 candidate; final dev7 push and PR CI passed.
- [ ] Final release candidate tests and CI.

## Publication blockers

- [x] Maintainer confirmed MIT and Copyright (c) 2026 fbnk. LICENSE, THIRD_PARTY_NOTICES.md and separate OFL notice added; original embedded notice retained.
- [ ] Complete review of the derived outline distribution and provenance, including reserved font name usage.
- [ ] Inspect all tracked files and reachable Git history, including deleted files, for credentials, private deployment identifiers, local addresses, personal metadata and copied private logs. Inspect public-facing PR/issue text, comments, attachments, Actions logs/artifacts and commit author metadata separately. Git ignore rules are not evidence of clean history.
- [ ] Resolve any sensitive findings before changing visibility; revoke or rotate exposed credentials as necessary. Do not copy secret values into a report.
- [ ] Review application and third-party code provenance, dependencies and applicable notices.
- [ ] Review trust boundaries: root installer/helper, Docker daemon, systemd credential path, API authentication and validation, remote notification delivery, and widget token handling.
- [ ] Add security reporting instructions, contribution guidance, release notes, and beginner-oriented setup with local-only defaults.
- [ ] Align agent/widget version metadata and documentation. Verify release tag target and artifact contents.
- [ ] Maintainer review and explicit authorization before publication/tagging a public release.

## Known limitations to retain in release notes

Ubuntu is the initial tested systemd target. Optional watchdog/sync and redundant DNS combinations have not been fully live-tested under the final sandbox. Rollback is best effort for ordinary errors, not crash-durable. Layout migration, automatic reinstall with retained configuration and adding helper units to existing installations are not supported. The Docker helper's daemon access is root-equivalent. Source credentials are plaintext at rest, protected by file permissions. Remote mode is not an egress allowlist. KV is eventually consistent; notifications are not guaranteed and must not be the only critical alert channel. Long-duration notification deduplication, runtime restart persistence, live multi-host widget rendering and actual iOS home-screen refresh remain unverified. Recovery optional unknown values can prevent incident resolution.

This checklist is an internal release work item, not an assertion that the pending reviews have passed.
