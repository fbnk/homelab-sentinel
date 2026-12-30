# Alpha.3 native installation validation

Date: 2026-12-30. Candidate: `6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9`. Unreleased; version metadata remains alpha.2. This report summarizes operator-supplied terminal evidence, pending independent review. It is not a release approval.

## Environment and scope

Dedicated physical Ubuntu Server 24.04.5 LTS target, systemd 255, Python 3.12.3, OpenSSL 3.0.13. Root-controlled staged source from the candidate; synthetic host identifiers, recovery files and loopback HTTPS receiver. No production hosts or Cloudflare resources changed. The receiver is a simplified contract test, not the Worker.

The initial native suite at the preceding integrated commit failed with 27 fixture errors (including subtests) under group-writable checkout permissions; a separate 0022 checkout passed 137 tests. PR #28 corrected test fixtures and CI coverage without weakening runtime checks. Native group-writable checkout of the fix passed 138 tests. The candidate includes that fix.

## Regular lifecycle matrix

| Selection | Fresh install | Explicit operation | Recurrence | Managed uninstall | Retained-config reinstall and one-shot |
| --- | --- | --- | --- | --- | --- |
| Local only | PASS | PASS | PASS | PASS | PASS |
| Local + helper | PASS | PASS | PASS | PASS | PASS |
| Upload | PASS | PASS | PASS | PASS | PASS |
| Upload + helper | PASS | PASS | PASS | PASS | PASS |

Commands used the staged deploy/install.py with /usr/bin/python3 -I -B and a synthetic --host. Fresh installation used --plan and --install, adding --with-helper where applicable. Upload was explicitly configured with --configure-upload and a local HTTPS DNS origin, using hidden interactive token input. Removal used --uninstall-plan and --uninstall. Restoration used --reinstall-plan and --reinstall with matching --with-helper / --with-upload selections. Explicit systemctl start of services and timers exercised runtime behavior; timers were stopped after observation, not enabled.

Plans were checked for nonmutation. Reinstall preserved configuration and applicable credential bytes, ownership, permissions and checked inodes; no automatic service start or timer enablement. Managed removal removed application files, units and applicable runtime snapshots/drop-ins while preserving configuration and credentials. External synthetic recovery state remained unchanged during operation and removal/reinstall.

## Observations

- A: five successful collector runs including three in a seven-minute timer window and a post-reinstall one-shot. Timer completion-to-next-start intervals 185 and 183 seconds. Local-only collector configured with DynamicUser and private networking.
- B: helper with no enabled modules refused execution with exit 2, as expected. Synthetic recovery state then produced a root-owned 0644 snapshot in a root-owned 0755 runtime directory. Installed collector succeeded; content was additionally inspected in a transient unit with selected equivalent restrictions, not the full installed sandbox. Seven-minute window: nine helper and three collector successes; sampled snapshot age at most 48.5 seconds. Post-reinstall helper and collector succeeded.
- C: six successful HTTPS uploads, four expected failures (untrusted CA, genuine wrong token HTTP 401, HTTP 503 twice). Upload failures exited 1. In a seven-minute timer window the sequence was 204, 503, 204 without manual collector restart/reset between attempts. Observed upload intervals 186 and 185 seconds. Post-reinstall upload succeeded.
- D: five successful HTTPS uploads including three in a seven-minute combined timer window and one after reinstall. Receiver checked presence, exact type and value of all 13 expected recovery fields on every upload; additional fields were not prohibited. Nine helper successes during the timer window; seven snapshot-age samples ranged from 4.66 to 48.86 seconds. Upload intervals 186 and 183 seconds. No unexpected service failures in that window. Post-reinstall helper snapshot age 0.71 seconds, both services exited 0 and receiver returned 204. Managed uninstall removed 17 files including the runtime snapshot; reinstall restored 16 managed files without creating runtime state or activating units.

Synthetic recovery observations included valid timestamps, repository usage below budget, intentionally absent backup units (error), and intentionally unconfigured monitor (disabled). These are not real backup health or failover evidence.

## Security and test setup

Upload collector used the managed systemd credential and DynamicUser. A temporary pre-start probe in C verified nonroot execution, root-owned mode 0440 runtime credential with POSIX ACL, successful original token reader and denied access to the source credential. The probe was removed and normal upload repeated. The helper retained private networking, AF_UNIX restriction and no credential directive; effective configuration was inspected, not comprehensively penetration-tested.

A temporary per-service CA override enabled trust of the isolated TLS receiver; default trust rejected its certificate. Global CA bundle was unchanged. Initial setup using an IP literal was rejected by the installer DNS-origin policy; a synthetic DNS name mapped to loopback corrected the test setup. A mistaken token entry during D onboarding was detected before upload and corrected through managed uninstall and fresh installation. These were test setup issues, not demonstrated product defects. The receiver extension passed 43 offline validator checks; transient receiver restart warnings occurred but subsequent TLS and HTTP checks succeeded.

Final cleanup removed the managed installation, stopped the receiver, closed the test port, restored original hosts-file bytes, removed temporary CA overrides and known token/private-key files, and retained nonsecret test sources and root-restricted configuration evidence. Zero failed systemd units were reported. Ordinary file deletion is not forensic erasure.

## Limitations and remaining gates

This is regular lifecycle evidence, not comprehensive native acceptance. Snapshot age is sampled, not a continuous bound; timer intervals are observations, not SLAs. Post-reinstall recurrence was not repeated. The simultaneous helper/collector start observed in D is not a systematic race test. Native normal-failure rollback and additional active sandbox negative probes remain open. No live Worker, KV/D1 billing, mixed-version rollout/rollback, real DNS/VIP failover, scheduled notification delivery or physical iOS behavior is established here. See [remaining acceptance checks](alpha3-acceptance.md). No version bump, release, production deployment or issue closure follows from this report alone.
