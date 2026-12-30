"""Shared safety and pinned-runtime helpers for native acceptance runners."""
from __future__ import annotations

import fcntl
import importlib.util
import io
import os
from pathlib import Path, PurePosixPath
import platform
import socket
import stat
import subprocess
import tarfile

RUNTIME_COMMIT = "6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9"
RUNTIME_TREE = "f1cdceea1822f53f9a009a726e7b3a1b20b74101"
HOST = "test01"
TEST_HOST = "acceptance-01"
STAGE = Path("/opt/sentinel-alpha3-native-acceptance-source")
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


def systemctl(*args, capture=True, check=True):
    return command(["/usr/bin/systemctl", *args], capture=capture, check=check)


def show(unit: str, prop: str) -> str:
    return systemctl("show", "-p", prop, "--value", unit).stdout.strip()


def host_guard(confirmed: bool):
    if not confirmed:
        raise SafetyError("Explicit disposable-host confirmation is required")
    if platform.system() != "Linux" or socket.gethostname().split(".")[0] != HOST:
        raise SafetyError("Host guard rejected this machine; expected test01")
    if os.geteuid() != 0 or os.getegid() != 0:
        raise SafetyError("Run the acceptance runner with effective UID and GID 0")
    if Path("/proc/1/comm").read_text().strip() != "systemd":
        raise SafetyError("A running systemd system manager is required")
    for directory in (Path("/opt"), Path("/etc"), Path("/etc/systemd"),
                      Path("/etc/systemd/system"), Path("/run"), Path("/run/lock")):
        info = os.lstat(directory)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0:
            raise SafetyError("A required system parent is not a root-owned directory")
        if info.st_mode & 0o022 and not (directory == Path("/run/lock") and info.st_mode & stat.S_ISVTX):
            raise SafetyError("A required system parent is group/world writable")


class ExclusiveLock:
    def __init__(self):
        self.fd = None

    def __enter__(self):
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        try:
            self.fd = os.open(LOCK, flags, 0o600)
        except OSError:
            raise SafetyError("Could not open the native-runner lock") from None
        info = os.fstat(self.fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            os.close(self.fd)
            self.fd = None
            raise SafetyError("Unsafe native-runner lock metadata")
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self.fd)
            self.fd = None
            raise SafetyError("Another native acceptance runner is active") from None
        return self

    def __exit__(self, *_):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)


def repository_root(script: Path) -> Path:
    root = script.resolve().parents[2]
    result = command(["/usr/bin/git", "-c", f"safe.directory={root}", "-C", str(root),
                      "rev-parse", "--show-toplevel"])
    if Path(result.stdout.strip()).resolve() != root:
        raise SafetyError("Runner is not inside the expected Git worktree")
    command(["/usr/bin/git", "-c", f"safe.directory={root}", "-C", str(root),
             "cat-file", "-e", f"{RUNTIME_COMMIT}^{{commit}}"])
    tree = command(["/usr/bin/git", "-c", f"safe.directory={root}", "-C", str(root),
                    "rev-parse", f"{RUNTIME_COMMIT}^{{tree}}"]).stdout.strip()
    if tree != RUNTIME_TREE:
        raise SafetyError("Pinned runtime tree does not match the reviewed tree")
    return root


def _safe_extract_archive(data: bytes, destination: Path):
    destination.mkdir(mode=0o755)
    os.chmod(destination, 0o755)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for member in archive.getmembers():
            rel = PurePosixPath(member.name)
            if rel.is_absolute() or not rel.parts or any(p in ("", ".", "..") for p in rel.parts):
                raise SafetyError("Pinned source archive contains an unsafe path")
            target = destination.joinpath(*rel.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True, mode=0o755)
                os.chmod(target, 0o755)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                os.chmod(target.parent, 0o755)
                source = archive.extractfile(member)
                if source is None:
                    raise SafetyError("Pinned source archive has an unreadable file")
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                             getattr(os, "O_NOFOLLOW", 0), 0o644)
                with os.fdopen(fd, "wb") as out:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                os.chmod(target, 0o644)
            else:
                raise SafetyError("Pinned source archive contains a non-regular entry")


def stage_runtime(root: Path) -> Path:
    if os.path.lexists(STAGE):
        raise SafetyError("Pinned runtime staging path already exists")
    result = subprocess.run(
        ["/usr/bin/git", "-c", f"safe.directory={root}", "-C", str(root),
         "archive", RUNTIME_COMMIT],
        capture_output=True, check=True, timeout=45, cwd="/", env=ENV,
    )
    _safe_extract_archive(result.stdout, STAGE)
    installer_path = STAGE / "deploy" / "install.py"
    if not installer_path.is_file() or installer_path.is_symlink():
        raise SafetyError("Pinned installer is missing from staged source")
    return STAGE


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
    for path in (ETC, *sorted(ETC.rglob("*"))):
        info = os.lstat(path)
        if stat.S_ISREG(info.st_mode):
            data = path.read_bytes()
        elif stat.S_ISDIR(info.st_mode):
            data = None
        else:
            raise SafetyError("Unexpected retained configuration object")
        result[str(path.relative_to(ETC))] = (
            data, info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode), info.st_ino)
    return result


def remove_retained_config():
    if not os.path.lexists(ETC):
        return
    actual = set(ETC.iterdir())
    allowed = {ETC / "agent.toml", ETC / "write-token"}
    if not actual or actual - allowed or ETC / "agent.toml" not in actual:
        raise SafetyError("Retained configuration has unexpected entries; preserving evidence")
    for path in actual:
        info = os.lstat(path)
        expected_mode = 0o600 if path.name == "write-token" else 0o644
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0
                or stat.S_IMODE(info.st_mode) != expected_mode):
            raise SafetyError("Retained fixture file identity changed; preserving evidence")
        os.unlink(path)
    os.rmdir(ETC)


def remove_generated_tree(root: Path):
    if not os.path.lexists(root):
        return
    for current, dirs, files in os.walk(root, topdown=False, followlinks=False):
        base = Path(current)
        for name in files:
            path = base / name
            info = os.lstat(path)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0:
                raise SafetyError("Generated staging tree changed; preserving evidence")
            os.unlink(path)
        for name in dirs:
            path = base / name
            info = os.lstat(path)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0:
                raise SafetyError("Generated staging directory changed; preserving evidence")
            os.rmdir(path)
    os.rmdir(root)
