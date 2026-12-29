#!/usr/bin/env python3
"""Explicit installation management; never start or enable a unit."""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
import warnings
from urllib.parse import urlsplit

NAME = "homelab-sentinel-oss"
SERVICE = NAME + ".service"
TIMER = NAME + ".timer"
HELPER_SERVICE = NAME + "-helper.service"
HELPER_TIMER = NAME + "-helper.timer"
MANIFEST_NAME = "install-manifest.json"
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



def unit_names(with_helper=False):
    return (SERVICE, TIMER, HELPER_SERVICE, HELPER_TIMER) if with_helper else (SERVICE, TIMER)


def managed_key(path, *, app=APP, units=UNITS):
    # Only known application modules, exact unit names and upload drop-in.
    # User configuration and secrets never belong to the managed inventory.
    if path.parent == app / "sentinel" and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.py", path.name):
        return "app/sentinel/" + path.name
    if path.parent == units and path.name in unit_names(True):
        return "units/" + path.name
    if path == units / (SERVICE + ".d") / "10-upload.conf":
        return "units/" + SERVICE + ".d/10-upload.conf"
    raise ValueError(f"Not a managed installation path: {path}")


def manifest_bytes(files, *, app=APP, etc=ETC, units=UNITS):
    entries = {}
    for path, data in files.items():
        if path in (etc / "agent.toml", app / MANIFEST_NAME):
            continue
        key = managed_key(path, app=app, units=units)
        entries[key] = hashlib.sha256(data).hexdigest()
    return (json.dumps({"schema_version": 1, "files": entries},
                       sort_keys=True, indent=2) + "\n").encode("ascii")



def read_manifest(raw, *, app=APP, units=UNITS):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate manifest key")
            result[key] = value
        return result

    data = json.loads(raw, object_pairs_hook=unique)
    if (not isinstance(data, dict) or set(data) != {"schema_version", "files"}
            or type(data["schema_version"]) is not int or data["schema_version"] != 1
            or not isinstance(data["files"], dict) or len(data["files"]) > 256):
        raise ValueError("Invalid installation manifest")
    paths = {}
    for key, digest in data["files"].items():
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Invalid managed file digest")
        if key.startswith("app/"):
            path = app / key[4:]
        elif key.startswith("units/"):
            path = units / key[6:]
        else:
            raise ValueError("Invalid managed file key")
        if managed_key(path, app=app, units=units) != key:
            raise ValueError("Noncanonical managed file key")
        paths[path] = digest
    if not {units / SERVICE, units / TIMER,
            *(app / "sentinel" / name for name in
              ("__init__.py", "__main__.py", "config.py", "agent.py", "transport.py"))} <= paths.keys():
        raise ValueError("Incomplete installation manifest")
    if (units / HELPER_SERVICE in paths) != (units / HELPER_TIMER in paths):
        raise ValueError("Incomplete helper units")
    return paths


def verified_inventory(raw, *, app=APP, units=UNITS):
    paths = read_manifest(raw, app=app, units=units)
    contents = {}
    for path, digest in paths.items():
        trusted_directory(path.parent)
        trusted_file(path)
        data = source_bytes(path)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Managed file changed: {path}")
        contents[path] = data
    if set((app / "sentinel").iterdir()) != {p for p in paths if p.parent == app / "sentinel"}:
        raise ValueError("Unexpected installed package entries")
    return contents


def plan(host, source=SOURCE, *, with_helper=False):
    """Pure filesystem read; no subprocess, root, network or system writes."""
    package = source / "sentinel"
    if not stat.S_ISDIR(package.lstat().st_mode):
        raise ValueError("Unexpected source package")
    modules = sorted(package.glob("*.py"))
    if not {"__init__.py", "__main__.py", "config.py", "agent.py", "transport.py"} <= {p.name for p in modules}:
        raise ValueError("Incomplete source package")
    files = {APP / "sentinel" / p.name: source_bytes(p) for p in modules}
    files[ETC / "agent.toml"] = config_bytes(host)
    for name in unit_names(with_helper):
        files[UNITS / name] = source_bytes(source / "deploy/systemd" / name)
    files[APP / MANIFEST_NAME] = manifest_bytes(files)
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


def preflight(with_helper=False, *, preserve_config=False, source=SOURCE, app=APP,
              etc=ETC, units=UNITS, runtime=Path("/run") / NAME, runner=run):
    if sys.platform != "linux" or os.geteuid() != 0:
        raise ValueError("Installation requires Linux and root")
    if Path("/proc/1/comm").read_text().strip() != "systemd":
        raise ValueError("A running systemd system manager is required")
    for p in (app.parent, etc.parent, units, source, source / "sentinel",
              source / "deploy", source / "deploy/systemd"):
        trusted_directory(p)
    for p in [Path(__file__), *sorted((source / "sentinel").glob("*.py")),
              *(source / "deploy/systemd" / name for name in unit_names(with_helper))]:
        info = p.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError(f"Untrusted installation source: {p}")
    for p in (app, *(units / name for name in unit_names(True)), runtime):
        absent(p)
    if preserve_config:
        trusted_directory(etc)
    else:
        absent(etc)
    runner(PYTHON, "-I", "-c", "import sys; assert sys.version_info >= (3, 11)")
    # Inspect the manager's actual unit search path, including runtime units,
    # dangling aliases and name-specific or prefix-wide drop-in directories.
    paths = runner(SYSTEMCTL, "show", "-p", "UnitPath", "--value", capture=True).stdout.split()
    if not paths or str(units) not in paths or not all(Path(p).is_absolute() for p in paths):
        raise ValueError("Could not establish systemd unit search paths")
    for name in unit_names(True):
        suffix = name.rsplit(".", 1)[1]
        prefixes = [name + ".d", suffix + ".d"]
        parts = name.rsplit(".", 1)[0].split("-")
        prefixes.extend("-".join(parts[:i]) + "-." + suffix + ".d" for i in range(1,len(parts)))
        for raw in paths:
            base = Path(raw)
            for item in (name, *prefixes):
                absent(base / item)
            # Do not silently inherit existing enablement links.
            for pattern in ("*.wants", "*.requires", "*.upholds"):
                for directory in base.glob(pattern):
                    absent(directory / name)
        result = runner(SYSTEMCTL, "show", "-p", "LoadState", "--value", name,
                     capture=True, check=False)
        if result.returncode not in (0, 1, 4) or result.stdout.strip() != "not-found":
            raise ValueError(f"Unit already exists or manager check failed: {name}")


def write_new(path, data, created, mode=0o644):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    created.append(path)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fchmod(stream.fileno(), mode)
        os.fsync(stream.fileno())


def require_reinstall_identity():
    if os.geteuid() != 0 or os.getegid() != 0:
        raise ValueError("Reinstall requires effective UID and GID 0")


def verify_reinstall_paths(directories, files):
    # Match the ownership, modes and types required for managed uninstall.
    for directory in directories:
        trusted_directory(directory)
        require_removal_mode(directory, 0o755)
    for path in files:
        trusted_file(path)
        require_removal_mode(path, 0o644)


def install(files, *, app=APP, etc=ETC, units=UNITS, runner=run,
            preserve_config=False, check_units=None):
    """Create only new paths; best-effort rollback of paths created this run.
    Caller must preflight and exclude concurrent administrative changes.
    Keyword injection is for offline tests, not exposed by the CLI.
    """
    directories = [app, app / "sentinel"]
    if preserve_config:
        require_reinstall_identity()
        if any(path.is_relative_to(etc) for path in files):
            raise ValueError("Reinstall must not write retained configuration")
        if units / (SERVICE + ".d") / "10-upload.conf" in files:
            directories.append(units / (SERVICE + ".d"))
    else:
        directories.append(etc)
    created = []
    reload_attempted = False
    try:
        for directory in directories:
            directory.mkdir(mode=0o755)
            created.append(directory)
            directory.chmod(0o755)
        # Install code and config before exposing systemd unit definitions.
        for path, data in files.items():
            write_new(path, data, created)
        if preserve_config:
            verify_reinstall_paths(directories, files)
        names = unit_names((units / HELPER_SERVICE) in files)
        runner(ANALYZE, "verify", *(str(units / name) for name in names))
        reload_attempted = True
        runner(SYSTEMCTL, "daemon-reload")
        if check_units is not None:
            check_units(files, units=units, runner=runner)
        if preserve_config:
            verify_reinstall_paths(directories, files)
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



def upload_config(host, origin):
    host_name(host)
    # Restrict the setup interface to the same ordinary HTTPS DNS origins as
    # the widget. No credentials, paths, escapes or IP literals.
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?", origin):
        raise ValueError("Expected an HTTPS DNS origin")
    parts = urlsplit(origin)
    labels = parts.hostname.split(".")
    if (len(parts.hostname) > 253 or len(labels) < 2 or not any(c.isalpha() for c in labels[-1])
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in labels)
            or parts.port == 0):
        raise ValueError("Expected an HTTPS DNS origin")
    origin = origin.rstrip("/")
    return (config_bytes(host).decode().replace("enabled = false", "enabled = true")
            + f'url = "{origin}"\n'
            + f'token_file = "/run/credentials/{SERVICE}/write_token"\n').encode("ascii")


def token_bytes(token):
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ValueError("Expected a 64-character lowercase hexadecimal write token")
    return (token + "\n").encode("ascii")


def prompt_token():
    if not sys.stdin.isatty():
        raise ValueError("Interactive terminal required for secret entry")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return token_bytes(getpass.getpass("Write token (hidden): "))
        except getpass.GetPassWarning:
            raise ValueError("Hidden input unavailable; refusing to read token") from None


def trusted_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError(f"Untrusted file: {path}")


def upload_preflight(previous_host):
    if sys.platform != "linux" or os.geteuid() != 0:
        raise ValueError("Configuration requires Linux and root")
    if Path("/proc/1/comm").read_text().strip() != "systemd":
        raise ValueError("A running systemd system manager is required")
    for p in (SOURCE, SOURCE / "deploy", SOURCE / "deploy/systemd", SOURCE / "sentinel",
              APP, APP / "sentinel", ETC, UNITS):
        trusted_directory(p)
    for p in (Path(__file__), SOURCE / "deploy/systemd/upload.conf.example",
              ETC / "agent.toml"):
        trusted_file(p)
    with_helper = any(os.path.lexists(UNITS / name)
                      for name in (HELPER_SERVICE, HELPER_TIMER))
    expected = reviewed_files(with_helper=with_helper, with_upload=False)
    compare_reviewed(expected)
    manifest = APP / MANIFEST_NAME
    if os.path.lexists(manifest):
        trusted_file(manifest)
        if verified_inventory(source_bytes(manifest)) != expected:
            raise ValueError("Installation manifest differs from reviewed local layout")
    check_stopped_units(expected)
    for p in (ETC / "write-token", UNITS / (SERVICE + ".d")):
        absent(p)
    if source_bytes(ETC / "agent.toml") != config_bytes(previous_host):
        raise ValueError("Configuration differs from fresh minimal local setup; refusing to overwrite")


def replace_config(path, data):
    fd, temp = tempfile.mkstemp(prefix=".agent-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.lexists(temp):
            os.unlink(temp)


def configure_upload(old, new, token, dropin, *, etc=ETC, units=UNITS, runner=run,
                     inventory=None):
    """Prepare upload, but never start or enable. Caller preflights first."""
    cfg = etc / "agent.toml"
    folder = units / (SERVICE + ".d")
    created = []
    replaced = False
    inventory_replaced = False
    reload_attempted = False
    if source_bytes(cfg) != old:
        raise ValueError("Configuration changed; refusing to overwrite")
    try:
        write_new(etc / "write-token", token, created, mode=0o600)
        folder.mkdir(mode=0o755)
        created.append(folder)
        folder.chmod(0o755)
        write_new(folder / "10-upload.conf", dropin, created)
        replace_config(cfg, new)
        replaced = True
        if inventory is not None:
            manifest_path, old_manifest, new_manifest = inventory
            if source_bytes(manifest_path) != old_manifest:
                raise ValueError("Installation manifest changed")
            replace_config(manifest_path, new_manifest)
            inventory_replaced = True
        runner(ANALYZE, "verify", str(units / SERVICE), str(units / TIMER))
        reload_attempted = True
        runner(SYSTEMCTL, "daemon-reload")
    except BaseException:
        failures = []
        if inventory_replaced:
            try:
                replace_config(manifest_path, old_manifest)
            except OSError:
                failures.append(str(manifest_path))
        if replaced:
            try:
                replace_config(cfg, old)
            except OSError:
                failures.append(str(cfg))
        for path in reversed(created):
            try:
                if path == folder:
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



def reviewed_files(*, with_helper, with_upload, source=SOURCE, app=APP, units=UNITS):
    mapping = {app / "sentinel" / p.name: p for p in sorted((source / "sentinel").glob("*.py"))}
    for name in unit_names(with_helper):
        mapping[units / name] = source / "deploy/systemd" / name
    if with_upload:
        mapping[units / (SERVICE + ".d") / "10-upload.conf"] = source / "deploy/systemd/upload.conf.example"
    result = {}
    for dest, path in mapping.items():
        trusted_directory(path.parent)
        trusted_file(path)
        result[dest] = source_bytes(path)
    # Validate that the reviewed source includes the required core.
    read_manifest(manifest_bytes(result, app=app, units=units), app=app, units=units)
    return result


def compare_reviewed(expected, *, app=APP):
    for path, data in expected.items():
        trusted_directory(path.parent)
        trusted_file(path)
        if source_bytes(path) != data:
            raise ValueError(f"Installed file differs from reviewed source: {path}")
    if set((app / "sentinel").iterdir()) != {p for p in expected if p.parent == app / "sentinel"}:
        raise ValueError("Unexpected installed package entries")


def check_stopped_units(files, *, units=UNITS, runner=run):
    paths = runner(SYSTEMCTL, "show", "-p", "UnitPath", "--value", capture=True).stdout.split()
    if not paths or str(units) not in paths or not all(Path(p).is_absolute() for p in paths):
        raise ValueError("Could not establish systemd unit search paths")
    for name in unit_names(True):
        installed = units / name in files
        dropin = units / (name + ".d") / "10-upload.conf"
        allowed_dropin = dropin in files
        suffix = name.rsplit(".", 1)[1]
        parts = name.rsplit(".", 1)[0].split("-")
        prefixes = [suffix + ".d", *("-".join(parts[:i]) + "-." + suffix + ".d"
                                    for i in range(1, len(parts)))]
        for raw in paths:
            base = Path(raw)
            if not (installed and base == units):
                absent(base / name)
            for prefix in prefixes:
                absent(base / prefix)
            folder = base / (name + ".d")
            if allowed_dropin and base == units:
                trusted_directory(folder)
                if set(folder.iterdir()) != {dropin}:
                    raise ValueError("Unexpected upload drop-in entries")
            else:
                absent(folder)
            for pattern in ("*.wants", "*.requires", "*.upholds"):
                for directory in base.glob(pattern):
                    absent(directory / name)
        def prop(key):
            return runner(SYSTEMCTL, "show", "-p", key, "--value", name,
                          capture=True, check=False).stdout.strip()
        if not installed:
            if prop("LoadState") != "not-found":
                raise ValueError(f"Unexpected installed unit: {name}")
            continue
        if (prop("LoadState") != "loaded" or prop("FragmentPath") != str(units / name)
                or prop("DropInPaths") != (str(dropin) if allowed_dropin else "")
                or prop("NeedDaemonReload") != "no"):
            raise ValueError(f"Unexpected effective unit configuration: {name}")
        if prop("ActiveState") != "inactive":
            raise ValueError(f"Stop unit before proceeding: {name}")
        if prop("UnitFileState") != ("disabled" if suffix == "timer" else "static"):
            raise ValueError(f"Unexpected enablement; disable timer before proceeding: {name}")


def adoption_preflight(host, *, with_helper, with_upload):
    if sys.platform != "linux" or os.geteuid() != 0:
        raise ValueError("Adoption requires Linux and root")
    if Path("/proc/1/comm").read_text().strip() != "systemd":
        raise ValueError("A running systemd system manager is required")
    for p in (SOURCE, SOURCE / "deploy", SOURCE / "deploy/systemd", SOURCE / "sentinel",
              APP, APP / "sentinel", ETC, UNITS):
        trusted_directory(p)
    trusted_file(Path(__file__))
    absent(APP / MANIFEST_NAME)
    cfg = ETC / "agent.toml"
    trusted_file(cfg)
    config = tomllib.loads(source_bytes(cfg).decode("utf-8"))
    if config.get("agent", {}).get("name") != host_name(host):
        raise ValueError("Installed host identifier differs")
    transport = config.get("transport", {})
    if transport.get("enabled", False) is not with_upload:
        raise ValueError("Explicit upload selection differs from installed configuration")
    token = ETC / "write-token"
    if with_upload:
        trusted_file(token)
        if stat.S_IMODE(token.lstat().st_mode) != 0o600 or token.lstat().st_gid != 0:
            raise ValueError("Unexpected source credential permissions")
        if transport.get("token_file") != f"/run/credentials/{SERVICE}/write_token":
            raise ValueError("Unexpected installed credential path")
    else:
        absent(token)
    expected = reviewed_files(with_helper=with_helper, with_upload=with_upload)
    compare_reviewed(expected)
    check_stopped_units(expected)
    return expected


def adopt(expected, *, app=APP, units=UNITS):
    # Recheck content immediately before creating only the new manifest.
    compare_reviewed(expected, app=app)
    created = []
    try:
        write_new(app / MANIFEST_NAME, manifest_bytes(expected, app=app, units=units), created)
    except BaseException:
        for path in created:
            path.unlink()
        raise



def update_preflight(host):
    if sys.platform != "linux" or os.geteuid() != 0:
        raise ValueError("Update requires Linux and root")
    if Path("/proc/1/comm").read_text().strip() != "systemd":
        raise ValueError("A running systemd system manager is required")
    for p in (SOURCE, SOURCE / "deploy", SOURCE / "deploy/systemd", SOURCE / "sentinel",
              APP, APP / "sentinel", ETC, UNITS):
        trusted_directory(p)
    trusted_file(Path(__file__))
    manifest = APP / MANIFEST_NAME
    trusted_file(manifest)
    raw = source_bytes(manifest)
    old = verified_inventory(raw)
    check_stopped_units(old)
    cfg = ETC / "agent.toml"
    trusted_file(cfg)
    config = tomllib.loads(source_bytes(cfg).decode("utf-8"))
    if config.get("agent", {}).get("name") != host_name(host):
        raise ValueError("Installed host identifier differs")
    with_upload = UNITS / (SERVICE + ".d") / "10-upload.conf" in old
    if config.get("transport", {}).get("enabled", False) is not with_upload:
        raise ValueError("Transport configuration differs from managed upload mode")
    if with_upload:
        token = ETC / "write-token"
        trusted_file(token)
        if stat.S_IMODE(token.lstat().st_mode) != 0o600 or token.lstat().st_gid != 0:
            raise ValueError("Unexpected source credential permissions")
        if config["transport"].get("token_file") != f"/run/credentials/{SERVICE}/write_token":
            raise ValueError("Unexpected installed credential path")
    new = reviewed_files(with_helper=UNITS / HELPER_SERVICE in old, with_upload=with_upload)
    # This first updater supports changes to existing managed files only.
    # A future layout migration must explicitly handle added/removed paths.
    if old.keys() != new.keys():
        raise ValueError("Managed layout changed; explicit migration required")
    for path in (*old, manifest):
        info = path.lstat()
        if info.st_gid != 0 or stat.S_IMODE(info.st_mode) != 0o644:
            raise ValueError(f"Unexpected managed file permissions: {path}")
    # Validate the existing config using the reviewed candidate parser,
    # without running collection or reading the token.
    run(PYTHON, "-I", "-B", "-c",
        "import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
        "from sentinel.config import load_config; load_config(Path(sys.argv[2]))",
        str(SOURCE), str(cfg))
    return raw, old, new


def update_installation(raw, old, new, *, app=APP, units=UNITS, runner=run,
                        check_units=check_stopped_units):
    """Update an unchanged, stopped managed layout; rollback ordinary failures."""
    if old.keys() != new.keys():
        raise ValueError("Managed layout changed; explicit migration required")
    manifest = app / MANIFEST_NAME
    if source_bytes(manifest) != raw:
        raise ValueError("Installation manifest changed")
    compare_reviewed(old, app=app)
    check_units(old, units=units, runner=runner)
    changed = [path for path in old if old[path] != new[path]]
    if not changed:
        return 0
    replaced = []
    manifest_replaced = False
    reload_attempted = False
    try:
        for path in changed:
            replace_config(path, new[path])
            replaced.append(path)
        names = unit_names(units / HELPER_SERVICE in new)
        runner(ANALYZE, "verify", *(str(units / name) for name in names))
        reload_attempted = True
        runner(SYSTEMCTL, "daemon-reload")
        check_units(new, units=units, runner=runner)
        replace_config(manifest, manifest_bytes(new, app=app, units=units))
        manifest_replaced = True
    except BaseException:
        failures = []
        if manifest_replaced:
            try:
                replace_config(manifest, raw)
            except OSError:
                failures.append(str(manifest))
        for path in reversed(replaced):
            try:
                replace_config(path, old[path])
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
    return len(changed)



def uninstall_preflight(host):
    if sys.platform != "linux" or os.geteuid() != 0:
        raise ValueError("Uninstall requires Linux and root")
    if Path("/proc/1/comm").read_text().strip() != "systemd":
        raise ValueError("A running systemd system manager is required")
    for p in (SOURCE, SOURCE / "deploy", APP, APP / "sentinel", ETC, UNITS):
        trusted_directory(p)
    trusted_file(Path(__file__))
    manifest = APP / MANIFEST_NAME
    trusted_file(manifest)
    raw = source_bytes(manifest)
    old = verified_inventory(raw)
    check_stopped_units(old)
    cfg = ETC / "agent.toml"
    trusted_file(cfg)
    config = tomllib.loads(source_bytes(cfg).decode("utf-8"))
    if config.get("agent", {}).get("name") != host_name(host):
        raise ValueError("Installed host identifier differs")
    return raw, old


def require_removal_mode(path, mode):
    info = path.lstat()
    if info.st_gid != 0 or stat.S_IMODE(info.st_mode) != mode:
        raise ValueError(f"Unexpected managed path permissions: {path}")


def removal_plan(raw, old, *, app=APP, units=UNITS, runtime=Path("/run") / NAME):
    """Only managed files, their empty directories and known helper snapshots."""
    manifest = app / MANIFEST_NAME
    trusted_file(manifest)
    if source_bytes(manifest) != raw:
        raise ValueError("Installation manifest changed")
    if manifest_bytes(old, app=app, units=units) != raw:
        # Managed manifests are written canonically by this installer.
        raise ValueError("Installation manifest does not match verified inventory")
    compare_reviewed(old, app=app)
    if set(app.iterdir()) != {app / "sentinel", manifest}:
        raise ValueError("Unexpected application directory entries")
    dropin = units / (SERVICE + ".d") / "10-upload.conf"
    directories = [app / "sentinel", app]
    if dropin in old:
        if set(dropin.parent.iterdir()) != {dropin}:
            raise ValueError("Unexpected upload drop-in entries")
        directories.insert(0, dropin.parent)
    files = dict(old)
    files[manifest] = raw
    if os.path.lexists(runtime):
        if units / HELPER_SERVICE not in old:
            raise ValueError("Unexpected helper runtime directory")
        trusted_directory(runtime)
        for path in runtime.iterdir():
            if path.name not in ("containers.json", "health.json"):
                raise ValueError("Unexpected helper runtime entry")
            trusted_file(path)
            files[path] = source_bytes(path)
        directories.insert(0, runtime)
    for path in files:
        trusted_file(path)
        require_removal_mode(path, 0o644)
    for path in directories:
        trusted_directory(path)
        require_removal_mode(path, 0o755)
        if path.is_mount():
            raise ValueError(f"Refusing to remove mounted directory: {path}")
    return files, directories


def uninstall_installation(raw, old, *, app=APP, units=UNITS,
                           runtime=Path("/run") / NAME, runner=run,
                           check_units=check_stopped_units):
    """Remove only verified files, never recursively delete user data."""
    files, directories = removal_plan(raw, old, app=app, units=units, runtime=runtime)
    check_units(old, units=units, runner=runner)
    removed_files, removed_dirs = [], []
    reload_attempted = False
    try:
        # Remove units and their drop-in before removing executable code.
        for path in sorted(files, key=lambda p: (not p.is_relative_to(units), str(p))):
            if source_bytes(path) != files[path]:
                raise ValueError(f"File changed before removal: {path}")
            path.unlink()
            removed_files.append(path)
        for path in directories:
            path.rmdir()
            removed_dirs.append(path)
        reload_attempted = True
        runner(SYSTEMCTL, "daemon-reload")
        check_units({}, units=units, runner=runner)
    except BaseException:
        failures = []
        for path in reversed(removed_dirs):
            try:
                path.mkdir(mode=0o755)
                path.chmod(0o755)
            except OSError:
                failures.append(str(path))
        for path in reversed(removed_files):
            try:
                write_new(path, files[path], [])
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
    return len(files)


def retained_file(path, mode):
    trusted_file(path)
    require_removal_mode(path, mode)
    if path.lstat().st_nlink != 1:
        raise ValueError("Retained configuration or credential has multiple hard links")


def validate_reinstall_config(cfg, files, host, with_helper, with_upload, *, app=APP, runner=run):
    # Use exactly the reviewed candidate modules, not arbitrary package entries
    # or existing __pycache__ in the source checkout. The temporary root-owned
    # directory is under the trusted application parent; no config/token copy.
    script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
# Import the actual CLI and its runtime dependencies without calling main().
import sentinel.__main__
from sentinel.config import load_config
cfg = load_config(Path(sys.argv[2]))
helper = sys.argv[4] == "true"
upload = sys.argv[5] == "true"
if cfg.name != sys.argv[3] or cfg.transport.enabled is not upload:
    raise ValueError("Host or upload mode mismatch")
if upload and cfg.transport.token_file != sys.argv[6]:
    raise ValueError("Managed upload credential path required")
if not helper and (cfg.container_provider == "helper" or cfg.dns_monitor.enabled or cfg.recovery.enabled):
    raise ValueError("Helper units required by retained configuration")
if helper:
    from sentinel.helper import validate_installed_config
    validate_installed_config(cfg)
"""
    with tempfile.TemporaryDirectory(prefix=".sentinel-validate-", dir=app.parent) as temp:
        package = Path(temp) / "sentinel"
        package.mkdir()
        for path, data in files.items():
            if path.parent == app / "sentinel":
                (package / path.name).write_bytes(data)
        try:
            runner(PYTHON, "-I", "-B", "-c", script, temp, str(cfg), host,
                   str(with_helper).lower(), str(with_upload).lower(),
                   f"/run/credentials/{SERVICE}/write_token", capture=True)
        except (OSError, ValueError, subprocess.SubprocessError):
            # Parser errors (including malformed TOML) can contain user input.
            # Never include subprocess output, config bytes or token material.
            raise ValueError("Retained configuration or reviewed runtime is invalid for the explicit reinstall mode") from None


def reinstall_plan(host, *, with_helper=False, with_upload=False, source=SOURCE,
                   app=APP, etc=ETC, units=UNITS, runtime=Path("/run") / NAME, runner=run):
    """Verify a fully uninstalled layout and retain the complete config tree."""
    host_name(host)
    require_reinstall_identity()
    preflight(with_helper, preserve_config=True, source=source, app=app, etc=etc,
              units=units, runtime=runtime, runner=runner)
    require_removal_mode(etc, 0o755)
    # Ensure newly created managed paths retain the root group expected by
    # the updater/uninstaller, including under setgid parents.
    for directory in (app.parent, units):
        if directory.lstat().st_gid != 0:
            raise ValueError("Unexpected managed parent group")
    cfg = etc / "agent.toml"
    retained_file(cfg, 0o644)
    if cfg.lstat().st_size > 1024 * 1024:
        raise ValueError("Retained configuration is too large")
    token = etc / "write-token"
    if with_upload:
        retained_file(token, 0o600)
        # Match the transport reader's bounded whitespace/hex semantics.
        if token.lstat().st_size > 128 or not re.fullmatch(rb"[a-f0-9]{64}", source_bytes(token).strip()):
            raise ValueError("Invalid retained source credential")
    else:
        absent(token)
    files = reviewed_files(with_helper=with_helper, with_upload=with_upload,
                           source=source, app=app, units=units)
    validate_reinstall_config(cfg, files, host, with_helper, with_upload, app=app, runner=runner)
    files[app / MANIFEST_NAME] = manifest_bytes(files, app=app, etc=etc, units=units)
    return files


def main():
    parser = argparse.ArgumentParser(description="Homelab Sentinel OSS local-only installer")
    parser.add_argument("--host", required=True, help="Unique host identifier")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="Print installation plan only")
    mode.add_argument("--install", action="store_true", help="Create fresh local-only installation")
    mode.add_argument("--configure-upload", action="store_true", help="Prepare optional HTTPS upload without starting")
    mode.add_argument("--adopt", action="store_true", help="Record a matching existing stopped installation")
    mode.add_argument("--update", action="store_true", help="Update a stopped managed installation")
    mode.add_argument("--reinstall-plan", action="store_true", help="Verify retained configuration and list reinstall paths")
    mode.add_argument("--reinstall", action="store_true", help="Reinstall from retained configuration without starting")
    mode.add_argument("--uninstall-plan", action="store_true", help="Verify and list removal paths without changes")
    mode.add_argument("--uninstall", action="store_true", help="Remove stopped managed installation, preserve user configuration")
    parser.add_argument("--with-helper", action="store_true", help="Include optional helper units in fresh installation, adoption or reinstall")
    parser.add_argument("--with-upload", action="store_true", help="Explicitly adopt or reinstall the managed upload mode")
    parser.add_argument("--origin", help="HTTPS Worker origin for upload configuration")
    parser.add_argument("--previous-host", help="Explicit old host identifier if renaming the fresh installation")
    args = parser.parse_args()
    try:
        if args.reinstall or args.reinstall_plan:
            if args.origin is not None or args.previous_host is not None:
                raise ValueError("Reinstall preserves the retained host and transport settings")
            files = reinstall_plan(args.host, with_helper=args.with_helper, with_upload=args.with_upload)
            for path in files:
                print("CREATE", path)
            print("PRESERVE", ETC, "(configuration and credentials)")
            if args.reinstall:
                install(files, preserve_config=True, check_units=check_stopped_units)
                print("Reinstalled. Configuration and credentials unchanged; no service or timer started or enabled.")
            else:
                print("Reinstall plan only. No managed paths changed.")
            return
        if args.uninstall or args.uninstall_plan:
            if args.with_helper or args.with_upload or args.origin is not None or args.previous_host is not None:
                raise ValueError("Uninstall uses the existing managed layout")
            raw, old = uninstall_preflight(args.host)
            files, directories = removal_plan(raw, old)
            for path in [*files, *directories]:
                print("REMOVE", path)
            print("PRESERVE", ETC, "(configuration and credentials)")
            if args.uninstall:
                count = uninstall_installation(raw, old)
                print(f"Uninstall complete: {count} files removed. Configuration and credentials preserved.")
            else:
                print("Removal plan only. No system changes performed.")
            return
        if args.update:
            if args.with_helper or args.with_upload or args.origin is not None or args.previous_host is not None:
                raise ValueError("Update preserves existing layout, host and transport settings")
            raw, old, new = update_preflight(args.host)
            count = update_installation(raw, old, new)
            print(f"Update complete: {count} managed files changed. Configuration and credentials unchanged.")
            print("Services and timers remain stopped; review before starting.")
            return
        if args.adopt:
            if args.origin is not None or args.previous_host is not None:
                raise ValueError("Adoption does not change host or origin")
            expected = adoption_preflight(args.host, with_helper=args.with_helper,
                                          with_upload=args.with_upload)
            adopt(expected)
            print("Adopted matching installation. Configuration and credentials unchanged.")
            return
        if args.with_upload:
            raise ValueError("--with-upload requires --adopt, --reinstall or --reinstall-plan")
        if args.configure_upload:
            if args.with_helper:
                raise ValueError("--with-helper is only for fresh installation or plan")
            if not args.origin:
                raise ValueError("--origin is required for upload configuration")
            previous = args.previous_host or args.host
            old = config_bytes(previous)
            new = upload_config(args.host, args.origin)
            upload_preflight(previous)
            dropin = source_bytes(SOURCE / "deploy/systemd/upload.conf.example")
            print("Preparing HTTPS upload for", args.host, "to", args.origin)
            inventory = None
            manifest_path = APP / MANIFEST_NAME
            if os.path.lexists(manifest_path):
                trusted_file(manifest_path)
                original = source_bytes(manifest_path)
                managed = verified_inventory(original)
                managed[UNITS / (SERVICE + ".d") / "10-upload.conf"] = dropin
                inventory = (manifest_path, original, manifest_bytes(managed))
            token = prompt_token()
            # Recheck after the interactive prompt before changing shared configuration.
            upload_preflight(previous)
            configure_upload(old, new, token, dropin, inventory=inventory)
            print("Upload configured. Collector and timer remain stopped; no network request performed.")
            return
        if args.origin is not None or args.previous_host is not None:
            raise ValueError("Upload options require --configure-upload")
        if args.install:
            preflight(args.with_helper)
        files = plan(args.host, with_helper=args.with_helper)
        print("Mode: local-only; upload disabled; no credentials; no automatic start")
        print("Host:", args.host)
        print("Optional helper units:", "included, inactive" if args.with_helper else "not included")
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
