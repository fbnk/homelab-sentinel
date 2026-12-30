"""Offline counter-probes for native acceptance runner safety invariants.

These tests do not execute systemd units or claim native sandbox/rollback evidence.
"""
import ast
import errno
import fcntl
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "tests" / "native"
sys.path.insert(0, str(NATIVE))

from common import (
    SafetyError,
    expected_denial_errno,
    git_blob_id,
    parse_stage_manifest,
    validate_cleanup_snapshot,
    validate_peer_payload,
    validate_stage_inventory,
    validate_staged_type,
    verify_git_blob_bytes,
)


class NativeRunnerSourceTests(unittest.TestCase):
    def test_runner_sources_and_embedded_probe_compile(self):
        for name in ("common.py", "rollback_runner.py", "sandbox_runner.py"):
            source = (NATIVE / name).read_text()
            compile(source, str(NATIVE / name), "exec")
            tree = ast.parse(source)
            if name == "sandbox_runner.py":
                probe = next(
                    node.value for node in tree.body
                    if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == "PROBE_SOURCE"
                            for target in node.targets)
                )
                compile(ast.literal_eval(probe), "embedded-native-probe.py", "exec")

    def test_bootstrap_shell_syntax_and_bounded_root_data_staging(self):
        subprocess.run(["bash", "-n", str(NATIVE / "bootstrap.sh")], check=True)
        source = (NATIVE / "bootstrap.sh").read_text()
        self.assertIn("TEST01-NATIVE-ACCEPTANCE", source)
        self.assertIn('RUNNER_COMMIT="25c1030c0442350607db044adb7ce16ad6779e0e"', source)
        self.assertIn('RUNNER_TREE="f709e63961fefd901b76d4d01979a7111e77fc07"', source)
        self.assertIn('RUNTIME_COMMIT="6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9"', source)
        self.assertIn("sudo /usr/bin/id -g", source)
        self.assertIn("flock --no-fork -n", source)
        self.assertIn("sudo /usr/bin/kill -0", source)
        self.assertIn("os.O_EXCL", source)
        self.assertIn("os.O_NOFOLLOW", source)
        self.assertIn("git hash-object", source)
        self.assertIn("/run/systemd/system", source)
        self.assertIn("/usr/bin/findmnt", source)
        self.assertNotIn("/usr/bin/tar", source)
        self.assertNotIn("chown -R", source)
        self.assertNotIn("find ", source)

    def test_manifest_rejects_missing_mutated_and_noncanonical_entries(self):
        data = b"reviewed payload\n"
        blob = git_blob_id(data)
        commit = "a" * 40
        tree = "b" * 40
        valid = f"COMMIT\t{commit}\nTREE\t{tree}\nFILE\tprobe.py\t{blob}\t{len(data)}\n"
        self.assertEqual(parse_stage_manifest(valid, commit, tree), {"probe.py": (blob, len(data))})
        verify_git_blob_bytes(data, blob, len(data))
        with self.assertRaises(SafetyError):
            verify_git_blob_bytes(b"mutated payload\n", blob, len(data))
        with self.assertRaises(SafetyError):
            parse_stage_manifest(f"COMMIT\t{commit}\nTREE\t{tree}\n", commit, tree)
        with self.assertRaises(SafetyError):
            parse_stage_manifest(f"COMMIT\t{commit}\nTREE\t{tree}\nFILE\t../escape\t{blob}\t{len(data)}\n")
        with self.assertRaises(SafetyError):
            parse_stage_manifest(f"COMMIT\t{commit}\nTREE\t{tree}\nFILE\tfoo//bar.py\t{blob}\t{len(data)}\n")
        with self.assertRaises(SafetyError):
            parse_stage_manifest(valid + f"FILE\tprobe.py\t{blob}\t{len(data)}\n")

    def test_staging_inventory_rejects_extra_path_and_symlink_type(self):
        self.assertTrue(validate_stage_inventory({"a.py"}, {"a.py"}, {"pkg"}, {"pkg"}))
        with self.assertRaises(SafetyError):
            validate_stage_inventory({"a.py"}, {"a.py", "unexpected"}, {"pkg"}, {"pkg"})
        with self.assertRaises(SafetyError):
            validate_stage_inventory({"a.py", "missing.py"}, {"a.py"}, {"pkg"}, {"pkg"})
        with self.assertRaises(SafetyError):
            validate_staged_type(stat.S_IFLNK | 0o777, "file")
        with self.assertRaises(SafetyError):
            validate_staged_type(stat.S_IFREG | 0o644, "dir")

    def test_peer_binding_rejects_wrong_pid_invocation_nonce_role_and_checks(self):
        payload = {
            "role": "helper-upload", "phase": "final", "nonce": "n" * 48,
            "pid": 321, "uid": 0, "invocation_id": "i" * 32,
            "cgroup": "/system.slice/helper.service", "checks": ["cap", "credential"],
        }
        args = dict(role="helper-upload", phase="final", nonce="n" * 48,
                    pid=321, uid=0, invocation="i" * 32,
                    cgroup="/system.slice/helper.service", checks=["cap", "credential"])
        self.assertTrue(validate_peer_payload(payload, **args))
        for key, value in (
            ("pid", 999), ("invocation_id", "x" * 32),
            ("nonce", "wrong"), ("role", "upload"), ("checks", ["cap"]),
        ):
            mutated = dict(payload)
            mutated[key] = value
            with self.subTest(key=key), self.assertRaises(SafetyError):
                validate_peer_payload(mutated, **args)

    def test_cleanup_snapshot_mismatch_is_hold_not_repair(self):
        before = {"config": (b"original", 0, 0, 0o644, 10, 20, 1)}
        self.assertTrue(validate_cleanup_snapshot(before, dict(before)))
        changed = {"config": (b"changed", 0, 0, 0o644, 10, 20, 1)}
        with self.assertRaises(SafetyError):
            validate_cleanup_snapshot(before, changed)

    def test_denial_errno_is_exact_and_enoent_is_not_policy_denial(self):
        self.assertTrue(expected_denial_errno(errno.EACCES, errno.EACCES))
        with self.assertRaises(SafetyError):
            expected_denial_errno(errno.ENOENT, errno.EACCES)
        with self.assertRaises(SafetyError):
            expected_denial_errno(errno.EPERM, errno.EACCES)

    def test_exclusive_lock_race_is_detected_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lock"
            first = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
            second = os.open(path, os.O_RDWR)
            try:
                fcntl.flock(first, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(second)
                os.close(first)

    def test_sandbox_uses_authenticated_peer_and_live_invocation(self):
        source = (NATIVE / "sandbox_runner.py").read_text()
        self.assertIn("socket.SO_PEERCRED", source)
        self.assertIn("InvocationID", source)
        self.assertIn("ControlGroup", source)
        self.assertIn("MainPID", source)
        self.assertIn("proc_effective_gid", source)
        self.assertIn("validate_peer_payload", source)
        self.assertIn("upload_source_credential_denied", source)
        self.assertIn("system.posix_acl_access", source)
        self.assertIn("DynamicUser", source)
        self.assertIn("Upload TCP nonce did not match", source)
        self.assertNotIn("--token-sha", source)

    def test_cleanup_is_snapshot_based_not_recursive(self):
        for path in NATIVE.glob("*.py"):
            source = path.read_text()
            self.assertNotIn("shutil.rmtree", source)
            self.assertNotIn("reset-failed", source)
        common = (NATIVE / "common.py").read_text()
        self.assertIn("validate_stage_inventory", common)
        self.assertIn("verify_git_blob_bytes", common)
        self.assertIn("remove_retained_config(expected,", common)


if __name__ == "__main__":
    unittest.main()
