#!/usr/bin/env python3
"""Active native systemd sandbox acceptance. Requires disposable test01."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import stat
import sys
import time

RUNNER_STAGE = Path("/opt/sentinel-alpha3-native-acceptance-runner")
if Path(__file__).resolve().parent != RUNNER_STAGE or os.geteuid() != 0:
    raise SystemExit("Use the unprivileged tests/native/bootstrap.sh launcher; refusing direct execution")
sys.path.insert(0, str(RUNNER_STAGE))

from common import (
    APP, ETC, STAGE, ExclusiveLock, SafetyError, assert_initially_clean,
    configure_synthetic_upload, host_guard, load_installer, remove_generated_tree,
    remove_retained_config, systemctl, show, uninstall_managed,
    verify_staged_sources,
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
        "private_tmp_write_read_positive",
    },
    "helper": {
        "helper_root_identity", "helper_empty_effective_capabilities",
        "helper_no_new_privileges", "unix_socketpair_positive",
        "ipv4_policy_denial", "ipv6_policy_denial", "private_network_namespace",
        "protected_file_read_positive", "protected_file_write_denied",
        "private_tmp_write_read_positive",
    },
    "upload": {
        "collector_dynamic_nonroot_identity", "unix_socketpair_positive",
        "upload_host_network_namespace", "upload_tcp_control_configured", "upload_loopback_tcp_positive",
        "protected_file_read_positive", "protected_file_write_denied",
        "private_tmp_write_read_positive", "systemd_credential_reader_positive",
    },
    "helper-upload": {
        "helper_root_identity", "helper_empty_effective_capabilities",
        "helper_no_new_privileges", "unix_socketpair_positive",
        "ipv4_policy_denial", "ipv6_policy_denial", "private_network_namespace",
        "protected_file_read_positive", "protected_file_write_denied",
        "private_tmp_write_read_positive", "helper_source_credential_policy_denial_errno",
        "helper_loaded_credential_policy_denial_errno",
    },
}

PROBE_SOURCE = r'''import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import socket
import tempfile
import sys

p = argparse.ArgumentParser()
p.add_argument("--role", required=True)
p.add_argument("--canary", required=True)
p.add_argument("--host-net-inode", required=True, type=int)
p.add_argument("--result-socket", required=True)
p.add_argument("--token-sha")
p.add_argument("--tcp-port", type=int)
p.add_argument("--credential-denial", action="store_true")
a = p.parse_args()
checks = []

def require(condition, name):
    if not condition:
        raise RuntimeError("probe failed: " + name)
    checks.append(name)

def denied_socket(family, name):
    try:
        s = socket.socket(family, socket.SOCK_STREAM)
    except OSError as exc:
        require(exc.errno == errno.EAFNOSUPPORT, name + "_policy_denial")
    else:
        s.close()
        raise RuntimeError("probe failed: " + name + "_unexpectedly_allowed")

def denied_open(path, name):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        require(exc.errno in (errno.EACCES, errno.EPERM, errno.ENOENT),
                name + "_policy_denial_errno")
    else:
        os.close(fd)
        raise RuntimeError("probe failed: " + name + "_unexpectedly_readable")

role = a.role
uid = os.geteuid()
if role in ("helper", "helper-upload"):
    require(uid == 0, "helper_root_identity")
    status = Path("/proc/self/status").read_text()
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    require(int(fields["CapEff"].strip(), 16) == 0, "helper_empty_effective_capabilities")
    require(fields["NoNewPrivs"].strip() == "1", "helper_no_new_privileges")
else:
    require(uid != 0, "collector_dynamic_nonroot_identity")

if role == "upload":
    sys.path.insert(0, "/opt/homelab-sentinel-oss")
    from sentinel.transport import read_token, SYSTEMD_TOKEN
    token = read_token(SYSTEMD_TOKEN)
    require(hashlib.sha256(token.encode("ascii")).hexdigest() == a.token_sha,
            "systemd_credential_reader_positive")
elif role == "helper-upload" and a.credential_denial:
    denied_open("/etc/homelab-sentinel-oss/write-token", "helper_source_credential")
    denied_open("/run/credentials/homelab-sentinel-oss.service/write_token",
                "helper_loaded_credential")

s = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
s[0].sendall(b"unix-control")
require(s[1].recv(32) == b"unix-control", "unix_socketpair_positive")
s[0].close(); s[1].close()

if role in ("local", "helper", "helper-upload"):
    denied_socket(socket.AF_INET, "ipv4")
    denied_socket(socket.AF_INET6, "ipv6")
    require(os.stat("/proc/self/ns/net").st_ino != a.host_net_inode,
            "private_network_namespace")
else:
    require(os.stat("/proc/self/ns/net").st_ino == a.host_net_inode,
            "upload_host_network_namespace")
    require(a.tcp_port is not None, "upload_tcp_control_configured")
    with socket.create_connection(("127.0.0.1", a.tcp_port), timeout=8) as conn:
        conn.sendall(b"READY\n")
        require(conn.recv(16) == b"GO\n", "upload_loopback_tcp_positive")

canary = Path(a.canary)
require(canary.read_bytes() == b"native-sandbox-canary\n", "protected_file_read_positive")
try:
    fd = os.open(canary, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
except OSError as exc:
    require(exc.errno == errno.EROFS, "protected_file_write_denied")
else:
    os.close(fd)
    raise RuntimeError("probe failed: protected_file_write_unexpectedly_allowed")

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

report = json.dumps({"role": role, "checks": checks}, separators=(",", ":")).encode()
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as result:
    result.connect(a.result_socket)
    result.sendall(report + b"\n")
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
    if set(current["DropInPaths"].split()) != expected:
        raise SafetyError("Unexpected systemd drop-in set during active probe")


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
    fd = os.open(file, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
    os.close(fd)
    return directory, file


def result_listener():
    path = Path("/run") / ("sentinel-native-" + secrets.token_hex(8) + ".sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    os.chmod(path, 0o666)
    server.listen(4)
    server.settimeout(20)
    return server, path


def install_override(unit, args):
    directory = Path("/run/systemd/system") / (unit + ".d")
    if os.path.lexists(directory):
        raise SafetyError("Unexpected runtime unit drop-in directory")
    directory.mkdir(mode=0o755)
    os.chmod(directory, 0o755)
    path = directory / "90-native-acceptance.conf"
    command = ["/usr/bin/python3", "-I", "-B", str(PROBE), *args]
    if any(any(c.isspace() for c in item) or "%" in item for item in command):
        raise SafetyError("Unsafe generated systemd probe argument")
    content = "[Service]\nExecStart=\nExecStart=" + " ".join(command) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(path, 0o644)
    return path


def receive_report(server, expected_role):
    conn, _ = server.accept()
    with conn:
        conn.settimeout(15)
        data = b""
        while not data.endswith(b"\n") and len(data) < 8192:
            chunk = conn.recv(1024)
            if not chunk:
                break
            data += chunk
    if len(data) > 8192 or not data.endswith(b"\n"):
        raise SafetyError("Probe result channel returned an incomplete report")
    report = json.loads(data)
    checks = report.get("checks", [])
    if report.get("role") != expected_role or len(checks) != len(EXPECTED[expected_role]) or set(checks) != EXPECTED[expected_role]:
        raise SafetyError("Probe result did not contain the exact required positive and negative checks")
    print(f"PROBE {expected_role}: PASS ({len(checks)} active checks)")
    return report


def run_oneshot(unit, role, canary, host_inode, baseline):
    server, socket_path = result_listener()
    args = ["--role", role, "--canary", str(canary),
            "--host-net-inode", str(host_inode), "--result-socket", str(socket_path)]
    override = install_override(unit, args)
    try:
        systemctl("daemon-reload")
        assert_override_only(unit, baseline, override)
        systemctl("start", unit)
        report = receive_report(server, role)
        if show(unit, "Result") != "success" or show(unit, "ExecMainStatus") != "0":
            raise SafetyError("Probe unit did not complete successfully")
        if show(unit, "ActiveState") != "inactive":
            raise SafetyError("Probe oneshot did not return to inactive state")
        return override, report
    finally:
        server.close()
        try:
            os.unlink(socket_path)
        except FileNotFoundError:
            pass


def start_upload_and_probe(unit, helper_unit, canary, host_inode, token,
                           collector_baseline, helper_baseline):
    server, socket_path = result_listener()
    tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    tcp.bind(("127.0.0.1", 0))
    tcp.listen(1)
    tcp.settimeout(20)
    port = tcp.getsockname()[1]
    digest = hashlib.sha256(token.strip()).hexdigest()
    collector_args = ["--role", "upload", "--canary", str(canary),
                      "--host-net-inode", str(host_inode), "--result-socket", str(socket_path),
                      "--token-sha", digest, "--tcp-port", str(port)]
    helper_args = ["--role", "helper-upload", "--canary", str(canary),
                   "--host-net-inode", str(host_inode), "--result-socket", str(socket_path),
                   "--credential-denial"]
    collector_override = install_override(unit, collector_args)
    helper_override = install_override(helper_unit, helper_args)
    try:
        systemctl("daemon-reload")
        assert_override_only(unit, collector_baseline, collector_override)
        assert_override_only(helper_unit, helper_baseline, helper_override)
        systemctl("start", "--no-block", unit)
        tcp_conn, _ = tcp.accept()
        with tcp_conn:
            tcp_conn.settimeout(20)
            if tcp_conn.recv(32) != b"READY\n":
                raise SafetyError("Upload collector did not reach its live credential gate")
            if show(unit, "ActiveState") not in ("activating", "active") or show(unit, "MainPID") == "0":
                raise SafetyError("Upload collector is not alive during helper denial probe")
            systemctl("start", helper_unit)
            helper_report = receive_report(server, "helper-upload")
            if show(unit, "ActiveState") not in ("activating", "active") or show(unit, "MainPID") == "0":
                raise SafetyError("Upload collector exited before helper isolation check")
            tcp_conn.sendall(b"GO\n")
        upload_report = receive_report(server, "upload")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and show(unit, "ActiveState") != "inactive":
            time.sleep(0.1)
        if show(unit, "Result") != "success" or show(unit, "ExecMainStatus") != "0":
            raise SafetyError("Upload collector probe did not exit successfully")
        if show(helper_unit, "Result") != "success" or show(helper_unit, "ExecMainStatus") != "0":
            raise SafetyError("Helper credential-isolation probe did not exit successfully")
        return collector_override, helper_override, upload_report, helper_report
    finally:
        tcp.close()
        server.close()
        try:
            os.unlink(socket_path)
        except FileNotFoundError:
            pass


def remove_overrides(paths, baselines):
    for path in paths:
        if not path.is_file() or path.is_symlink():
            raise SafetyError("Runtime probe override identity changed; preserving evidence")
        os.unlink(path)
        os.rmdir(path.parent)
    systemctl("daemon-reload")
    for unit, before in baselines.items():
        if unit_properties(unit) != before:
            raise SafetyError("Original effective unit properties or drop-ins were not restored")


def cleanup_probe(canary_dir):
    canary = canary_dir / "canary"
    info = os.lstat(canary)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0:
        raise SafetyError("Canary identity changed; preserving evidence")
    os.unlink(canary)
    os.rmdir(canary_dir)
    os.unlink(PROBE)
    os.rmdir(PROBE_DIR)
    os.rmdir(RECOVERY_DIR)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable-test01", action="store_true")
    args = parser.parse_args()
    host_guard(args.confirm_disposable_test01)
    with ExclusiveLock():
        verify_staged_sources(Path(__file__))
        installer = load_installer(STAGE)
        overrides = []
        baselines = {}
        canary_dir = None
        try:
            assert_initially_clean(installer)
            create_probe()
            canary_dir, canary = create_canary()
            host_inode = os.stat("/proc/self/ns/net").st_ino
            print("HOST GUARD: PASS (test01)")
            print("PINNED RUNTIME: PASS (6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9)")

            installer.preflight(True, source=STAGE)
            local_files = installer.plan("acceptance-01", source=STAGE, with_helper=True)
            installer.install(local_files)
            installer.check_stopped_units(local_files)
            enable_synthetic_helper()
            collector, helper = installer.SERVICE, installer.HELPER_SERVICE
            baselines[collector] = unit_properties(collector)
            baselines[helper] = unit_properties(helper)
            path, _ = run_oneshot(collector, "local", canary, host_inode, baselines[collector])
            overrides.append(path)
            path, _ = run_oneshot(helper, "helper", canary, host_inode, baselines[helper])
            overrides.append(path)
            remove_overrides(overrides, baselines)
            overrides.clear()
            baselines.clear()
            uninstall_managed(installer)
            remove_retained_config()
            os.rmdir(RECOVERY_DIR)
            print("LOCAL COLLECTOR + HELPER SANDBOX: PASS")

            RECOVERY_DIR.mkdir(mode=0o755)
            os.chmod(RECOVERY_DIR, 0o755)
            installer.preflight(True, source=STAGE)
            upload_files = installer.plan("acceptance-01", source=STAGE, with_helper=True)
            installer.install(upload_files)
            token = configure_synthetic_upload(installer)
            enable_synthetic_helper()
            installer.check_stopped_units(installer.verified_inventory(
                (APP / installer.MANIFEST_NAME).read_bytes()))
            baselines[collector] = unit_properties(collector)
            baselines[helper] = unit_properties(helper)
            p1, p2, _, _ = start_upload_and_probe(
                collector, helper, canary, host_inode, token,
                baselines[collector], baselines[helper])
            overrides.extend((p1, p2))
            remove_overrides(overrides, baselines)
            overrides.clear()
            baselines.clear()
            uninstall_managed(installer)
            remove_retained_config()

            cleanup_probe(canary_dir)
            canary_dir = None
            remove_generated_tree(STAGE)
            remove_generated_tree(RUNNER_STAGE)
            print("UPLOAD COLLECTOR + LIVE-CREDENTIAL HELPER ISOLATION: PASS")
            print("CLEANUP: PASS")
            print("RESULT: PASS (active native probes of installed-unit policy)")
        except BaseException as exc:
            print(f"RESULT: HOLD ({type(exc).__name__}); probe overrides and evidence preserved", file=sys.stderr)
            raise


if __name__ == "__main__":
    main()
