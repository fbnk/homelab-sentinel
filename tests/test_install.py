"""Offline installer tests. Never writes to system paths or runs systemctl."""
import importlib.util
import os
from pathlib import Path
import tempfile
import tomllib
import unittest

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
