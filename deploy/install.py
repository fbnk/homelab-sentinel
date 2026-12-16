#!/usr/bin/env python3
"""Explicit fresh local-only installation; never start or enable a unit."""
import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tomllib

NAME = "homelab-sentinel-oss"
SERVICE = NAME + ".service"
TIMER = NAME + ".timer"
SOURCE = Path(__file__).resolve().parents[1]
APP = Path("/opt") / NAME
ETC = Path("/etc") / NAME
UNITS = Path("/etc/systemd/system")
SYSTEMCTL = "/usr/bin/systemctl"
ANALYZE = "/usr/bin/systemd-analyze"
PYTHON = "/usr/bin/python3"
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "SYSTEMD_COLORS": "0"}


def host_name(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}", value):
        raise ValueError("Invalid host identifier")
    return value


def config_bytes(host):
    host_name(host)
    data = f'[agent]\nname = "{host}"\n\n[system]\ndisk_path = "/"\n\n[transport]\nenabled = false\n'
    return data.encode("ascii")


def source_bytes(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
        raise ValueError(f"Unexpected source file: {path.name}")
    return path.read_bytes()


def plan(host, source=SOURCE):
    """Pure filesystem read; no subprocess, root, network or system writes."""
    package = source / "sentinel"
    if not stat.S_ISDIR(package.lstat().st_mode):
        raise ValueError("Unexpected source package")
    modules = sorted(package.glob("*.py"))
    if not {"__init__.py", "__main__.py", "config.py", "agent.py", "transport.py"} <= {p.name for p in modules}:
        raise ValueError("Incomplete source package")
    files = {APP / "sentinel" / p.name: source_bytes(p) for p in modules}
    files[ETC / "agent.toml"] = config_bytes(host)
    for name in (SERVICE, TIMER):
        files[UNITS / name] = source_bytes(source / "deploy/systemd" / name)
    return files


def trusted_directory(path):
    # Reject symlinks, non-root ownership and writable parents.
    for p in [*reversed(path.parents), path]:
        info = p.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError(f"Untrusted directory: {p}")


def absent(path):
    # A dangling symlink is a collision too.
    if os.path.lexists(path):
        raise ValueError(f"Existing path; refusing to overwrite: {path}")


def run(*args, capture=False, check=True):
    return subprocess.run(args, check=check, text=True, capture_output=capture,
                          env=ENV, cwd="/", timeout=45)


def preflight():
    if sys.platform != "linux" or os.geteuid() != 0:
        raise ValueError("Installation requires Linux and root")
    if Path("/proc/1/comm").read_text().strip() != "systemd":
        raise ValueError("A running systemd system manager is required")
    for p in (APP.parent, ETC.parent, UNITS, SOURCE, SOURCE / "sentinel",
              SOURCE / "deploy", SOURCE / "deploy/systemd"):
        trusted_directory(p)
    for p in [Path(__file__), *sorted((SOURCE / "sentinel").glob("*.py")),
              SOURCE / "deploy/systemd" / SERVICE, SOURCE / "deploy/systemd" / TIMER]:
        info = p.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError(f"Untrusted installation source: {p}")
    for p in (APP, ETC, UNITS / SERVICE, UNITS / TIMER):
        absent(p)
    run(PYTHON, "-I", "-c", "import sys; assert sys.version_info >= (3, 11)")
    # Inspect the manager's actual unit search path, including runtime units,
    # dangling aliases and name-specific or prefix-wide drop-in directories.
    paths = run(SYSTEMCTL, "show", "-p", "UnitPath", "--value", capture=True).stdout.split()
    if not paths or str(UNITS) not in paths or not all(Path(p).is_absolute() for p in paths):
        raise ValueError("Could not establish systemd unit search paths")
    for name in (SERVICE, TIMER):
        suffix = name.rsplit(".", 1)[1]
        prefixes = [name + ".d", suffix + ".d"]
        parts = NAME.split("-")
        prefixes.extend("-".join(parts[:i]) + "-." + suffix + ".d" for i in range(1,len(parts)))
        for raw in paths:
            base = Path(raw)
            for item in (name, *prefixes):
                absent(base / item)
            # Do not silently inherit existing enablement links.
            for pattern in ("*.wants", "*.requires", "*.upholds"):
                for directory in base.glob(pattern):
                    absent(directory / name)
        result = run(SYSTEMCTL, "show", "-p", "LoadState", "--value", name,
                     capture=True, check=False)
        if result.returncode not in (0, 1, 4) or result.stdout.strip() != "not-found":
            raise ValueError(f"Unit already exists or manager check failed: {name}")


def write_new(path, data, created):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    created.append(path)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fchmod(stream.fileno(), 0o644)
        os.fsync(stream.fileno())


def install(files, *, app=APP, etc=ETC, units=UNITS, runner=run):
    """Create only new paths; best-effort rollback of paths created this run.
    Caller must preflight and exclude concurrent administrative changes.
    Keyword injection is for offline tests, not exposed by the CLI.
    """
    created = []
    reload_attempted = False
    try:
        for directory in (app, app / "sentinel", etc):
            directory.mkdir(mode=0o755)
            created.append(directory)
            directory.chmod(0o755)
        # Install code and config before exposing systemd unit definitions.
        for path, data in files.items():
            write_new(path, data, created)
        runner(ANALYZE, "verify", str(units / SERVICE), str(units / TIMER))
        reload_attempted = True
        runner(SYSTEMCTL, "daemon-reload")
    except BaseException:
        failures = []
        for path in reversed(created):
            try:
                if path.is_dir() and not path.is_symlink():
                    path.rmdir()
                else:
                    path.unlink()
            except OSError:
                failures.append(str(path))
        if reload_attempted:
            try:
                runner(SYSTEMCTL, "daemon-reload")
            except Exception:
                failures.append("systemd daemon-reload")
        if failures:
            print("Rollback incomplete; inspect: " + ", ".join(failures), file=sys.stderr)
        raise


def main():
    parser = argparse.ArgumentParser(description="Homelab Sentinel OSS local-only installer")
    parser.add_argument("--host", required=True, help="Unique host identifier")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="Print installation plan only")
    mode.add_argument("--install", action="store_true", help="Create fresh local-only installation")
    args = parser.parse_args()
    try:
        if args.install:
            preflight()
        files = plan(args.host)
        print("Mode: local-only; upload disabled; no credentials; no automatic start")
        print("Host:", args.host)
        for path in files:
            print("CREATE", path)
        if args.install:
            install(files)
            print("Installed. Service and timer have not been started or enabled.")
            print("Review effective units before manually starting anything.")
        else:
            print("Plan only. No system changes performed.")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Installation refused or failed: {exc}\n")


if __name__ == "__main__":
    main()
