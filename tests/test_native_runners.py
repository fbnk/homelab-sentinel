"""Static safety checks for the native acceptance runner entry points."""
import ast
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "tests" / "native"


class NativeRunnerSourceTests(unittest.TestCase):
    def test_runner_sources_compile_and_parse(self):
        for name in ("common.py", "rollback_runner.py", "sandbox_runner.py"):
            source = (NATIVE / name).read_text()
            compile(source, str(NATIVE / name), "exec")
            ast.parse(source)

    def test_pinned_runtime_and_explicit_host_confirmation_are_present(self):
        common = (NATIVE / "common.py").read_text()
        for runner in ("rollback_runner.py", "sandbox_runner.py"):
            source = (NATIVE / runner).read_text()
            self.assertIn("--confirm-disposable-test01", source)
            self.assertIn("host_guard(args.confirm_disposable_test01)", source)
        self.assertIn("6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9", common)
        self.assertIn("f1cdceea1822f53f9a009a726e7b3a1b20b74101", common)

    def test_bootstrap_shell_syntax(self):
        subprocess.run(["bash", "-n", str(NATIVE / "bootstrap.sh")], check=True)

    def test_unprivileged_bootstrap_pins_both_trees_before_staging(self):
        source = (NATIVE / "bootstrap.sh").read_text()
        self.assertIn('if [[ "$UID" -eq 0 ]]', source)
        self.assertIn('git -C "$ROOT" archive "$RUNNER_COMMIT"', source)
        self.assertIn('git -C "$ROOT" archive "$RUNTIME_COMMIT"', source)
        self.assertIn('sudo test -L "$directory"', source)
        self.assertIn('RUNNER_TREE=', source)
        self.assertIn('RUNTIME_TREE=', source)
        self.assertIn('sudo /usr/bin/python3 -I -B "$ENTRY"', source)

    def test_no_recursive_delete_or_system_wide_reset(self):
        for path in NATIVE.glob("*.py"):
            source = path.read_text()
            self.assertNotIn("shutil.rmtree", source)
            self.assertNotIn("reset-failed", source)
