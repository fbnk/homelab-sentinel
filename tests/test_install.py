"""Offline installer tests. Never writes to system paths or runs systemctl."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import tempfile
import tomllib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("oss_installer", ROOT / "deploy/install.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallTests(unittest.TestCase):
    def test_plan_local_only(self):
        plan = installer.plan("test-host")
        cfg = tomllib.loads(plan[installer.ETC / "agent.toml"].decode())
        self.assertEqual(cfg["agent"]["name"], "test-host")
        self.assertFalse(cfg["transport"]["enabled"])
        self.assertIn(installer.UNITS / installer.SERVICE, plan)
        self.assertIn(installer.UNITS / installer.TIMER, plan)
        self.assertNotIn(installer.ETC / "write-token", plan)
        self.assertNotIn(b"--send", plan[installer.UNITS / installer.SERVICE])

    def test_bad_identifier(self):
        for name in ("", "a/b", "a\nb", 'a"b', "..", "a"*64):
            with self.subTest(name=name), self.assertRaises(ValueError):
                installer.config_bytes(name)

    def test_dangling_symlink_collision(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "existing"
            path.symlink_to("missing")
            with self.assertRaises(ValueError):
                installer.absent(path)

    def test_source_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "link.py"
            path.symlink_to(ROOT / "sentinel/__init__.py")
            with self.assertRaises(ValueError):
                installer.source_bytes(path)

    def test_write_never_overwrites(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "existing"
            path.write_bytes(b"keep")
            created = []
            with self.assertRaises(FileExistsError):
                installer.write_new(path, b"replace", created)
            self.assertEqual(path.read_bytes(), b"keep")
            self.assertEqual(created, [])

    def fixture(self, root):
        app, etc, units = root / "app", root / "etc", root / "units"
        units.mkdir()
        files = {app / "sentinel/__init__.py": b"# fixture",
                 etc / "agent.toml": installer.config_bytes("test-host"),
                 units / installer.SERVICE: b"# service",
                 units / installer.TIMER: b"# timer"}
        return app, etc, units, files

    def test_fresh_install_does_not_start_or_enable(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, files = self.fixture(Path(temp))
            calls = []
            installer.install(files, app=app, etc=etc, units=units,
                              runner=lambda *args: calls.append(args))
            self.assertEqual([x[:2] for x in calls],
                             [(installer.ANALYZE, "verify"), (installer.SYSTEMCTL, "daemon-reload")])
            for path, content in files.items():
                self.assertEqual(path.read_bytes(), content)
                self.assertEqual(path.stat().st_mode & 0o777, 0o644)
            self.assertEqual(app.stat().st_mode & 0o777, 0o755)

    def test_failed_verify_rolls_back_only_created_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, files = self.fixture(Path(temp))
            unrelated = units / "existing.service"
            unrelated.write_text("keep")
            def fail(*args):
                raise ValueError("verify failed")
            with self.assertRaisesRegex(ValueError, "verify failed"):
                installer.install(files, app=app, etc=etc, units=units, runner=fail)
            self.assertFalse(app.exists())
            self.assertFalse(etc.exists())
            self.assertEqual(list(units.iterdir()), [unrelated])
            self.assertEqual(unrelated.read_text(), "keep")

    def test_collision_mid_install_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, files = self.fixture(Path(temp))
            collision = units / installer.TIMER
            collision.write_text("existing timer")
            with self.assertRaises(FileExistsError):
                installer.install(files, app=app, etc=etc, units=units,
                                  runner=lambda *args: self.fail("unexpected system call"))
            self.assertFalse(app.exists())
            self.assertFalse(etc.exists())
            self.assertEqual(collision.read_text(), "existing timer")
            self.assertFalse((units / installer.SERVICE).exists())

    def test_failed_reload_attempts_reload_after_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, files = self.fixture(Path(temp))
            calls = []
            def runner(*args):
                calls.append(args)
                if len(calls) == 2:
                    raise ValueError("reload failed")
            with self.assertRaisesRegex(ValueError, "reload failed"):
                installer.install(files, app=app, etc=etc, units=units, runner=runner)
            self.assertEqual(calls[-1], (installer.SYSTEMCTL, "daemon-reload"))
            self.assertFalse(app.exists())
            self.assertFalse(etc.exists())
            self.assertEqual(list(units.iterdir()), [])


    def test_upload_config_contains_only_origin_and_credential_path(self):
        cfg = tomllib.loads(installer.upload_config("node-a", "https://example.invalid/").decode())
        self.assertEqual(cfg["agent"]["name"], "node-a")
        self.assertEqual(cfg["transport"], {
            "enabled": True, "url": "https://example.invalid",
            "token_file": "/run/credentials/homelab-sentinel-oss.service/write_token"})
        for origin in ("http://example.invalid", "https://user@example.invalid",
                       "https://example.invalid/path", "https://127.0.0.1",
                       "https://example.invalid?x=1", "https://example.invalid:99999",
                       "https://-bad.invalid", 'https://example.invalid"\n'):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                installer.upload_config("node-a", origin)

    def test_token_format(self):
        self.assertEqual(installer.token_bytes("a"*64), b"a"*64+b"\n")
        for token in ("", "A"*64, "a"*63, "a"*64+"\n", "g"*64):
            with self.assertRaises(ValueError):
                installer.token_bytes(token)

    def test_upload_setup_is_stopped_and_token_is_owner_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            etc, units = root / "etc", root / "units"
            etc.mkdir(); units.mkdir()
            old = installer.config_bytes("old-host")
            new = installer.upload_config("node-a", "https://example.invalid")
            cfg = etc / "agent.toml"
            cfg.write_bytes(old)
            calls = []
            token = installer.token_bytes("a"*64)
            installer.configure_upload(old, new, token, b"# dropin", etc=etc, units=units,
                                       runner=lambda *args: calls.append(args))
            self.assertEqual(cfg.read_bytes(), new)
            self.assertEqual((etc / "write-token").read_bytes(), token)
            self.assertEqual((etc / "write-token").stat().st_mode & 0o777, 0o600)
            self.assertNotIn(token.strip(), cfg.read_bytes())
            self.assertEqual([x[:2] for x in calls],
                             [(installer.ANALYZE, "verify"), (installer.SYSTEMCTL, "daemon-reload")])

    def test_upload_failure_restores_config_and_removes_new_credential(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            etc, units = root / "etc", root / "units"
            etc.mkdir(); units.mkdir()
            old = installer.config_bytes("old-host")
            cfg = etc / "agent.toml"
            cfg.write_bytes(old)
            def fail(*args):
                raise ValueError("verify failed")
            with self.assertRaisesRegex(ValueError, "verify failed"):
                installer.configure_upload(old, installer.upload_config("node-a", "https://example.invalid"),
                                           installer.token_bytes("a"*64), b"# dropin",
                                           etc=etc, units=units, runner=fail)
            self.assertEqual(cfg.read_bytes(), old)
            self.assertEqual(list(etc.iterdir()), [cfg])
            self.assertEqual(list(units.iterdir()), [])

    def test_upload_refuses_modified_configuration_and_existing_credential(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            etc, units = root / "etc", root / "units"
            etc.mkdir(); units.mkdir()
            old = installer.config_bytes("old-host")
            cfg = etc / "agent.toml"
            cfg.write_bytes(b"custom config")
            new = installer.upload_config("node-a", "https://example.invalid")
            token = installer.token_bytes("a"*64)
            def runner(*args):
                self.fail("unexpected system call")
            with self.assertRaises(ValueError):
                installer.configure_upload(old, new, token, b"# dropin",
                                           etc=etc, units=units, runner=runner)
            self.assertEqual(cfg.read_bytes(), b"custom config")
            cfg.write_bytes(old)
            existing = etc / "write-token"
            existing.write_bytes(b"existing")
            with self.assertRaises(FileExistsError):
                installer.configure_upload(old, new, token, b"# dropin",
                                           etc=etc, units=units, runner=runner)
            self.assertEqual(existing.read_bytes(), b"existing")
            self.assertEqual(cfg.read_bytes(), old)


    def test_manifest_tracks_only_managed_files(self):
        plan = installer.plan("test-host")
        raw = plan[installer.APP / installer.MANIFEST_NAME]
        inventory = installer.read_manifest(raw)
        self.assertEqual(set(inventory), set(plan) - {
            installer.ETC / "agent.toml", installer.APP / installer.MANIFEST_NAME})
        for path, digest in inventory.items():
            self.assertEqual(digest, hashlib.sha256(plan[path]).hexdigest())
        self.assertNotIn(b"test-host", raw)
        self.assertNotIn(b"write-token", raw)

    def test_optional_helper_plan_is_explicit(self):
        normal = installer.plan("test-host")
        helper = installer.plan("test-host", with_helper=True)
        self.assertEqual(set(helper) - set(normal), {
            installer.UNITS / installer.HELPER_SERVICE,
            installer.UNITS / installer.HELPER_TIMER})
        self.assertIn(installer.UNITS / installer.HELPER_SERVICE,
                      installer.read_manifest(helper[installer.APP / installer.MANIFEST_NAME]))
        self.assertEqual(normal[installer.ETC / "agent.toml"],
                         helper[installer.ETC / "agent.toml"])

    def test_manifest_rejects_unmanaged_paths_and_invalid_hashes(self):
        plan = installer.plan("test-host")
        manifest = plan[installer.APP / installer.MANIFEST_NAME]
        for key in ("app/../agent.toml", "units/other.service",
                    "units//etc/shadow", "app/sentinel/../config.py",
                    "etc/write-token", "app/sentinel/./config.py"):
            data = json.loads(manifest)
            data["files"][key] = "a"*64
            with self.subTest(key=key), self.assertRaises(ValueError):
                installer.read_manifest(json.dumps(data))
        data = json.loads(manifest)
        data["files"]["units/" + installer.SERVICE] = "bad"
        with self.assertRaises(ValueError):
            installer.read_manifest(json.dumps(data))
        with self.assertRaises(ValueError):
            installer.read_manifest(b'{"schema_version":1,"schema_version":1,"files":{}}')

    def test_manifest_rejects_incomplete_helper(self):
        plan = installer.plan("test-host", with_helper=True)
        data = json.loads(plan[installer.APP / installer.MANIFEST_NAME])
        del data["files"]["units/" + installer.HELPER_TIMER]
        with self.assertRaises(ValueError):
            installer.read_manifest(json.dumps(data))

    def test_install_verifies_optional_helper_units(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, files = self.fixture(Path(temp))
            for name in (installer.HELPER_SERVICE, installer.HELPER_TIMER):
                files[units / name] = b"# helper"
            calls = []
            installer.install(files, app=app, etc=etc, units=units,
                              runner=lambda *args: calls.append(args))
            self.assertEqual(calls, [
                (installer.ANALYZE, "verify", *(str(units / name) for name in installer.unit_names(True))),
                (installer.SYSTEMCTL, "daemon-reload")])

    def test_upload_inventory_updated_and_rolled_back(self):
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                etc, units = root / "etc", root / "units"
                etc.mkdir(); units.mkdir()
                old = installer.config_bytes("old-host")
                cfg = etc / "agent.toml"
                cfg.write_bytes(old)
                manifest = root / "install-manifest.json"
                manifest.write_bytes(b"old")
                def runner(*args):
                    if fail:
                        raise ValueError("verify failed")
                args = dict(etc=etc, units=units, runner=runner,
                            inventory=(manifest, b"old", b"new"))
                params = (old, installer.upload_config("node-a", "https://example.invalid"),
                          installer.token_bytes("a"*64), b"# dropin")
                if fail:
                    with self.assertRaisesRegex(ValueError, "verify failed"):
                        installer.configure_upload(*params, **args)
                    self.assertEqual(manifest.read_bytes(), b"old")
                    self.assertEqual(cfg.read_bytes(), old)
                    self.assertFalse((etc / "write-token").exists())
                else:
                    installer.configure_upload(*params, **args)
                    self.assertEqual(manifest.read_bytes(), b"new")


    def adoption_fixture(self, root):
        app, etc, units, files = self.fixture(root)
        app.mkdir()
        (app / "sentinel").mkdir()
        etc.mkdir()
        files.pop(etc / "agent.toml")
        for path, data in files.items():
            path.write_bytes(data)
        return app, etc, units, files

    def test_adopt_records_only_reviewed_files(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, files = self.adoption_fixture(Path(temp))
            cfg = etc / "agent.toml"
            token = etc / "write-token"
            cfg.write_bytes(b"custom config")
            token.write_bytes(b"keep secret")
            token.chmod(0o600)
            with patch.object(installer, "trusted_directory"), patch.object(installer, "trusted_file"):
                installer.adopt(files, app=app, units=units)
                with self.assertRaises(FileExistsError):
                    installer.adopt(files, app=app, units=units)
            manifest = app / installer.MANIFEST_NAME
            self.assertEqual(manifest.read_bytes(),
                             installer.manifest_bytes(files, app=app, units=units))
            self.assertEqual(cfg.read_bytes(), b"custom config")
            self.assertEqual(token.read_bytes(), b"keep secret")
            self.assertEqual(token.stat().st_mode & 0o777, 0o600)

    def test_adopt_refuses_modified_or_extra_module(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, files = self.adoption_fixture(Path(temp))
            path = app / "sentinel/__init__.py"
            with patch.object(installer, "trusted_directory"), patch.object(installer, "trusted_file"):
                path.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "differs"):
                    installer.adopt(files, app=app, units=units)
                path.write_bytes(files[path])
                (path.parent / "unexpected.py").write_bytes(b"extra")
                with self.assertRaisesRegex(ValueError, "Unexpected"):
                    installer.adopt(files, app=app, units=units)
            self.assertFalse((app / installer.MANIFEST_NAME).exists())

    def test_adopt_refuses_symlinked_managed_file(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, files = self.adoption_fixture(Path(temp))
            path = app / "sentinel/__init__.py"
            original = etc / "original.py"
            original.write_bytes(files[path])
            path.unlink()
            path.symlink_to(original)
            with patch.object(installer, "trusted_directory"), patch.object(installer, "trusted_file"):
                with self.assertRaises(ValueError):
                    installer.adopt(files, app=app, units=units)
            self.assertFalse((app / installer.MANIFEST_NAME).exists())

    def test_stopped_unit_checks_refuse_active_enabled_or_altered_units(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, files = self.adoption_fixture(Path(temp))
            override = {}
            def runner(*args, **kwargs):
                key = args[3]
                if key == "UnitPath":
                    return SimpleNamespace(stdout=str(units))
                name = args[-1]
                props = {"LoadState": "loaded" if units / name in files else "not-found",
                         "FragmentPath": str(units / name), "DropInPaths": "",
                         "NeedDaemonReload": "no", "ActiveState": "inactive",
                         "UnitFileState": "disabled" if name.endswith(".timer") else "static"}
                return SimpleNamespace(stdout=override.get((name, key), props[key]))
            installer.check_stopped_units(files, units=units, runner=runner)
            for key, value in (("ActiveState", "active"), ("UnitFileState", "enabled"),
                               ("NeedDaemonReload", "yes"), ("DropInPaths", "/tmp/extra.conf")):
                override[(installer.TIMER, key)] = value
                with self.subTest(key=key), self.assertRaises(ValueError):
                    installer.check_stopped_units(files, units=units, runner=runner)
                override.clear()
            (units / "service.d").mkdir()
            with self.assertRaises(ValueError):
                installer.check_stopped_units(files, units=units, runner=runner)


    def test_upload_preflight_checks_optional_helper_and_inventory(self):
        for with_helper in (False, True):
            with self.subTest(with_helper=with_helper):
                expected = {installer.UNITS / n: b"unit" for n in installer.unit_names(with_helper)}
                def exists(path):
                    return path == installer.APP / installer.MANIFEST_NAME or (
                        with_helper and path == installer.UNITS / installer.HELPER_SERVICE)
                def contents(path):
                    return (installer.config_bytes("test-host") if path == installer.ETC / "agent.toml"
                            else b"inventory")
                with patch.object(installer.sys, "platform", "linux"), \
                     patch.object(installer.os, "geteuid", return_value=0), \
                     patch.object(Path, "read_text", return_value="systemd"), \
                     patch.object(installer.os.path, "lexists", side_effect=exists), \
                     patch.object(installer, "trusted_directory"), \
                     patch.object(installer, "trusted_file"), \
                     patch.object(installer, "source_bytes", side_effect=contents), \
                     patch.object(installer, "reviewed_files", return_value=expected) as review, \
                     patch.object(installer, "compare_reviewed") as compare, \
                     patch.object(installer, "verified_inventory", return_value=expected) as inventory, \
                     patch.object(installer, "absent"), \
                     patch.object(installer, "check_stopped_units") as stopped:
                    installer.upload_preflight("test-host")
                    review.assert_called_once_with(with_helper=with_helper, with_upload=False)
                    compare.assert_called_once_with(expected)
                    stopped.assert_called_once_with(expected)
                    stopped.side_effect = ValueError("Stop helper")
                    with self.assertRaisesRegex(ValueError, "Stop helper"):
                        installer.upload_preflight("test-host")
                    inventory.return_value = {}
                    with self.assertRaisesRegex(ValueError, "manifest differs"):
                        installer.upload_preflight("test-host")

    def test_stopped_unit_checks_refuse_running_helper(self):
        with tempfile.TemporaryDirectory() as temp:
            units = Path(temp)
            files = {units / n: b"unit" for n in installer.unit_names(True)}
            for path, content in files.items():
                path.write_bytes(content)
            def runner(*args, **kwargs):
                key = args[3]
                if key == "UnitPath":
                    return SimpleNamespace(stdout=str(units))
                name = args[-1]
                props = {"LoadState": "loaded", "FragmentPath": str(units / name),
                         "DropInPaths": "", "NeedDaemonReload": "no",
                         "ActiveState": "active" if name == installer.HELPER_SERVICE else "inactive",
                         "UnitFileState": "disabled" if name.endswith(".timer") else "static"}
                return SimpleNamespace(stdout=props[key])
            with self.assertRaisesRegex(ValueError, "Stop unit.*helper"):
                installer.check_stopped_units(files, units=units, runner=runner)

    def update_fixture(self, root):
        app, etc, units, old = self.adoption_fixture(root)
        raw = installer.manifest_bytes(old, app=app, units=units)
        (app / installer.MANIFEST_NAME).write_bytes(raw)
        (etc / "agent.toml").write_bytes(b"keep config")
        (etc / "write-token").write_bytes(b"keep secret")
        (etc / "write-token").chmod(0o600)
        new = dict(old)
        new[app / "sentinel/__init__.py"] = b"# new version"
        new[units / installer.SERVICE] = b"# new service"
        return app, etc, units, raw, old, new

    def test_update_changes_only_managed_files_and_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, raw, old, new = self.update_fixture(Path(temp))
            calls = []
            with patch.object(installer, "trusted_directory"), patch.object(installer, "trusted_file"):
                count = installer.update_installation(raw, old, new, app=app, units=units,
                    runner=lambda *args: calls.append(args), check_units=lambda *args, **kw: None)
            self.assertEqual(count, 2)
            for path, data in new.items():
                self.assertEqual(path.read_bytes(), data)
            self.assertEqual((app / installer.MANIFEST_NAME).read_bytes(),
                             installer.manifest_bytes(new, app=app, units=units))
            self.assertEqual((etc / "agent.toml").read_bytes(), b"keep config")
            self.assertEqual((etc / "write-token").read_bytes(), b"keep secret")
            self.assertEqual((etc / "write-token").stat().st_mode & 0o777, 0o600)
            self.assertEqual([x[:2] for x in calls],
                             [(installer.ANALYZE, "verify"), (installer.SYSTEMCTL, "daemon-reload")])

    def test_update_rolls_back_verify_reload_and_effective_unit_failures(self):
        for failure in ("verify", "reload", "effective"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temp:
                app, etc, units, raw, old, new = self.update_fixture(Path(temp))
                calls = []
                checks = []
                def runner(*args):
                    calls.append(args)
                    if failure == "verify" and len(calls) == 1:
                        raise ValueError("verify failed")
                    if failure == "reload" and len(calls) == 2:
                        raise ValueError("reload failed")
                def check(*args, **kwargs):
                    checks.append(args)
                    if failure == "effective" and len(checks) == 2:
                        raise ValueError("effective units failed")
                with patch.object(installer, "trusted_directory"), patch.object(installer, "trusted_file"):
                    with self.assertRaisesRegex(ValueError, "failed"):
                        installer.update_installation(raw, old, new, app=app, units=units,
                                                      runner=runner, check_units=check)
                for path, data in old.items():
                    self.assertEqual(path.read_bytes(), data)
                self.assertEqual((app / installer.MANIFEST_NAME).read_bytes(), raw)
                self.assertEqual((etc / "agent.toml").read_bytes(), b"keep config")
                self.assertEqual((etc / "write-token").read_bytes(), b"keep secret")
                if failure != "verify":
                    self.assertEqual(calls[-1], (installer.SYSTEMCTL, "daemon-reload"))

    def test_update_refuses_modified_file_and_changed_layout(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, raw, old, new = self.update_fixture(Path(temp))
            path = app / "sentinel/__init__.py"
            path.write_bytes(b"locally modified")
            with patch.object(installer, "trusted_directory"), patch.object(installer, "trusted_file"):
                with self.assertRaisesRegex(ValueError, "differs"):
                    installer.update_installation(raw, old, new, app=app, units=units)
                self.assertEqual(path.read_bytes(), b"locally modified")
                path.write_bytes(old[path])
                new[app / "sentinel/extra.py"] = b"extra"
                with self.assertRaisesRegex(ValueError, "layout changed"):
                    installer.update_installation(raw, old, new, app=app, units=units)
            self.assertEqual((app / installer.MANIFEST_NAME).read_bytes(), raw)

    def test_update_noop_has_no_mutation_or_reload(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, raw, old, new = self.update_fixture(Path(temp))
            with patch.object(installer, "trusted_directory"), patch.object(installer, "trusted_file"):
                count = installer.update_installation(raw, old, old, app=app, units=units,
                    runner=lambda *args: self.fail("unexpected system call"),
                    check_units=lambda *args, **kw: None)
            self.assertEqual(count, 0)
            self.assertEqual((app / installer.MANIFEST_NAME).read_bytes(), raw)

    def test_update_refuses_changed_manifest_or_running_service(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, raw, old, new = self.update_fixture(Path(temp))
            manifest = app / installer.MANIFEST_NAME
            manifest.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "manifest changed"):
                installer.update_installation(raw, old, new, app=app, units=units)
            manifest.write_bytes(raw)
            def reject(*args, **kwargs):
                raise ValueError("Stop unit before proceeding")
            with patch.object(installer, "trusted_directory"), patch.object(installer, "trusted_file"):
                with self.assertRaisesRegex(ValueError, "Stop unit"):
                    installer.update_installation(raw, old, new, app=app, units=units,
                                                  check_units=reject)
            for path, data in old.items():
                self.assertEqual(path.read_bytes(), data)


    def uninstall_fixture(self, root):
        app, etc, units, raw, old, new = self.update_fixture(root)
        runtime = root / "runtime"
        runtime.mkdir()
        (runtime / "containers.json").write_bytes(b'{"schema_version":1}')
        for name in (installer.HELPER_SERVICE, installer.HELPER_TIMER):
            path = units / name
            old[path] = b"# helper"
            path.write_bytes(old[path])
        dropin = units / (installer.SERVICE + ".d") / "10-upload.conf"
        dropin.parent.mkdir()
        old[dropin] = b"# upload"
        dropin.write_bytes(old[dropin])
        raw = installer.manifest_bytes(old, app=app, units=units)
        (app / installer.MANIFEST_NAME).write_bytes(raw)
        (etc / "unrelated.txt").write_bytes(b"keep")
        return app, etc, units, runtime, raw, old

    def test_uninstall_plan_and_success_preserve_user_data(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, runtime, raw, old = self.uninstall_fixture(Path(temp))
            unrelated = units / "unrelated.service"
            unrelated.write_bytes(b"keep")
            calls = []
            with patch.object(installer, "trusted_directory"), \
                 patch.object(installer, "trusted_file"), \
                 patch.object(installer, "require_removal_mode"):
                files, dirs = installer.removal_plan(raw, old, app=app, units=units, runtime=runtime)
                self.assertEqual(len(files), len(old) + 2)
                self.assertTrue(app.exists())
                self.assertTrue(runtime.exists())
                self.assertFalse(any(p.is_relative_to(etc) for p in [*files, *dirs]))
                count = installer.uninstall_installation(raw, old, app=app, units=units,
                    runtime=runtime, runner=lambda *args: calls.append(args),
                    check_units=lambda *args, **kw: None)
            self.assertEqual(count, len(old) + 2)
            self.assertFalse(app.exists())
            self.assertFalse(runtime.exists())
            self.assertEqual(list(units.iterdir()), [unrelated])
            self.assertEqual((etc / "agent.toml").read_bytes(), b"keep config")
            self.assertEqual((etc / "write-token").read_bytes(), b"keep secret")
            self.assertEqual((etc / "write-token").stat().st_mode & 0o777, 0o600)
            self.assertEqual((etc / "unrelated.txt").read_bytes(), b"keep")
            self.assertEqual(calls, [(installer.SYSTEMCTL, "daemon-reload")])

    def test_uninstall_rolls_back_reload_or_manager_failure(self):
        for failure in ("reload", "manager"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temp:
                app, etc, units, runtime, raw, old = self.uninstall_fixture(Path(temp))
                calls = []
                def runner(*args):
                    calls.append(args)
                    if failure == "reload" and len(calls) == 1:
                        raise ValueError("reload failed")
                def check(files, **kwargs):
                    if failure == "manager" and not files:
                        raise ValueError("manager failed")
                with patch.object(installer, "trusted_directory"), \
                     patch.object(installer, "trusted_file"), \
                     patch.object(installer, "require_removal_mode"):
                    with self.assertRaisesRegex(ValueError, "failed"):
                        installer.uninstall_installation(raw, old, app=app, units=units,
                            runtime=runtime, runner=runner, check_units=check)
                for path, data in old.items():
                    self.assertEqual(path.read_bytes(), data)
                self.assertEqual((app / installer.MANIFEST_NAME).read_bytes(), raw)
                self.assertEqual((runtime / "containers.json").read_bytes(), b'{"schema_version":1}')
                self.assertEqual((etc / "write-token").read_bytes(), b"keep secret")
                self.assertEqual(calls[-1], (installer.SYSTEMCTL, "daemon-reload"))

    def test_uninstall_refuses_unknown_entries_or_changed_files(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, runtime, raw, old = self.uninstall_fixture(Path(temp))
            with patch.object(installer, "trusted_directory"), \
                 patch.object(installer, "trusted_file"), \
                 patch.object(installer, "require_removal_mode"):
                for directory in (app, runtime, units / (installer.SERVICE + ".d")):
                    extra = directory / "unknown"
                    extra.write_bytes(b"keep")
                    with self.assertRaises(ValueError):
                        installer.removal_plan(raw, old, app=app, units=units, runtime=runtime)
                    self.assertEqual(extra.read_bytes(), b"keep")
                    extra.unlink()
                path = app / "sentinel/__init__.py"
                path.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "differs"):
                    installer.removal_plan(raw, old, app=app, units=units, runtime=runtime)
            self.assertEqual((app / installer.MANIFEST_NAME).read_bytes(), raw)

    def test_uninstall_refuses_active_units(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, runtime, raw, old = self.uninstall_fixture(Path(temp))
            def reject(*args, **kw):
                raise ValueError("Stop unit")
            with patch.object(installer, "trusted_directory"), \
                 patch.object(installer, "trusted_file"), \
                 patch.object(installer, "require_removal_mode"):
                with self.assertRaisesRegex(ValueError, "Stop unit"):
                    installer.uninstall_installation(raw, old, app=app, units=units,
                        runtime=runtime, check_units=reject)
            for path, data in old.items():
                self.assertEqual(path.read_bytes(), data)

    def test_uninstall_refuses_unmanaged_runtime(self):
        with tempfile.TemporaryDirectory() as temp:
            app, etc, units, raw, old, new = self.update_fixture(Path(temp))
            runtime = Path(temp) / "runtime"
            runtime.mkdir()
            with patch.object(installer, "trusted_directory"), patch.object(installer, "trusted_file"):
                with self.assertRaisesRegex(ValueError, "Unexpected helper runtime"):
                    installer.removal_plan(raw, old, app=app, units=units, runtime=runtime)
            self.assertTrue(runtime.exists())
