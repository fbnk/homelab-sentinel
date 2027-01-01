# Reinstallation acceptance evidence map (#12)

Status: candidate evidence index, not issue closure or release approval.

Historical native candidate: `6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9`. Current comparison baseline: `02e6685b30bb5262771ee1595b02036dceea7c5e`. [Native lifecycle report (draft #29)](https://github.com/fbnk/homelab-sentinel/pull/29) records four supported layouts. [Native runners (draft #30)](https://github.com/fbnk/homelab-sentinel/pull/30) are a separate evidence gate.

| Issue criterion | Evidence and remaining work |
| --- | --- |
| Explicit reinstall plan and operation | #29 reports successful plan and reinstall for local, helper, upload and combined layouts. |
| Validate configuration, ownership, permissions and conflicts | Review exact negative regression cases and map their results; #29 alone is insufficient. |
| Preserve configuration and credentials without printing secrets | #29 reports preserved bytes, ownership, permissions and checked inodes. |
| No automatic activation | #29 reports no automatic service start or timer enablement. |
| Success, invalid configuration, conflicts and normal rollback | Regular success documented in #29; negative regression mapping and independent rollback evidence linkage pending. Do not substitute sandbox tests for rollback or vice versa. |
| Document supported scenarios and crash limitations | #29 and [lifecycle guide](../deploy/README.md#configuration-preserving-reinstall) distinguish normal rollback from crash recovery. |

## Applicability to the newer candidate

GitHub comparison of the historical native candidate with the comparison baseline reports no changes under deploy/ and changes to four collector modules: sentinel/__main__.py, sentinel/agent.py, sentinel/checks.py and sentinel/config.py. The installer and unit definitions are therefore unchanged in that comparison, but the full installed payload is not identical. Historical native results must remain attributed to the historical candidate; they are not a fresh native acceptance of the newer payload.

Post-reinstall recurrence was not repeated in #29. The loopback HTTPS receiver was not Cloudflare. The separate native sandbox gate remains open. No crash-durable recovery, layout migration, live notifications or release approval is implied.

Before closing #12, review the negative test mapping, attach the exact independently accepted rollback evidence and decide whether additional native regression on the release candidate is required. Keep the issue open until that decision.
