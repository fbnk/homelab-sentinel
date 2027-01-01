# First-run acceptance checklist (#13)

This is a test procedure, not an acceptance report. It covers the unprivileged local-only portion of [first-run onboarding](first-run-and-onboarding.md) on the unreleased candidate. It does not replace the managed installation, rollback, remote onboarding or release gates in [alpha.3 acceptance](alpha3-acceptance.md).

## Preconditions

- Clean, isolated Ubuntu 24.04 LTS environment with Python 3.11 or newer; use an ordinary non-root account.
- Reviewed source tree at the exact candidate commit. Record the commit and whether the tree is clean before and after the check.
- No cloud credentials, Docker access, helper, or second host required. Do not install packages, use sudo, enable services or deploy anything as part of this procedure.
- Run from the source root. Do not publish raw snapshots, hostnames, paths or private metrics.

## Local checks

Run each command separately and record its exit status. Stop on unexpected failure.

```sh
python3 --version
python3 -B -m sentinel --config deploy/agent.minimal.toml --check-config
python3 -B -m sentinel --config deploy/agent.minimal.toml --dry-run --local-only
python3 -B deploy/install.py --host example-host --plan
python3 -B deploy/install.py --host example-host --with-helper --plan
```

Expected results:

| Check | Expected observation |
| --- | --- |
| Python | 3.11 or newer |
| Static configuration | Exit 0; no collection or credential access |
| Local snapshot | Exit 0; JSON object with schema_version 1, host example-host, metrics and empty optional containers/targets; unavailable measurements may be null |
| Minimal plan | Exit 0; proposed paths and `Plan only. No system changes performed.` |
| Helper plan | Exit 0; additional helper service/timer in the proposed layout, no activation |

The helper plan is a preview only. The optional helper is not needed for the baseline and Docker socket access is root-equivalent. Select it before fresh installation only after reviewing [installation and hardening](../deploy/README.md).

## Evidence record

Record candidate commit, OS version, Python version, non-root execution, each command's exit status, the expected observations above, and whether the source tree remained unchanged. Record any pre-existing managed units separately; do not remove or modify them. A clean Git tree is not proof that no system files changed.

Mark unperformed checks NOT RUN, unexpected results HOLD, and only observed expected results PASS. A previously used host or fixture is not a clean-host acceptance. No privileged lifecycle, network isolation enforcement, remote upload, physical widget or notification acceptance is implied. For a widget-only first run use the [offline demo](../widget/README.md#try-without-any-server).

This checklist is a documentation-only contribution to #13. Clean supported environment execution and independent review remain required.
