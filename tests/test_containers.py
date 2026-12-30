import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sentinel import containers
from sentinel.agent import collect
from sentinel.config import Config, load_config

NOW = 1800000000
NAMES = ("web", "db")


class DockerTests(unittest.TestCase):
    @patch("sentinel.containers.shutil.which", return_value="/usr/bin/docker")
    @patch("sentinel.containers.subprocess.run")
    def test_running_stopped_missing(self, run, which):
        run.return_value = Mock(returncode=0, stdout="web\trunning\ndb\texited\n")
        self.assertEqual(containers.docker_status(NAMES + ("cache",)),
                         ({"web": True, "db": False, "cache": False}, True))
        self.assertIn("--host=unix:///var/run/docker.sock", run.call_args.args[0])
        self.assertNotIn("DOCKER_HOST", run.call_args.kwargs["env"])

    @patch("sentinel.containers.shutil.which", return_value="/usr/bin/docker")
    @patch("sentinel.containers.subprocess.run")
    def test_failure_is_unknown(self, run, which):
        run.return_value = Mock(returncode=1, stdout="")
        self.assertEqual(containers.docker_status(NAMES), (containers.unknown(NAMES), False))
        run.side_effect = subprocess.TimeoutExpired("docker", 10)
        self.assertEqual(containers.docker_status(NAMES), (containers.unknown(NAMES), None))

    @patch("sentinel.containers.shutil.which", return_value=None)
    def test_missing_docker(self, which):
        self.assertEqual(containers.docker_status(NAMES), (containers.unknown(NAMES), None))

    @patch("sentinel.containers.shutil.which", return_value="/usr/bin/docker")
    @patch("sentinel.containers.subprocess.run")
    def test_malformed_listing(self, run, which):
        run.return_value = Mock(returncode=0, stdout="web\trunning\nbad row")
        self.assertEqual(containers.docker_status(NAMES), (containers.unknown(NAMES), None))


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.cfg = Config("test", container_provider="helper", container_names=NAMES,
                          helper_directory=str(self.path), helper_owner_uid=os.geteuid())
        self.states = {"web": True, "db": False}
        self.file = self.path / containers.STATUS_NAME

    def write(self):
        containers.write_helper_status(self.cfg, self.states, True, NOW)

    def test_roundtrip(self):
        self.write()
        self.assertEqual(containers.read_helper_status(self.cfg, NOW), (self.states, True))
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o644)
        self.assertEqual(list(self.path.iterdir()), [self.file])
        containers.write_helper_status(self.cfg, {"web": False, "db": None}, True, NOW)
        self.assertEqual(containers.read_helper_status(self.cfg, NOW), ({"web": False, "db": None}, True))

    def test_stale_future_missing(self):
        self.assertEqual(containers.read_helper_status(self.cfg, NOW), (containers.unknown(NAMES), None))
        self.write()
        for stamp in (NOW + 121, NOW - 1):
            self.assertEqual(containers.read_helper_status(self.cfg, stamp), (containers.unknown(NAMES), None))

    def test_wrong_host_and_invalid_states(self):
        self.write()
        original = json.loads(self.file.read_text())
        for patch_data in ({"host": "other"}, {"containers": {"web": 1, "db": False}},
                           {"containers": {"web": True}}, {"schema_version": True}):
            self.file.write_text(json.dumps({**original, **patch_data}))
            self.assertEqual(containers.read_helper_status(self.cfg, NOW), (containers.unknown(NAMES), None))

    def test_writable_file_rejected(self):
        self.write()
        self.file.chmod(0o666)
        self.assertEqual(containers.read_helper_status(self.cfg, NOW), (containers.unknown(NAMES), None))

    def test_writable_directory_rejected(self):
        self.path.chmod(0o777)
        with self.assertRaises(PermissionError):
            self.write()
        self.assertEqual(containers.read_helper_status(self.cfg, NOW), (containers.unknown(NAMES), None))

    def test_symlink_rejected(self):
        self.write()
        other = self.path / "other.json"
        self.file.rename(other)
        self.file.symlink_to(other)
        self.assertEqual(containers.read_helper_status(self.cfg, NOW), (containers.unknown(NAMES), None))

    def test_fifo_rejected(self):
        os.mkfifo(self.file)
        self.assertEqual(containers.read_helper_status(self.cfg, NOW), (containers.unknown(NAMES), None))

    def test_failed_query_never_marks_missing(self):
        containers.write_helper_status(self.cfg, self.states, False, NOW)
        self.assertEqual(containers.read_helper_status(self.cfg, NOW), (containers.unknown(NAMES), False))

    def test_oversize_rejected(self):
        # Exercise the exact size boundary with valid JSON and safe file modes.
        # The exact-limit payload reaches JSON/schema validation; +1 is rejected
        # by the size guard before the parser is called.
        payload = {"schema_version": 1, "host": self.cfg.name, "generated_at": NOW,
                   "containers": self.states, "docker": True, "padding": ""}
        for size in (containers.MAX_BYTES, containers.MAX_BYTES + 1):
            payload["padding"] = ""
            encoded = json.dumps(payload, separators=(",", ":")).encode()
            payload["padding"] = "x" * (size - len(encoded))
            data = json.dumps(payload, separators=(",", ":")).encode()
            self.assertEqual(len(data), size)
            self.file.write_bytes(data)
            self.file.chmod(0o644)
            with patch("sentinel.containers.json.loads", wraps=json.loads) as loads:
                self.assertEqual(containers.read_helper_status(self.cfg, NOW),
                                 (containers.unknown(NAMES), None))
                if size == containers.MAX_BYTES:
                    loads.assert_called_once()
                else:
                    loads.assert_not_called()


class CadvisorTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Config("test", container_provider="cadvisor", container_names=NAMES,
                          prometheus_enabled=True)
        self.provider = Mock()
        self.up = {"metric": {"instance": "example:8080"}, "value": [NOW, "1"]}

    def test_states(self):
        self.provider.query.side_effect = [self.up, [
            {"metric": {"name": "web"}, "value": [NOW, "20"]},
            {"metric": {"name": "db"}, "value": [NOW, "121"]}]]
        self.assertEqual(containers.cadvisor_status(self.cfg, self.provider, NOW),
                         ({"web": True, "db": False}, True))
        self.assertIn('instance="example:8080"', self.provider.query.call_args.args[1]["query"])

    def test_target_down(self):
        self.provider.query.return_value = {**self.up, "value": [NOW, "0"]}
        self.assertEqual(containers.cadvisor_status(self.cfg, self.provider, NOW),
                         (containers.unknown(NAMES), False))
        self.provider.query.assert_called_once()

    def test_no_matching_names(self):
        self.provider.query.side_effect = [self.up, [
            {"metric": {"name": "other"}, "value": [NOW, "5"]}]]
        self.assertEqual(containers.cadvisor_status(self.cfg, self.provider, NOW),
                         (containers.unknown(NAMES), True))

    def test_missing_expected_name(self):
        self.provider.query.side_effect = [self.up, [
            {"metric": {"name": "web"}, "value": [NOW, "5"]}]]
        self.assertEqual(containers.cadvisor_status(self.cfg, self.provider, NOW),
                         ({"web": True, "db": False}, True))

    def test_invalid_sample(self):
        self.provider.query.side_effect = [self.up, [
            {"metric": {"name": "web"}, "value": [NOW, "NaN"]}]]
        self.assertEqual(containers.cadvisor_status(self.cfg, self.provider, NOW),
                         (containers.unknown(NAMES), True))

    @patch("sentinel.agent.providers.Prometheus")
    @patch("sentinel.agent.checks.cpu_percent", return_value=2)
    def test_local_only(self, cpu, prometheus):
        data = collect(self.cfg, local_only=True)
        prometheus.assert_not_called()
        self.assertEqual(data["containers"], containers.unknown(NAMES))
        self.assertEqual(data["targets"], {"cadvisor": None})


class ConfigTests(unittest.TestCase):
    def test_container_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            for bad in ('provider="bad"', 'provider="helper"', 'names=["x","x"]',
                        'provider="cadvisor"\nnames=["web"]', 'helper_owner_uid=true',
                        'helper_directory="relative"', 'helper_max_age_seconds=0'):
                path.write_text('[agent]\nname="test"\n[containers]\n' + bad)
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    load_config(path)
            path.write_text('[agent]\nname="test"\n[containers]\nprovider="helper"\nnames=["web"]\n')
            cfg = load_config(path)
            self.assertEqual(cfg.container_names, ("web",))
            self.assertEqual(cfg.helper_owner_uid, 0)
