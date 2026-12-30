"""Offline managed reinstall lifecycle using real temporary paths and fake systemd."""
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import importlib.util
import io
import os
import shutil
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REAL_GETEGID = os.getegid
REAL_EGID = REAL_GETEGID()
spec = importlib.util.spec_from_file_location("reinstall_installer", ROOT / "deploy/install.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class Fixture:
    def __init__(self, stack, root):
        self.root = root
        # Build a synthetic source tree with explicit metadata. Never inherit
        # checkout modes or the process umask in installer trust-boundary tests.
        self.root.chmod(0o755)
        self.source = root / "source"
        self.app = root / "opt" / installer.NAME
        self.etc = root / "etc" / installer.NAME
        self.units = root / "etc/systemd/system"
        self.vendor = root / "usr/lib/systemd/system"
        self.runtime = root / "run" / installer.NAME
        directories = (
            self.app.parent, self.etc.parent, self.units.parent, self.units,
            self.vendor.parent.parent, self.vendor.parent, self.vendor,
            self.runtime.parent, self.source, self.source / "sentinel",
            self.source / "deploy", self.source / "deploy/systemd",
        )
        for path in directories:
            path.mkdir(parents=True, exist_ok=True)
            path.chmod(0o755)
        source_files = [
            *sorted((ROOT / "sentinel").glob("*.py")),
            ROOT / "deploy/install.py",
            *sorted((ROOT / "deploy/systemd").iterdir()),
        ]
        for original in source_files:
            if not original.is_file():
                continue
            target = self.source / original.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.parent.chmod(0o755)
            target.write_bytes(original.read_bytes())
            target.chmod(0o644)
        # preflight() independently validates the loaded installer's __file__.
        stack.enter_context(patch.object(installer, "__file__", str(self.source / "deploy/install.py")))
        self.owner_overrides = {}
        self.real_group_paths = set()
        self.calls = []
        self.failure = None
        self.failed = False
        self.manager_overrides = {}
        real_lstat = Path.lstat
        real_read_text = Path.read_text

        def fake_lstat(path, *args, **kwargs):
            # Keep actual file types, modes, links and sizes inside fake root;
            # emulate root ownership and only trust the outer test ancestry.
            info = real_lstat(path, *args, **kwargs)
            data = list(info)
            data[4], data[5] = self.owner_overrides.get(path, (0, 0))
            if path in self.real_group_paths:
                data[5] = info.st_gid
            if not path.is_relative_to(root) and stat.S_ISDIR(info.st_mode):
                data[0] = stat.S_IFDIR | 0o755
            return os.stat_result(data)

        def fake_read_text(path, *args, **kwargs):
            if path == Path("/proc/1/comm"):
                return "systemd\n"
            return real_read_text(path, *args, **kwargs)

        stack.enter_context(patch.object(Path, "lstat", fake_lstat))
        stack.enter_context(patch.object(Path, "read_text", fake_read_text))
        stack.enter_context(patch.object(installer.os, "geteuid", return_value=0))
        stack.enter_context(patch.object(installer.os, "getegid", return_value=0))
        stack.enter_context(patch.object(installer.sys, "platform", "linux"))
        stack.enter_context(patch.object(installer, "PYTHON", sys.executable))
        self.kw = dict(app=self.app, etc=self.etc, units=self.units, runner=self.runner)
        self.preflight_kw = dict(**self.kw, runtime=self.runtime, source=self.source)

    def runner(self, *args, **kwargs):
        self.calls.append(args[:2])
        if args[0] == installer.PYTHON:
            if "-B" in args and not kwargs.get("capture",False):
                raise AssertionError("Candidate parser diagnostics must be captured")
            # Run the real reviewed candidate parser in isolated Python, never
            # collection, the helper, systemctl or a network process.
            return subprocess.run(args, text=True, capture_output=kwargs.get("capture", False),
                                  check=kwargs.get("check", True), timeout=15, cwd=self.root)
        if args[:2] == (installer.ANALYZE, "verify"):
            if self.failure == "verify":
                raise ValueError("verify failed")
            return SimpleNamespace(stdout="", returncode=0)
        if args[:2] == (installer.SYSTEMCTL, "daemon-reload"):
            if self.failure == "reload" and not self.failed:
                self.failed = True
                raise ValueError("reload failed")
            return SimpleNamespace(stdout="", returncode=0)
        if args[:2] != (installer.SYSTEMCTL, "show") or args[2] != "-p":
            raise AssertionError(f"Unexpected command: {args[:2]}")
        key = args[3]
        if key == "UnitPath":
            return SimpleNamespace(stdout=f"{self.units} {self.vendor}", returncode=0)
        name = args[-1]
        if name not in installer.unit_names(True):
            raise AssertionError("Unexpected unit")
        installed = (self.units / name).is_file()
        dropin = self.units / (name + ".d") / "10-upload.conf"
        props = {"LoadState": "loaded" if installed else "not-found",
                 "FragmentPath": str(self.units / name),
                 "DropInPaths": str(dropin) if dropin.is_file() else "",
                 "NeedDaemonReload": "no", "ActiveState": "inactive",
                 "UnitFileState": "disabled" if name.endswith(".timer") else "static"}
        if self.failure == "effective" and installed:
            props["NeedDaemonReload"] = "yes"
        return SimpleNamespace(stdout=self.manager_overrides.get((name, key), props[key]), returncode=0)

    def fresh_then_uninstall(self, *, helper=False, upload=False):
        # Exercise the existing fresh/install, optional upload setup and managed
        # uninstall paths before hitting the new explicit reinstall operation.
        expected = installer.reviewed_files(with_helper=helper, with_upload=False,
                                            source=self.source, app=self.app, units=self.units)
        cfg = self.etc / "agent.toml"
        files = {**expected, cfg: installer.config_bytes("test-host")}
        manifest = self.app / installer.MANIFEST_NAME
        files[manifest] = installer.manifest_bytes(expected, app=self.app, units=self.units)
        installer.install(files, **self.kw)
        if upload:
            dropin = (self.source / "deploy/systemd/upload.conf.example").read_bytes()
            expected[self.units / (installer.SERVICE + ".d") / "10-upload.conf"] = dropin
            old = manifest.read_bytes()
            new = installer.manifest_bytes(expected, app=self.app, units=self.units)
            installer.configure_upload(cfg.read_bytes(), installer.upload_config("test-host", "https://example.invalid"),
                                       installer.token_bytes("a" * 64), dropin, etc=self.etc, units=self.units,
                                       runner=self.runner, inventory=(manifest, old, new))
            # Preserve exact valid bytes, even when not byte-identical to setup.
            (self.etc / "write-token").write_bytes(b" \t" + b"a" * 64 + b"\r\n")
        data = b"# retained custom config\n" + cfg.read_bytes()
        if helper:
            data += b'\n[containers]\nprovider = "helper"\nnames = ["synthetic-private-name"]\n'
        cfg.write_bytes(data.replace(b"\n", b"\r\n"))
        (self.etc / "unrelated").mkdir()
        (self.etc / "unrelated/data").write_bytes(b"arbitrary user data")
        (self.units / "unrelated.service").write_bytes(b"# keep")
        raw = manifest.read_bytes()
        old = installer.verified_inventory(raw, app=self.app, units=self.units)
        installer.uninstall_installation(raw, old, app=self.app, units=self.units,
                                         runtime=self.runtime, runner=self.runner)
        self.calls.clear()
        self.before = self.retained_snapshot()
        self.expected = expected

    def retained_snapshot(self):
        result = {}
        for path in [self.etc, *sorted(self.etc.rglob("*"))]:
            info = os.lstat(path)
            data = path.read_bytes() if stat.S_ISREG(info.st_mode) else None
            result[path.relative_to(self.etc)] = (data, info.st_uid, info.st_gid,
                                                  stat.S_IMODE(info.st_mode), info.st_ino)
        return result

    def plan(self, *, helper=False, upload=False, host="test-host"):
        return installer.reinstall_plan(host, with_helper=helper, with_upload=upload, **self.preflight_kw)

    def execute(self, files):
        installer.install(files, **self.kw, preserve_config=True, check_units=installer.check_stopped_units)

    def leftovers(self):
        return sorted(p.name for p in self.units.iterdir())


class ReinstallTests(unittest.TestCase):
    def fixture(self, stack, *, helper=False, upload=False):
        temp = stack.enter_context(tempfile.TemporaryDirectory())
        f = Fixture(stack, Path(temp).resolve())
        f.fresh_then_uninstall(helper=helper, upload=upload)
        return f

    def assert_uninstalled(self, f):
        self.assertFalse(os.path.lexists(f.app))
        self.assertFalse(os.path.lexists(f.runtime))
        self.assertEqual(f.leftovers(), ["unrelated.service"])
        self.assertEqual(list(f.app.parent.iterdir()), [])

    def test_fixture_source_metadata_is_controlled_and_untrusted_sources_fail_closed(self):
        with ExitStack() as stack:
            f = self.fixture(stack, upload=True)
            for directory in (f.root, f.source, f.source / "sentinel",
                              f.source / "deploy", f.source / "deploy/systemd"):
                self.assertEqual(stat.S_IMODE(directory.lstat().st_mode), 0o755)
            for path in (*sorted((f.source / "sentinel").glob("*.py")),
                         f.source / "deploy/install.py",
                         *sorted((f.source / "deploy/systemd").iterdir())):
                self.assertEqual(stat.S_IMODE(path.lstat().st_mode), 0o644)

            source_file = f.source / "sentinel/__init__.py"
            source_dir = f.source / "sentinel"
            with self.subTest(reason="group-writable source file"):
                source_file.chmod(0o664)
                with self.assertRaisesRegex(ValueError, "Untrusted installation source"):
                    f.plan(upload=True)
                source_file.chmod(0o644)
            with self.subTest(reason="group-writable source parent"):
                source_dir.chmod(0o775)
                with self.assertRaisesRegex(ValueError, "Untrusted directory"):
                    f.plan(upload=True)
                source_dir.chmod(0o755)
            with self.subTest(reason="untrusted source file owner"):
                f.owner_overrides[source_file] = (1000, 0)
                with self.assertRaisesRegex(ValueError, "Untrusted installation source"):
                    f.plan(upload=True)
                del f.owner_overrides[source_file]
            with self.subTest(reason="untrusted source directory owner"):
                f.owner_overrides[source_dir] = (1000, 0)
                with self.assertRaisesRegex(ValueError, "Untrusted directory"):
                    f.plan(upload=True)
                del f.owner_overrides[source_dir]
            with self.subTest(reason="symlink source file"):
                saved = source_file.with_name("__init__.py.saved")
                source_file.rename(saved)
                source_file.symlink_to(f.source / "sentinel/config.py")
                with self.assertRaisesRegex(ValueError, "Untrusted installation source"):
                    f.plan(upload=True)
                source_file.unlink()
                saved.rename(source_file)
            with self.subTest(reason="symlink source parent"):
                saved = source_dir.with_name("sentinel.saved")
                source_dir.rename(saved)
                source_dir.symlink_to(f.source / "deploy")
                with self.assertRaisesRegex(ValueError, "Untrusted directory"):
                    f.plan(upload=True)
                source_dir.unlink()
                saved.rename(source_dir)
            with self.subTest(reason="non-regular source file"):
                saved = source_file.with_name("__init__.py.saved")
                source_file.rename(saved)
                source_file.mkdir()
                with self.assertRaisesRegex(ValueError, "Untrusted installation source"):
                    f.plan(upload=True)
                source_file.rmdir()
                saved.rename(source_file)
            self.assertEqual(f.calls, [])

    def test_roundtrip_all_explicit_modes_preserve_tree_and_new_manifest(self):
        for helper in (False, True):
            for upload in (False, True):
                with self.subTest(helper=helper, upload=upload), ExitStack() as stack:
                    f = self.fixture(stack, helper=helper, upload=upload)
                    with self.assertRaises(ValueError):
                        installer.preflight(helper, **f.preflight_kw)  # Fresh path still refuses ETC.
                    files = f.plan(helper=helper, upload=upload)
                    self.assert_uninstalled(f)
                    self.assertEqual(f.retained_snapshot(), f.before)
                    self.assertNotIn((installer.SYSTEMCTL, "daemon-reload"), f.calls)
                    self.assertEqual({p: d for p, d in files.items() if p != f.app / installer.MANIFEST_NAME}, f.expected)
                    f.execute(files)
                    self.assertEqual(f.retained_snapshot(), f.before)
                    manifest = (f.app / installer.MANIFEST_NAME).read_bytes()
                    self.assertEqual(installer.verified_inventory(manifest, app=f.app, units=f.units), f.expected)
                    self.assertNotIn(b"write-token", manifest)
                    self.assertNotIn(b"synthetic-private-name", manifest)
                    for p in files:
                        info = p.lstat()
                        self.assertTrue(stat.S_ISREG(info.st_mode))
                        self.assertEqual((info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)), (0,0,0o644))
                    directories = [f.app, f.app / "sentinel"]
                    if upload:
                        directories.append(f.units / (installer.SERVICE + ".d"))
                    for p in directories:
                        info = p.lstat()
                        self.assertTrue(stat.S_ISDIR(info.st_mode))
                        self.assertEqual((info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)), (0,0,0o755))
                    self.assertEqual(f.calls.count((installer.ANALYZE, "verify")), 1)
                    self.assertEqual(f.calls.count((installer.SYSTEMCTL, "daemon-reload")), 1)
                    self.assertFalse(any(c in f.calls for c in [(installer.SYSTEMCTL,"start"), (installer.SYSTEMCTL,"enable")]))
                    with self.assertRaises(ValueError):
                        f.plan(helper=helper, upload=upload)  # Not an update/repair.

    def test_wrong_host_upload_mode_and_helper_presence_are_refused(self):
        for helper, upload in [(False,False),(True,False),(False,True),(True,True)]:
            with self.subTest(helper=helper, upload=upload), ExitStack() as stack:
                f = self.fixture(stack, helper=helper, upload=upload)
                invalid = [(helper, upload, "wrong-host"), (helper, not upload, "test-host")]
                if helper:
                    invalid.append((False,upload,"test-host"))
                for h,u,name in invalid:
                    with self.assertRaises((ValueError, OSError)):
                        f.plan(helper=h, upload=u, host=name)
                    self.assert_uninstalled(f)
                    self.assertEqual(f.retained_snapshot(), f.before)

    def test_bad_config_and_credential_values_are_not_rewritten_or_leaked(self):
        with ExitStack() as stack:
            f = self.fixture(stack, upload=True)
            cfg = f.etc / "agent.toml"
            token = f.etc / "write-token"
            original = cfg.read_bytes()
            for data in (b"not TOML synthetic-secret", b'[agent]\nname=[]',
                         original + b'\n[dns]\nserver="synthetic-secret"\n',
                         original.replace(b'write_token"', b'other_token"'),
                         original + b'\n[unknown]\nprivate_key="synthetic-secret"\n',
                         b"x" * (1024 * 1024 + 1)):
                cfg.write_bytes(data)
                with self.assertRaises(ValueError) as error:
                    f.plan(upload=True)
                self.assertNotIn("synthetic-secret", str(error.exception))
                self.assertEqual(cfg.read_bytes(), data)
                self.assert_uninstalled(f)
            cfg.write_bytes(original)
            for data in (b"synthetic-secret", b"A" * 64, b"a" * 63, b"a" * 129):
                token.write_bytes(data)
                with self.assertRaises(ValueError) as error:
                    f.plan(upload=True)
                self.assertNotIn("synthetic-secret", str(error.exception))
                self.assertEqual(token.read_bytes(), data)
                self.assert_uninstalled(f)

    def test_symlinks_hardlinks_ownership_and_modes_fail_closed(self):
        with ExitStack() as stack:
            f = self.fixture(stack, upload=True)
            cfg,token = f.etc / "agent.toml", f.etc / "write-token"
            for path,mode in ((f.etc,0o700),(cfg,0o640),(cfg,0o664),(token,0o644),(token,0o640)):
                old = stat.S_IMODE(path.stat().st_mode)
                path.chmod(mode)
                with self.assertRaises(ValueError):
                    f.plan(upload=True)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode),mode)
                path.chmod(old)
            for path in (f.etc,cfg,token):
                for owner in ((1000,0),(0,1000)):
                    f.owner_overrides[path] = owner
                    with self.assertRaises(ValueError):
                        f.plan(upload=True)
                    del f.owner_overrides[path]
            for path in (cfg,token,f.etc):
                moved = path.with_name(path.name+"-original")
                path.rename(moved)
                path.symlink_to(moved)
                with self.assertRaises(ValueError):
                    f.plan(upload=True)
                self.assertTrue(path.is_symlink())
                path.unlink();moved.rename(path)
            for path in (cfg,token):
                duplicate = path.with_name(path.name+"-hardlink")
                os.link(path,duplicate)
                with self.assertRaises(ValueError):
                    f.plan(upload=True)
                duplicate.unlink()
            self.assert_uninstalled(f)
            self.assertEqual(f.retained_snapshot(),f.before)

    def test_missing_retained_files_and_incompatible_helper_config_are_refused(self):
        with ExitStack() as stack:
            f = self.fixture(stack, helper=True, upload=True)
            cfg,token = f.etc / "agent.toml", f.etc / "write-token"
            for path in (cfg,token):
                moved = path.with_name(path.name+"-missing")
                path.rename(moved)
                with self.assertRaises((ValueError,OSError)):
                    f.plan(helper=True, upload=True)
                self.assertFalse(path.exists())
                moved.rename(path)
            original = cfg.read_bytes()
            cfg.write_bytes(original + b'\nhelper_directory="/unmanaged-helper"\n')
            with self.assertRaises(ValueError):
                f.plan(helper=True, upload=True)
            cfg.write_bytes(original)
            self.assert_uninstalled(f)
            self.assertEqual(f.retained_snapshot(),f.before)

    def test_reserved_paths_and_effective_manager_collisions_fail_closed(self):
        with ExitStack() as stack:
            f = self.fixture(stack, upload=True)
            for path in (f.app, f.runtime, f.units / installer.SERVICE,
                         f.units / installer.HELPER_TIMER, f.vendor / installer.TIMER,
                         f.units / (installer.SERVICE + ".d"), f.vendor / "homelab-.service.d",
                         f.units / "timers.target.wants" / installer.TIMER):
                path.parent.mkdir(parents=True,exist_ok=True)
                path.parent.chmod(0o755)
                path.symlink_to("missing-synthetic-target")
                with self.assertRaises(ValueError):
                    f.plan(upload=True)
                self.assertTrue(path.is_symlink())
                path.unlink()
            (f.units / "timers.target.wants").rmdir()
            f.app.mkdir()
            f.app.chmod(0o755)
            malformed = f.app / installer.MANIFEST_NAME
            malformed.write_bytes(b"invalid manifest")
            with self.assertRaises(ValueError):
                f.plan(upload=True)
            self.assertEqual(malformed.read_bytes(),b"invalid manifest")
            malformed.unlink();f.app.rmdir()
            f.manager_overrides[(installer.SERVICE,"LoadState")]="loaded"
            with self.assertRaises(ValueError):
                f.plan(upload=True)
            self.assert_uninstalled(f)
            self.assertEqual(f.retained_snapshot(),f.before)

    def test_nonroot_effective_group_rejected_before_plan_or_operation_mutation(self):
        with ExitStack() as stack:
            f = self.fixture(stack, upload=True)
            # On the normal unprivileged test runner expose its real kernel GID;
            # running the offline suite as root also gets a synthetic negative.
            nonroot_group = REAL_GETEGID if REAL_EGID else lambda: 1234
            with patch.object(installer.os, "getegid", side_effect=nonroot_group) as group:
                with self.assertRaisesRegex(ValueError, "effective UID and GID 0"):
                    f.plan(upload=True)
                group.assert_called_once()
            self.assertEqual(f.calls, [])
            self.assert_uninstalled(f)
            files = f.plan(upload=True)
            calls = list(f.calls)
            with patch.object(installer.os, "getegid", side_effect=nonroot_group) as group:
                with self.assertRaisesRegex(ValueError, "effective UID and GID 0"):
                    f.execute(files)
                group.assert_called_once()
            self.assertEqual(f.calls,calls)
            self.assert_uninstalled(f)
            self.assertEqual(f.retained_snapshot(),f.before)

    def test_new_path_metadata_and_type_failures_roll_back_before_manager_reload(self):
        for failure,which in (("uid","file"),("gid","file"),("gid","directory"),
                              ("mode","file"),("mode","directory"),("type","file")):
            with self.subTest(failure=failure,which=which), ExitStack() as stack:
                f = self.fixture(stack, upload=True)
                files = f.plan(upload=True)
                target = f.app if which == "directory" else f.units / installer.SERVICE
                if failure in ("uid","gid"):
                    # Expose the actual kernel GID of the created path on a
                    # nonroot runner instead of masking it as root. For a root
                    # runner (and the UID case) use explicit negative metadata.
                    if failure == "gid" and REAL_EGID:
                        f.real_group_paths.add(target)
                    else:
                        f.owner_overrides[target] = (1234,0) if failure == "uid" else (0,1234)
                else:
                    original = installer.write_new
                    def altered(path,data,created,*args,**kwargs):
                        if path == target and failure == "type":
                            path.mkdir();created.append(path)
                            return
                        original(path,data,created,*args,**kwargs)
                        if path == target or which == "directory":
                            target.chmod(0o700 if which == "directory" else 0o600)
                    stack.enter_context(patch.object(installer,"write_new",side_effect=altered))
                with self.assertRaises(ValueError):
                    f.execute(files)
                self.assertNotIn((installer.ANALYZE,"verify"),f.calls)
                self.assertNotIn((installer.SYSTEMCTL,"daemon-reload"),f.calls)
                self.assert_uninstalled(f)
                self.assertEqual(f.retained_snapshot(),f.before)

    def test_path_metadata_rechecked_after_reload_before_success(self):
        with ExitStack() as stack:
            f = self.fixture(stack, upload=True)
            files = f.plan(upload=True)
            target = f.units / installer.SERVICE
            def runner(*args,**kwargs):
                result = f.runner(*args,**kwargs)
                if args[:2] == (installer.SYSTEMCTL,"daemon-reload"):
                    f.owner_overrides[target]=(0,1234)
                return result
            with self.assertRaises(ValueError):
                installer.install(files, **dict(f.kw,runner=runner), preserve_config=True,
                                  check_units=installer.check_stopped_units)
            self.assertEqual(f.calls.count((installer.SYSTEMCTL,"daemon-reload")),2)
            self.assert_uninstalled(f)
            self.assertEqual(f.retained_snapshot(),f.before)

    def test_incomplete_candidate_runtime_rejected_before_managed_path_creation(self):
        with ExitStack() as stack:
            f = self.fixture(stack)
            source = f.root / "candidate"
            source.mkdir()
            source.chmod(0o755)
            for name in ("sentinel","deploy"):
                shutil.copytree(f.source / name, source / name,ignore=shutil.ignore_patterns("__pycache__"))
            (source / "sentinel/checks.py").unlink()
            # Required manifest core files are present, but the actual CLI import
            # cannot load this candidate's runtime dependency. No collection.
            with self.assertRaisesRegex(ValueError,"reviewed runtime is invalid"):
                installer.reinstall_plan("test-host", **dict(f.preflight_kw,source=source))
            self.assertNotIn((installer.ANALYZE,"verify"),f.calls)
            self.assertNotIn((installer.SYSTEMCTL,"daemon-reload"),f.calls)
            self.assert_uninstalled(f)
            self.assertEqual(f.retained_snapshot(),f.before)

    def test_normal_rollback_after_write_verify_reload_and_effective_checks(self):
        for failure in ("write","verify","reload","effective"):
            with self.subTest(failure=failure), ExitStack() as stack:
                f = self.fixture(stack, helper=True, upload=True)
                files = f.plan(helper=True, upload=True)
                f.failure = failure
                if failure == "write":
                    stack.enter_context(patch.object(installer.os,"fsync",side_effect=OSError("write failed")))
                with self.assertRaises((ValueError,OSError)):
                    f.execute(files)
                self.assert_uninstalled(f)
                self.assertEqual(f.retained_snapshot(),f.before)
                expected_reload = 2 if failure in ("reload","effective") else 0
                self.assertEqual(f.calls.count((installer.SYSTEMCTL,"daemon-reload")),expected_reload)

    def test_collision_after_plan_does_not_remove_existing_path_or_retained_files(self):
        with ExitStack() as stack:
            f = self.fixture(stack, upload=True)
            files = f.plan(upload=True)
            existing = f.units / installer.TIMER
            existing.write_bytes(b"existing unrelated timer")
            with self.assertRaises(FileExistsError):
                f.execute(files)
            self.assertEqual(existing.read_bytes(),b"existing unrelated timer")
            existing.unlink()
            self.assert_uninstalled(f)
            self.assertEqual(f.retained_snapshot(),f.before)

    def test_cli_plan_then_operation_with_fake_system_paths(self):
        with ExitStack() as stack:
            f = self.fixture(stack, helper=True, upload=True)
            stack.enter_context(patch.object(installer,"ETC",f.etc))
            original_plan,original_install = installer.reinstall_plan,installer.install
            stack.enter_context(patch.object(installer,"reinstall_plan", side_effect=lambda *a,**kw:
                original_plan(*a,**kw,**f.preflight_kw)))
            stack.enter_context(patch.object(installer,"install", side_effect=lambda *a,**kw:
                original_install(*a,**kw,**f.kw)))
            def invoke(mode, *extra):
                stream=io.StringIO()
                with patch.object(sys,"argv",["install.py","--host","test-host",mode,"--with-helper","--with-upload",*extra]), \
                    redirect_stdout(stream), redirect_stderr(stream):
                    installer.main()
                return stream.getvalue()
            output=invoke("--reinstall-plan")
            self.assertIn("PRESERVE",output);self.assertNotIn("a"*64,output)
            self.assert_uninstalled(f)
            output=invoke("--reinstall")
            self.assertIn("Reinstalled",output);self.assertNotIn("a"*64,output)
            self.assertEqual(f.retained_snapshot(),f.before)
            with self.assertRaises(SystemExit):
                invoke("--reinstall","--origin","https://other.invalid")
