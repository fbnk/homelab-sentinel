# Native acceptance runners

These runners are destructive by design and restricted to the disposable Linux
host `test01`. Use only the exact independently reviewed and approved Git commit.
Verify that the checked-out bootstrap bytes match that commit before invoking it;
a mutable branch or unverified working-tree launcher is not a trusted root anchor.
Run the bootstrap as the ordinary checkout owner, without sudo:

```bash
bash tests/native/bootstrap.sh rollback
bash tests/native/bootstrap.sh sandbox
```

The launcher checks Linux, hostname and systemd PID 1, then requires the
operator to type `TEST01-NATIVE-ACCEPTANCE`. The root stager repeats the host
and effective UID/GID checks and validates the complete required parent chain
and critical systemd mountpoints before creating its lock or staging anything.

## Immutable staging and lock lifetime

The bootstrap embeds a fixed manifest for exactly three reviewed runner blobs
and sixteen runtime blobs. Every entry contains its canonical relative path,
Git blob SHA-1 and exact byte size. The unprivileged side streams each object
from the local Git object database with a strict size bound. A single
root-controlled stager then reads the complete bounded stream, verifies all
nineteen actual byte sequences against its own embedded manifest, rejects
truncation and trailing data, and only then creates either staging tree.

The stager uses exclusive root-controlled directories and individual
`O_EXCL | O_NOFOLLOW` file creation. It does not extract archives, use tar,
recursively chown, or trust a manifest generated from the same untrusted
listing that supplied the bytes. Each staged file is a regular single-link
file with the exact expected size, mode and owner. The runner and runtime
manifest files are generated from the fixed table, not from Git command
metadata. The original path/blob/size tables are also passed from the stager
to the child runner. The runner compares the on-disk manifests against those
original tables both before execution and again before staging cleanup; a
changed manifest cannot authorize deletion of different bytes.

A root-only lock file is opened with `O_NOFOLLOW`, checked with `fstat`, and
locked with nonblocking `flock`. The stager keeps that exact file descriptor
open and passes it to the child runner. The runner checks the inherited
descriptor against the lock path and confirms a separate open description
cannot acquire the lock. There is one lock acquisition, before staging, held
through execution and cleanup. The runner has a bounded 360-second deadline.
On timeout or a caught Ctrl-C interruption, the stager sends SIGINT to the
isolated child process group, waits
for controlled runner-side diagnostics/cleanup, then escalates to SIGTERM and
SIGKILL only after bounded grace periods. The lock descriptor remains open
until the child has exited. An abrupt termination of the stager itself (for
example SIGKILL or host shutdown) cannot guarantee cleanup; preserve evidence
and verify the managed state before retrying. No background sleep process or PID-liveness
heuristic is used.

The child runs only the verified root-owned staged runner with Python isolated
mode. It receives the immutable runner commit/tree pins from the stager and
revalidates the complete runner/runtime manifests and staged bytes before
loading the pinned installer. A missing pin, changed byte, unexpected path,
symlink, special file, mount boundary or metadata mismatch is HOLD.

## Rollback runner

`rollback` exercises three ordinary-exception compensation paths with real
filesystem operations, `systemd-analyze verify`, manager reloads and unit
readback:

- Fresh local install with helper units.
- Upload onboarding with a synthetic token and managed upload drop-in.
- Reinstall after managed uninstall, preserving a complete synthetic
  configuration tree containing the original config, upload credential and a
  nested operator-owned fixture directory/file.

The reinstall scenario captures and validates its exact retained inventory
before uninstall and before injection. The post-reload hook verifies the
forward state, disarms before the forward reload can be repeated, and raises a
typed normal Python exception. The installer's compensation must perform its
own second successful real manager reload. After rollback, the complete
retained snapshot is compared and one snapshot-authorized cleanup removes all
retained objects, including the nested fixture and parent directory.

The installer writes its managed installation manifest with mode `0644`,
matching the uninstall path policy. The offline regression calls the real
`write_new` implementation under a restrictive umask and checks the resulting
mode and invoking-user ownership without using `chown`.

Upload rollback also validates the complete pre-change retained inventory and
checks the restored bytes and metadata. Atomic replacement may change the
configuration file inode; its content, type, ownership, mode and link count
must still match.

This proves rollback after a controlled normal Python exception with real
filesystem and systemd operations. It does not prove recovery from SIGKILL,
kernel failure, power loss, or an actual systemd command failure.

## Sandbox runner

The test-only sandbox runner requires `python3-dbus` for `/usr/bin/python3` on
`test01`; the collector and installer do not depend on it. Before creating its
probe or installing units, it verifies the fixed local system bus and that PID
1 owns the systemd manager name. A dedicated bus connection holds `RefUnit`
through each authenticated probe's completion check and owned-stop handling;
both units are held together for the overlapping upload/helper test. An empty
invocation or zeroed post-GC metadata is not success. The completion check
requires the same authenticated invocation and PID, normal exit with status 0,
inactive/dead state, coherent monotonic timestamps, and a live reference from
the private sender in the same property snapshot. Offline controls use no real
system manager and do not replace the required systemd 255 native validation.

`sandbox` probes the installed local collector, upload collector and helper
under their real installed systemd unit names. Temporary runtime drop-ins
replace only `ExecStart`; the effective command argv, fragment path,
drop-in set, loaded state, reload state, unit type, timers and installed
hardening properties are read back before starting a probe. The local collector
must retain its `DynamicUser`, private-network, no-new-privileges and strict
filesystem policy; the helper must retain its root identity and reviewed
hardening properties.

The local collector and helper exercise role identity, AF_UNIX positive
controls, AF_INET/AF_INET6 policy denials, private network namespaces,
protected-file read/write policy, private `/tmp` write/read, and a host
`/tmp` canary hidden by `PrivateTmp`. Host-side IPv4 and IPv6 socket creation
is a required positive control.

The upload collector calls the production `transport.read_token` against its
live systemd credential and proves a nonce-bound loopback TCP exchange. For
the installed `DynamicUser` collector, the host-side loaded credential is
checked as a root-owned 0440 file with its POSIX access ACL and exact bytes.
The helper is probed while the exact upload collector PID, effective UID/GID,
cgroup and InvocationID remain live. It must receive EACCES when opening both
the existing 0600 source credential and the existing loaded systemd credential.
Host-side existence, mode, ACL and byte controls are checked before and after
the helper probe; ENOENT is not accepted as a policy denial.

Upload and helper results use separate authenticated AF_UNIX listeners, so the
collector's final report cannot race or impersonate the helper report. The TCP
gate uses a bounded newline-framed nonce exchange. The protocol requires the
ordered upload-ready, TCP acknowledgement, helper-final, helper-inactive,
upload-final and upload-inactive transitions. Each unit is stopped only when
its exact invocation is still active; an already completed invocation does
not prevent safe handling of the other probe.
Stop failures are recorded independently for each owned invocation, including
command failures and timeouts, so one failed stop does not skip the other probe.

On 2027-01-01, a controlled native sandbox replay on disposable test01
(Ubuntu 24.04, systemd 255) at HEAD
`f77fb96850ba8547717ea6109382732df90d56b9` reported HOLD at
`INACTIVE / INACTIVE_SUCCESS` after the local collector probe. The system
manager journal recorded STARTING, successful deactivation and FINISHED
(`JOB_RESULT=done`) for the same invocation; a subsequent manager state query
showed an empty InvocationID and zeroed execution timestamps. This strongly
supports loss of inactive unit state through garbage collection, but does not
directly prove the GC event or provide an explicit process exit code. The
reference-based completion proof above is a targeted runner correction.

A separate native synthetic reference control on 2027-01-01 on test01
(systemd 255.4) used the exact sandbox runner source from commit
`e1c78574eac7ed0979b93423049efdb8af506e6f`, blob
`5e42cabaf4970b6dc8e96f38b98cec2552f106f0`. The operator-provided output
reported both references held, successful immediate and delayed completion
checks (at least five seconds), rejection of wrong invocation and PID and an
actual exit status 1, exact transient unit absence after reference release,
a fresh successful invocation under the same name, and actual reference loss
causing the expected cleanup HOLD. Proof and postflight both returned 0.
A separate read-only postflight confirmed the expected retained Sentinel state,
empty synthetic inventory and unchanged prior diagnostic identity, without
reading the diagnostic contents. This was an isolated transient-unit control,
not execution of the installed Sentinel sandbox runner. Native acquisition
was after start but before acknowledgement and exit; pre-start acquisition
ordering remains covered offline only. The historical GC cause is not proven.
The prior HOLD evidence remains preserved; neither cleanup nor replay is
implied by this control.

These are active probes of the installed units with a temporary test payload
in place of the normal application command. They do not prove normal
collection, Docker access, remote delivery, or every systemd sandbox property.

## Cleanup and result semantics

Generated trees, retained configuration, canaries, drop-ins and result sockets
are checked before the first unlink. File reads use `lstat`, type/owner/mode/
link-count/size checks and `O_NOFOLLOW` bounded reads. Retained-tree traversal
is top-down and stops at unexpected mounts or non-directories. Cleanup removes
only exact inventoried objects individually. An unexpected path, symlink,
mount, changed identity, changed bytes, timeout, ambiguous denial or incomplete
cleanup produces HOLD and preserves evidence.

A root-private diagnostic records only phase and failure class. It contains no
raw traceback, command arguments, configuration, token or credential digest.

Offline tests execute the actual embedded stager's byte verifier, staging
writer and lock acquisition against temporary paths. They include mutated,
truncated and trailing payloads, a symlink staging destination, lock contention,
retained operator-fixture happy-path/cleanup, and the complete ordered
upload/helper protocol with a local framed TCP nonce exchange. These are
offline behavioral tests, not native systemd evidence.

Earlier native rollback evidence covers fresh install, upload onboarding and
reinstall compensation following controlled ordinary exceptions on test01; it
does not establish crash or power-loss recovery. The later sandbox replay
described above remains HOLD. Offline tests and CI do not establish native
sandbox PASS. The isolated systemd 255 control described above passed;
independent review of the integration candidate and separately authorized
cleanup and native replay remain required.


## Typed systemd credential policy

The sandbox runner reads credential configuration through fixed systemd D-Bus
object paths and typed property signatures. It verifies the exact unit identity
before querying the two service units. The accepted signatures are
`LoadCredential`/`LoadCredentialEncrypted` as `a(ss)`, `ImportCredential`
as `as`, and `SetCredential`/`SetCredentialEncrypted` as `a(say)`.
Duplicate JSON keys, unexpected envelope fields, malformed signatures or
payloads, nonzero queries, and timeouts fail closed. Credential values are
never included in diagnostics.

The local collector and helper must have no configured credential mechanism.
The synthetic upload collector must expose exactly one `LoadCredential` pair:
`write_token` sourced from `/etc/homelab-sentinel-oss/write-token`. The
upload helper and all alternative credential mechanisms must remain empty.
