"""Shared safety and pinned-runtime helpers for native acceptance runners."""
from __future__ import annotations

import importlib.util
import hashlib
import json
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
LOCK = Path("/run/homelab-sentinel-native-acceptance.lock")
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


DIAGNOSTIC_STAGES = frozenset({
    "BOOTSTRAP", "PREPARE", "INSTALL", "LOCAL", "UPLOAD", "CLEANUP",
    "PARSER", "MANAGER", "START", "AUTH", "REPORT", "ACK",
    "INACTIVE", "PROBE", "TYPED_DBUS",
})
DIAGNOSTIC_CHECKS = frozenset({
    "BOOTSTRAP_ATTESTATION", "STAGED_SOURCE_VERIFY", "INSTALLER_LOAD",
    "INITIAL_STATE", "NETWORK_CONTROL", "PROBE_CREATE", "CANARY_CREATE",
    "HOST_TMP_CREATE", "INSTALL_PREFLIGHT", "INSTALL_PLAN", "INSTALL_WRITE",
    "UNIT_MANAGER_READBACK", "UNIT_POLICY", "CONFIG_WRITE", "LOCAL_SOURCE_ABSENT",
    "OVERRIDE_CREATE", "DAEMON_RELOAD", "OVERRIDE_READBACK", "EXECSTART_READBACK",
    "START_REQUEST", "LIVE_INVOCATION", "PEER_IDENTITY", "PROBE_FRAME",
    "PROBE_PAYLOAD", "REPORT_AUTHENTICATED", "ACK_SEND", "ACK_RECEIVE",
    "INACTIVE_SUCCESS", "OWNED_STOP", "RESULT_SOCKET_CLEANUP",
    "OVERRIDE_CLEANUP", "MANAGED_CLEANUP", "FIXTURE_CLEANUP",
    "STAGE_CLEANUP", "FINAL_STATE",
    "DBUS_UNIT_ID", "DBUS_LOADCREDENTIAL", "DBUS_LOADCREDENTIALENCRYPTED",
    "DBUS_IMPORTCREDENTIAL", "DBUS_SETCREDENTIAL",
    "DBUS_SETCREDENTIALENCRYPTED", "DBUS_RESPONSE_ENVELOPE",
    "DBUS_RESPONSE_SIGNATURE", "DBUS_RESPONSE_SHAPE",
    "PROBE_CHECK_LOCAL", "PROBE_CHECK_HELPER", "PROBE_CHECK_UPLOAD",
    "PROBE_CHECK_HELPER_UPLOAD", "DIAGNOSTIC_WRITE", "OTHER",
})
_DIAGNOSTIC_STAGE = "PREPARE"
_DIAGNOSTIC_CHECK = "OTHER"
_DIAGNOSTIC_SECONDARY = None


def set_diagnostic_context(stage: str, check: str):
    global _DIAGNOSTIC_STAGE, _DIAGNOSTIC_CHECK, _DIAGNOSTIC_SECONDARY
    if stage not in DIAGNOSTIC_STAGES or check not in DIAGNOSTIC_CHECKS:
        _DIAGNOSTIC_STAGE, _DIAGNOSTIC_CHECK = "PREPARE", "OTHER"
        _DIAGNOSTIC_SECONDARY = None
        raise SafetyError("Diagnostic context rejected an unapproved identifier")
    _DIAGNOSTIC_STAGE, _DIAGNOSTIC_CHECK = stage, check
    _DIAGNOSTIC_SECONDARY = None


def get_diagnostic_context():
    return _DIAGNOSTIC_STAGE, _DIAGNOSTIC_CHECK, _DIAGNOSTIC_SECONDARY


def set_secondary_diagnostic(stage: str, check: str):
    global _DIAGNOSTIC_SECONDARY
    if stage not in DIAGNOSTIC_STAGES or check not in DIAGNOSTIC_CHECKS:
        _DIAGNOSTIC_SECONDARY = ("CLEANUP", "OTHER")
    else:
        _DIAGNOSTIC_SECONDARY = (stage, check)


def _safe_failure_class(exc: BaseException) -> str:
    name = type(exc).__name__
    return name if name in {
        "SafetyError", "TimeoutExpired", "CalledProcessError", "OSError",
        "PermissionError", "FileNotFoundError", "ValueError", "TypeError",
        "JSONDecodeError", "AssertionError",
    } else "OTHER"



def attempt_owned_stops(targets, stopper):
    """Attempt every runner-owned stop independently; report safe failure classes."""
    errors = []
    for unit, pid, invocation in targets:
        if pid is None or invocation is None:
            continue
        try:
            stopper(unit, pid, invocation)
        except Exception as exc:
            errors.append((unit, type(exc).__name__))
    return errors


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


_CREDENTIAL_PROPERTIES = (
    ("LoadCredential", "a(ss)"),
    ("LoadCredentialEncrypted", "a(ss)"),
    ("ImportCredential", "as"),
    ("SetCredential", "a(say)"),
    ("SetCredentialEncrypted", "a(say)"),
)


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _credential_property(unit: str, interface: str, prop: str):
    if unit not in (UNIT_NAMES[0], UNIT_NAMES[2]):
        raise SafetyError("Credential query rejected an unapproved unit")
    escaped = unit.replace("-", "_2d").replace(".", "_2e")
    object_path = "/org/freedesktop/systemd1/unit/" + escaped
    args = [
        "/usr/bin/busctl", "--system", "--no-pager", "--json=short",
        "--timeout=5s", "get-property", "org.freedesktop.systemd1",
        object_path, interface, prop,
    ]
    try:
        result = subprocess.run(
            args, cwd="/", env=ENV, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise SafetyError("Typed systemd credential query failed") from None
    if result.returncode != 0:
        raise SafetyError("Typed systemd credential query failed")
    try:
        if len(result.stdout.encode("utf-8")) > 16384:
            raise ValueError("oversized JSON")
        value = json.loads(result.stdout, object_pairs_hook=_unique_json_object)
    except (UnicodeError, ValueError, TypeError):
        raise SafetyError("Typed systemd credential response is malformed") from None
    if type(value) is not dict or set(value) != {"type", "data"}:
        raise SafetyError("Typed systemd credential envelope is invalid")
    return value["type"], value["data"]


def credential_properties(unit: str) -> dict[str, tuple]:
    """Read credential properties through typed D-Bus; never expose values in diagnostics."""
    if unit not in (UNIT_NAMES[0], UNIT_NAMES[2]):
        raise SafetyError("Credential query rejected an unapproved unit")

    set_diagnostic_context("TYPED_DBUS", "DBUS_UNIT_ID")
    identity_type, identity_data = _credential_property(
        unit, "org.freedesktop.systemd1.Unit", "Id"
    )
    if identity_type != "s" or identity_data != unit:
        raise SafetyError("Typed systemd unit identity mismatch")

    result = {}
    for prop, expected_type in _CREDENTIAL_PROPERTIES:
        property_check = {
            "LoadCredential": "DBUS_LOADCREDENTIAL",
            "LoadCredentialEncrypted": "DBUS_LOADCREDENTIALENCRYPTED",
            "ImportCredential": "DBUS_IMPORTCREDENTIAL",
            "SetCredential": "DBUS_SETCREDENTIAL",
            "SetCredentialEncrypted": "DBUS_SETCREDENTIALENCRYPTED",
        }[prop]
        set_diagnostic_context("TYPED_DBUS", property_check)
        actual_type, data = _credential_property(
            unit, "org.freedesktop.systemd1.Service", prop
        )
        if actual_type != expected_type or type(data) is not list:
            raise SafetyError("Typed systemd credential signature mismatch")

        if expected_type == "a(ss)":
            pairs = []
            names = set()
            for pair in data:
                if (type(pair) is not list or len(pair) != 2
                        or type(pair[0]) is not str or not pair[0]
                        or type(pair[1]) is not str or not pair[1]
                        or "\x00" in pair[0] or "\x00" in pair[1]
                        or pair[0] in names):
                    raise SafetyError("Typed systemd credential pair is invalid")
                names.add(pair[0])
                pairs.append((pair[0], pair[1]))
            normalized = tuple(pairs)
        elif expected_type == "as":
            if any(type(item) is not str or "\x00" in item for item in data):
                raise SafetyError("Typed systemd credential list is invalid")
            normalized = tuple(data)
        else:
            pairs = []
            names = set()
            for pair in data:
                if (type(pair) is not list or len(pair) != 2
                        or type(pair[0]) is not str or not pair[0]
                        or "\x00" in pair[0] or pair[0] in names
                        or type(pair[1]) is not list
                        or any(type(byte) is not int or byte < 0 or byte > 255
                               for byte in pair[1])):
                    raise SafetyError("Typed systemd credential byte array is invalid")
                names.add(pair[0])
                pairs.append((pair[0], tuple(pair[1])))
            normalized = tuple(pairs)

        if prop != "LoadCredential" and normalized:
            raise SafetyError("Unexpected alternate systemd credential mechanism")
        result[prop] = normalized

    return result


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


def safe_read_regular(path: Path, *, expected_info=None, max_bytes=1024 * 1024) -> bytes:
    before = os.lstat(path)
    identity = (before.st_dev, before.st_ino, before.st_uid, before.st_gid,
                stat.S_IFMT(before.st_mode), stat.S_IMODE(before.st_mode),
                before.st_nlink, before.st_size)
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
            or before.st_size < 0 or before.st_size > max_bytes):
        raise SafetyError("File is not a bounded single-link regular file")
    if expected_info is not None:
        expected_identity = (expected_info.st_dev, expected_info.st_ino,
                             expected_info.st_uid, expected_info.st_gid,
                             stat.S_IFMT(expected_info.st_mode),
                             stat.S_IMODE(expected_info.st_mode),
                             expected_info.st_nlink, expected_info.st_size)
        if identity != expected_identity:
            raise SafetyError("File identity changed before safe read")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0))
    try:
        opened = os.fstat(fd)
        opened_identity = (opened.st_dev, opened.st_ino, opened.st_uid, opened.st_gid,
                           stat.S_IFMT(opened.st_mode), stat.S_IMODE(opened.st_mode),
                           opened.st_nlink, opened.st_size)
        if opened_identity != identity:
            raise SafetyError("Opened file identity differs from lstat")
        chunks, remaining = [], before.st_size
        while remaining:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                raise SafetyError("File shortened during safe read")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(fd, 1):
            raise SafetyError("File grew during safe read")
        after = os.fstat(fd)
        after_identity = (after.st_dev, after.st_ino, after.st_uid, after.st_gid,
                          stat.S_IFMT(after.st_mode), stat.S_IMODE(after.st_mode),
                          after.st_nlink, after.st_size)
        if after_identity != identity:
            raise SafetyError("File identity changed during safe read")
        return b"".join(chunks)
    finally:
        os.close(fd)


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


def write_safe_diagnostic(phase: str, exc: BaseException, *, directory: Path | None = None):
    stage, check, secondary = get_diagnostic_context()
    root = Path("/run/lock") if directory is None else directory
    path = root / f"homelab-sentinel-native-acceptance.{os.getpid()}.diagnostic"
    lines = [
        "result=HOLD",
        f"phase={phase if phase in ('rollback', 'sandbox') else 'native'}",
        f"stage_id={stage}",
        f"check_id={check}",
        f"failure_class={_safe_failure_class(exc)}",
        "host=test01",
    ]
    if secondary is not None:
        lines.extend((f"secondary_stage_id={secondary[0]}",
                      f"secondary_check_id={secondary[1]}"))
    payload = ("\n".join(lines) + "\n").encode("ascii")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600
                or (directory is None and (info.st_uid != 0 or info.st_gid != 0))):
            raise SafetyError("Diagnostic artifact identity mismatch")
        with os.fdopen(fd, "wb", closefd=False) as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        os.close(fd)
    return path


class UploadHelperSequence:
    EVENTS = ("upload-ready", "tcp-go", "helper-final", "helper-inactive",
              "upload-final", "upload-inactive")

    def __init__(self):
        self.index = 0

    def advance(self, event):
        if self.index >= len(self.EVENTS) or event != self.EVENTS[self.index]:
            expected = self.EVENTS[self.index] if self.index < len(self.EVENTS) else "complete"
            raise SafetyError("Upload/helper protocol order mismatch; expected " + expected)
        self.index += 1

    def complete(self):
        if self.index != len(self.EVENTS):
            raise SafetyError("Upload/helper protocol ended before both invocations completed")
        return True


def read_bounded_line(stream, maximum):
    raw = stream.readline(maximum + 1)
    if len(raw) > maximum or not raw.endswith(b"\n"):
        raise SafetyError("Bounded protocol frame is malformed")
    return raw


def tcp_nonce_gate(listener, nonce, timeout=5):
    listener.settimeout(timeout)
    conn, _ = listener.accept()
    with conn:
        conn.settimeout(timeout)
        with conn.makefile("rwb", buffering=0) as stream:
            received = read_bounded_line(stream, 128)
            if received != (nonce + "\n").encode("ascii"):
                raise SafetyError("Upload TCP nonce did not match this invocation")
            stream.write(("GO " + nonce + "\n").encode("ascii"))
    return True


def validate_operator_fixture_snapshot(snapshot):
    required = {".", "agent.toml", "write-token", "operator-fixture", "operator-fixture/note"}
    if set(snapshot) != required:
        raise SafetyError("Retained reinstall fixture inventory is not exact")
    root, fixture_dir, note = snapshot["."], snapshot["operator-fixture"], snapshot["operator-fixture/note"]
    owner = (os.geteuid(), os.getegid())
    if root[0] != "dir" or root[2:4] != owner or root[4] != 0o755:
        raise SafetyError("Retained configuration root identity mismatch")
    if fixture_dir[0] != "dir" or fixture_dir[2:4] != owner or fixture_dir[4] != 0o700:
        raise SafetyError("Retained operator fixture directory identity mismatch")
    if (note[0] != "file" or note[1] != b"synthetic retained operator data\n"
            or note[2:4] != owner or note[4] != 0o600 or note[7] != 1):
        raise SafetyError("Retained operator fixture bytes or metadata mismatch")
    config, token = snapshot["agent.toml"], snapshot["write-token"]
    if config[0] != "file" or config[2:4] != owner or config[4] != 0o644 or config[7] != 1:
        raise SafetyError("Retained configuration bytes or metadata invalid")
    if token[0] != "file" or token[2:4] != owner or token[4] != 0o600 or token[7] != 1:
        raise SafetyError("Retained upload credential metadata invalid")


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
    mounts = mountpoint_paths()
    if root in mounts:
        raise SafetyError("Staging root is a mountpoint")
    manifest = root / ".native-manifest"
    if manifest in mounts:
        raise SafetyError("Staging manifest is a mountpoint")
    mi = os.lstat(manifest)
    if not stat.S_ISREG(mi.st_mode) or mi.st_uid != 0 or mi.st_gid != 0 or mi.st_nlink != 1 or mi.st_dev != info.st_dev or stat.S_IMODE(mi.st_mode) != 0o600:
        raise SafetyError("Staging manifest identity mismatch")
    manifest_bytes = safe_read_regular(manifest, expected_info=mi, max_bytes=16384)
    try:
        manifest_text = manifest_bytes.decode("ascii")
    except UnicodeDecodeError:
        raise SafetyError("Staging manifest is not ASCII") from None
    entries = parse_stage_manifest(manifest_text, expected_commit, expected_tree)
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
            verify_git_blob_bytes(safe_read_regular(item, expected_info=fi, max_bytes=4 * 1024 * 1024), blob, size)
    validate_stage_inventory(expected_files, actual_files, expected_dirs, actual_dirs)
    return entries, actual_dirs


def assert_bootstrap_lock():
    if os.environ.get("SENTINEL_NATIVE_STAGE_VERIFIED") != "1":
        raise SafetyError("Root stager did not attest verified payload staging")
    try:
        inherited_fd = int(os.environ["SENTINEL_NATIVE_LOCK_FD"])
        inherited = os.fstat(inherited_fd)
        path_info = os.lstat(LOCK)
        probe_fd = os.open(LOCK, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except (KeyError, ValueError, OSError):
        raise SafetyError("Inherited bootstrap lock descriptor is unavailable") from None
    try:
        probe = os.fstat(probe_fd)
        identity = (inherited.st_dev, inherited.st_ino)
        if (not stat.S_ISREG(inherited.st_mode) or inherited.st_uid != 0
                or inherited.st_gid != 0 or inherited.st_nlink != 1
                or stat.S_IMODE(inherited.st_mode) != 0o600
                or identity != (path_info.st_dev, path_info.st_ino)
                or identity != (probe.st_dev, probe.st_ino)
                or not stat.S_ISREG(path_info.st_mode) or path_info.st_uid != 0
                or path_info.st_gid != 0 or path_info.st_nlink != 1
                or stat.S_IMODE(path_info.st_mode) != 0o600):
            raise SafetyError("Inherited bootstrap lock identity mismatch")
        import fcntl
        try:
            fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        fcntl.flock(probe_fd, fcntl.LOCK_UN)
        raise SafetyError("Root stager no longer holds the exclusive lock")
    finally:
        os.close(probe_fd)


def verify_staged_sources(script: Path):
    if script.resolve().parent != RUNNER_STAGE:
        raise SafetyError("Refusing to execute a runner outside root-controlled staging")
    assert_bootstrap_lock()
    runner_commit = os.environ.get("SENTINEL_NATIVE_RUNNER_COMMIT")
    runner_tree = os.environ.get("SENTINEL_NATIVE_RUNNER_TREE")
    if (not runner_commit or not runner_tree or len(runner_commit) != 40
            or len(runner_tree) != 40):
        raise SafetyError("Root stager did not provide immutable runner pins")
    runner_entries, _ = _read_stage_manifest(RUNNER_STAGE, runner_commit, runner_tree)
    runtime_entries, _ = _read_stage_manifest(STAGE, RUNTIME_COMMIT, RUNTIME_TREE)
    validate_manifest_entries(runner_entries, expected_stage_entries("runner"))
    validate_manifest_entries(runtime_entries, expected_stage_entries("runtime"))


def expected_stage_entries(kind: str):
    if kind == "runner":
        env_name = "SENTINEL_NATIVE_RUNNER_MANIFEST"
        commit = os.environ.get("SENTINEL_NATIVE_RUNNER_COMMIT")
        tree = os.environ.get("SENTINEL_NATIVE_RUNNER_TREE")
    elif kind == "runtime":
        env_name = "SENTINEL_NATIVE_RUNTIME_MANIFEST"
        commit, tree = RUNTIME_COMMIT, RUNTIME_TREE
    else:
        raise SafetyError("Unknown immutable staging manifest kind")
    raw = os.environ.get(env_name)
    if not raw or not commit or not tree:
        raise SafetyError("Root stager did not provide the original immutable blob manifest")
    return parse_stage_manifest(f"COMMIT\t{commit}\nTREE\t{tree}\n{raw}\n", commit, tree)


def validate_manifest_entries(actual, expected):
    if actual != expected:
        raise SafetyError("Staging manifest differs from the original embedded blob table")
    return True


def remove_generated_tree(root: Path):
    if root == RUNNER_STAGE:
        entries, directories = _read_stage_manifest(
            root, os.environ.get("SENTINEL_NATIVE_RUNNER_COMMIT"),
            os.environ.get("SENTINEL_NATIVE_RUNNER_TREE"))
        validate_manifest_entries(entries, expected_stage_entries("runner"))
    elif root == STAGE:
        entries, directories = _read_stage_manifest(root, RUNTIME_COMMIT, RUNTIME_TREE)
        validate_manifest_entries(entries, expected_stage_entries("runtime"))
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
    assert_not_mountpoint(path)
    info = os.lstat(path)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0
            or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != mode):
        raise SafetyError("Unexpected managed file identity")
    if safe_read_regular(path, expected_info=info, max_bytes=max(len(data), 1)) != data:
        raise SafetyError("Managed file content mismatch")


def assert_absent(paths):
    for path in paths:
        if os.path.lexists(path):
            raise SafetyError(f"Expected managed path to be absent: {path}")


def assert_uninstalled(installer):
    assert_absent((APP, RUNTIME, *(UNITS / name for name in UNIT_NAMES),
                   *(UNITS / (name + ".d") for name in UNIT_NAMES)))
    installer.check_stopped_units({}, runner=installer.run)


def configure_synthetic_upload(installer):
    set_diagnostic_context("UPLOAD", "CONFIG_WRITE")
    installer.upload_preflight(TEST_HOST)
    config = ETC / "agent.toml"
    config_info = os.lstat(config)
    if (not stat.S_ISREG(config_info.st_mode) or config_info.st_uid != 0
            or config_info.st_gid != 0 or config_info.st_nlink != 1
            or stat.S_IMODE(config_info.st_mode) != 0o644):
        raise SafetyError("Synthetic upload config source identity mismatch")
    old = safe_read_regular(config, expected_info=config_info, max_bytes=65536)
    new = installer.upload_config(TEST_HOST, "https://acceptance.invalid")
    token = installer.token_bytes("0" * 64)
    dropin_path = STAGE / "deploy/systemd/upload.conf.example"
    dropin_info = os.lstat(dropin_path)
    dropin = safe_read_regular(dropin_path, expected_info=dropin_info, max_bytes=4096)
    manifest = APP / installer.MANIFEST_NAME
    manifest_info = os.lstat(manifest)
    if (not stat.S_ISREG(manifest_info.st_mode) or manifest_info.st_uid != 0
            or manifest_info.st_gid != 0 or manifest_info.st_nlink != 1
            or stat.S_IMODE(manifest_info.st_mode) != 0o644):
        raise SafetyError("Synthetic upload manifest identity mismatch")
    old_manifest = safe_read_regular(manifest, expected_info=manifest_info, max_bytes=1024 * 1024)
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


def retained_snapshot(root: Path = ETC):
    root_info = os.lstat(root)
    mounts = mountpoint_paths()
    if (root in mounts or not stat.S_ISDIR(root_info.st_mode)
            or root_info.st_uid != os.geteuid() or root_info.st_gid != os.getegid()
            or stat.S_IMODE(root_info.st_mode) != 0o755):
        raise SafetyError("Retained configuration root is not an owned plain directory")
    result = {}
    for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
        base = Path(current)
        dirs.sort()
        files.sort()
        for name in list(dirs):
            path = base / name
            info = os.lstat(path)
            if (path in mounts or info.st_dev != root_info.st_dev
                    or not stat.S_ISDIR(info.st_mode)
                    or info.st_uid != os.geteuid() or info.st_gid != os.getegid()):
                dirs.remove(name)
                raise SafetyError("Retained configuration contains a mount, symlink or non-directory")
            result[str(path.relative_to(root))] = (
                "dir", None, info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode),
                info.st_dev, info.st_ino, info.st_nlink)
        for name in files:
            path = base / name
            info = os.lstat(path)
            if path in mounts or info.st_dev != root_info.st_dev:
                raise SafetyError("Retained configuration contains a mount boundary")
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.geteuid() or info.st_gid != os.getegid()):
                raise SafetyError("Unexpected retained configuration object")
            data = safe_read_regular(path, expected_info=info, max_bytes=1024 * 1024)
            result[str(path.relative_to(root))] = (
                "file", data, info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode),
                info.st_dev, info.st_ino, info.st_nlink)
    result["."] = ("dir", None, root_info.st_uid, root_info.st_gid,
                   stat.S_IMODE(root_info.st_mode), root_info.st_dev,
                   root_info.st_ino, root_info.st_nlink)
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


def remove_retained_config(expected, *, root: Path = ETC, ignore_inode_paths=()):
    if not expected or not os.path.lexists(root):
        raise SafetyError("Retained configuration snapshot is missing")
    actual = retained_snapshot(root)
    compare_retained_snapshot(expected, actual, ignore_inode_paths=ignore_inode_paths)
    files = [root / rel for rel, value in expected.items() if value[0] == "file"]
    dirs = [root / rel for rel, value in expected.items() if value[0] == "dir"]
    for path in sorted(files, key=lambda p: len(p.parts), reverse=True):
        os.unlink(path)
    for path in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        os.rmdir(path)



