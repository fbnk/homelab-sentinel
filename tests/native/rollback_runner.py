#!/usr/bin/env python3
"""Native managed-path rollback acceptance. Requires disposable test01."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import stat
import sys

RUNNER_STAGE = Path("/opt/sentinel-alpha3-native-acceptance-runner")
if Path(__file__).resolve().parent != RUNNER_STAGE or os.geteuid() != 0:
    raise SystemExit("Use the unprivileged tests/native/bootstrap.sh launcher; refusing direct execution")
if (os.environ.get("SENTINEL_NATIVE_STAGE_VERIFIED") != "1"
        or "SENTINEL_NATIVE_LOCK_FD" not in os.environ
        or os.geteuid() != 0):
    raise SystemExit("Root stager attestation is missing; refusing runner import")
sys.path.insert(0, str(RUNNER_STAGE))

from common import (
    APP, ETC, STAGE, UNITS, InjectedFailure, SafetyError,
    assert_absent, assert_file, assert_initially_clean, assert_uninstalled,
    configure_synthetic_upload, host_guard, load_installer, remove_generated_tree,
    assert_not_mountpoint, compare_retained_snapshot, remove_retained_config, retained_snapshot, safe_read_regular, validate_operator_fixture_snapshot, verify_staged_sources, write_safe_diagnostic,
)


def managed_snapshot(files, *, allow_operator_fixture=False):
    expected_paths = set(files)
    for path, expected in files.items():
        assert_not_mountpoint(path)
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0 or info.st_nlink != 1:
            raise SafetyError("Managed file identity mismatch")
        if stat.S_IMODE(info.st_mode) != 0o644 or safe_read_regular(path, expected_info=info, max_bytes=max(len(expected), 1)) != expected:
            raise SafetyError("Managed file content or mode mismatch")
    package = APP / "sentinel"
    for directory in (APP, package):
        assert_not_mountpoint(directory)
        di = os.lstat(directory)
        if not stat.S_ISDIR(di.st_mode) or di.st_uid != 0 or di.st_gid != 0 or stat.S_IMODE(di.st_mode) != 0o755:
            raise SafetyError("Managed directory identity or mode mismatch")
    if set(package.iterdir()) != {p for p in expected_paths if p.parent == package}:
        raise SafetyError("Unexpected installed package entries")
    if set(APP.iterdir()) != {package, APP / "install-manifest.json"}:
        raise SafetyError("Unexpected application directory entries")
    if os.path.lexists(ETC):
        assert_not_mountpoint(ETC)
        di = os.lstat(ETC)
        if not stat.S_ISDIR(di.st_mode) or di.st_uid != 0 or di.st_gid != 0 or stat.S_IMODE(di.st_mode) != 0o755:
            raise SafetyError("Configuration directory identity mismatch")
        expected_etc = {ETC / "agent.toml"}
        if UNITS / "homelab-sentinel-oss.service.d" / "10-upload.conf" in expected_paths:
            expected_etc.add(ETC / "write-token")
        fixture_dir = ETC / "operator-fixture"
        fixture_note = fixture_dir / "note"
        if allow_operator_fixture:
            expected_etc.add(fixture_dir)
            fixture_info = os.lstat(fixture_dir)
            if (not stat.S_ISDIR(fixture_info.st_mode) or fixture_info.st_uid != 0
                    or fixture_info.st_gid != 0 or stat.S_IMODE(fixture_info.st_mode) != 0o700
                    or set(fixture_dir.iterdir()) != {fixture_note}):
                raise SafetyError("Retained operator fixture directory mismatch")
            assert_file(fixture_note, b"synthetic retained operator data\n", 0o600)
        if set(ETC.iterdir()) != expected_etc:
            raise SafetyError("Configuration directory inventory mismatch")
        assert_not_mountpoint(ETC / "agent.toml")
        config_info = os.lstat(ETC / "agent.toml")
        if not stat.S_ISREG(config_info.st_mode) or config_info.st_uid != 0 or config_info.st_gid != 0 or config_info.st_nlink != 1 or stat.S_IMODE(config_info.st_mode) != 0o644:
            raise SafetyError("Configuration file identity mismatch")
        if ETC / "write-token" in expected_etc:
            assert_not_mountpoint(ETC / "write-token")
            token_info = os.lstat(ETC / "write-token")
            if not stat.S_ISREG(token_info.st_mode) or token_info.st_uid != 0 or token_info.st_gid != 0 or token_info.st_nlink != 1 or stat.S_IMODE(token_info.st_mode) != 0o600:
                raise SafetyError("Upload source credential identity mismatch")
    dropin_dir = UNITS / "homelab-sentinel-oss.service.d"
    dropin = dropin_dir / "10-upload.conf"
    if dropin in expected_paths:
        assert_not_mountpoint(dropin_dir)
        assert_not_mountpoint(dropin)
        di = os.lstat(dropin_dir)
        if not stat.S_ISDIR(di.st_mode) or di.st_uid != 0 or di.st_gid != 0 or stat.S_IMODE(di.st_mode) != 0o755 or set(dropin_dir.iterdir()) != {dropin}:
            raise SafetyError("Upload drop-in directory inventory mismatch")
    elif os.path.lexists(dropin_dir):
        raise SafetyError("Unexpected upload drop-in directory")


class PostReloadInjector:
    def __init__(self, installer, marker, verify):
        self.installer = installer
        self.marker = marker
        self.verify = verify
        self.armed = True
        self.injected = 0
        self.reloads = 0

    def __call__(self, *args, **kwargs):
        result = self.installer.run(*args, **kwargs)
        if args[:2] == (self.installer.SYSTEMCTL, "daemon-reload"):
            self.reloads += 1
            if self.armed:
                self.armed = False
                self.verify()
                self.injected += 1
                raise InjectedFailure(self.marker)
        return result


def expect_injected(call, injector, marker):
    try:
        call()
    except InjectedFailure as exc:
        if exc.marker != marker:
            raise SafetyError("Unexpected injected-failure marker") from None
    else:
        raise SafetyError("Expected post-reload failure was not raised")
    if injector.armed or injector.injected != 1 or injector.reloads != 2:
        raise SafetyError("Injection/reload accounting did not match the required sequence")


def rollback_fresh(installer):
    installer.preflight(True, source=STAGE)
    files = installer.plan("acceptance-01", source=STAGE, with_helper=True)
    def verify():
        managed_snapshot(files)
        installer.check_stopped_units(files, runner=installer.run)
    injector = PostReloadInjector(installer, "fresh-post-reload", verify)
    expect_injected(lambda: installer.install(files, runner=injector),
                    injector, "fresh-post-reload")
    assert_uninstalled(installer)
    assert_absent((ETC,))


def validate_upload_retained_snapshot(snapshot):
    if set(snapshot) != {".", "agent.toml"}:
        raise SafetyError("Upload pre-change retained inventory is not exact")
    root, config = snapshot["."], snapshot["agent.toml"]
    if root[0] != "dir" or root[2:5] != (0, 0, 0o755):
        raise SafetyError("Upload pre-change configuration root identity mismatch")
    if config[0] != "file" or config[2:5] != (0, 0, 0o644) or config[7] != 1:
        raise SafetyError("Upload pre-change configuration file identity mismatch")


def rollback_upload(installer):
    installer.preflight(True, source=STAGE)
    files = installer.plan("acceptance-01", source=STAGE, with_helper=True)
    installer.install(files)
    installer.check_stopped_units(files)
    installer.upload_preflight("acceptance-01")
    retained_before = retained_snapshot()
    validate_upload_retained_snapshot(retained_before)
    old = safe_read_regular(ETC / "agent.toml", max_bytes=65536)
    new = installer.upload_config("acceptance-01", "https://acceptance.invalid")
    token = installer.token_bytes("0" * 64)
    dropin = installer.source_bytes(STAGE / "deploy/systemd/upload.conf.example")
    manifest = APP / installer.MANIFEST_NAME
    old_manifest = manifest.read_bytes()
    managed = installer.verified_inventory(old_manifest)
    managed[UNITS / (installer.SERVICE + ".d") / "10-upload.conf"] = dropin
    new_manifest = installer.manifest_bytes(managed)
    expected = dict(managed)
    expected[manifest] = new_manifest

    def verify():
        managed_snapshot(expected)
        assert_file(ETC / "agent.toml", new, 0o644)
        assert_file(ETC / "write-token", token, 0o600)
        installer.check_stopped_units(managed, runner=installer.run)

    injector = PostReloadInjector(installer, "upload-post-reload", verify)
    expect_injected(
        lambda: installer.configure_upload(
            old, new, token, dropin, runner=injector,
            inventory=(manifest, old_manifest, new_manifest),
        ),
        injector, "upload-post-reload",
    )
    if (ETC / "agent.toml").read_bytes() != old or manifest.read_bytes() != old_manifest:
        raise SafetyError("Upload rollback did not restore original configuration bytes")
    compare_retained_snapshot(retained_before, retained_snapshot(), ignore_inode_paths={"agent.toml"})
    managed_snapshot(files)
    assert_absent((ETC / "write-token", UNITS / (installer.SERVICE + ".d")))
    installer.check_stopped_units(files, runner=installer.run)
    raw, old_inventory = installer.uninstall_preflight("acceptance-01")
    installer.uninstall_installation(raw, old_inventory)
    assert_uninstalled(installer)
    remove_retained_config(retained_before, ignore_inode_paths={"agent.toml"})


def rollback_reinstall(installer):
    installer.preflight(True, source=STAGE)
    files = installer.plan("acceptance-01", source=STAGE, with_helper=True)
    installer.install(files)
    installer.check_stopped_units(files)
    configure_synthetic_upload(installer)
    fixture_dir = ETC / "operator-fixture"
    fixture_dir.mkdir(mode=0o700)
    os.chmod(fixture_dir, 0o700)
    fixture = fixture_dir / "note"
    fd = os.open(fixture, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(b"synthetic retained operator data\\n")
        stream.flush()
        os.fsync(stream.fileno())

    # Capture and validate the complete retained tree before uninstall or
    # the injected reinstall failure. This is the sole cleanup authority.
    before = retained_snapshot()
    validate_operator_fixture_snapshot(before)
    raw, old_inventory = installer.uninstall_preflight("acceptance-01")
    installer.uninstall_installation(raw, old_inventory)
    assert_uninstalled(installer)
    compare_retained_snapshot(before, retained_snapshot())
    reinstall_files = installer.reinstall_plan(
        "acceptance-01", with_helper=True, with_upload=True, source=STAGE,
    )

    def verify():
        managed_snapshot(reinstall_files, allow_operator_fixture=True)
        installer.check_stopped_units(reinstall_files, runner=installer.run)
        compare_retained_snapshot(before, retained_snapshot())

    injector = PostReloadInjector(installer, "reinstall-post-reload", verify)
    expect_injected(
        lambda: installer.install(
            reinstall_files, preserve_config=True,
            check_units=installer.check_stopped_units, runner=injector,
        ),
        injector, "reinstall-post-reload",
    )
    assert_uninstalled(installer)
    compare_retained_snapshot(before, retained_snapshot())
    # One validated snapshot governs deletion of every retained object,
    # including the operator fixture and its parent directory.
    remove_retained_config(before)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable-test01", action="store_true")
    args = parser.parse_args()
    guarded = False
    try:
        host_guard(args.confirm_disposable_test01)
        guarded = True
        verify_staged_sources(Path(__file__))
        installer = load_installer(STAGE)
        assert_initially_clean(installer)
        print("HOST GUARD: PASS (test01)")
        print("PINNED RUNTIME: PASS (6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9)")
        rollback_fresh(installer)
        print("ROLLBACK FRESH INSTALL: PASS")
        rollback_upload(installer)
        print("ROLLBACK UPLOAD ONBOARDING: PASS")
        rollback_reinstall(installer)
        print("ROLLBACK REINSTALL: PASS")
        assert_uninstalled(installer)
        remove_generated_tree(STAGE)
        remove_generated_tree(RUNNER_STAGE)
        print("CLEANUP: PASS")
        print("RESULT: PASS (native managed-path rollback; normal exception only)")
    except BaseException as exc:
        if guarded:
            try:
                write_safe_diagnostic("rollback", exc)
            except OSError:
                pass
        print(f"RESULT: HOLD (failure class {type(exc).__name__}); state and evidence preserved", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
