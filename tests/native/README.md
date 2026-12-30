# Native acceptance runners

These runners are destructive by design and are restricted to the disposable host
named `test01`. Run the bootstrap as the ordinary checkout owner, not with sudo.
It verifies pinned Git commit/tree/blob IDs, stages the runner and runtime archives
into root-owned directories, then executes only the root-owned staged runner with
Python isolated mode. The runner requires a running systemd manager and explicit
confirmation. Both acquire one exclusive lock and refuse pre-existing managed
Sentinel paths or units. Direct execution of checkout copies is refused.

Both runners stage the immutable runtime commit
`6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9` from the local Git object database
into a root-owned path. They do not use the current working-tree runtime as
installer input. A staged-source or preflight mismatch is a HOLD.

## Rollback runner

From the repository root:

```bash
bash tests/native/bootstrap.sh rollback
```

It exercises three ordinary-exception rollback paths using real managed files,
real `systemd-analyze verify`, real manager reloads, and real unit readback:

- Fresh install with helper units.
- Upload onboarding with a synthetic token and managed upload drop-in.
- Reinstall after managed uninstall, preserving the complete synthetic
  configuration tree including bytes, ownership, modes, and inodes.

For each scenario, a one-shot hook delegates the exact command and keyword
arguments to the installer's real `run`. It disarms before the first successful
`systemctl daemon-reload`, independently verifies the intermediate installed
state, and then raises a typed test exception. The installer must perform its
own compensation and a second successful real manager reload.

This is evidence for rollback after a controlled Python exception. It is not
evidence for recovery from SIGKILL, kernel failure, power loss, or an actual
systemd command failure.

## Sandbox runner

From the repository root:

```bash
bash tests/native/bootstrap.sh sandbox
```

It creates synthetic recovery configuration and a synthetic upload credential,
then probes the installed local collector, upload collector, and helper under
their real installed systemd unit names. Temporary runtime drop-ins replace
only `ExecStart`; the installed UID, capabilities, namespaces, credential
directives, filesystem protections, runtime directory, and other hardening
properties are read back and compared before and after each probe.

The local collector and helper are checked for non-root/root identity as
appropriate, AF_UNIX positive controls, AF_INET/AF_INET6 policy denials,
private network namespaces, read-only protected-file access, and writable
private temporary storage. The upload collector proves a successful read via the production
`transport.read_token` function, separately proves that its DynamicUser cannot
open the existing 0600 source credential, and completes a loopback TCP nonce
round-trip. While that same collector invocation is held alive after the
successful credential read, the helper must be unable to open either the
source credential or the live systemd credential path. Host-side existence,
mode, ACL and byte controls are checked before and after the helper probe;
ENOENT by itself is not a PASS.

These are active probes of the installed units with a temporary test payload
in place of the normal application command. They are not a proof of every
systemd sandbox property or a test of normal collection, Docker access, or
remote delivery.

## Result semantics and cleanup

`PASS` is emitted only after all mandatory native probes, independent
systemd-manager readback, and exact cleanup succeed. A missing prerequisite,
unsupported kernel policy, timeout, ambiguous denial, or incomplete cleanup is
`HOLD`, never a green result. Unexpected state stops the run and preserves
evidence. No recursive deletion, broad reset, production credentials,
production network endpoint, Docker socket, or production recovery source is
used.

The rollback runner proves compensation after a deliberately injected normal
exception. It does not prove crash or power-loss recovery. The sandbox runner
tests only the explicitly listed controls; omitted properties remain untested.
