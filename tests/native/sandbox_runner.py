#!/usr/bin/env python3
"""Active native systemd sandbox acceptance. Requires disposable test01."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import re
import shlex
import stat
import struct
import sys
import time

RUNNER_STAGE = Path("/opt/sentinel-alpha3-native-acceptance-runner")
if Path(__file__).resolve().parent != RUNNER_STAGE or os.geteuid() != 0:
    raise SystemExit("Use the unprivileged tests/native/bootstrap.sh launcher; refusing direct execution")
if (os.environ.get("SENTINEL_NATIVE_STAGE_VERIFIED") != "1"
        or "SENTINEL_NATIVE_LOCK_FD" not in os.environ
        or os.geteuid() != 0):
    raise SystemExit("Root stager attestation is missing; refusing runner import")
sys.path.insert(0, str(RUNNER_STAGE))

from common import (
    APP, ETC, STAGE, SafetyError, assert_initially_clean, assert_file, safe_read_regular, assert_not_mountpoint,
    configure_synthetic_upload, host_guard, load_installer, remove_generated_tree,
    remove_retained_config, retained_snapshot, systemctl, show, uninstall_managed,
    UploadHelperSequence, tcp_nonce_gate, validate_peer_payload, attempt_owned_stops,
    verify_staged_sources, write_safe_diagnostic, credential_properties,
    set_diagnostic_context, set_secondary_diagnostic, get_diagnostic_context,
)

PROBE_DIR = Path("/opt/sentinel-alpha3-native-probe")
PROBE = PROBE_DIR / "probe.py"
RECOVERY_DIR = Path("/opt/sentinel-native-recovery")
PROPERTY_KEYS = (
    "FragmentPath", "User", "Group", "DynamicUser", "PrivateNetwork",
    "RestrictAddressFamilies", "CapabilityBoundingSet", "AmbientCapabilities",
    "NoNewPrivileges", "ProtectSystem", "ProtectHome", "PrivateTmp",
    "PrivateDevices", "InaccessiblePaths", "LoadCredential", "RuntimeDirectory",
    "RuntimeDirectoryMode", "UMask", "MemoryDenyWriteExecute",
    "RestrictSUIDSGID", "RestrictNamespaces", "ProtectKernelTunables",
    "ProtectKernelModules", "ProtectKernelLogs", "ProtectControlGroups",
    "ProtectClock", "ProtectHostname", "ProtectProc", "DropInPaths",
)
EXPECTED = {
    "local": {
        "collector_dynamic_nonroot_identity", "unix_socketpair_positive",
        "ipv4_policy_denial", "ipv6_policy_denial", "private_network_namespace",
        "protected_file_read_positive", "protected_file_write_denied",
        "private_tmp_write_read_positive", "private_tmp_host_canary_hidden",
        "local_source_credential_absent",
    },
    "helper": {
        "helper_root_identity", "helper_empty_effective_capabilities",
        "helper_no_new_privileges", "unix_socketpair_positive",
        "ipv4_policy_denial", "ipv6_policy_denial", "private_network_namespace",
        "protected_file_read_positive", "protected_file_write_denied",
        "private_tmp_write_read_positive", "private_tmp_host_canary_hidden",
    },
    "upload": {
        "collector_dynamic_nonroot_identity", "unix_socketpair_positive",
        "upload_host_network_namespace", "upload_loopback_tcp_positive",
        "protected_file_read_positive", "protected_file_write_denied",
        "private_tmp_write_read_positive", "private_tmp_host_canary_hidden",
        "systemd_credential_reader_positive", "upload_source_credential_denied",
    },
    "helper-upload": {
        "helper_root_identity", "helper_empty_effective_capabilities",
        "helper_no_new_privileges", "unix_socketpair_positive",
        "ipv4_policy_denial", "ipv6_policy_denial", "private_network_namespace",
        "protected_file_read_positive", "protected_file_write_denied",
        "private_tmp_write_read_positive", "private_tmp_host_canary_hidden",
        "helper_source_credential_denied", "helper_loaded_credential_denied",
    },
}

PROBE_SOURCE = r'''import argparse
import errno
import json
import os
from pathlib import Path
import socket
import tempfile
import sys

p = argparse.ArgumentParser()
p.add_argument("--role", required=True)
p.add_argument("--canary", required=True)
p.add_argument("--host-tmp-canary", required=True)
p.add_argument("--host-net-inode", required=True, type=int)
p.add_argument("--result-socket", required=True)
p.add_argument("--nonce", required=True)
p.add_argument("--tcp-port", type=int)
a = p.parse_args()
role = a.role
checks = []

def require(condition, name):
    if not condition:
        raise RuntimeError("probe check failed: " + name)
    checks.append(name)

def denied_socket(family, name):
    try:
        s = socket.socket(family, socket.SOCK_STREAM)
    except OSError as exc:
        require(exc.errno == errno.EAFNOSUPPORT, name + "_policy_denial")
    else:
        s.close()
        raise RuntimeError("probe check failed: " + name + "_unexpectedly_allowed")

def denied_open(path, name):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        require(exc.errno == errno.EACCES, name + "_denied")
    else:
        os.close(fd)
        raise RuntimeError("probe check failed: " + name + "_unexpectedly_readable")

uid = os.geteuid()
if role in ("helper", "helper-upload"):
    require(uid == 0, "helper_root_identity")
    status = Path("/proc/self/status").read_text()
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    require(int(fields["CapEff"].strip(), 16) == 0, "helper_empty_effective_capabilities")
    require(fields["NoNewPrivs"].strip() == "1", "helper_no_new_privileges")
else:
    require(uid != 0, "collector_dynamic_nonroot_identity")

sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
sock[0].sendall(b"unix-control")
require(sock[1].recv(32) == b"unix-control", "unix_socketpair_positive")
sock[0].close()
sock[1].close()

if role in ("local", "helper", "helper-upload"):
    denied_socket(socket.AF_INET, "ipv4")
    denied_socket(socket.AF_INET6, "ipv6")
    require(os.stat("/proc/self/ns/net").st_ino != a.host_net_inode,
            "private_network_namespace")
else:
    require(os.stat("/proc/self/ns/net").st_ino == a.host_net_inode,
            "upload_host_network_namespace")

canary = Path(a.canary)
require(canary.read_bytes() == b"native-sandbox-canary\n", "protected_file_read_positive")
try:
    fd = os.open(canary, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
except OSError as exc:
    require(exc.errno == errno.EROFS, "protected_file_write_denied")
else:
    os.close(fd)
    raise RuntimeError("probe check failed: protected_file_write_allowed")

host_tmp = Path(a.host_tmp_canary)
try:
    host_tmp.read_bytes()
except OSError as exc:
    require(exc.errno == errno.ENOENT, "private_tmp_host_canary_hidden")
else:
    raise RuntimeError("probe check failed: host /tmp canary visible inside PrivateTmp")

fd, temp = tempfile.mkstemp(prefix="sentinel-native-", dir="/tmp")
try:
    os.write(fd, b"private-tmp")
    os.close(fd)
    require(Path(temp).read_bytes() == b"private-tmp", "private_tmp_write_read_positive")
finally:
    try:
        os.unlink(temp)
    except FileNotFoundError:
        pass

if role == "local":
    require(not os.path.lexists("/etc/homelab-sentinel-oss/write-token"),
            "local_source_credential_absent")
elif role == "upload":
    sys.path.insert(0, "/opt/homelab-sentinel-oss")
    from sentinel.transport import read_token, SYSTEMD_TOKEN
    token = read_token(SYSTEMD_TOKEN)
    require(bool(token), "systemd_credential_reader_positive")
    denied_open("/etc/homelab-sentinel-oss/write-token", "upload_source_credential")
elif role == "helper-upload":
    denied_open("/etc/homelab-sentinel-oss/write-token", "helper_source_credential")
    denied_open("/run/credentials/homelab-sentinel-oss.service/write_token",
                "helper_loaded_credential")

def report(phase, payload=None):
    value = {
        "role": role, "phase": phase, "nonce": a.nonce,
        "pid": os.getpid(), "uid": os.geteuid(),
        "invocation_id": os.environ.get("INVOCATION_ID", ""),
        "cgroup": next((line.split(":", 2)[2] for line in Path("/proc/self/cgroup").read_text().splitlines()
                        if line.startswith("0::")), ""),
        "checks": list(checks),
    }
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(a.result_socket)
    stream = sock.makefile("rwb", buffering=0)
    stream.write(json.dumps(value, separators=(",", ":")).encode() + b"\n")
    ack = json.loads(stream.readline(4096))
    if ack.get("ack") != a.nonce:
        raise RuntimeError("probe acknowledgement mismatch")
    if payload is not None:
        return ack.get("token")
    stream.close()
    sock.close()
    return None

if role == "upload":
    expected = report("ready", payload=True)
    if not isinstance(expected, str) or token != expected:
        raise RuntimeError("credential reader value did not match synthetic control")
    if a.tcp_port is None:
        raise RuntimeError("upload loopback control missing")
    with socket.create_connection(("127.0.0.1", a.tcp_port), timeout=20) as conn:
        stream = conn.makefile("rwb", buffering=0)
        stream.write((a.nonce + "\n").encode())
        if stream.readline(128) != ("GO " + a.nonce + "\n").encode():
            raise RuntimeError("upload TCP nonce acknowledgement mismatch")
        stream.close()
    checks.append("upload_loopback_tcp_positive")
    report("final")
else:
    report("final")
'''

def unit_properties(unit):
    values = {key: show(unit, key) for key in PROPERTY_KEYS if key != "LoadCredential"}
    values.update(credential_properties(unit))
    return values


def security_properties(values):
    return {key: value for key, value in values.items() if key != "DropInPaths"}


def assert_override_only(unit, baseline, override):
    current = unit_properties(unit)
    if security_properties(current) != security_properties(baseline):
        raise SafetyError("Temporary probe changed an installed unit security property")
    expected = set(baseline["DropInPaths"].split()) | {str(override)}
    if set(current["DropInPaths"].split()) != expected or show(unit, "NeedDaemonReload") != "no":
        raise SafetyError("Unexpected loaded drop-in set or pending daemon reload")


def assert_loaded_probe(unit, expected_argv, override):
    set_diagnostic_context("MANAGER", "EXECSTART_READBACK")
    if show(unit, "LoadState") != "loaded" or show(unit, "NeedDaemonReload") != "no":
        raise SafetyError("Probe unit is not loaded from the current manager configuration")
    if show(unit, "FragmentPath") != str(Path("/etc/systemd/system") / unit):
        raise SafetyError("Probe unit fragment path is not the expected installed unit")
    raw = show(unit, "ExecStart")
    matches = re.findall(r"argv\[\]=(.*?)(?: ;| \})", raw)
    if len(matches) != 1 or shlex.split(matches[0]) != expected_argv:
        raise SafetyError("Effective ExecStart argv differs from the exact staged probe command")
    if show(unit, "Type") != "oneshot" or show(unit, "ActiveState") != "inactive":
        raise SafetyError("Unexpected unit type or state before native probe")


def assert_timers_disabled(installer):
    for name in (installer.TIMER, installer.HELPER_TIMER):
        if show(name, "ActiveState") != "inactive" or show(name, "UnitFileState") != "disabled":
            raise SafetyError("A Sentinel timer is active or enabled")


def create_probe():
    if os.path.lexists(PROBE_DIR) or os.path.lexists(RECOVERY_DIR):
        raise SafetyError("Native probe or synthetic recovery path already exists")
    PROBE_DIR.mkdir(mode=0o755)
    os.chmod(PROBE_DIR, 0o755)
    fd = os.open(PROBE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(PROBE_SOURCE)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(PROBE, 0o644)
    RECOVERY_DIR.mkdir(mode=0o755)
    os.chmod(RECOVERY_DIR, 0o755)
    pi, di = os.lstat(PROBE), os.lstat(PROBE_DIR)
    ri = os.lstat(RECOVERY_DIR)
    return ((pi.st_dev, pi.st_ino, pi.st_uid, pi.st_gid, stat.S_IMODE(pi.st_mode), pi.st_nlink,
                     safe_read_regular(PROBE, expected_info=pi, max_bytes=65536)),
            (di.st_dev, di.st_ino, di.st_uid, di.st_gid, stat.S_IMODE(di.st_mode), di.st_nlink),
            (ri.st_dev, ri.st_ino, ri.st_uid, ri.st_gid, stat.S_IMODE(ri.st_mode), ri.st_nlink))


def enable_synthetic_helper(expected_original):
    cfg = ETC / "agent.toml"
    assert_not_mountpoint(ETC)
    assert_not_mountpoint(cfg)
    parent_info = os.lstat(ETC)
    original_info = os.lstat(cfg)
    if (not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != 0
            or parent_info.st_gid != 0 or stat.S_IMODE(parent_info.st_mode) != 0o755
            or not stat.S_ISREG(original_info.st_mode) or original_info.st_uid != 0
            or original_info.st_gid != 0 or original_info.st_nlink != 1
            or stat.S_IMODE(original_info.st_mode) != 0o644):
        raise SafetyError("Synthetic helper config source identity mismatch")
    original = safe_read_regular(cfg, expected_info=original_info, max_bytes=65536)
    if original != expected_original:
        raise SafetyError("Synthetic helper config source bytes changed")
    extra = (
        '\n[recovery]\n'
        'enabled = true\n'
        'source_host = "acceptance-source"\n'
        f'state_directory = "{RECOVERY_DIR}"\n'
        'backup_service = "sentinel-acceptance-backup.service"\n'
        'backup_timer = "sentinel-acceptance-backup.timer"\n'
    ).encode("ascii")
    temporary = ETC / (".agent.toml.native-acceptance-" + secrets.token_hex(12))
    replacement_bytes = original + extra
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    temp_identity = None
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(replacement_bytes)
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), 0o644)
        temp_info = os.lstat(temporary)
        temp_identity = (temp_info.st_dev, temp_info.st_ino, temp_info.st_uid,
                         temp_info.st_gid, temp_info.st_nlink, stat.S_IMODE(temp_info.st_mode))
        if (not stat.S_ISREG(temp_info.st_mode) or temp_identity[2:] != (0, 0, 1, 0o644)
                or safe_read_regular(temporary, expected_info=temp_info, max_bytes=65536) != replacement_bytes):
            raise SafetyError("Synthetic helper temporary config identity mismatch")
        current_parent = os.lstat(ETC)
        current_source = os.lstat(cfg)
        if ((current_parent.st_dev, current_parent.st_ino) != (parent_info.st_dev, parent_info.st_ino)
                or (current_source.st_dev, current_source.st_ino) != (original_info.st_dev, original_info.st_ino)
                or safe_read_regular(cfg, expected_info=current_source, max_bytes=65536) != original):
            raise SafetyError("Synthetic helper config changed before atomic replacement")
        os.replace(temporary, cfg)
        assert_file(cfg, replacement_bytes, 0o644)
    except BaseException:
        if temp_identity is not None and os.path.lexists(temporary):
            ti = os.lstat(temporary)
            current_identity = (ti.st_dev, ti.st_ino, ti.st_uid, ti.st_gid,
                                ti.st_nlink, stat.S_IMODE(ti.st_mode))
            if (stat.S_ISREG(ti.st_mode) and current_identity == temp_identity
                    and safe_read_regular(temporary, expected_info=ti, max_bytes=65536) == replacement_bytes):
                os.unlink(temporary)
        raise


def create_canary():
    directory = Path("/etc") / ("sentinel-native-" + secrets.token_hex(8))
    if os.path.lexists(directory):
        raise SafetyError("Canary path collision")
    directory.mkdir(mode=0o755)
    os.chmod(directory, 0o755)
    file = directory / "canary"
    fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o666)
    with os.fdopen(fd, "wb") as stream:
        stream.write(b"native-sandbox-canary\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(file, 0o666)
    # Positive host-side open control: O_WRONLY without O_TRUNC changes no bytes.
    before = file.read_bytes()
    fd = os.open(file, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
    os.close(fd)
    if file.read_bytes() != before:
        raise SafetyError("Host canary control changed file content")
    info = os.lstat(file)
    di = os.lstat(directory)
    return directory, file, ((info.st_dev, info.st_ino, info.st_uid, info.st_gid,
                             stat.S_IMODE(info.st_mode), info.st_nlink, before),
                             (di.st_dev, di.st_ino, di.st_uid, di.st_gid, stat.S_IMODE(di.st_mode), di.st_nlink))


def create_host_tmp_canary():
    path = Path("/tmp") / ("sentinel-host-tmp-" + secrets.token_hex(8))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "wb") as stream:
        stream.write(b"host-private-tmp-control\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(path, 0o644)
    info = os.lstat(path)
    return path, (info.st_dev, info.st_ino, info.st_uid, info.st_gid,
                  stat.S_IMODE(info.st_mode), info.st_nlink, safe_read_regular(path, expected_info=info, max_bytes=256))


def assert_host_tmp_control(record):
    path, expected = record
    assert_not_mountpoint(path)
    info = os.lstat(path)
    metadata = (info.st_dev, info.st_ino, info.st_uid, info.st_gid,
                stat.S_IMODE(info.st_mode), info.st_nlink)
    if not stat.S_ISREG(info.st_mode) or metadata != expected[:6]:
        raise SafetyError("Host PrivateTmp positive control identity changed")
    actual = metadata + (safe_read_regular(path, expected_info=info, max_bytes=256),)
    if actual != expected:
        raise SafetyError("Host PrivateTmp positive control is absent or changed")


def assert_local_source_absent(installer, files):
    config = ETC / "agent.toml"
    expected = files[config]
    di = os.lstat(ETC)
    if not stat.S_ISDIR(di.st_mode) or di.st_uid != 0 or di.st_gid != 0 or stat.S_IMODE(di.st_mode) != 0o755:
        raise SafetyError("Local configuration directory identity mismatch")
    if set(ETC.iterdir()) != {config}:
        raise SafetyError("Local-only configuration unexpectedly contains credentials or extra paths")
    assert_file(config, expected, 0o644)
    if os.path.lexists(ETC / "write-token"):
        raise SafetyError("Local-only source credential unexpectedly exists")


def host_network_controls():
    for family in (socket.AF_INET, socket.AF_INET6):
        probe = socket.socket(family, socket.SOCK_STREAM)
        probe.close()


def result_listener():
    path = Path("/run") / ("sentinel-native-" + secrets.token_hex(12) + ".sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o666)
    server.listen(4)
    server.settimeout(80)
    info = os.lstat(path)
    snapshot = (info.st_dev, info.st_ino, info.st_uid, info.st_gid,
                stat.S_IMODE(info.st_mode), info.st_nlink)
    return server, path, snapshot


def remove_result_socket(server, path, snapshot):
    set_diagnostic_context("CLEANUP", "RESULT_SOCKET_CLEANUP")
    server.close()
    assert_not_mountpoint(path)
    info = os.lstat(path)
    current = (info.st_dev, info.st_ino, info.st_uid, info.st_gid,
               stat.S_IMODE(info.st_mode), info.st_nlink)
    if not stat.S_ISSOCK(info.st_mode) or current != snapshot:
        raise SafetyError("Result socket identity changed; preserving evidence")
    os.unlink(path)


def result_listener_pair():
    first = result_listener()
    try:
        second = result_listener()
    except BaseException:
        remove_result_socket(*first)
        raise
    return first, second


def install_override(unit, role, nonce, args):
    set_diagnostic_context("START", "OVERRIDE_CREATE")
    directory = Path("/run/systemd/system") / (unit + ".d")
    if os.path.lexists(directory):
        raise SafetyError("Unexpected runtime unit drop-in directory")
    directory.mkdir(mode=0o755)
    os.chmod(directory, 0o755)
    path = directory / "90-native-acceptance.conf"
    command = ["/usr/bin/python3", "-I", "-B", str(PROBE), *args,
               "--role", role, "--nonce", nonce]
    if any(any(c.isspace() for c in item) or "%" in item for item in command):
        raise SafetyError("Unsafe generated systemd probe argument")
    content = "[Service]\nExecStart=\nExecStart=" + " ".join(command) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(path, 0o644)
    return path, (os.lstat(directory).st_dev, os.lstat(directory).st_ino,
                  os.lstat(path).st_dev, os.lstat(path).st_ino, path.read_bytes()), command


def current_invocation(unit):
    pid = int(show(unit, "MainPID") or "0")
    invocation = show(unit, "InvocationID")
    cgroup = show(unit, "ControlGroup")
    state = show(unit, "ActiveState")
    substate = show(unit, "SubState")
    if pid <= 0 or state not in ("activating", "active") or substate != "start" or not invocation or not cgroup:
        raise SafetyError("Systemd did not expose a live oneshot invocation")
    return pid, invocation, cgroup


def wait_live_invocation(unit, timeout=75):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if show(unit, "ActiveState") in ("activating", "active"):
            try:
                return current_invocation(unit)
            except SafetyError:
                pass
        time.sleep(0.1)
    raise SafetyError("Timed out waiting for the started unit invocation")


def proc_identity(pid):
    status = Path(f"/proc/{pid}/status").read_text()
    uid_line = next(line for line in status.splitlines() if line.startswith("Uid:"))
    uid = int(uid_line.split()[2])
    cgroup_line = next((line for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines()
                        if line.startswith("0::")), None)
    if cgroup_line is None:
        raise SafetyError("Process has no unified cgroup identity")
    cgroup = cgroup_line.split(":", 2)[2]
    environ = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    invocation = next((item.split(b"=", 1)[1].decode() for item in environ
                       if item.startswith(b"INVOCATION_ID=")), "")
    return uid, cgroup, invocation


def proc_effective_gid(pid):
    status = Path(f"/proc/{pid}/status").read_text()
    gid_line = next(line for line in status.splitlines() if line.startswith("Gid:"))
    return int(gid_line.split()[2])


def authenticate_report(server, unit, role, nonce, phase, expected_checks, expected_pid=None, expected_invocation=None):
    set_diagnostic_context("AUTH", "PEER_IDENTITY")
    conn, _ = server.accept()
    conn.settimeout(20)
    try:
        peer_pid, peer_uid, peer_gid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if expected_pid is not None and peer_pid != expected_pid:
            raise SafetyError("Probe peer PID does not match the live systemd MainPID")
        if show(unit, "MainPID") != str(peer_pid):
            raise SafetyError("Probe peer is not the unit's current MainPID")
        invocation = show(unit, "InvocationID")
        cgroup = show(unit, "ControlGroup")
        if expected_invocation is not None and invocation != expected_invocation:
            raise SafetyError("Systemd invocation changed during probe")
        if show(unit, "ActiveState") not in ("activating", "active") or show(unit, "SubState") != "start":
            raise SafetyError("Probe unit is not in its expected live oneshot state")
        proc_uid, proc_cgroup, proc_invocation = proc_identity(peer_pid)
        proc_gid = proc_effective_gid(peer_pid)
        if (peer_uid != proc_uid or peer_gid != proc_gid
                or proc_cgroup != cgroup or proc_invocation != invocation):
            raise SafetyError("Probe peer credentials, cgroup or invocation do not match systemd")
        set_diagnostic_context("PARSER", "PROBE_FRAME")
        raw = conn.makefile("rb").readline(8193)
        if len(raw) > 8192 or not raw.endswith(b"\n"):
            raise SafetyError("Probe report framing invalid")
        report = json.loads(raw)
        probe_check = {
            "local": "PROBE_CHECK_LOCAL",
            "helper": "PROBE_CHECK_HELPER",
            "upload": "PROBE_CHECK_UPLOAD",
            "helper-upload": "PROBE_CHECK_HELPER_UPLOAD",
        }[role]
        set_diagnostic_context("PROBE", probe_check)
        validate_peer_payload(
            report, role=role, phase=phase, nonce=nonce, pid=peer_pid,
            uid=peer_uid, invocation=invocation, cgroup=cgroup,
            checks=expected_checks)
        if show(unit, "MainPID") != str(peer_pid) or show(unit, "InvocationID") != invocation:
            raise SafetyError("Systemd invocation changed while authenticating probe report")
        uid_after, cgroup_after, invocation_after = proc_identity(peer_pid)
        gid_after = proc_effective_gid(peer_pid)
        if ((uid_after, gid_after, cgroup_after, invocation_after)
                != (proc_uid, proc_gid, proc_cgroup, proc_invocation)):
            raise SafetyError("Probe process identity changed while authenticating report")
        if peer_gid != 0 and role.startswith("helper"):
            raise SafetyError("Helper probe peer group identity mismatch")
        set_diagnostic_context("REPORT", "REPORT_AUTHENTICATED")
        return conn, report, peer_pid, invocation, cgroup
    except BaseException:
        conn.close()
        raise


def send_ack(conn, nonce, token=None):
    response = {"ack": nonce}
    if token is not None:
        response["token"] = token
    conn.sendall(json.dumps(response, separators=(",", ":")).encode() + b"\n")


class UnitReferences:
    """One private sender; keep referenced unit state through authenticated exit/owned stop."""

    manager_interface = "org.freedesktop.systemd1.Manager"
    manager_path = "/org/freedesktop/systemd1"
    allowed = frozenset(("homelab-sentinel-oss.service", "homelab-sentinel-oss-helper.service"))

    def __init__(self):
        self.bus = None
        self.units = []

    def __enter__(self):
        # Never use the environment-selected default system bus in a privileged test.
        from dbus.bus import BusConnection
        self.bus = BusConnection("unix:path=/run/dbus/system_bus_socket")
        try:
            def broker(method, name):
                return self.bus.call_blocking("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                              "org.freedesktop.DBus", method, "s", (name,), timeout=3)
            self.owner = broker("GetNameOwner", "org.freedesktop.systemd1")
            self.sender = self.bus.get_unique_name()
            if (not self.owner.startswith(":") or not self.sender.startswith(":")
                    or broker("GetConnectionUnixProcessID", self.owner) != 1):
                raise SafetyError("Expected the system manager on the local system bus")
            return self
        except BaseException:
            try:
                self.bus.close()
            except BaseException:
                set_secondary_diagnostic("CLEANUP", "OTHER")
            self.bus = None
            raise

    def manager(self, method, unit):
        return self.bus.call_blocking(self.owner, self.manager_path, self.manager_interface,
                                      method, "s", (unit,), timeout=3)

    def hold(self, *units):
        if (not units or len(set(units)) != len(units)
                or set(units) - self.allowed or set(units).intersection(self.units)):
            raise SafetyError("Invalid unit reference request")
        for unit in units:
            self.manager("RefUnit", unit)
            self.units.append(unit)
            path = self.manager("GetUnit", unit)
            def get(name):
                return self.bus.call_blocking(self.owner, path, "org.freedesktop.DBus.Properties",
                                              "Get", "ss", ("org.freedesktop.systemd1.Unit", name), timeout=3)
            if get("Id") != unit or self.sender not in get("Refs"):
                raise SafetyError("Unit reference not held by this bus connection")

    def __exit__(self, kind, value, traceback):
        failed = False
        for unit in reversed(self.units):
            try:
                self.manager("UnrefUnit", unit)
            except BaseException:
                failed = True
        try:
            # Disconnect also releases any ref acquired by an ambiguous timed-out call.
            self.bus.close()
        except BaseException:
            failed = True
        if failed:
            if kind is None:
                set_diagnostic_context("CLEANUP", "OTHER")
                raise SafetyError("Could not release the private systemd unit references")
            if get_diagnostic_context()[2] is None:
                set_secondary_diagnostic("CLEANUP", "OTHER")
        return False


_EXIT_FIELDS = (
    "Id", "Refs", "InvocationID", "ActiveState", "SubState", "MainPID", "Result",
    "ExecMainPID", "ExecMainCode", "ExecMainStatus", "ExecMainStartTimestampMonotonic",
    "ExecMainExitTimestampMonotonic", "InactiveEnterTimestampMonotonic",
)


def wait_inactive_success(refs, unit, pid, invocation, timeout=80):
    set_diagnostic_context("INACTIVE", "INACTIVE_SUCCESS")
    if (unit not in refs.units or type(pid) is not int or pid <= 0
            or not isinstance(invocation, str) or not re.fullmatch(r"[0-9a-f]{32}", invocation)
            or invocation == "0" * 32):
        raise SafetyError("Missing authenticated execution identity or unit reference")
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        # systemd 255 systemctl show_one() prints selected fields from ONE GetAll reply.
        # Refs, invocation, Unit and Service properties thus describe the same instant;
        # never combine status defaults from a newly loaded object with an earlier ID.
        result = systemctl("show", "--all", "--property=" + ",".join(_EXIT_FIELDS),
                           unit, timeout=min(remaining, 5))
        fields = {}
        for row in result.stdout.splitlines():
            key, sep, val = row.partition("=")
            if not sep or key not in _EXIT_FIELDS or key in fields:
                raise SafetyError("Unexpected systemd completion property")
            fields[key] = val
        if (fields.keys() != set(_EXIT_FIELDS) or fields["Id"] != unit
                or refs.sender not in fields["Refs"].split() or not refs.bus.get_is_connected()
                or fields["InvocationID"] != invocation):
            raise SafetyError("Completion snapshot has wrong unit, sender or invocation")
        state = fields["ActiveState"]
        if state == "inactive":
            if not (fields["SubState"] == "dead" and fields["MainPID"] == "0"
                    and fields["ExecMainPID"] == str(pid) and fields["Result"] == "success"
                    and fields["ExecMainCode"] == "1" and fields["ExecMainStatus"] == "0"):
                raise SafetyError("Unit invocation did not exit normally with success")
            times = [fields[k] for k in ("ExecMainStartTimestampMonotonic",
                     "ExecMainExitTimestampMonotonic", "InactiveEnterTimestampMonotonic")]
            if (not all(re.fullmatch(r"[1-9][0-9]{0,19}", t) for t in times)
                    or not int(times[0]) <= int(times[1]) <= int(times[2])):
                raise SafetyError("Unit completion timestamps are absent or inconsistent")
            if time.monotonic() >= deadline:
                raise SafetyError("Unit completion snapshot exceeded the bounded deadline")
            return
        if state not in ("activating", "active", "deactivating") or fields["MainPID"] not in ("0", str(pid)):
            raise SafetyError("Probe failed or its MainPID changed")
        time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    raise SafetyError("Unit did not become inactive within the bounded wait")


def stop_own_invocation(unit, pid, invocation):
    set_diagnostic_context("CLEANUP", "OWNED_STOP")
    current_pid = show(unit, "MainPID")
    current_invocation = show(unit, "InvocationID")
    state = show(unit, "ActiveState")
    if current_invocation == invocation and current_pid == "0" and state == "inactive":
        return False
    if current_pid == str(pid) and current_invocation == invocation and state in ("activating", "active"):
        systemctl("stop", unit, timeout=10)
        if (show(unit, "MainPID") != "0" or show(unit, "InvocationID") != invocation
                or show(unit, "ActiveState") != "inactive"):
            raise SafetyError("Could not stop the exact started probe invocation")
        return True
    raise SafetyError("Refusing to stop a unit whose invocation identity changed")


def assert_timer_baseline(installer):
    for name in (installer.TIMER, installer.HELPER_TIMER):
        if show(name, "ActiveState") != "inactive" or show(name, "UnitFileState") != "disabled":
            raise SafetyError("A Sentinel timer is active or enabled")


def run_oneshot(unit, role, canary, host_tmp_record, host_inode, baseline):
    with UnitReferences() as refs:
        return _run_oneshot(refs, unit, role, canary, host_tmp_record, host_inode, baseline)


def _run_oneshot(refs, unit, role, canary, host_tmp_record, host_inode, baseline):
    host_tmp, host_tmp_snapshot = host_tmp_record
    server, socket_path, socket_snapshot = result_listener()
    nonce = secrets.token_hex(24)
    args = ["--canary", str(canary), "--host-tmp-canary", str(host_tmp),
            "--host-net-inode", str(host_inode), "--result-socket", str(socket_path)]
    override = override_snapshot = expected_argv = None
    pid = invocation = None
    primary_context = None
    try:
        set_diagnostic_context("START", "OVERRIDE_CREATE")
        override, override_snapshot, expected_argv = install_override(unit, role, nonce, args)
        set_diagnostic_context("MANAGER", "DAEMON_RELOAD")
        systemctl("daemon-reload")
        set_diagnostic_context("MANAGER", "OVERRIDE_READBACK")
        assert_override_only(unit, baseline, override)
        assert_loaded_probe(unit, expected_argv, override)
        assert_host_tmp_control(host_tmp_record)
        set_diagnostic_context("START", "START_REQUEST")
        refs.hold(unit)
        systemctl("start", "--no-block", unit, timeout=5)
        set_diagnostic_context("START", "LIVE_INVOCATION")
        pid, invocation, _ = wait_live_invocation(unit)
        conn, report, _, _, _ = authenticate_report(server, unit, role, nonce, "final", EXPECTED[role], pid, invocation)
        set_diagnostic_context("ACK", "ACK_SEND")
        send_ack(conn, nonce)
        conn.close()
        wait_inactive_success(refs, unit, pid, invocation)
        assert_host_tmp_control(host_tmp_record)
        return override, override_snapshot
    except BaseException:
        primary = sys.exc_info()[1]
        primary_context = get_diagnostic_context()[:2]
        if pid is not None and invocation is not None:
            try:
                stop_own_invocation(unit, pid, invocation)
            except BaseException:
                set_secondary_diagnostic("CLEANUP", "OWNED_STOP")
        raise primary
    finally:
        active_error = sys.exc_info()[0] is not None
        try:
            remove_result_socket(server, socket_path, socket_snapshot)
        except BaseException:
            if active_error:
                set_secondary_diagnostic("CLEANUP", "RESULT_SOCKET_CLEANUP")
            else:
                raise
        if active_error and primary_context is not None:
            secondary_context = get_diagnostic_context()[2]
            set_diagnostic_context(*primary_context)
            if secondary_context is not None:
                set_secondary_diagnostic(*secondary_context)


def assert_credential_host_control(token):
    source = ETC / "write-token"
    assert_not_mountpoint(source)
    si = os.lstat(source)
    if (not stat.S_ISREG(si.st_mode) or si.st_uid != 0 or si.st_gid != 0
            or si.st_nlink != 1 or stat.S_IMODE(si.st_mode) != 0o600
            or safe_read_regular(source, expected_info=si, max_bytes=128) != token):
        raise SafetyError("Upload source credential host control failed")
    loaded = Path("/run/credentials/homelab-sentinel-oss.service/write_token")
    assert_not_mountpoint(loaded)
    li = os.lstat(loaded)
    if (not stat.S_ISREG(li.st_mode) or li.st_uid != 0 or li.st_gid != 0
            or li.st_nlink != 1 or stat.S_IMODE(li.st_mode) != 0o440
            or "system.posix_acl_access" not in os.listxattr(loaded, follow_symlinks=False)
            or safe_read_regular(loaded, expected_info=li, max_bytes=128) != token):
        raise SafetyError("Loaded systemd credential host control failed")


def start_upload_and_probe(unit, helper_unit, canary, host_tmp_record, host_inode, token,
                           collector_baseline, helper_baseline):
    with UnitReferences() as refs:
        return _start_upload_and_probe(refs, unit, helper_unit, canary, host_tmp_record, host_inode, token,
                                      collector_baseline, helper_baseline)


def _start_upload_and_probe(refs, unit, helper_unit, canary, host_tmp_record, host_inode, token,
                           collector_baseline, helper_baseline):
    host_tmp, host_tmp_snapshot = host_tmp_record
    upload_listener, helper_listener = result_listener_pair()
    upload_server, upload_socket_path, upload_socket_snapshot = upload_listener
    helper_server, helper_socket_path, helper_socket_snapshot = helper_listener
    tcp = None
    port = None
    nonce = secrets.token_hex(24)
    common_args = ["--canary", str(canary), "--host-tmp-canary", str(host_tmp),
                   "--host-net-inode", str(host_inode)]
    upload_args = common_args + ["--result-socket", str(upload_socket_path)]
    helper_args = common_args + ["--result-socket", str(helper_socket_path)]
    collector_override = collector_snapshot = collector_argv = None
    helper_override = helper_snapshot = helper_argv = None
    helper_nonce = secrets.token_hex(24)
    upload_conn = helper_conn = None
    upload_pid = upload_invocation = None
    helper_pid = helper_invocation = None
    sequence = UploadHelperSequence()
    primary_context = None
    deadline = time.monotonic() + 80
    def remaining():
        value = deadline - time.monotonic()
        if value <= 0:
            raise SafetyError("Combined upload/helper gate exceeded its bounded deadline")
        return value
    try:
        tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        tcp.bind(("127.0.0.1", 0))
        tcp.listen(1)
        tcp.settimeout(remaining())
        port = tcp.getsockname()[1]
        set_diagnostic_context("START", "OVERRIDE_CREATE")
        collector_override, collector_snapshot, collector_argv = install_override(
            unit, "upload", nonce, upload_args + ["--tcp-port", str(port)])
        helper_override, helper_snapshot, helper_argv = install_override(
            helper_unit, "helper-upload", helper_nonce, helper_args)
        set_diagnostic_context("MANAGER", "DAEMON_RELOAD")
        systemctl("daemon-reload")
        set_diagnostic_context("MANAGER", "OVERRIDE_READBACK")
        assert_override_only(unit, collector_baseline, collector_override)
        assert_override_only(helper_unit, helper_baseline, helper_override)
        assert_loaded_probe(unit, collector_argv, collector_override)
        assert_loaded_probe(helper_unit, helper_argv, helper_override)
        assert_host_tmp_control(host_tmp_record)
        set_diagnostic_context("START", "START_REQUEST")
        refs.hold(unit, helper_unit)
        systemctl("start", "--no-block", unit)
        set_diagnostic_context("START", "LIVE_INVOCATION")
        upload_pid, upload_invocation, upload_cgroup = wait_live_invocation(unit, timeout=min(75, remaining()))
        upload_server.settimeout(remaining())
        upload_conn, ready, _, _, _ = authenticate_report(
            upload_server, unit, "upload", nonce, "ready",
            EXPECTED["upload"] - {"upload_loopback_tcp_positive"},
            upload_pid, upload_invocation)
        sequence.advance("upload-ready")
        set_diagnostic_context("ACK", "ACK_SEND")
        send_ack(upload_conn, nonce, token.decode("ascii").strip())
        upload_conn.close()
        upload_conn = None

        tcp_nonce_gate(tcp, nonce, timeout=min(5, remaining()))
        sequence.advance("tcp-go")

        # The same upload collector must still be alive, in the same cgroup
        # and invocation, after the successful credential read.
        if current_invocation(unit) != (upload_pid, upload_invocation, upload_cgroup):
            raise SafetyError("Upload collector invocation changed before helper probe")

        assert_credential_host_control(token)
        set_diagnostic_context("START", "START_REQUEST")
        systemctl("start", "--no-block", helper_unit, timeout=5)
        set_diagnostic_context("START", "LIVE_INVOCATION")
        helper_pid, helper_invocation, _ = wait_live_invocation(helper_unit, timeout=min(75, remaining()))
        helper_server.settimeout(remaining())
        helper_conn, helper_report, _, _, _ = authenticate_report(
            helper_server, helper_unit, "helper-upload", helper_nonce, "final",
            EXPECTED["helper-upload"], helper_pid, helper_invocation)
        sequence.advance("helper-final")
        set_diagnostic_context("ACK", "ACK_SEND")
        send_ack(helper_conn, helper_nonce)
        helper_conn.close()
        helper_conn = None
        wait_inactive_success(refs, helper_unit, helper_pid, helper_invocation, timeout=min(75, remaining()))
        sequence.advance("helper-inactive")
        assert_credential_host_control(token)
        assert_host_tmp_control(host_tmp_record)
        if current_invocation(unit) != (upload_pid, upload_invocation, upload_cgroup):
            raise SafetyError("Upload collector invocation changed during helper denial probe")
        upload_server.settimeout(remaining())
        final = authenticate_report(
            upload_server, unit, "upload", nonce, "final", EXPECTED["upload"],
            upload_pid, upload_invocation)
        final_conn = final[0]
        sequence.advance("upload-final")
        set_diagnostic_context("ACK", "ACK_SEND")
        send_ack(final_conn, nonce)
        final_conn.close()
        wait_inactive_success(refs, unit, upload_pid, upload_invocation, timeout=min(75, remaining()))
        sequence.advance("upload-inactive")
        sequence.complete()
        return (collector_override, collector_snapshot), (helper_override, helper_snapshot)
    except BaseException:
        if helper_conn is not None:
            helper_conn.close()
        if upload_conn is not None:
            upload_conn.close()
        primary = sys.exc_info()[1]
        primary_context = get_diagnostic_context()[:2]
        stop_errors = attempt_owned_stops(
            (
                (helper_unit, helper_pid, helper_invocation),
                (unit, upload_pid, upload_invocation),
            ),
            stop_own_invocation,
        )
        if stop_errors:
            set_secondary_diagnostic("CLEANUP", "OWNED_STOP")
        raise primary
    finally:
        if tcp is not None:
            tcp.close()
        socket_errors = []
        for server_obj, socket_path_obj, socket_snapshot_obj in (
            (upload_server, upload_socket_path, upload_socket_snapshot),
            (helper_server, helper_socket_path, helper_socket_snapshot),
        ):
            try:
                remove_result_socket(server_obj, socket_path_obj, socket_snapshot_obj)
            except BaseException:
                socket_errors.append(socket_path_obj.name)
        active_error = sys.exc_info()[0] is not None
        if socket_errors:
            if active_error:
                set_secondary_diagnostic("CLEANUP", "RESULT_SOCKET_CLEANUP")
            else:
                raise SafetyError("One or more owned result sockets could not be safely removed")
        if active_error and primary_context is not None:
            secondary_context = get_diagnostic_context()[2]
            set_diagnostic_context(*primary_context)
            if secondary_context is not None:
                set_secondary_diagnostic(*secondary_context)


def remove_overrides(records, baselines):
    set_diagnostic_context("CLEANUP", "OVERRIDE_CLEANUP")
    # Verify every exact file and parent directory before the first unlink.
    for path, snapshot in records:
        directory = path.parent
        assert_not_mountpoint(directory)
        assert_not_mountpoint(path)
        di = os.lstat(directory)
        fi = os.lstat(path)
        if ((di.st_dev, di.st_ino, fi.st_dev, fi.st_ino) != snapshot[:4]
                or not stat.S_ISDIR(di.st_mode) or di.st_uid != 0 or di.st_gid != 0
                or stat.S_IMODE(di.st_mode) != 0o755 or not stat.S_ISREG(fi.st_mode)
                or fi.st_uid != 0 or fi.st_gid != 0 or stat.S_IMODE(fi.st_mode) != 0o644
                or fi.st_nlink != 1):
            raise SafetyError("Runtime probe override identity changed; preserving evidence")
        current_bytes = safe_read_regular(path, expected_info=fi, max_bytes=65536)
        if current_bytes != snapshot[4]:
            raise SafetyError("Runtime probe override bytes changed; preserving evidence")
        if set(directory.iterdir()) != {path}:
            raise SafetyError("Runtime probe drop-in directory has unexpected entries")
    for path, _ in records:
        os.unlink(path)
        os.rmdir(path.parent)
    systemctl("daemon-reload")
    for unit, before in baselines.items():
        if unit_properties(unit) != before or show(unit, "NeedDaemonReload") != "no":
            raise SafetyError("Original effective unit properties were not restored")


def cleanup_probe(canary_record, host_tmp_record, probe_snapshot, recovery_snapshot):
    set_diagnostic_context("CLEANUP", "FIXTURE_CLEANUP")
    canary_dir, canary, (file_snapshot, dir_snapshot) = canary_record
    assert_not_mountpoint(canary_dir)
    assert_not_mountpoint(canary)
    info = os.lstat(canary)
    di = os.lstat(canary_dir)
    current_meta = (info.st_dev, info.st_ino, info.st_uid, info.st_gid,
                    stat.S_IMODE(info.st_mode), info.st_nlink)
    current_dir = (di.st_dev, di.st_ino, di.st_uid, di.st_gid,
                   stat.S_IMODE(di.st_mode), di.st_nlink)
    if (not stat.S_ISREG(info.st_mode) or not stat.S_ISDIR(di.st_mode)
            or current_meta != file_snapshot[:6] or current_dir != dir_snapshot
            or set(canary_dir.iterdir()) != {canary}):
        raise SafetyError("Protected canary identity changed; preserving evidence")
    current = current_meta + (safe_read_regular(canary, expected_info=info, max_bytes=256),)
    if current != file_snapshot:
        raise SafetyError("Protected canary changed; preserving evidence")
    tmp_path, tmp_snapshot = host_tmp_record
    assert_not_mountpoint(tmp_path)
    ti = os.lstat(tmp_path)
    current_tmp_meta = (ti.st_dev, ti.st_ino, ti.st_uid, ti.st_gid,
                        stat.S_IMODE(ti.st_mode), ti.st_nlink)
    if not stat.S_ISREG(ti.st_mode) or current_tmp_meta != tmp_snapshot[:6]:
        raise SafetyError("Host PrivateTmp canary identity changed; preserving evidence")
    current_tmp = current_tmp_meta + (safe_read_regular(tmp_path, expected_info=ti, max_bytes=256),)
    if current_tmp != tmp_snapshot:
        raise SafetyError("Host PrivateTmp canary changed; preserving evidence")
    for path in (PROBE, PROBE_DIR, RECOVERY_DIR):
        assert_not_mountpoint(path)
    pi = os.lstat(PROBE)
    di = os.lstat(PROBE_DIR)
    current_probe_meta = (pi.st_dev, pi.st_ino, pi.st_uid, pi.st_gid,
                          stat.S_IMODE(pi.st_mode), pi.st_nlink)
    current_probe_dir = (di.st_dev, di.st_ino, di.st_uid, di.st_gid,
                         stat.S_IMODE(di.st_mode), di.st_nlink)
    if (not stat.S_ISREG(pi.st_mode) or not stat.S_ISDIR(di.st_mode)
            or current_probe_meta != probe_snapshot[0][:6]
            or current_probe_dir != probe_snapshot[1]
            or set(PROBE_DIR.iterdir()) != {PROBE}):
        raise SafetyError("Probe payload identity changed; preserving evidence")
    current_probe = current_probe_meta + (safe_read_regular(PROBE, expected_info=pi, max_bytes=65536),)
    if current_probe != probe_snapshot[0]:
        raise SafetyError("Probe payload tree changed; preserving evidence")
    ri = os.lstat(RECOVERY_DIR)
    current_recovery = (ri.st_dev, ri.st_ino, ri.st_uid, ri.st_gid,
                        stat.S_IMODE(ri.st_mode), ri.st_nlink)
    if current_recovery != recovery_snapshot or any(RECOVERY_DIR.iterdir()):
        raise SafetyError("Synthetic recovery directory changed; preserving evidence")
    os.unlink(canary)
    os.rmdir(canary_dir)
    os.unlink(tmp_path)
    os.unlink(PROBE)
    os.rmdir(PROBE_DIR)
    os.rmdir(RECOVERY_DIR)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable-test01", action="store_true")
    args = parser.parse_args()
    guarded = False
    overrides = []
    baselines = {}
    try:
        set_diagnostic_context("PREPARE", "STAGED_SOURCE_VERIFY")
        host_guard(args.confirm_disposable_test01)
        guarded = True
        verify_staged_sources(Path(__file__))
        set_diagnostic_context("INSTALL", "INSTALLER_LOAD")
        installer = load_installer(STAGE)
        set_diagnostic_context("PREPARE", "INITIAL_STATE")
        assert_initially_clean(installer)
        # Fail before creating canaries or installing units if python3-dbus/local PID1 is unavailable.
        with UnitReferences():
            pass
        set_diagnostic_context("PREPARE", "NETWORK_CONTROL")
        host_network_controls()
        set_diagnostic_context("PREPARE", "PROBE_CREATE")
        probe_snapshot = create_probe()
        set_diagnostic_context("PREPARE", "CANARY_CREATE")
        canary_record = create_canary()
        set_diagnostic_context("PREPARE", "HOST_TMP_CREATE")
        host_tmp_record = create_host_tmp_canary()
        canary_dir, canary, _ = canary_record
        host_tmp, _ = host_tmp_record
        host_inode = os.stat("/proc/self/ns/net").st_ino
        print("HOST GUARD: PASS (test01)")
        print("PINNED RUNTIME: PASS (6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9)")

        set_diagnostic_context("INSTALL", "INSTALL_PREFLIGHT")
        installer.preflight(True, source=STAGE)
        set_diagnostic_context("INSTALL", "INSTALL_PLAN")
        local_files = installer.plan("acceptance-01", source=STAGE, with_helper=True)
        set_diagnostic_context("INSTALL", "INSTALL_WRITE")
        installer.install(local_files)
        installer.check_stopped_units(local_files)
        assert_timer_baseline(installer)
        assert_local_source_absent(installer, local_files)
        enable_synthetic_helper(local_files[ETC / "agent.toml"])
        local_retained = retained_snapshot()
        collector, helper = installer.SERVICE, installer.HELPER_SERVICE
        set_diagnostic_context("MANAGER", "UNIT_MANAGER_READBACK")
        baselines[collector] = unit_properties(collector)
        baselines[helper] = unit_properties(helper)
        set_diagnostic_context("LOCAL", "UNIT_POLICY")
        local_policy = baselines[collector]
        helper_policy = baselines[helper]
        if (local_policy["DynamicUser"] != "yes" or local_policy["PrivateNetwork"] != "yes"
                or local_policy["NoNewPrivileges"] != "yes" or local_policy["ProtectSystem"] != "strict"
                or local_policy["PrivateTmp"] != "yes" or "AF_UNIX" not in local_policy["RestrictAddressFamilies"]
                or local_policy["LoadCredential"]):
            raise SafetyError("Local collector unit policy does not match the reviewed runtime")
        if (helper_policy["User"] != "root" or helper_policy["Group"] != "root"
                or helper_policy["PrivateNetwork"] != "yes" or helper_policy["NoNewPrivileges"] != "yes"
                or helper_policy["ProtectSystem"] != "strict" or helper_policy["PrivateTmp"] != "yes"
                or "AF_UNIX" not in helper_policy["RestrictAddressFamilies"]
                or helper_policy["LoadCredential"]):
            raise SafetyError("Helper unit policy does not match the reviewed runtime")
        set_diagnostic_context("LOCAL", "PROBE_CHECK_LOCAL")
        local_rec = run_oneshot(collector, "local", canary, host_tmp_record, host_inode, baselines[collector])
        set_diagnostic_context("LOCAL", "PROBE_CHECK_HELPER")
        local_helper = run_oneshot(helper, "helper", canary, host_tmp_record, host_inode, baselines[helper])
        overrides.extend((local_rec, local_helper))
        set_diagnostic_context("CLEANUP", "OVERRIDE_CLEANUP")
        remove_overrides(overrides, baselines)
        overrides.clear()
        baselines.clear()
        set_diagnostic_context("CLEANUP", "MANAGED_CLEANUP")
        uninstall_managed(installer)
        remove_retained_config(local_retained)
        local_recovery = os.lstat(RECOVERY_DIR)
        if (local_recovery.st_dev, local_recovery.st_ino, local_recovery.st_uid, local_recovery.st_gid, stat.S_IMODE(local_recovery.st_mode), local_recovery.st_nlink) != probe_snapshot[2] or any(RECOVERY_DIR.iterdir()):
            raise SafetyError("Local recovery fixture changed; preserving evidence")
        os.rmdir(RECOVERY_DIR)
        print("LOCAL COLLECTOR + HELPER SANDBOX: PASS")

        RECOVERY_DIR.mkdir(mode=0o755)
        os.chmod(RECOVERY_DIR, 0o755)
        upload_recovery_info = os.lstat(RECOVERY_DIR)
        upload_recovery_snapshot = (upload_recovery_info.st_dev, upload_recovery_info.st_ino, upload_recovery_info.st_uid, upload_recovery_info.st_gid, stat.S_IMODE(upload_recovery_info.st_mode), upload_recovery_info.st_nlink)
        set_diagnostic_context("UPLOAD", "INSTALL_PREFLIGHT")
        installer.preflight(True, source=STAGE)
        set_diagnostic_context("UPLOAD", "INSTALL_PLAN")
        upload_files = installer.plan("acceptance-01", source=STAGE, with_helper=True)
        set_diagnostic_context("UPLOAD", "INSTALL_WRITE")
        installer.install(upload_files)
        installer.check_stopped_units(upload_files)
        assert_timer_baseline(installer)
        token = configure_synthetic_upload(installer)
        upload_config_expected = installer.upload_config("acceptance-01", "https://acceptance.invalid")
        enable_synthetic_helper(upload_config_expected)
        upload_retained = retained_snapshot()
        installer.check_stopped_units(installer.verified_inventory(safe_read_regular(APP / installer.MANIFEST_NAME, max_bytes=1024 * 1024)))
        set_diagnostic_context("MANAGER", "UNIT_MANAGER_READBACK")
        baselines[collector] = unit_properties(collector)
        baselines[helper] = unit_properties(helper)
        set_diagnostic_context("UPLOAD", "UNIT_POLICY")
        if (baselines[collector]["LoadCredential"] != (
                ("write_token", str(ETC / "write-token")),
            )
                or baselines[helper]["LoadCredential"]):
            raise SafetyError("Upload credential mapping differs from the exact synthetic policy")
        set_diagnostic_context("UPLOAD", "PROBE_CHECK_UPLOAD")
        upload_records = start_upload_and_probe(
            collector, helper, canary, host_tmp_record, host_inode, token,
            baselines[collector], baselines[helper])
        overrides.extend(upload_records)
        set_diagnostic_context("CLEANUP", "OVERRIDE_CLEANUP")
        remove_overrides(overrides, baselines)
        overrides.clear()
        baselines.clear()
        set_diagnostic_context("CLEANUP", "MANAGED_CLEANUP")
        uninstall_managed(installer)
        set_diagnostic_context("CLEANUP", "FIXTURE_CLEANUP")
        remove_retained_config(upload_retained)

        set_diagnostic_context("CLEANUP", "FIXTURE_CLEANUP")
        cleanup_probe(canary_record, host_tmp_record, probe_snapshot, upload_recovery_snapshot)
        set_diagnostic_context("CLEANUP", "STAGE_CLEANUP")
        remove_generated_tree(STAGE)
        remove_generated_tree(RUNNER_STAGE)
        print("UPLOAD COLLECTOR + LIVE-CREDENTIAL HELPER ISOLATION: PASS")
        print("CLEANUP: PASS")
        print("RESULT: PASS (active native probes of installed-unit policy)")
        return 0
    except BaseException as exc:
        stage_id, check_id, secondary = get_diagnostic_context()
        if guarded:
            try:
                write_safe_diagnostic("sandbox", exc)
            except BaseException:
                stage_id, check_id = "CLEANUP", "DIAGNOSTIC_WRITE"
        failure_class = type(exc).__name__
        if failure_class not in {"SafetyError", "TimeoutExpired", "CalledProcessError",
                                 "OSError", "PermissionError", "FileNotFoundError",
                                 "ValueError", "TypeError", "JSONDecodeError",
                                 "AssertionError"}:
            failure_class = "OTHER"
        print(f"RESULT: HOLD (stage_id={stage_id} check_id={check_id} failure_class={failure_class}); state and evidence preserved",
              file=sys.stderr)
        if secondary is not None:
            print(f"SECONDARY: stage_id={secondary[0]} check_id={secondary[1]}",
                  file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
