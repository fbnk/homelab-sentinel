# Reinstallation acceptance evidence map (#12)

Status: candidate evidence index, not issue closure or release approval.

Historical native candidate: `6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9`. Current comparison baseline: `02e6685b30bb5262771ee1595b02036dceea7c5e`. [Native lifecycle report (draft #29)](https://github.com/fbnk/homelab-sentinel/pull/29) records four supported layouts. [Native runners (draft #30)](https://github.com/fbnk/homelab-sentinel/pull/30) are a separate evidence gate.

| Issue criterion | Evidence and remaining work |
| --- | --- |
| Explicit reinstall plan and operation | #29 reports successful plan and reinstall for local, helper, upload and combined layouts. |
| Validate configuration, ownership, permissions and conflicts | Offline negative regression references below; #29 alone is insufficient. |
| Preserve configuration and credentials without printing secrets | #29 reports preserved bytes, ownership, permissions and checked inodes. |
| No automatic activation | #29 reports no automatic service start or timer enablement. |
| Success, invalid configuration, conflicts and normal rollback | Regular success documented in #29; offline negative and rollback regression references below; historical native rollback evidence below. Do not substitute sandbox tests for rollback or vice versa. |
| Document supported scenarios and crash limitations | #29 and [lifecycle guide](../deploy/README.md#configuration-preserving-reinstall) distinguish normal rollback from crash recovery. |

## Offline regression evidence

Independent operator report: on test01 as an unprivileged user, Python 3.12, exact checkout `0b3c6a6aad6add63e3b646d701bfe650982dccce`, 14/14 reinstall tests passed under each of three umasks (42/42 total). Test blob `fd42e33fdd2291e95e7ee8761f4fd00ea3aaac27`; installer blob `e2b4f4e943c3f9af1ab3f9507154e4765c3bb730`. These are offline fixtures, not actual managed installation or systemd acceptance.

| Coverage | Pinned test references |
| --- | --- |
| Source trust and all explicit modes | [L199–257](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L199-L257), [L258–292](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L258-L292) |
| Host, upload/helper selection, malformed config/token and nonleakage | [L293–305](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L293-L305), [L306–331](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L306-L331) |
| Symlinks, hardlinks, ownership, modes and missing retained files | [L332–365](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L332-L365), [L366–384](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L366-L384) |
| Reserved paths, manager conflicts and effective identity | [L385–413](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L385-L413), [L414–435](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L414-L435) |
| Metadata before and after reload; incomplete runtime | [L436–467](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L436-L467), [L468–484](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L468-L484), [L485–502](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L485-L502) |
| Normal failure rollback and collision preservation | [L503–517](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L503-L517), [L518–530](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L518-L530) |
| CLI plan and operation with fake system paths | [L531 onward](https://github.com/fbnk/homelab-sentinel/blob/0b3c6a6aad6add63e3b646d701bfe650982dccce/tests/test_reinstall.py#L531) |

## Historical native normal-failure rollback

Operator-reported terminal evidence, 2026-12-31 08:30:42 UTC, independently evidence-reviewed. No new native reproduction was performed by the independent reviewer.

- Bootstrap commit: `9550529ce1248d64de545deaadfbeea1e34d4269`; bootstrap blob: `ab545b26809319216694646dae34ea301efb7a5f`.
- Runtime commit: `6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9`.
- Rollback runner blob: `836663c2fcd9831475fbeeb3d0d7fdfe63c78de1`, independently verified unchanged at #30 commit `f77fb96850ba8547717ea6109382732df90d56b9`.

Sanitized operator result: HOST GUARD PASS; PINNED RUNTIME PASS; ROLLBACK FRESH INSTALL PASS; ROLLBACK UPLOAD ONBOARDING PASS; ROLLBACK REINSTALL PASS; CLEANUP PASS; RESULT PASS (native managed-path rollback; normal exception only).

This covers normal injected exceptions after actual systemd manager reload on the historical pinned runtime. It does not establish crash or power-loss recovery, native sandbox acceptance, or equivalent results for the current Main payload. Identical rollback runner bytes do not establish identical installed runtime behavior.

## Applicability to the newer candidate

GitHub comparison of the historical native candidate with the comparison baseline reports no changes under deploy/ and changes to four collector modules: sentinel/__main__.py, sentinel/agent.py, sentinel/checks.py and sentinel/config.py. The installer and unit definitions are therefore unchanged in that comparison, but the full installed payload is not identical. Historical native results must remain attributed to the historical candidate; they are not a fresh native acceptance of the newer payload.

Post-reinstall recurrence was not repeated in #29. The loopback HTTPS receiver was not Cloudflare. The separate native sandbox gate remains open. No crash-durable recovery, layout migration, live notifications or release approval is implied.

Before closing #12, independently review this consolidated evidence map and decide whether additional native regression on the release candidate is required. Keep the issue open until that decision.
