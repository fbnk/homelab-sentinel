"""Offline configuration checking through the module CLI."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SECRET = "synthetic-private-marker"
VALID = f'[agent]\nname = "{SECRET}"\n'


class ConfigCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / (SECRET + ".toml")
        self.config.write_text(VALID)
        self.token = self.root / (SECRET + "-token")

    def invoke(self, *args, platform="linux"):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sentinel", "--config", str(self.config), *args]), \
             patch.object(sys, "platform", platform), \
             patch("sentinel.agent.collect") as collect, \
             patch("sentinel.transport.read_token") as read_token, \
             patch("sentinel.transport.send_snapshot") as send, \
             patch("subprocess.run") as run, \
             patch("socket.socket") as socket, \
             redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                runpy.run_module("sentinel", run_name="__main__")
            except SystemExit as exc:
                code = exc.code
            else:
                code = 0
            for forbidden in (collect, read_token, send, run, socket):
                forbidden.assert_not_called()
        return code, stdout.getvalue(), stderr.getvalue()

    def subprocess_check(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "sentinel", "--config", str(self.config), *args],
            cwd=ROOT, capture_output=True, text=True, timeout=10,
        )

    def assert_check(self, result, code, message, *, success=False):
        self.assertEqual(result, (code, message + "\n", "") if success
                         else (code, "", "sentinel: " + message + "\n"))
        self.assertNotIn(SECRET, result[1] + result[2])
        self.assertNotIn(str(self.root), result[1] + result[2])

    def test_valid_config_and_no_token_access_linux_and_macos(self):
        self.config.write_text(
            VALID + '[transport]\nenabled = true\nurl = "https://example.invalid"\n'
            f'token_file = "{self.token}"\n'
        )
        self.assertFalse(self.token.exists())
        known_files = set(self.root.iterdir())
        initial = self.config.read_bytes()
        original_open = Path.open

        def config_open(path, *args, **kwargs):
            self.assertEqual(path, self.config)
            self.assertEqual(args, ("rb",))
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", config_open):
            for platform in ("linux", "darwin"):
                with self.subTest(platform=platform):
                    self.assert_check(self.invoke("--check-config", platform=platform), 0,
                                      "Configuration syntax and policy valid", success=True)
        result = self.subprocess_check("--check-config")
        self.assert_check((result.returncode, result.stdout, result.stderr), 0,
                          "Configuration syntax and policy valid", success=True)
        self.assertEqual(set(self.root.iterdir()), known_files)
        self.assertEqual(self.config.read_bytes(), initial)
        self.assertFalse(self.token.exists())

    def test_invalid_inputs_are_categorized_without_leaks(self):
        for raw, message in (
            (f'[agent]\nname = "{SECRET}\n'.encode(), "Malformed TOML configuration"),
            (b'\xff' + SECRET.encode(), "Malformed TOML configuration"),
            ((VALID + f'[{SECRET}]\nprivate = "{SECRET}"\n').encode(),
             "Configuration policy validation failed"),
            ((VALID + f'[dns]\nserver = "{SECRET}"\n').encode(),
             "Configuration policy validation failed"),
            ((VALID + f'[transport]\nurl = "https://{SECRET}@example.invalid"\n').encode(),
             "Configuration policy validation failed"),
            ((VALID + f'[transport]\nurl = "https://example.invalid:{SECRET}"\n').encode(),
             "Configuration policy validation failed"),
        ):
            with self.subTest(message=message):
                self.config.write_bytes(raw)
                self.assert_check(self.invoke("--check-config"), 2, message)
                actual = self.subprocess_check("--check-config")
                self.assert_check((actual.returncode, actual.stdout, actual.stderr), 2, message)

    def test_missing_and_unreadable_config_diagnostic(self):
        self.config.unlink()
        self.assert_check(self.invoke("--check-config"), 2, "Cannot read configuration file")
        result = self.subprocess_check("--check-config")
        self.assert_check((result.returncode, result.stdout, result.stderr), 2,
                          "Cannot read configuration file")
        self.config.mkdir()
        self.assert_check(self.invoke("--check-config"), 2, "Cannot read configuration file")
        result = self.subprocess_check("--check-config")
        self.assert_check((result.returncode, result.stdout, result.stderr), 2,
                          "Cannot read configuration file")

    def test_mode_conflicts_and_collection_platform_guard(self):
        for flag, diagnostic in (
            ("--dry-run", "not allowed with argument"),
            ("--send", "not allowed with argument"),
            ("--local-only", "--local-only cannot be combined with --check-config"),
        ):
            with self.subTest(flag=flag):
                result = self.subprocess_check("--check-config", flag)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn(diagnostic, result.stderr)
                self.assertNotIn(SECRET, result.stderr)
        for flag in ("--dry-run", "--send"):
            with self.subTest(flag=flag):
                code, stdout, stderr = self.invoke(flag, platform="darwin")
                self.assertEqual((code, stdout), (2, ""))
                self.assertIn("The collector requires Linux", stderr)


if __name__ == "__main__":
    unittest.main()
