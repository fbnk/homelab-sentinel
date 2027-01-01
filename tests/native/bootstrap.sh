#!/usr/bin/env bash
set -euo pipefail
[[ "$UID" -ne 0 ]] || { echo "Run without sudo." >&2; exit 2; }
[[ "$(uname -s)" == Linux && "$(hostname -s)" == test01 ]] || { echo "HOLD: expected Linux test01." >&2; exit 2; }
[[ "$(cat /proc/1/comm)" == systemd ]] || { echo "HOLD: systemd must be PID 1." >&2; exit 2; }
MODE="$1"
case "$MODE" in rollback|sandbox) ;; *) echo "Usage: bash tests/native/bootstrap.sh {rollback|sandbox}" >&2; exit 2;; esac
printf 'Disposable test01 only. Eingabe erwartet: TEST01-NATIVE-ACCEPTANCE + Enter: '
read -r CONSENT
[[ "$CONSENT" == TEST01-NATIVE-ACCEPTANCE ]] || { echo "HOLD: consent not given." >&2; exit 2; }
ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"

ROOT_STAGER="$(cat <<'PY'
import fcntl, hashlib, os, platform, signal, socket, stat, subprocess, sys
from pathlib import Path

RUNNER_COMMIT = "e1c78574eac7ed0979b93423049efdb8af506e6f"
RUNNER_TREE = "3ded2f503bc8b8ddf39617a6766f05f5d44e249f"
RUNTIME_COMMIT = "6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9"
RUNTIME_TREE = "f1cdceea1822f53f9a009a726e7b3a1b20b74101"
RUNNER_STAGE = Path("/opt/sentinel-alpha3-native-acceptance-runner")
RUNTIME_STAGE = Path("/opt/sentinel-alpha3-native-acceptance-source")
LOCK = Path("/run/homelab-sentinel-native-acceptance.lock")
RUNNER = (
    ("common.py", "bfbe65b5d322b516e4221b2d6d0a00ffa2011bc4", 37776),
    ("rollback_runner.py", "836663c2fcd9831475fbeeb3d0d7fdfe63c78de1", 12749),
    ("sandbox_runner.py", "5e42cabaf4970b6dc8e96f38b98cec2552f106f0", 58087),
)
RUNTIME = (
    ("deploy/install.py", "e2b4f4e943c3f9af1ab3f9507154e4765c3bb730", 43057),
    ("deploy/systemd/homelab-sentinel-oss.service", "39a7de384c774fbd447e99e395bace10566ad9a7", 994),
    ("deploy/systemd/homelab-sentinel-oss.timer", "5997dc1b55224ceb9d18c100af93831aa0f99c2d", 205),
    ("deploy/systemd/homelab-sentinel-oss-helper.service", "d9a3d20fe4171a9d191572ea69a6243b19567774", 1101),
    ("deploy/systemd/homelab-sentinel-oss-helper.timer", "9b5d718458a0d3c810249c237344f2128c824be2", 205),
    ("deploy/systemd/upload.conf.example", "5155697738bce18775cff1a76ea9c5775ba781b4", 520),
    ("sentinel/__init__.py", "4b0fbdd7e058cdfdfad081cdc139c6893c25357a", 78),
    ("sentinel/__main__.py", "63d591612014007581697ed8d62aac154a81584e", 1538),
    ("sentinel/agent.py", "eadd029052682585102e760fa64c197b368f2cc2", 3291),
    ("sentinel/checks.py", "b3ac83ade2bcf8408c66ad5d18e0b8ac3c37ee94", 3548),
    ("sentinel/config.py", "ebb8f4afd41fa7750a246f55812012e20487274b", 13873),
    ("sentinel/containers.py", "52f5d4cc3d26d5411885b88d431463fd46dfe45e", 8250),
    ("sentinel/health.py", "03f8593c8bd13b0b9a227fa036274dd5632724b4", 17385),
    ("sentinel/helper.py", "4769ad1e210ae045966b964e5bb3f4f247e949a2", 3233),
    ("sentinel/providers.py", "f53da17931645de7fb75429fcb8cd5f8460a9142", 5478),
    ("sentinel/transport.py", "e21955e5da7f338b032d53896b7b1740be901b3e", 3596),
)
ALL = RUNNER + RUNTIME
assert len(RUNNER) == 3 and len(RUNTIME) == 16 and len({p for p, _, _ in ALL}) == 19

def fail(message):
    raise RuntimeError(message)

def mountpoints():
    result = set()
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        if len(fields) < 6:
            fail("malformed mount table")
        value = fields[4]
        for encoded, decoded in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", chr(92))):
            value = value.replace(encoded, decoded)
        result.add(Path(value))
    return result

def host_parent_guard():
    if (platform.system() != "Linux" or os.uname().nodename.split(".")[0] != "test01"
            or os.geteuid() != 0 or os.getegid() != 0
            or Path("/proc/1/comm").read_text().strip() != "systemd"):
        fail("host, privilege or systemd PID 1 guard rejected this machine")
    mounts = mountpoints()
    if any(p in mounts for p in (Path("/etc/systemd"), Path("/etc/systemd/system"),
                                  Path("/run/systemd"), Path("/run/systemd/system"),
                                  Path("/opt"))):
        fail("unexpected critical parent mountpoint")
    for path in (Path("/"), Path("/opt"), Path("/etc"), Path("/etc/systemd"),
                 Path("/etc/systemd/system"), Path("/run"), Path("/run/systemd"),
                 Path("/run/systemd/system"), Path("/run/lock"), Path("/tmp")):
        info = os.lstat(path)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_gid != os.getegid():
            fail("required parent is not a root-owned directory")
        if info.st_mode & 0o022 and not (path in (Path("/run/lock"), Path("/tmp"))
                                         and info.st_mode & stat.S_ISVTX):
            fail("required parent is writable by group or others")

def acquire_lock(lock_path=LOCK):
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), 0o600)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_gid != os.getegid()
            or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
        os.close(fd)
        fail("lock file identity is unsafe")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        fail("another native acceptance run owns the lock")
    return fd

def read_exact(stream, size):
    chunks, remaining = [], size
    while remaining:
        part = stream.read(remaining)
        if not part:
            fail("truncated staged payload")
        chunks.append(part)
        remaining -= len(part)
    return b"".join(chunks)

def git_blob_id(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()

def read_and_verify_payload(stream):
    verified = []
    for path, blob, size in ALL:
        if size < 0 or size > 65536:
            fail("fixed manifest size is outside the staging bound")
        data = read_exact(stream, size)
        if len(data) != size or git_blob_id(data) != blob:
            fail("payload bytes do not match the embedded immutable manifest")
        verified.append((path, blob, size, data))
    if stream.read(1):
        fail("unexpected trailing payload bytes")
    return verified

def write_new_file(path, data, mode):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                fail("short write while staging verified payload")
            view = view[written:]
        os.fchmod(fd, mode)
        os.fsync(fd)
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_gid != os.getegid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != mode
                or info.st_size != len(data)):
            fail("staged file metadata did not match expected identity")
    finally:
        os.close(fd)

def safe_stage_match(path, expected, mode):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return False
    try:
        before = os.fstat(fd)
        identity = (before.st_dev, before.st_ino, before.st_uid, before.st_gid,
                    stat.S_IFMT(before.st_mode), stat.S_IMODE(before.st_mode),
                    before.st_nlink, before.st_size)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.geteuid()
                or before.st_gid != os.getegid() or before.st_nlink != 1
                or stat.S_IMODE(before.st_mode) != mode or before.st_size != len(expected)):
            return False
        chunks, remaining = [], len(expected)
        while remaining:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                return False
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(fd, 1):
            return False
        after = os.fstat(fd)
        after_identity = (after.st_dev, after.st_ino, after.st_uid, after.st_gid,
                          stat.S_IFMT(after.st_mode), stat.S_IMODE(after.st_mode),
                          after.st_nlink, after.st_size)
        return after_identity == identity and b"".join(chunks) == expected
    finally:
        os.close(fd)


def make_manifest(commit, tree, entries):
    lines = [f"COMMIT\t{commit}", f"TREE\t{tree}"]
    lines.extend(f"FILE\t{path}\t{blob}\t{size}" for path, blob, size, _ in entries)
    return ("\n".join(lines) + "\n").encode("ascii")

def stage_verified_payload(entries):
    if os.path.lexists(RUNNER_STAGE) or os.path.lexists(RUNTIME_STAGE):
        fail("staging destination already exists; preserving it")
    created_dirs = []
    created_roots = set()
    try:
        for root in (RUNNER_STAGE, RUNTIME_STAGE):
            os.mkdir(root, 0o755)
            os.chmod(root, 0o755)
            created_dirs.append(root)
            created_roots.add(root)
        for root, group in ((RUNNER_STAGE, entries[:len(RUNNER)]),
                            (RUNTIME_STAGE, entries[len(RUNNER):])):
            for rel, _, _, data in group:
                target = root / rel
                current = root
                for component in Path(rel).parts[:-1]:
                    current = current / component
                    if not os.path.exists(current):
                        os.mkdir(current, 0o755)
                        os.chmod(current, 0o755)
                        created_dirs.append(current)
                    info = os.lstat(current)
                    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                            or info.st_gid != os.getegid() or stat.S_IMODE(info.st_mode) != 0o755):
                        fail("staging parent identity changed")
                write_new_file(target, data, 0o644)
            commit, tree = ((RUNNER_COMMIT, RUNNER_TREE) if root == RUNNER_STAGE
                            else (RUNTIME_COMMIT, RUNTIME_TREE))
            write_new_file(root / ".native-manifest", make_manifest(commit, tree, group), 0o600)
    except BaseException:
        # Partial stage cleanup is restricted to objects with exact recorded bytes.
        for root, group in ((RUNNER_STAGE, entries[:len(RUNNER)]),
                            (RUNTIME_STAGE, entries[len(RUNNER):])):
            if root not in created_roots or not os.path.lexists(root):
                continue
            manifest = root / ".native-manifest"
            if os.path.lexists(manifest):
                expected = make_manifest(RUNNER_COMMIT if root == RUNNER_STAGE else RUNTIME_COMMIT,
                                          RUNNER_TREE if root == RUNNER_STAGE else RUNTIME_TREE, group)
                if safe_stage_match(manifest, expected, 0o600):
                    os.unlink(manifest)
            for rel, _, _, data in reversed(group):
                path = root / rel
                if os.path.lexists(path):
                    if safe_stage_match(path, data, 0o644):
                        os.unlink(path)
        for path in reversed(created_dirs):
            try:
                os.rmdir(path)
            except OSError:
                pass
        raise

def run_runner(args, env, lock_fd, timeout=360, interrupt_grace=20, terminate_grace=10):
    """Run an isolated child group; retain the lock through bounded shutdown."""
    child = subprocess.Popen(
        args, cwd="/", env=env, pass_fds=(lock_fd,), start_new_session=True)
    try:
        return child.wait(timeout=timeout)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        try:
            os.killpg(child.pid, signal.SIGINT)
        except ProcessLookupError:
            pass
        try:
            child.wait(timeout=interrupt_grace)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                child.wait(timeout=terminate_grace)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
        raise RuntimeError(
            "runner interrupted or exceeded its bounded deadline; controlled shutdown completed; lock retained until exit"
        )


def main():
    mode, consent = sys.argv[1], sys.argv[2]
    if mode not in ("rollback", "sandbox") or consent != "TEST01-NATIVE-ACCEPTANCE":
        fail("invalid mode or explicit operator consent missing")
    host_parent_guard()
    lock_fd = acquire_lock()
    try:
        entries = read_and_verify_payload(sys.stdin.buffer)
        stage_verified_payload(entries)
        entry = RUNNER_STAGE / ("rollback_runner.py" if mode == "rollback" else "sandbox_runner.py")
        env = dict(os.environ)
        env["SENTINEL_NATIVE_LOCK_FD"] = str(lock_fd)
        env["SENTINEL_NATIVE_STAGE_VERIFIED"] = "1"
        env["SENTINEL_NATIVE_RUNNER_COMMIT"] = RUNNER_COMMIT
        env["SENTINEL_NATIVE_RUNNER_TREE"] = RUNNER_TREE
        env["SENTINEL_NATIVE_RUNNER_MANIFEST"] = "\n".join(
            f"FILE\t{path}\t{blob}\t{size}" for path, blob, size in RUNNER)
        env["SENTINEL_NATIVE_RUNTIME_MANIFEST"] = "\n".join(
            f"FILE\t{path}\t{blob}\t{size}" for path, blob, size in RUNTIME)
        result_code = run_runner(
            ["/usr/bin/python3", "-I", "-B", str(entry), "--confirm-disposable-test01"],
            env, lock_fd, timeout=360)
        if result_code == 0 and (os.path.lexists(RUNNER_STAGE) or os.path.lexists(RUNTIME_STAGE)):
            fail("runner reported success without removing both staged trees")
        return result_code
    finally:
        os.close(lock_fd)

if __name__ == "__main__":
    try:
        rc = main()
    except BaseException as exc:
        print("HOLD: root stager rejected the run (" + type(exc).__name__ + ")", file=sys.stderr)
        rc = 1
    raise SystemExit(rc)
PY
)"
python3 - "$ROOT" <<'PY' | sudo /usr/bin/python3 -I -c "$ROOT_STAGER" "$MODE" "$CONSENT"
import hashlib, subprocess, sys
root = sys.argv[1]
manifest = (
    ("bfbe65b5d322b516e4221b2d6d0a00ffa2011bc4", 37776),
    ("836663c2fcd9831475fbeeb3d0d7fdfe63c78de1", 12749),
    ("5e42cabaf4970b6dc8e96f38b98cec2552f106f0", 58087),
    ("e2b4f4e943c3f9af1ab3f9507154e4765c3bb730", 43057),
    ("39a7de384c774fbd447e99e395bace10566ad9a7", 994),
    ("5997dc1b55224ceb9d18c100af93831aa0f99c2d", 205),
    ("d9a3d20fe4171a9d191572ea69a6243b19567774", 1101),
    ("9b5d718458a0d3c810249c237344f2128c824be2", 205),
    ("5155697738bce18775cff1a76ea9c5775ba781b4", 520),
    ("4b0fbdd7e058cdfdfad081cdc139c6893c25357a", 78),
    ("63d591612014007581697ed8d62aac154a81584e", 1538),
    ("eadd029052682585102e760fa64c197b368f2cc2", 3291),
    ("b3ac83ade2bcf8408c66ad5d18e0b8ac3c37ee94", 3548),
    ("ebb8f4afd41fa7750a246f55812012e20487274b", 13873),
    ("52f5d4cc3d26d5411885b88d431463fd46dfe45e", 8250),
    ("03f8593c8bd13b0b9a227fa036274dd5632724b4", 17385),
    ("4769ad1e210ae045966b964e5bb3f4f247e949a2", 3233),
    ("f53da17931645de7fb75429fcb8cd5f8460a9142", 5478),
    ("e21955e5da7f338b032d53896b7b1740be901b3e", 3596),
)
for blob, size in manifest:
    proc = subprocess.Popen(["git", "-C", root, "cat-file", "blob", blob],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    data = proc.stdout.read(size + 1)
    proc.stdout.close()
    status = proc.wait(timeout=10)
    actual = hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()
    if status or len(data) != size or actual != blob:
        raise SystemExit("HOLD: local Git object did not match fixed manifest")
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
PY
