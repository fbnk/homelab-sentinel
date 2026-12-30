"""Shared safety and pinned-runtime helpers for native acceptance runners."""
from __future__ import annotations

import importlib.util
import hashlib
import os
from pathlib import Path
import platform
import socket
import stat
import subprocess

RUNTIME_COMMIT = "6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9"
RUNTIME_TREE = "f1cdceea1822f53f9a009a726e7b3a1b20b74101"
HOST = "test01"
TEST_HOST = "acceptance-01"
STAGE = Path("/opt/sentinel-alpha3-native-acceptance-source")
RUNNER_STAGE = Path("/opt/sentinel-alpha3-native-acceptance-runner")
LOCK = Path("/run/lock/homelab-sentinel-native-acceptance.lock")
APP = Path("/opt/homelab-sentinel-oss")
ETC = Path("/etc/homelab-sentinel-oss")
RUNTIME = Path("/run/homelab-sentinel-oss")
UNITS = Path("/etc/systemd/system")
UNIT_NAMES = (
    "homelab-sentinel-oss.service",
    "homelab-sentinel-oss.timer",
    "homelab-sentinel-oss-helper.service",
    "homelab-sentinel-oss-helper.timer",
)
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "SYSTEMD_COLORS": "0"}


class SafetyError(RuntimeError):
    pass


class InjectedFailure(RuntimeError):
    def __init__(self, marker: str):
        super().__init__(marker)
        self.marker = marker


def command(args, *, capture=True, check=True, timeout=45):
    return subprocess.run(args, text=True, capture_output=capture, check=check,
                          timeout=timeout, cwd="/", env=ENV)


def systemctl(*args, capture=True, check=True, timeout=45):
    return command(["/usr/bin/systemctl", *args], capture=capture, check=check, timeout=timeout)


def show(unit: str, prop: str) -> str:
    result = systemctl("show", "-p", prop, "--value", unit, check=False, timeout=5)
    value = result.stdout.strip()
    if result.returncode == 0:
        return value
    if result.returncode in (1, 4) and value == "not-found":
        return value
    raise SafetyError("systemd manager query failed")


def host_guard(confirmed: bool):
    if not confirmed:
        raise SafetyError("Explicit disposable-host confirmation is required")
    if platform.system() != "Linux" or socket.gethostname().split(".")[0] != HOST:
        raise SafetyError("Host guard rejected this machine; expected test01")
    if os.geteuid() != 0 or os.getegid() != 0:
        raise SafetyError("Run the acceptance runner with effective UID and GID 0")
    if Path("/proc/1/comm").read_text().strip() != "systemd":
        raise SafetyError("A running systemd system manager is required")
    mounts = mountpoint_paths()
    for critical in (Path("/etc/systemd"), Path("/etc/systemd/system"),
                     Path("/run/systemd"), Path("/run/systemd/system")):
        if critical in mounts:
            raise SafetyError("A critical systemd parent is an unexpected mountpoint")
    for directory in (Path("/opt"), Path("/etc"), Path("/etc/systemd"),
                      Path("/etc/systemd/system"), Path("/run"), Path("/run/systemd"),
                      Path("/run/systemd/system"), Path("/run/lock"), Path("/tmp")):
        info = os.lstat(directory)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0:
            raise SafetyError("A required system parent is not a root-owned directory")
        if info.st_mode & 0o022 and not (directory in (Path("/run/lock"), Path("/tmp")) and info.st_mode & stat.S_ISVTX):
            raise SafetyError("A required system parent is group/world writable")



def git_blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()


def verify_git_blob_bytes(data: bytes, expected_blob: str, expected_size: int):
    if len(data) != expected_size or git_blob_id(data) != expected_blob:
        raise SafetyError("Staged file bytes do not match the pinned Git blob")


def validate_peer_payload(report, *, role, phase, nonce, pid, uid, invocation, cgroup, checks):
    expected_keys = {"role", "phase", "nonce", "pid", "uid", "invocation_id", "cgroup", "checks"}
    if not isinstance(report, dict) or set(report) != expected_keys:
        raise SafetyError("Probe report fields are incomplete or unexpected")
    received = report.get("checks")
    if (report.get("role") != role or report.get("phase") != phase
            or report.get("nonce") != nonce or report.get("pid") != pid
            or report.get("uid") != uid or report.get("invocation_id") != invocation
            or report.get("cgroup") != cgroup or not isinstance(received, list)
            or len(received) != len(checks) or len(set(received)) != len(received)
            or set(received) != set(checks)):
        raise SafetyError("Probe report does not match authenticated invocation")
    return True


def validate_cleanup_snapshot(expected, actual):
    if expected != actual:
        raise SafetyError("Cleanup evidence changed; preserving all objects")
    return True


def validate_staged_type(mode, expected_kind):
    valid = stat.S_ISREG(mode) if expected_kind == "file" else stat.S_ISDIR(mode)
    if not valid:
        raise SafetyError("Unexpected staged filesystem object type")
    return True


def validate_stage_inventory(expected_files, actual_files, expected_dirs, actual_dirs):
    if set(expected_files) != set(actual_files) or set(expected_dirs) != set(actual_dirs):
        raise SafetyError("Staged tree contains missing or unexpected paths")
    return True


def write_safe_diagnostic(phase: str, exc: BaseException):
    path = Path("/run/lock") / f"homelab-sentinel-native-acceptance.{os.getpid()}.diagnostic"
    payload = (
        "result=HOLD\n"
        f"phase={phase}\n"
        f"failure_class={type(exc).__name__}\n"
        "host=test01\n"
    ).encode("ascii")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return path


def expected_denial_errno(actual_errno, expected_errno):
    if actual_errno != expected_errno:
        raise SafetyError("Probe denial errno did not match the required policy result")
    return True


def parse_stage_manifest(raw: str, expected_commit=None, expected_tree=None):
    lines = raw.splitlines()
    if len(lines) < 3 or lines[0].split("\t")[0] != "COMMIT" or lines[1].split("\t")[0] != "TREE":
        raise SafetyError("Staging manifest header invalid")
    commit_fields, tree_fields = lines[0].split("\t"), lines[1].split("\t")
    if len(commit_fields) != 2 or len(tree_fields) != 2:
        raise SafetyError("Staging manifest header invalid")
    commit, tree = commit_fields[1], tree_fields[1]
    if len(commit) != 40 or len(tree) != 40 or any(c not in "0123456789abcdef" for c in commit + tree):
        raise SafetyError("Staging manifest identity invalid")
    if expected_commit is not None and commit != expected_commit:
        raise SafetyError("Staging commit pin mismatch")
    if expected_tree is not None and tree != expected_tree:
        raise SafetyError("Staging tree pin mismatch")
    entries, total = {}, 0
    for line in lines[2:]:
        fields = line.split("\t")
        if len(fields) != 4 or fields[0] != "FILE":
            raise SafetyError("Staging manifest entry malformed")
        rel, blob, size_text = fields[1:]
        path = Path(rel)
        if path.is_absolute() or not path.parts or str(path) != rel or rel == ".native-manifest" or any(p in ("", ".", "..") for p in path.parts) or "\\" in rel:
            raise SafetyError("Staging manifest path is not canonical")
        if rel in entries or len(blob) != 40 or any(c not in "0123456789abcdef" for c in blob):
            raise SafetyError("Staging manifest blob invalid or duplicated")
        if not size_text.isdecimal():
            raise SafetyError("Staging manifest size invalid")
        size = int(size_text)
        if size > 4 * 1024 * 1024:
            raise SafetyError("Staging blob exceeds per-file bound")
        total += size
        if total > 32 * 1024 * 1024:
            raise SafetyError("Staging tree exceeds total size bound")
        entries[rel] = (blob, size)
    if not entries or len(entries) > 160:
        raise SafetyError("Staging tree file count outside bounds")
    return entries


def mountpoint_paths():
    result = set()
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        if len(fields) < 6:
            raise SafetyError("Malformed mount table")
        value = fields[4]
        for encoded, decoded in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", chr(92))):
            value = value.replace(encoded, decoded)
        result.add(Path(value))
    return result


def assert_not_mountpoint(path: Path):
    if path in mountpoint_paths():
        raise SafetyError("Unexpected mountpoint in generated test inventory")


def _read_stage_manifest(root: Path, expected_commit: str | None, expected_tree: str | None):
    info = os.lstat(root)
    parent_info = os.lstat(root.parent)
    if (not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != 0
            or parent_info.st_gid != 0 or parent_info.st_mode & 0o022):
        raise SafetyError("Pinned staging parent is not root-controlled")
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_gid != 0
            or stat.S_IMODE(info.st_mode) != 0o755 or info.st_dev != parent_info.st_dev):
        raise SafetyError("Pinned staging root is not root-controlled or is a mount boundary")
    manifest = root / ".native-manifest"
    mi = os.lstat(manifest)
    if not stat.S_ISREG(mi.st_mode) or mi.st_uid != 0 or mi.st_gid != 0 or mi.st_nlink != 1 or mi.st_dev != info.st_dev or stat.S_IMODE(mi.st_mode) != 0o600:
        raise SafetyError("Staging manifest identity mismatch")
    entries = parse_stage_manifest(manifest.read_text(encoding="ascii"), expected_commit, expected_tree)
    mounts = mountpoint_paths()
    if root in mounts:
        raise SafetyError("Staging root is a mountpoint")
    expected_files = set(entries) | {".native-manifest"}
    expected_dirs = set()
    for rel in entries:
        parent = Path(rel).parent
        while str(parent) != ".":
            expected_dirs.add(str(parent))
            parent = parent.parent
    actual_files, actual_dirs = set(), set()
    for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
        base = Path(current)
        for name in dirs:
            item = base / name
            di = os.lstat(item)
            if item in mounts:
                raise SafetyError("Staged tree contains an unexpected mountpoint")
            if not stat.S_ISDIR(di.st_mode) or di.st_uid != 0 or di.st_gid != 0 or stat.S_IMODE(di.st_mode) != 0o755 or di.st_dev != info.st_dev:
                raise SafetyError("Unsafe directory in staged tree")
            actual_dirs.add(str(item.relative_to(root)))
        for name in files:
            item = base / name
            if item in mounts:
                raise SafetyError("Staged tree contains an unexpected file mountpoint")
            fi = os.lstat(item)
            if not stat.S_ISREG(fi.st_mode) or fi.st_uid != 0 or fi.st_gid != 0 or fi.st_nlink != 1 or fi.st_dev != info.st_dev:
                raise SafetyError("Unsafe file in staged tree")
            rel = str(item.relative_to(root))
            actual_files.add(rel)
            if rel == ".native-manifest":
                continue
            if rel not in entries or stat.S_IMODE(fi.st_mode) != 0o644:
                raise SafetyError("Unexpected staged file or mode")
            blob, size = entries[rel]
            if fi.st_size != size:
                raise SafetyError("Staged file size mismatch")
            validate_staged_type(fi.st_mode, "file")
            verify_git_blob_bytes(item.read_bytes(), blob, size)
    validate_stage_inventory(expected_files, actual_files, expected_dirs, actual_dirs)
    return entries, actual_dirs


def assert_bootstrap_lock():
    fd = os.open(LOCK, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise SafetyError("Bootstrap lock identity mismatch")
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        fcntl.flock(fd, fcntl.LOCK_UN)
        raise SafetyError("Bootstrap did not retain the exclusive lock")
    finally:
        os.close(fd)


def verify_staged_sources(script: Path):
    if script.resolve().parent != RUNNER_STAGE:
        raise SafetyError("Refusing to execute a runner outside root-controlled staging")
    assert_bootstrap_lock()
    runner_entries, _ = _read_stage_manifest(RUNNER_STAGE, None, None)
    runtime_entries, _ = _read_stage_manifest(STAGE, RUNTIME_COMMIT, RUNTIME_TREE)
    if set(runner_entries) != {"common.py", "rollback_runner.py", "sandbox_runner.py"}:
        raise SafetyError("Pinned runner payload is not the reviewed three-file set")
    required_runtime = {
        "deploy/install.py",
        "deploy/systemd/homelab-sentinel-oss.service",
        "deploy/systemd/homelab-sentinel-oss.timer",
        "deploy/systemd/homelab-sentinel-oss-helper.service",
        "deploy/systemd/homelab-sentinel-oss-helper.timer",
        "deploy/systemd/upload.conf.example",
        "sentinel/__init__.py", "sentinel/__main__.py", "sentinel/agent.py",
        "sentinel/checks.py", "sentinel/config.py", "sentinel/containers.py",
        "sentinel/health.py", "sentinel/helper.py", "sentinel/providers.py",
        "sentinel/transport.py",
    }
    if set(runtime_entries) != required_runtime:
        raise SafetyError("Pinned runtime payload contains missing or unexpected paths")


def remove_generated_tree(root: Path):
    if root == RUNNER_STAGE:
        entries, directories = _read_stage_manifest(root, None, None)
    elif root == STAGE:
        entries, directories = _read_stage_manifest(root, RUNTIME_COMMIT, RUNTIME_TREE)
    else:
        raise SafetyError("Refusing cleanup outside exact generated staging roots")
    manifest = root / ".native-manifest"
    # Validate the complete path set and all bytes before the first unlink.
    for rel in sorted(entries, key=lambda value: (value.count("/"), value), reverse=True):
        os.unlink(root / rel)
    os.unlink(manifest)
    for rel in sorted(directories, key=lambda value: (value.count("/"), value), reverse=True):
        os.rmdir(root / rel)
    os.rmdir(root)



def load_installer(stage: Path):
    spec = importlib.util.spec_from_file_location(
        "sentinel_native_acceptance_installer", stage / "deploy" / "install.py")
    if spec is None or spec.loader is None:
        raise SafetyError("Could not load pinned installer")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assert_initially_clean(installer):
    for path in (APP, ETC, RUNTIME, *(UNITS / name for name in UNIT_NAMES),
                 *(UNITS / (name + ".d") for name in UNIT_NAMES)):
        if os.path.lexists(path):
            raise SafetyError(f"Managed path is not absent: {path}")
    for name in UNIT_NAMES:
        if show(name, "LoadState") != "not-found":
            raise SafetyError(f"Unexpected pre-existing systemd unit: {name}")
    for name in UNIT_NAMES:
        for path in (Path("/run/systemd/system") / name,
                     Path("/run/systemd/system") / (name + ".d")):
            if os.path.lexists(path):
                raise SafetyError(f"Unexpected runtime systemd override: {path}")
    installer.preflight(True, source=STAGE)


def assert_file(path: Path, data: bytes, mode=0o644):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0:
        raise SafetyError(f"Unexpected file identity: {path}")
    if stat.S_IMODE(info.st_mode) != mode or path.read_bytes() != data:
        raise SafetyError(f"File content or mode mismatch: {path}")


def assert_absent(paths):
    for path in paths:
        if os.path.lexists(path):
            raise SafetyError(f"Expected managed path to be absent: {path}")


def assert_uninstalled(installer):
    assert_absent((APP, RUNTIME, *(UNITS / name for name in UNIT_NAMES),
                   *(UNITS / (name + ".d") for name in UNIT_NAMES)))
    installer.check_stopped_units({}, runner=installer.run)


def configure_synthetic_upload(installer):
    installer.upload_preflight(TEST_HOST)
    old = (ETC / "agent.toml").read_bytes()
    new = installer.upload_config(TEST_HOST, "https://acceptance.invalid")
    token = installer.token_bytes("0" * 64)
    dropin = installer.source_bytes(STAGE / "deploy/systemd/upload.conf.example")
    manifest = APP / installer.MANIFEST_NAME
    old_manifest = manifest.read_bytes()
    managed = installer.verified_inventory(old_manifest)
    managed[UNITS / (installer.SERVICE + ".d") / "10-upload.conf"] = dropin
    new_manifest = installer.manifest_bytes(managed)
    installer.configure_upload(old, new, token, dropin,
                               inventory=(manifest, old_manifest, new_manifest))
    installer.check_stopped_units(managed)
    return token


def uninstall_managed(installer):
    raw, old = installer.uninstall_preflight(TEST_HOST)
    installer.uninstall_installation(raw, old)
    assert_uninstalled(installer)


def retained_snapshot():
    result = {}
    root_info = os.lstat(ETC)
    mounts = mountpoint_paths()
    if ETC in mounts:
        raise SafetyError("Retained configuration root is a mountpoint")
    if not stat.S_ISDIR(root_info.st_mode):
        raise SafetyError("Retained configuration root is not a directory")
    for path in (ETC, *sorted(ETC.rglob("*"))):
        info = os.lstat(path)
        if path != ETC and path in mounts:
            raise SafetyError("Retained configuration contains a mountpoint")
        if info.st_dev != root_info.st_dev:
            raise SafetyError("Retained configuration contains a mount boundary")
        if stat.S_ISREG(info.st_mode):
            if info.st_nlink != 1:
                raise SafetyError("Retained file has multiple links")
            data = path.read_bytes()
            kind = "file"
        elif stat.S_ISDIR(info.st_mode):
            data = None
            kind = "dir"
        else:
            raise SafetyError("Unexpected retained configuration object")
        result[str(path.relative_to(ETC))] = (
            kind, data, info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode),
            info.st_dev, info.st_ino, info.st_nlink)
    return result


def compare_retained_snapshot(expected, actual, *, ignore_inode_paths=()):
    if set(expected) != set(actual):
        raise SafetyError("Retained configuration path inventory changed")
    ignored = set(ignore_inode_paths)
    for rel in expected:
        left, right = list(expected[rel]), list(actual[rel])
        if rel in ignored:
            left[6] = right[6]
        if left != right:
            raise SafetyError("Retained configuration bytes or metadata changed")
    return True


def remove_retained_config(expected, *, ignore_inode_paths=()):
    if not expected or not os.path.lexists(ETC):
        raise SafetyError("Retained configuration snapshot is missing")
    actual = retained_snapshot()
    compare_retained_snapshot(expected, actual, ignore_inode_paths=ignore_inode_paths)
    files = [ETC / rel for rel, value in expected.items() if value[0] == "file"]
    dirs = [ETC / rel for rel, value in expected.items() if value[0] == "dir"]
    for path in sorted(files, key=lambda p: len(p.parts), reverse=True):
        os.unlink(path)
    for path in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        os.rmdir(path)



