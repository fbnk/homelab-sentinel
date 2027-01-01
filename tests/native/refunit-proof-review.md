# Independent systemd 255 RefUnit diagnostic (test-only candidate)

**Offline review candidate only. Two prior hosted executions stopped at
the hostname prerequisite before any synthetic unit was created.** Not an
installer acceptance, systemd sandbox acceptance, rollback acceptance, or
release gate approval. No Sentinel runtime units, paths, credentials,
deployments or production resources are involved.

The standalone diagnostic compiles only the three selected definitions from
the exact 58,087-byte sandbox runner, Git blob
`5e42cabaf4970b6dc8e96f38b98cec2552f106f0` and SHA-256
`7231c3b33304d5dd3247638f47612e9dc4f48ae6ffa68096b667e46e3d4a24ad`.
The original entrypoint and top-level guards are never imported or executed.
A test-local subclass uses only freshly randomized synthetic names.

## Intended review/execution environment

Prefer a **single explicitly authorized ephemeral GitHub-hosted
`ubuntu-24.04` VM**, using an independently reviewed, immutable commit,
with the repository verified public and a free standard runner, no credentials/secrets, minimal
`permissions: contents: read`, `persist-credentials: false`, short job timeout
(e.g. 5 minutes), no deployments, and no pull-request-triggered privileged
execution of untrusted code. Do not execute on test01/lab01/lab02,
self-hosted runners or any persistent host. No package install is included:
if `/usr/bin/python3` cannot import `dbus.bus`, hold rather than modifying
the host. Guard requires root with isolated interpreter, GitHub-hosted
Linux runner indicators, exact repository/event/execution-v3 branch and
image `ubuntu24`/`20261129.29.1`, explicit hostname equality, valid DNS
label and exclusion of lab/test prefixes regardless of case, Ubuntu
24.04, PID 1 systemd, systemd major release 255, Microsoft VM detection
and a trusted root-owned unit directory. GitHub does not provide a stable
runner hostname pattern; both narrower guarded attempts safely held. The
reviewed branch, hosted runner environment and pinned image are the
containment conditions; a hostname alone is not an environment identity.
The workflow prints only the selected host prerequisite markers before
privilege for diagnostic context. The
environment/hostname guards are defense-in-depth, not a cryptographic
attestation of the VM's provenance. Unexpected runner images hold.

Offline command (ordinary isolated local shell, no root):

    /usr/bin/python3 -I refunit-proof.py --source /path/to/verified/sandbox_runner.py --offline-check

The inert `refunit-proof-workflow.yml.txt` proposal is **not a workflow** and
cannot execute. After independent review, a separate one-time evidence branch
may receive that exact workflow at `.github/workflows/refunit-proof.yml`.
The workflow checks the GitHub-hosted runner and source pins without privilege,
then copies only the two exact files into a root-owned private temporary stage,
rechecks both file hashes as root and runs the control. No package install,
repository secrets, credentials persisted by checkout, caches or artifacts.
The trigger is restricted to that one evidence branch; do not activate it on
main or the PR #30 feature branch. This is not authorization to run it here.

The diagnostic creates uniquely named root-owned synthetic oneshot unit
files under /run/systemd/system plus a private /run directory containing
its own test payload and sockets. It does a daemon-reload and starts only
those names; all starts have bounded timeouts. Preflight rejects conflicting
unit paths, enable links, and drop-ins (including generic service drop-ins).
A legitimate generic service drop-in can exist on a hosted image; this is
an intentionally conservative prerequisite HOLD, not a defect in the runner.
Do not remove or change any such drop-in to force the test to execute.
After controlled terminal checks, exact inventoried files/socket identities
are verified before individual unlink and cleanup reload. Every one of the
five synthetic manager objects must then read not-found/inactive/dead, PID 0,
with no references, fragment, drop-ins or queued job. Unexpected
conditions produce HOLD and preserve artifacts; no blanket stop/reset-failed,
recursive deletion, secret collection or persistent install. The disposable
job VM is the final containment boundary. Native script logs only test
markers and systemd version/hypervisor.

## Evidence scope

- Actual native: two simultaneous held references before starts, immediate
  and delayed authenticated oneshot exit, retained post-exit metadata,
  fresh second invocation, wrong invocation/PID, actual exit1 and SIGTERM,
  active timeout, real private bus disconnection/reference loss and secondary
  cleanup failure. Socket peer pid/uid/gid and active manager identity
  are cross-checked before ACK. Exact candidate completion function is used.
- Mixed native/injection: partial second RefUnit deliberately rejected in
  test-local subclass, first acquired and released using actual system bus.
  This models an acquisition failure, not a naturally occurring manager fault.
- Offline: pin/mutation/nonregular file rejection, allowlist and generated
  payload/host guard tests. These do not replace native evidence.
- This diagnostic proves candidate behavior with synthetic units on the
  actual tested systemd image only; even GREEN does not close the native
  sandbox replay on test01 or prove the mechanism caused the earlier HOLD.
