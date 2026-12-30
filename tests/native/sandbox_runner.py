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
sys.path.insert(0, str(RUNNER_STAGE))

from common import (
    APP, ETC, STAGE, SafetyError, assert_initially_clean, assert_file, assert_not_mountpoint,
    configure_synthetic_upload, host_guard, load_installer, remove_generated_tree,
    remove_retained_config, retained_snapshot, systemctl, show, uninstall_managed,
    validate_peer_payload, verify_staged_sources, write_safe_diagnostic,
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
        conn.sendall((a.nonce + "\n").encode())
        if conn.recv(256) != ("GO " + a.nonce + "\n").encode():
            raise RuntimeError("upload TCP nonce acknowledgement mismatch")
    checks.append("upload_loopback_tcp_positive")
    report("final")
else:
    report("final")
'''

def unit_properties(unit):
    return {key: show(unit, key) for key in PROPERTY_KEYS}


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
    return ((pi.st_dev, pi.st_ino, pi.st_uid, pi.st_gid, stat.S_IMODE(pi.st_mode), pi.st_nlink, PROBE.read_bytes()),
            (di.st_dev, di.st_ino, di.st_uid, di.st_gid, stat.S_IMODE(di.st_mode), di.st_nlink),
            (ri.st_dev, ri.st_ino, ri.st_uid, ri.st_gid, stat.S_IMODE(ri.st_mode), ri.st_nlink))


def enable_synthetic_helper():
    cfg = ETC / "agent.toml"
    original = cfg.read_bytes()
    extra = (
        '\n[recovery]\n'
        'enabled = true\n'
        'source_host = "acceptance-source"\n'
        f'state_directory = "{RECOVERY_DIR}"\n'
        'backup_service = "sentinel-acceptance-backup.service"\n'
        'backup_timer = "sentinel-acceptance-backup.timer"\n'
    ).encode("ascii")
    fd = os.open(cfg, os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "wb") as stream:
        stream.write(original + extra)
        stream.flush()
        os.fsync(stream.fileno())
        os.fchmod(stream.fileno(), 0o644)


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
                  stat.S_IMODE(info.st_mode), info.st_nlink, path.read_bytes())


def assert_host_tmp_control(record):
    path, expected = record
    info = os.lstat(path)
    actual = (info.st_dev, info.st_ino, info.st_uid, info.st_gid,
              stat.S_IMODE(info.st_mode), info.st_nlink, path.read_bytes())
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
    server.close()
    assert_not_mountpoint(path)
    info = os.lstat(path)
    current = (info.st_dev, info.st_ino, info.st_uid, info.st_gid,
               stat.S_IMODE(info.st_mode), info.st_nlink)
    if not stat.S_ISSOCK(info.st_mode) or current != snapshot:
        raise SafetyError("Result socket identity changed; preserving evidence")
    os.unlink(path)


def install_override(unit, role, nonce, args):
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


def proc_effective_gid(pid):
    status = Path(f"/proc/{pid}/status").read_text()
    gid_line = next(line for line in status.splitlines() if line.startswith("Gid:"))
    return int(gid_line.split()[1])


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
    uid = int(uid_line.split()[1])
    cgroup_line = next((line for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines()
                        if line.startswith("0::")), None)
    if cgroup_line is None:
        raise SafetyError("Process has no unified cgroup identity")
    cgroup = cgroup_line.split(":", 2)[2]
    environ = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    invocation = next((item.split(b"=", 1)[1].decode() for item in environ
                       if item.startswith(b"INVOCATION_ID=")), "")
    return uid, cgroup, invocation


def authenticate_report(server, unit, role, nonce, phase, expected_checks, expected_pid=None, expected_invocation=None):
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
        raw = conn.makefile("rb").readline(8193)
        if len(raw) > 8192 or not raw.endswith(b"\n"):
            raise SafetyError("Probe report framing invalid")
        report = json.loads(raw)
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
        return conn, report, peer_pid, invocation, cgroup
    except BaseException:
        conn.close()
        raise


def send_ack(conn, nonce, token=None):
    response = {"ack": nonce}
    if token is not None:
        response["token"] = token
    conn.sendall(json.dumps(response, separators=(",", ":")).encode() + b"\n")


def wait_inactive_success(unit, pid, invocation, timeout=80):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if show(unit, "ActiveState") == "inactive":
            if show(unit, "InvocationID") != invocation or show(unit, "Result") != "success" or show(unit, "ExecMainStatus") != "0":
                raise SafetyError("Unit invocation did not finish successfully")
            return
        if show(unit, "MainPID") not in ("0", str(pid)):
            raise SafetyError("Unit MainPID changed unexpectedly")
        time.sleep(0.1)
    raise SafetyError("Unit did not become inactive within the bounded wait")


def stop_own_invocation(unit, pid, invocation):
    if show(unit, "MainPID") == str(pid) and show(unit, "InvocationID") == invocation:
        systemctl("stop", unit, timeout=10)
        if show(unit, "MainPID") not in ("0", str(pid)):
            raise SafetyError("Could not stop the exact started probe invocation")
    else:
        raise SafetyError("Refusing to stop a unit whose invocation identity changed")


def assert_timer_baseline(installer):
    for name in (installer.TIMER, installer.HELPER_TIMER):
        if show(name, "ActiveState") != "inactive" or show(name, "UnitFileState") != "disabled":
            raise SafetyError("A Sentinel timer is active or enabled")


def run_oneshot(unit, role, canary, host_tmp_record, host_inode, baseline):
    host_tmp, host_tmp_snapshot = host_tmp_record
    server, socket_path, socket_snapshot = result_listener()
    nonce = secrets.token_hex(24)
    args = ["--canary", str(canary), "--host-tmp-canary", str(host_tmp),
            "--host-net-inode", str(host_inode), "--result-socket", str(socket_path)]
    override = override_snapshot = expected_argv = None
    pid = invocation = None
    try:
        override, override_snapshot, expected_argv = install_override(unit, role, nonce, args)
        systemctl("daemon-reload")
        assert_override_only(unit, baseline, override)
        assert_loaded_probe(unit, expected_argv, override)
        assert_host_tmp_control(host_tmp_record)
        systemctl("start", "--no-block", unit, timeout=5)
        pid, invocation, _ = wait_live_invocation(unit)
        conn, report, _, _, _ = authenticate_report(server, unit, role, nonce, "final", EXPECTED[role], pid, invocation)
        send_ack(conn, nonce)
        conn.close()
        wait_inactive_success(unit, pid, invocation)
        assert_host_tmp_control(host_tmp_record)
        return override, override_snapshot
    except BaseException:
        if pid is not None and invocation is not None:
            stop_own_invocation(unit, pid, invocation)
        raise
    finally:
        remove_result_socket(server, socket_path, socket_snapshot)


def assert_credential_host_control(token):
    source = ETC / "write-token"
    assert_not_mountpoint(source)
    si = os.lstat(source)
    if (not stat.S_ISREG(si.st_mode) or si.st_uid != 0 or si.st_gid != 0
            or si.st_nlink != 1 or stat.S_IMODE(si.st_mode) != 0o600
            or source.read_bytes() != token):
        raise SafetyError("Upload source credential host control failed")
    loaded = Path("/run/credentials/homelab-sentinel-oss.service/write_token")
    assert_not_mountpoint(loaded)
    li = os.lstat(loaded)
    if (not stat.S_ISREG(li.st_mode) or li.st_uid != 0 or li.st_gid != 0
            or li.st_nlink != 1 or stat.S_IMODE(li.st_mode) != 0o440
            or "system.posix_acl_access" not in os.listxattr(loaded)
            or loaded.read_bytes() != token):
        raise SafetyError("Loaded systemd credential host control failed")


def start_upload_and_probe(unit, helper_unit, canary, host_tmp_record, host_inode, token,
                           collector_baseline, helper_baseline):
    host_tmp, host_tmp_snapshot = host_tmp_record
    server, socket_path, socket_snapshot = result_listener()
    tcp = None
    port = None
    nonce = secrets.token_hex(24)
    common_args = ["--canary", str(canary), "--host-tmp-canary", str(host_tmp),
                   "--host-net-inode", str(host_inode), "--result-socket", str(socket_path)]
    collector_override = collector_snapshot = collector_argv = None
    helper_override = helper_snapshot = helper_argv = None
    helper_nonce = secrets.token_hex(24)
    upload_conn = helper_conn = None
    upload_pid = upload_invocation = None
    helper_pid = helper_invocation = None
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
        server.settimeout(remaining())
        port = tcp.getsockname()[1]
        collector_override, collector_snapshot, collector_argv = install_override(
            unit, "upload", nonce, common_args + ["--tcp-port", str(port)])
        helper_override, helper_snapshot, helper_argv = install_override(
            helper_unit, "helper-upload", helper_nonce, common_args)
        systemctl("daemon-reload")
        assert_override_only(unit, collector_baseline, collector_override)
        assert_override_only(helper_unit, helper_baseline, helper_override)
        assert_loaded_probe(unit, collector_argv, collector_override)
        assert_loaded_probe(helper_unit, helper_argv, helper_override)
        assert_host_tmp_control(host_tmp_record)
        systemctl("start", "--no-block", unit)
        upload_pid, upload_invocation, upload_cgroup = wait_live_invocation(unit, timeout=min(75, remaining()))
        server.settimeout(remaining())
        upload_conn, ready, _, _, _ = authenticate_report(
            server, unit, "upload", nonce, "ready",
            EXPECTED["upload"] - {"upload_loopback_tcp_positive"},
            upload_pid, upload_invocation)
        send_ack(upload_conn, nonce, token.decode("ascii").strip())
        upload_conn.close()
        upload_conn = None

        tcp.settimeout(remaining())
        tcp_conn, _ = tcp.accept()
        with tcp_conn:
            tcp_conn.settimeout(min(5, remaining()))
            tcp_stream = tcp_conn.makefile("rwb", buffering=0)
            line = tcp_stream.readline(128)
            if line != (nonce + "\n").encode():
                raise SafetyError("Upload TCP nonce did not match this invocation")
            tcp_stream.write(("GO " + nonce + "\n").encode())
            tcp_stream.close()

        # The same upload collector must still be alive, in the same cgroup
        # and invocation, after the successful credential read.
        if current_invocation(unit) != (upload_pid, upload_invocation, upload_cgroup):
            raise SafetyError("Upload collector invocation changed before helper probe")

        assert_credential_host_control(token)
        systemctl("start", "--no-block", helper_unit, timeout=5)
        helper_pid, helper_invocation, _ = wait_live_invocation(helper_unit, timeout=min(75, remaining()))
        server.settimeout(remaining())
        helper_conn, helper_report, _, _, _ = authenticate_report(
            server, helper_unit, "helper-upload", helper_nonce, "final",
            EXPECTED["helper-upload"], helper_pid, helper_invocation)
        send_ack(helper_conn, helper_nonce)
        helper_conn.close()
        helper_conn = None
        wait_inactive_success(helper_unit, helper_pid, helper_invocation, timeout=min(75, remaining()))
        assert_credential_host_control(token)
        assert_host_tmp_control(host_tmp_record)
        if current_invocation(unit) != (upload_pid, upload_invocation, upload_cgroup):
            raise SafetyError("Upload collector invocation changed during helper denial probe")
        server.settimeout(remaining())
        final = authenticate_report(
            server, unit, "upload", nonce, "final", EXPECTED["upload"],
            upload_pid, upload_invocation)
        final_conn = final[0]
        send_ack(final_conn, nonce)
        final_conn.close()
        upload_conn.close()
        upload_conn = None
        wait_inactive_success(unit, upload_pid, upload_invocation, timeout=min(75, remaining()))
        return (collector_override, collector_snapshot), (helper_override, helper_snapshot)
    except BaseException:
        if helper_conn is not None:
            helper_conn.close()
        if upload_conn is not None:
            upload_conn.close()
        if helper_pid is not None and helper_invocation is not None:
            stop_own_invocation(helper_unit, helper_pid, helper_invocation)
        if upload_pid is not None and upload_invocation is not None:
            stop_own_invocation(unit, upload_pid, upload_invocation)
        raise
    finally:
        if tcp is not None:
            tcp.close()
        remove_result_socket(server, socket_path, socket_snapshot)


def remove_overrides(records, baselines):
    # Verify every exact file and parent directory before the first unlink.
    for path, snapshot in records:
        directory = path.parent
        assert_not_mountpoint(directory)
        assert_not_mountpoint(path)
        di = os.lstat(directory)
        fi = os.lstat(path)
        current = (di.st_dev, di.st_ino, fi.st_dev, fi.st_ino, path.read_bytes())
        if current != snapshot or di.st_uid != 0 or di.st_gid != 0 or stat.S_IMODE(di.st_mode) != 0o755 or fi.st_uid != 0 or fi.st_gid != 0 or stat.S_IMODE(fi.st_mode) != 0o644 or fi.st_nlink != 1:
            raise SafetyError("Runtime probe override changed; preserving evidence")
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
    canary_dir, canary, (file_snapshot, dir_snapshot) = canary_record
    assert_not_mountpoint(canary_dir)
    assert_not_mountpoint(canary)
    info = os.lstat(canary)
    current = (info.st_dev, info.st_ino, info.st_uid, info.st_gid,
               stat.S_IMODE(info.st_mode), info.st_nlink, canary.read_bytes())
    di = os.lstat(canary_dir)
    current_dir = (di.st_dev, di.st_ino, di.st_uid, di.st_gid,
                   stat.S_IMODE(di.st_mode), di.st_nlink)
    if current != file_snapshot or current_dir != dir_snapshot or set(canary_dir.iterdir()) != {canary}:
        raise SafetyError("Protected canary changed; preserving evidence")
    tmp_path, tmp_snapshot = host_tmp_record
    assert_not_mountpoint(tmp_path)
    ti = os.lstat(tmp_path)
    current_tmp = (ti.st_dev, ti.st_ino, ti.st_uid, ti.st_gid,
                   stat.S_IMODE(ti.st_mode), ti.st_nlink, tmp_path.read_bytes())
    if current_tmp != tmp_snapshot:
        raise SafetyError("Host PrivateTmp canary changed; preserving evidence")
    for path in (PROBE, PROBE_DIR, RECOVERY_DIR):
        assert_not_mountpoint(path)
    pi = os.lstat(PROBE)
    di = os.lstat(PROBE_DIR)
    current_probe = (pi.st_dev, pi.st_ino, pi.st_uid, pi.st_gid,
                     stat.S_IMODE(pi.st_mode), pi.st_nlink, PROBE.read_bytes())
    current_probe_dir = (di.st_dev, di.st_ino, di.st_uid, di.st_gid,
                         stat.S_IMODE(di.st_mode), di.st_nlink)
    if current_probe != probe_snapshot[0] or current_probe_dir != probe_snapshot[1] or set(PROBE_DIR.iterdir()) != {PROBE}:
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
    host_guard(args.confirm_disposable_test01)
    verify_staged_sources(Path(__file__))
    installer = load_installer(STAGE)
    overrides = []
    baselines = {}
    try:
        assert_initially_clean(installer)
        host_network_controls()
        probe_snapshot = create_probe()
        canary_record = create_canary()
        host_tmp_record = create_host_tmp_canary()
        canary_dir, canary, _ = canary_record
        host_tmp, _ = host_tmp_record
        host_inode = os.stat("/proc/self/ns/net").st_ino
        print("HOST GUARD: PASS (test01)")
        print("PINNED RUNTIME: PASS (6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9)")

        installer.preflight(True, source=STAGE)
        local_files = installer.plan("acceptance-01", source=STAGE, with_helper=True)
        installer.install(local_files)
        installer.check_stopped_units(local_files)
        assert_timer_baseline(installer)
        assert_local_source_absent(installer, local_files)
        enable_synthetic_helper()
        local_retained = retained_snapshot()
        collector, helper = installer.SERVICE, installer.HELPER_SERVICE
        baselines[collector] = unit_properties(collector)
        baselines[helper] = unit_properties(helper)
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
        local_rec, local_helper = run_oneshot(collector, "local", canary, host_tmp_record, host_inode, baselines[collector]), run_oneshot(helper, "helper", canary, host_tmp_record, host_inode, baselines[helper])
        overrides.extend((local_rec, local_helper))
        remove_overrides(overrides, baselines)
        overrides.clear()
        baselines.clear()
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
        installer.preflight(True, source=STAGE)
        upload_files = installer.plan("acceptance-01", source=STAGE, with_helper=True)
        installer.install(upload_files)
        installer.check_stopped_units(upload_files)
        assert_timer_baseline(installer)
        token = configure_synthetic_upload(installer)
        enable_synthetic_helper()
        upload_retained = retained_snapshot()
        installer.check_stopped_units(installer.verified_inventory((APP / installer.MANIFEST_NAME).read_bytes()))
        baselines[collector] = unit_properties(collector)
        baselines[helper] = unit_properties(helper)
        upload_records = start_upload_and_probe(
            collector, helper, canary, host_tmp_record, host_inode, token,
            baselines[collector], baselines[helper])
        overrides.extend(upload_records)
        remove_overrides(overrides, baselines)
        overrides.clear()
        baselines.clear()
        uninstall_managed(installer)
        remove_retained_config(upload_retained)

        cleanup_probe(canary_record, host_tmp_record, probe_snapshot, upload_recovery_snapshot)
        remove_generated_tree(STAGE)
        remove_generated_tree(RUNNER_STAGE)
        print("UPLOAD COLLECTOR + LIVE-CREDENTIAL HELPER ISOLATION: PASS")
        print("CLEANUP: PASS")
        print("RESULT: PASS (active native probes of installed-unit policy)")
        return 0
    except BaseException as exc:
        try:
            write_safe_diagnostic("sandbox", exc)
        except OSError:
            pass
        print(f"RESULT: HOLD (failure class {type(exc).__name__}); state and evidence preserved", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
