"""Offline counter-probes for native acceptance runner safety invariants.

These tests do not execute systemd units or claim native sandbox/rollback evidence.
"""
import ast
import errno
import fcntl
import io
import json
import importlib.util
import os
import re
import socket
import threading
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "tests" / "native"
sys.path.insert(0, str(NATIVE))

from common import (
    SafetyError,
    credential_properties,
    set_diagnostic_context, set_secondary_diagnostic,
    get_diagnostic_context, write_safe_diagnostic,
    set_diagnostic_context, set_secondary_diagnostic,
    get_diagnostic_context, write_safe_diagnostic,
    expected_denial_errno,
    git_blob_id,
    parse_stage_manifest,
    validate_cleanup_snapshot,
    validate_peer_payload,
    validate_stage_inventory,
    validate_staged_type,
    UploadHelperSequence, tcp_nonce_gate,
    retained_snapshot, compare_retained_snapshot,
    remove_retained_config, validate_operator_fixture_snapshot,
    expected_stage_entries, validate_manifest_entries,
    verify_git_blob_bytes,
    attempt_owned_stops,
)


class NativeRunnerSourceTests(unittest.TestCase):
    def extract_root_stager(self):
        source = (NATIVE / "bootstrap.sh").read_text()
        match = re.search(r'ROOT_STAGER="\$\(cat <<\'PY\'\n(.*?)\nPY\n\)"', source, re.S)
        self.assertIsNotNone(match, "embedded root stager must be present")
        return match.group(1), source

    def test_actual_root_stager_rejects_bad_stream_and_stages_verified_bytes(self):
        source, _ = self.extract_root_stager()
        namespace = {"__name__": "native_stager_offline_test"}
        exec(compile(source, "embedded-root-stager.py", "exec"), namespace)
        manifest = namespace["ALL"]
        def source_path(path):
            if path in {"common.py", "rollback_runner.py", "sandbox_runner.py"}:
                return NATIVE / path
            return ROOT / path
        payload = b"".join(source_path(path).read_bytes() for path, _, _ in manifest)
        verified = namespace["read_and_verify_payload"](io.BytesIO(payload))
        self.assertEqual(len(verified), 19)

        mutated = bytearray(payload)
        mutated[0] ^= 1
        with self.assertRaises(RuntimeError):
            namespace["read_and_verify_payload"](io.BytesIO(mutated))
        with self.assertRaises(RuntimeError):
            namespace["read_and_verify_payload"](io.BytesIO(payload[:-1]))
        with self.assertRaises(RuntimeError):
            namespace["read_and_verify_payload"](io.BytesIO(payload + b"unexpected"))

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            namespace["RUNNER_STAGE"] = root / "runner"
            namespace["RUNTIME_STAGE"] = root / "runtime"
            namespace["stage_verified_payload"](verified)
            for path, _, size in manifest:
                stage = namespace["RUNNER_STAGE"] if path in {
                    "common.py", "rollback_runner.py", "sandbox_runner.py"
                } else namespace["RUNTIME_STAGE"]
                target = stage / path
                self.assertTrue(target.is_file())
                self.assertEqual(target.stat().st_size, size)
                self.assertEqual(target.read_bytes(), source_path(path).read_bytes())
            self.assertEqual(
                set(p.name for p in namespace["RUNNER_STAGE"].iterdir()),
                {"common.py", "rollback_runner.py", "sandbox_runner.py", ".native-manifest"},
            )
            self.assertTrue((namespace["RUNTIME_STAGE"] / ".native-manifest").is_file())

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "foreign"
            target.mkdir()
            (target / "keep").write_text("preserve")
            link = root / "runner"
            link.symlink_to(target, target_is_directory=True)
            namespace["RUNNER_STAGE"] = link
            namespace["RUNTIME_STAGE"] = root / "runtime"
            with self.assertRaises(RuntimeError):
                namespace["stage_verified_payload"](verified)
            self.assertEqual((target / "keep").read_text(), "preserve")
            self.assertFalse(namespace["RUNTIME_STAGE"].exists())

    def test_cleanup_manifest_is_compared_to_original_stager_table(self):
        source, _ = self.extract_root_stager()
        namespace = {"__name__": "native_manifest_offline_test"}
        exec(compile(source, "embedded-root-stager.py", "exec"), namespace)
        runner_rows = "\n".join(
            f"FILE\t{path}\t{blob}\t{size}"
            for path, blob, size in namespace["RUNNER"])
        runtime_rows = "\n".join(
            f"FILE\t{path}\t{blob}\t{size}"
            for path, blob, size in namespace["RUNTIME"])
        env = {
            "SENTINEL_NATIVE_RUNNER_COMMIT": namespace["RUNNER_COMMIT"],
            "SENTINEL_NATIVE_RUNNER_TREE": namespace["RUNNER_TREE"],
            "SENTINEL_NATIVE_RUNNER_MANIFEST": runner_rows,
            "SENTINEL_NATIVE_RUNTIME_MANIFEST": runtime_rows,
        }
        with patch.dict(os.environ, env):
            expected_runner = expected_stage_entries("runner")
            expected_runtime = expected_stage_entries("runtime")
            self.assertEqual(len(expected_runner), 3)
            self.assertEqual(len(expected_runtime), 16)
            self.assertTrue(validate_manifest_entries(expected_runner, dict(expected_runner)))
            mutated = dict(expected_runner)
            mutated["common.py"] = ("0" * 40, mutated["common.py"][1])
            with self.assertRaises(SafetyError):
                validate_manifest_entries(mutated, expected_runner)

    def test_root_stager_exit_code_propagates_outside_hold_handler(self):
        source, _ = self.extract_root_stager()
        tail = source[source.index('if __name__ == "__main__":'):]
        for expected in (0, 7):
            program = "import sys\nmain = lambda: " + str(expected) + "\n" + tail
            result = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True)
            self.assertEqual(result.returncode, expected, result.stderr)

    def test_root_stager_main_preserves_exit_code_and_requires_cleanup(self):
        source, _ = self.extract_root_stager()
        for code, cleanup, expected in ((0, True, 0), (0, False, None),
                                        (7, False, 7)):
            with self.subTest(code=code, cleanup=cleanup), tempfile.TemporaryDirectory() as temp:
                namespace = {"__name__": "native_stager_main_test"}
                exec(compile(source, "embedded-root-stager.py", "exec"), namespace)
                root = Path(temp)
                lock = root / "lock"
                runner = root / "runner"
                runtime = root / "runtime"
                acquire = namespace["acquire_lock"]

                def stage(_):
                    runner.mkdir()
                    runtime.mkdir()

                def run(_args, _env, lock_fd, **_kwargs):
                    self.assertTrue(os.fstat(lock_fd).st_ino == lock.stat().st_ino)
                    with self.assertRaises(RuntimeError):
                        acquire(lock)
                    if cleanup:
                        runner.rmdir()
                        runtime.rmdir()
                    return code

                namespace.update(
                    RUNNER_STAGE=runner, RUNTIME_STAGE=runtime,
                    host_parent_guard=lambda: None,
                    acquire_lock=lambda: acquire(lock),
                    read_and_verify_payload=lambda _stream: [],
                    stage_verified_payload=stage, run_runner=run,
                )
                with patch.object(sys, "argv",
                                  ["stager", "rollback", "TEST01-NATIVE-ACCEPTANCE"]), \
                     patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO())):
                    if expected is None:
                        with self.assertRaisesRegex(RuntimeError, "without removing both"):
                            namespace["main"]()
                    else:
                        self.assertEqual(namespace["main"](), expected)
                fd = acquire(lock)
                os.close(fd)
                self.assertEqual(runner.exists(), not cleanup)
                self.assertEqual(runtime.exists(), not cleanup)

    def test_root_stager_keyboard_interrupt_requests_controlled_shutdown(self):
        source, _ = self.extract_root_stager()
        namespace = {"__name__": "native_stager_interrupt_test"}
        exec(compile(source, "embedded-root-stager.py", "exec"), namespace)
        with patch.object(namespace["subprocess"], "Popen") as popen, \
             patch.object(namespace["os"], "killpg") as kill:
            child = popen.return_value
            child.pid = 98765
            child.wait.side_effect = [KeyboardInterrupt(), 0]
            with self.assertRaisesRegex(RuntimeError, "controlled shutdown completed"):
                namespace["run_runner"](["synthetic"], {}, 9, timeout=360)
            kill.assert_called_once_with(child.pid, namespace["signal"].SIGINT)
            self.assertEqual(child.wait.call_count, 2)

    def test_root_stager_timeout_requests_controlled_shutdown_before_return(self):
        source, _ = self.extract_root_stager()
        namespace = {"__name__": "native_stager_timeout_test"}
        exec(compile(source, "embedded-root-stager.py", "exec"), namespace)
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "sigint-received"
            lock_fd = namespace["acquire_lock"](Path(directory) / "lock")
            script = (
                "import pathlib,signal,sys,time\n"
                "marker=pathlib.Path(sys.argv[1])\n"
                "def stop(signum, frame):\n"
                " marker.write_text(str(signum))\n"
                " raise SystemExit(0)\n"
                "signal.signal(signal.SIGINT, stop)\n"
                "time.sleep(30)\n"
            )
            try:
                with self.assertRaisesRegex(RuntimeError, "controlled shutdown completed"):
                    namespace["run_runner"](
                        [sys.executable, "-c", script, str(marker)],
                        dict(os.environ), lock_fd, timeout=0.1,
                        interrupt_grace=2, terminate_grace=1,
                    )
                self.assertEqual(marker.read_text(), "2")
            finally:
                os.close(lock_fd)

    def test_actual_root_stager_lock_is_exclusive_and_no_follow(self):
        source, _ = self.extract_root_stager()
        namespace = {"__name__": "native_stager_lock_test"}
        exec(compile(source, "embedded-root-stager.py", "exec"), namespace)
        with tempfile.TemporaryDirectory() as temp:
            lock = Path(temp) / "lock"
            first = namespace["acquire_lock"](lock)
            try:
                with self.assertRaises(RuntimeError):
                    namespace["acquire_lock"](lock)
            finally:
                os.close(first)
            target = Path(temp) / "target"
            target.write_text("untouched")
            link = Path(temp) / "link"
            link.symlink_to(target)
            with self.assertRaises(OSError):
                namespace["acquire_lock"](link)
            fifo = Path(temp) / "fifo"
            os.mkfifo(fifo)
            with self.assertRaises(RuntimeError):
                namespace["acquire_lock"](fifo)
            self.assertEqual(target.read_text(), "untouched")

    def test_installer_write_new_default_mode_matches_installed_manifest_contract(self):
        spec = importlib.util.spec_from_file_location(
            "native_installer_write_mode_test", ROOT / "deploy" / "install.py")
        self.assertIsNotNone(spec)
        installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installer)
        payload = b'{"synthetic":"installer write_new mode fixture"}\n'
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "install-manifest.json"
            created = []
            previous_umask = os.umask(0o077)
            try:
                installer.write_new(target, payload, created)
            finally:
                os.umask(previous_umask)
            info = os.lstat(target)
            self.assertTrue(stat.S_ISREG(info.st_mode))
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o644)
            # Ownership is the invoking test user here; no chown/root privilege
            # is simulated. The same write_new call runs as root on test01.
            self.assertEqual((info.st_uid, info.st_gid), (os.geteuid(), os.getegid()))
            self.assertEqual(created, [target])

    def test_sandbox_stop_failures_do_not_skip_the_other_owned_probe(self):
        attempted = []
        def stopper(unit, pid, invocation):
            attempted.append(unit)
            if unit == "helper.service":
                raise subprocess.TimeoutExpired(["systemctl", "stop"], 5)
            raise subprocess.CalledProcessError(1, ["systemctl", "stop"])
        errors = attempt_owned_stops(
            (("helper.service", 101, "h" * 32), ("upload.service", 202, "u" * 32)),
            stopper,
        )
        self.assertEqual(attempted, ["helper.service", "upload.service"])
        self.assertEqual(errors, [
            ("helper.service", "TimeoutExpired"),
            ("upload.service", "CalledProcessError"),
        ])
        self.assertEqual(attempt_owned_stops(
            (("missing.service", None, None),), stopper), [])

    def test_reinstall_retained_fixture_happy_path_and_snapshot_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "etc"
            root.mkdir(mode=0o755)
            os.chmod(root, 0o755)
            (root / "agent.toml").write_bytes(b"name = \"acceptance-01\"\n")
            os.chmod(root / "agent.toml", 0o644)
            (root / "write-token").write_bytes(b"t" * 64)
            os.chmod(root / "write-token", 0o600)
            fixture = root / "operator-fixture"
            fixture.mkdir(mode=0o700)
            os.chmod(fixture, 0o700)
            note = fixture / "note"
            note.write_bytes(b"synthetic retained operator data\n")
            os.chmod(note, 0o600)

            before = retained_snapshot(root)
            validate_operator_fixture_snapshot(before)
            # Simulate uninstall/reinstall preserving the complete config tree.
            compare_retained_snapshot(before, retained_snapshot(root))
            rogue = fixture / "unexpected"
            rogue.write_text("not owned by the runner")
            with self.assertRaises(SafetyError):
                compare_retained_snapshot(before, retained_snapshot(root))
            rogue.unlink()
            note.write_bytes(b"mutated fixture\n")
            with self.assertRaises(SafetyError):
                compare_retained_snapshot(before, retained_snapshot(root))
            note.write_bytes(b"synthetic retained operator data\n")
            compare_retained_snapshot(before, retained_snapshot(root))

            remove_retained_config(before, root=root)
            self.assertFalse(root.exists())

    def test_upload_helper_full_protocol_and_framed_tcp_gate(self):
        sequence = UploadHelperSequence()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        nonce = "a" * 48
        errors = []

        def gate():
            try:
                tcp_nonce_gate(listener, nonce, timeout=3)
            except BaseException as exc:
                errors.append(exc)

        worker = threading.Thread(target=gate)
        worker.start()
        with socket.create_connection(listener.getsockname(), timeout=3) as client:
            stream = client.makefile("rwb", buffering=0)
            stream.write((nonce + "\n").encode("ascii"))
            self.assertEqual(stream.readline(128), ("GO " + nonce + "\n").encode("ascii"))
            stream.close()
        worker.join(timeout=3)
        listener.close()
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])

        for event in ("upload-ready", "tcp-go", "helper-final",
                      "helper-inactive", "upload-final", "upload-inactive"):
            sequence.advance(event)
        self.assertTrue(sequence.complete())

        wrong = UploadHelperSequence()
        wrong.advance("upload-ready")
        with self.assertRaises(SafetyError):
            wrong.advance("helper-final")
        with self.assertRaises(SafetyError):
            wrong.complete()

        bad_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        bad_listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        bad_listener.bind(("127.0.0.1", 0))
        bad_listener.listen(1)
        bad_errors = []
        def bad_gate():
            try:
                tcp_nonce_gate(bad_listener, nonce, timeout=3)
            except BaseException as exc:
                bad_errors.append(exc)
        bad_worker = threading.Thread(target=bad_gate)
        bad_worker.start()
        with socket.create_connection(bad_listener.getsockname(), timeout=3) as client:
            client.sendall(b"wrong-nonce\n")
            client.settimeout(1)
            self.assertEqual(client.recv(1), b"")
        bad_worker.join(timeout=3)
        bad_listener.close()
        self.assertFalse(bad_worker.is_alive())
        self.assertEqual(len(bad_errors), 1)
        self.assertIsInstance(bad_errors[0], SafetyError)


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
        stager, _ = self.extract_root_stager()
        self.assertIn("TEST01-NATIVE-ACCEPTANCE", source)
        self.assertIn('RUNNER_COMMIT = "1a3082973577ee833a1fa215fe0cfed56ab04661"', stager)
        self.assertIn('RUNNER_TREE = "ebe12da1baf54ba446988d98e8c8a6188ac43301"', stager)
        self.assertIn('("common.py", "bc81cc9b7d7364d67217ebc7ad496e0ecd1cb9c4", 37683)', stager)
        self.assertIn('("rollback_runner.py", "836663c2fcd9831475fbeeb3d0d7fdfe63c78de1", 12749)', stager)
        self.assertIn('("sandbox_runner.py", "7a601fb9197311dfbfe113719fc09411e6b6245e", 51075)', stager)
        self.assertIn("RUNTIME_COMMIT =", stager)
        self.assertIn("RUNTIME_TREE =", stager)
        self.assertIn("len(RUNNER) == 3", stager)
        self.assertIn("len(RUNTIME) == 16", stager)
        self.assertIn("read_and_verify_payload", stager)
        self.assertIn("git_blob_id(data)", stager)
        self.assertIn("O_NOFOLLOW", stager)
        self.assertIn("O_NONBLOCK", stager)
        self.assertIn("O_EXCL", stager)
        self.assertIn("pass_fds=(lock_fd,)", stager)
        self.assertIn("SENTINEL_NATIVE_LOCK_FD", stager)
        self.assertIn("SENTINEL_NATIVE_RUNNER_COMMIT", stager)
        self.assertIn("SENTINEL_NATIVE_RUNNER_MANIFEST", stager)
        self.assertIn("SENTINEL_NATIVE_RUNTIME_MANIFEST", stager)
        self.assertIn("SENTINEL_NATIVE_RUNNER_MANIFEST", stager)
        self.assertIn("SENTINEL_NATIVE_RUNTIME_MANIFEST", stager)
        self.assertNotIn("ls-tree", source)
        self.assertNotIn("git hash-object", source)
        self.assertNotIn("oflag=excl", source)
        self.assertNotIn("flock --no-fork", source)
        self.assertNotIn("sleep 86400", source)
        self.assertNotIn("sudo /usr/bin/kill", source)
        self.assertNotIn("tar -", source)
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
        self.assertIn("proc_effective_gid", source)
        self.assertIn("InvocationID", source)
        self.assertIn("ControlGroup", source)
        self.assertIn("MainPID", source)
        self.assertIn("validate_peer_payload", source)
        self.assertIn("system.posix_acl_access", source)
        self.assertIn("upload_source_credential_denied", source)
        self.assertIn("DynamicUser", source)
        common = (NATIVE / "common.py").read_text()
        self.assertIn("def read_bounded_line", common)
        self.assertIn("def tcp_nonce_gate", common)
        self.assertIn('received != (nonce + "\\n").encode("ascii")', common)
        self.assertIn('stream.write(("GO " + nonce + "\\n").encode("ascii"))', common)
        self.assertNotIn("--token-sha", source)
        self.assertIn("result_listener_pair()", source)
        self.assertIn("sequence.complete()", source)
        self.assertIn("tcp_nonce_gate(tcp", source)
        self.assertNotIn("os.O_TRUNC", source)

    def test_cleanup_is_snapshot_based_not_recursive(self):
        for path in NATIVE.glob("*.py"):
            source = path.read_text()
            self.assertNotIn("shutil.rmtree", source)
            self.assertNotIn("reset-failed", source)
        common = (NATIVE / "common.py").read_text()
        self.assertIn("validate_stage_inventory", common)
        self.assertIn("verify_git_blob_bytes", common)
        self.assertIn("remove_retained_config(expected,", common)


    def test_embedded_git_payload_producer_matches_root_manifest_and_streams_real_blobs(self):
        root_source, bootstrap = self.extract_root_stager()
        producer_match = re.search(
            r'python3 - "\$ROOT" <<\'PY\' \| sudo[^\n]*\n(.*?)\nPY\n',
            bootstrap,
            re.S,
        )
        self.assertIsNotNone(producer_match, "embedded unprivileged Git payload producer must be present")
        producer = producer_match.group(1)

        root_namespace = {"__name__": "native_root_manifest_test"}
        exec(compile(root_source, "embedded-root-stager.py", "exec"), root_namespace)
        expected = [(path, blob, size) for path, blob, size in root_namespace["ALL"]]

        producer_tree = ast.parse(producer)
        producer_manifest = None
        for node in producer_tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "manifest"
                for target in node.targets
            ):
                producer_manifest = ast.literal_eval(node.value)
                break
        self.assertIsNotNone(producer_manifest, "producer manifest must be a literal immutable table")
        self.assertEqual(
            producer_manifest,
            tuple((blob, size) for _, blob, size in expected),
            "unprivileged producer and root stager must have identical ordered blob/size pins",
        )

        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "git-objects"
            repo.mkdir()
            subprocess.run(["git", "init", "--quiet", str(repo)], check=True)

            expected_payload = bytearray()
            for path, blob, size in expected:
                source = (NATIVE / path if path in {
                    "common.py", "rollback_runner.py", "sandbox_runner.py"
                } else ROOT / path)
                data = source.read_bytes()
                self.assertEqual(len(data), size, path)
                hashed = subprocess.run(
                    ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
                    input=data, capture_output=True, check=True,
                ).stdout.decode("ascii").strip()
                self.assertEqual(hashed, blob, path)
                expected_payload.extend(data)

            produced = subprocess.run(
                [sys.executable, "-c", producer, str(repo)],
                capture_output=True,
                check=False,
            )
            self.assertEqual(produced.returncode, 0, produced.stderr.decode("utf-8", "replace"))
            self.assertEqual(produced.stdout, bytes(expected_payload))

            verified = root_namespace["read_and_verify_payload"](
                io.BytesIO(produced.stdout)
            )
            self.assertEqual(
                [(path, blob, size) for path, blob, size, _ in verified],
                expected,
            )
            self.assertEqual(len(verified), 19)

class NativeDiagnosticSafetyTests(unittest.TestCase):
    def test_allowlisted_stage_and_check_are_written_without_exception_content(self):
        secret = "TOP-SECRET-NONCE-DO-NOT-LEAK"
        with tempfile.TemporaryDirectory() as directory:
            set_diagnostic_context("AUTH", "PROBE_PAYLOAD")
            path = write_safe_diagnostic(
                "sandbox", RuntimeError(secret), directory=Path(directory)
            )
            raw = path.read_text()
            self.assertIn("stage_id=AUTH\\n", raw)
            self.assertIn("check_id=PROBE_PAYLOAD\\n", raw)
            self.assertIn("failure_class=OTHER\\n", raw)
            self.assertNotIn(secret, raw)
            self.assertNotIn("RuntimeError(", raw)
            info = os.lstat(path)
            self.assertTrue(stat.S_ISREG(info.st_mode))
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
            self.assertEqual(info.st_nlink, 1)

    def test_invalid_diagnostic_ids_fail_closed(self):
        with self.assertRaises(SafetyError):
            set_diagnostic_context("AUTH", "UNTRUSTED-SECRET-CONTENT")
        self.assertEqual(get_diagnostic_context()[:2], ("PREPARE", "OTHER"))

    def test_secondary_cleanup_does_not_replace_primary_context(self):
        set_diagnostic_context("REPORT", "PROBE_PAYLOAD")
        set_secondary_diagnostic("CLEANUP", "OWNED_STOP")
        stage, check, secondary = get_diagnostic_context()
        self.assertEqual((stage, check), ("REPORT", "PROBE_PAYLOAD"))
        self.assertEqual(secondary, ("CLEANUP", "OWNED_STOP"))

    def test_diagnostic_failures_across_stages_never_emit_pass_or_untrusted_data(self):
        secret = "secret-shaped-output-7f5c-nonce"
        cases = (
            ("PARSER", "PROBE_FRAME"),
            ("MANAGER", "OVERRIDE_READBACK"),
            ("START", "START_REQUEST"),
            ("AUTH", "PEER_IDENTITY"),
            ("REPORT", "PROBE_PAYLOAD"),
            ("ACK", "ACK_SEND"),
            ("INACTIVE", "INACTIVE_SUCCESS"),
            ("CLEANUP", "FIXTURE_CLEANUP"),
            ("TYPED_DBUS", "DBUS_LOADCREDENTIAL"),
        )
        for stage, check in cases:
            with tempfile.TemporaryDirectory() as directory:
                set_diagnostic_context(stage, check)
                path = write_safe_diagnostic(
                    "sandbox", RuntimeError(secret), directory=Path(directory)
                )
                raw = path.read_text()
                self.assertIn("result=HOLD\\n", raw)
                self.assertIn(f"stage_id={stage}\\n", raw)
                self.assertIn(f"check_id={check}\\n", raw)
                self.assertNotIn("PASS", raw)
                self.assertNotIn(secret, raw)
                self.assertNotIn("argv", raw)
                self.assertNotIn("nonce", raw)

    def test_secondary_cleanup_is_recorded_without_replacing_primary_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            set_diagnostic_context("AUTH", "PROBE_PAYLOAD")
            set_secondary_diagnostic("CLEANUP", "OWNED_STOP")
            path = write_safe_diagnostic(
                "sandbox", RuntimeError("secret-shaped-output"), directory=Path(directory)
            )
            raw = path.read_text()
            self.assertIn("stage_id=AUTH\\n", raw)
            self.assertIn("check_id=PROBE_PAYLOAD\\n", raw)
            self.assertIn("secondary_stage_id=CLEANUP\\n", raw)
            self.assertIn("secondary_check_id=OWNED_STOP\\n", raw)
            self.assertNotIn("secret-shaped-output", raw)

    def test_unapproved_secondary_identifier_is_normalized(self):
        set_secondary_diagnostic("CLEANUP", "SECRET-EXCEPTION-TEXT")
        self.assertEqual(get_diagnostic_context()[2], ("CLEANUP", "OTHER"))

    def test_sandbox_runner_has_allowlisted_stage_markers_and_no_raw_exception_output(self):
        source = (NATIVE / "sandbox_runner.py").read_text()
        for marker in (
            'set_diagnostic_context("MANAGER", "EXECSTART_READBACK")',
            'set_diagnostic_context("AUTH", "PEER_IDENTITY")',
            'set_diagnostic_context("REPORT", "PROBE_FRAME")',
            'set_diagnostic_context("REPORT", "PROBE_PAYLOAD")',
            'set_diagnostic_context("ACK", "ACK_SEND")',
            'set_diagnostic_context("INACTIVE", "INACTIVE_SUCCESS")',
            'set_diagnostic_context("CLEANUP", "FIXTURE_CLEANUP")',
        ):
            self.assertIn(marker, source)
        self.assertIn("failure_class=failure_class", source)
        self.assertNotIn("str(exc)", source)
        self.assertNotIn("repr(exc)", source)
        self.assertNotIn("exc.args", source)


class NativeDiagnosticSafetyTests(unittest.TestCase):
    def test_allowlisted_stage_and_check_are_written_without_exception_content(self):
        secret = "TOP-SECRET-NONCE-DO-NOT-LEAK"
        with tempfile.TemporaryDirectory() as directory:
            set_diagnostic_context("AUTH", "PROBE_PAYLOAD")
            path = write_safe_diagnostic(
                "sandbox", RuntimeError(secret), directory=Path(directory)
            )
            raw = path.read_text()
            self.assertIn("stage_id=AUTH\\n", raw)
            self.assertIn("check_id=PROBE_PAYLOAD\\n", raw)
            self.assertIn("failure_class=OTHER\\n", raw)
            self.assertNotIn(secret, raw)
            self.assertNotIn("RuntimeError(", raw)
            info = os.lstat(path)
            self.assertTrue(stat.S_ISREG(info.st_mode))
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
            self.assertEqual(info.st_nlink, 1)

    def test_invalid_diagnostic_ids_fail_closed(self):
        with self.assertRaises(SafetyError):
            set_diagnostic_context("AUTH", "UNTRUSTED-SECRET-CONTENT")
        self.assertEqual(get_diagnostic_context()[:2], ("PREPARE", "OTHER"))

    def test_secondary_cleanup_does_not_replace_primary_context(self):
        set_diagnostic_context("REPORT", "PROBE_PAYLOAD")
        set_secondary_diagnostic("CLEANUP", "OWNED_STOP")
        stage, check, secondary = get_diagnostic_context()
        self.assertEqual((stage, check), ("REPORT", "PROBE_PAYLOAD"))
        self.assertEqual(secondary, ("CLEANUP", "OWNED_STOP"))

    def test_unapproved_secondary_identifier_is_normalized(self):
        set_secondary_diagnostic("CLEANUP", "SECRET-EXCEPTION-TEXT")
        self.assertEqual(get_diagnostic_context()[2], ("CLEANUP", "OTHER"))

    def test_sandbox_runner_has_allowlisted_stage_markers_and_no_raw_exception_output(self):
        source = (NATIVE / "sandbox_runner.py").read_text()
        for marker in (
            'set_diagnostic_context("MANAGER", "EXECSTART_READBACK")',
            'set_diagnostic_context("AUTH", "PEER_IDENTITY")',
            'set_diagnostic_context("REPORT", "PROBE_FRAME")',
            'set_diagnostic_context("REPORT", "PROBE_PAYLOAD")',
            'set_diagnostic_context("ACK", "ACK_SEND")',
            'set_diagnostic_context("INACTIVE", "INACTIVE_SUCCESS")',
            'set_diagnostic_context("CLEANUP", "FIXTURE_CLEANUP")',
        ):
            self.assertIn(marker, source)
        self.assertNotIn("str(exc)", source)
        self.assertNotIn("repr(exc)", source)
        self.assertNotIn("exc.args", source)


class TypedSystemdCredentialTests(unittest.TestCase):
    UNIT = "homelab-sentinel-oss.service"

    def response_map(self, *, load=(), alternate=None):
        alternate = alternate or {}
        return {
            "Id": {"type": "s", "data": self.UNIT},
            "LoadCredential": {"type": "a(ss)", "data": list(load)},
            "LoadCredentialEncrypted": {"type": "a(ss)", "data": alternate.get("LoadCredentialEncrypted", [])},
            "ImportCredential": {"type": "as", "data": alternate.get("ImportCredential", [])},
            "SetCredential": {"type": "a(say)", "data": alternate.get("SetCredential", [])},
            "SetCredentialEncrypted": {"type": "a(say)", "data": alternate.get("SetCredentialEncrypted", [])},
        }

    def patched_query(self, responses):
        def fake_run(args, **kwargs):
            prop = args[-1]
            value = responses[prop]
            if isinstance(value, BaseException):
                raise value
            if isinstance(value, str):
                stdout = value
            else:
                stdout = json.dumps(value, separators=(",", ":"))
            return subprocess.CompletedProcess(args, 0, stdout, "")
        return patch("common.subprocess.run", side_effect=fake_run)

    def test_empty_typed_credentials_are_normalized_for_both_services(self):
        from common import UNIT_NAMES
        for unit in (UNIT_NAMES[0], UNIT_NAMES[2]):
            responses = self.response_map()
            responses["Id"]["data"] = unit
            with self.subTest(unit=unit), self.patched_query(responses):
                result = credential_properties(unit)
                self.assertEqual(result, {
                    "LoadCredential": (),
                    "LoadCredentialEncrypted": (),
                    "ImportCredential": (),
                    "SetCredential": (),
                    "SetCredentialEncrypted": (),
                })

    def test_upload_collector_accepts_only_exact_single_load_credential_pair(self):
        responses = self.response_map(
            load=(("write_token", "/etc/homelab-sentinel-oss/write-token"),)
        )
        with self.patched_query(responses):
            result = credential_properties(self.UNIT)
        self.assertEqual(
            result["LoadCredential"],
            (("write_token", "/etc/homelab-sentinel-oss/write-token"),),
        )

    def test_nonempty_alternative_credential_mechanisms_are_rejected(self):
        cases = (
            ("LoadCredentialEncrypted", [("secret", "/tmp/credential")]),
            ("ImportCredential", ["secret*"]),
            ("SetCredential", [["secret", [115, 101, 99, 114, 101, 116]]]),
            ("SetCredentialEncrypted", [["secret", [1, 2, 3]]]),
        )
        for prop, data in cases:
            responses = self.response_map(alternate={prop: data})
            with self.subTest(prop=prop), self.patched_query(responses):
                with self.assertRaises(SafetyError):
                    credential_properties(self.UNIT)

    def test_duplicate_json_keys_wrong_signatures_and_malformed_pairs_hold(self):
        cases = (
            '{"type":"a(ss)","type":"as","data":[]}',
            '{"type":"a(ss)","data":[],"extra":false}',
            '{"type":"as","data":[]}',
            '{"type":"a(ss)","data":[["write_token"]]}',
            '{"type":"a(ss)","data":[["write_token","/one"],["write_token","/two"]]}',
            '{"type":"a(say)","data":[["secret",[256]]]}',
        )
        for raw in cases:
            responses = self.response_map()
            responses["LoadCredential"] = raw
            with self.subTest(raw=raw), self.patched_query(responses):
                with self.assertRaises(SafetyError):
                    credential_properties(self.UNIT)

    def test_missing_or_wrong_unit_identity_and_busctl_failures_hold(self):
        responses = self.response_map()
        responses["Id"] = {"type": "s", "data": "other.service"}
        with self.patched_query(responses):
            with self.assertRaises(SafetyError):
                credential_properties(self.UNIT)

        responses = self.response_map()
        responses["LoadCredential"] = subprocess.CalledProcessError(1, ["busctl"])
        with self.patched_query(responses):
            with self.assertRaises(SafetyError):
                credential_properties(self.UNIT)

        responses = self.response_map()
        responses["LoadCredential"] = subprocess.TimeoutExpired(["busctl"], 5)
        with self.patched_query(responses):
            with self.assertRaises(SafetyError):
                credential_properties(self.UNIT)

    def test_unapproved_unit_is_rejected_before_busctl(self):
        with patch("common.subprocess.run") as run:
            with self.assertRaises(SafetyError):
                credential_properties("homelab-sentinel-oss.timer")
            run.assert_not_called()





if __name__ == "__main__":
    unittest.main()
