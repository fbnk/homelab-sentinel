import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from sentinel import checks
from sentinel.agent import collect
from sentinel.config import Config, load_config


class ConfigTests(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(text)
            return load_config(path)

    def test_defaults(self):
        cfg = self.load('[agent]\nname="test-host"\n')
        self.assertFalse(cfg.dns_enabled)
        self.assertEqual(cfg.nfs_mounts, ())

    def test_invalid_port(self):
        with self.assertRaises(ValueError):
            self.load('[agent]\nname="test"\n[storage]\ntcp_host="example.invalid"\ntcp_ports=[0]\n')

    def test_unknown_key(self):
        with self.assertRaises(ValueError):
            self.load('[agent]\nname="test"\nsecret="invalid"\n')

    def test_invalid_vip(self):
        with self.assertRaises(ValueError):
            self.load('[agent]\nname="test"\n[dns]\nvip="::1"\n')

    def test_invalid_interval(self):
        with self.assertRaises(ValueError):
            self.load('[agent]\nname="test"\n[system]\ncpu_sample_seconds=true\n')

    def test_example(self):
        cfg = load_config(Path(__file__).resolve().parents[1] / "examples/agent.toml")
        self.assertEqual(cfg.name, "example-host")


class CheckTests(unittest.TestCase):
    def test_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "meminfo"
            p.write_text("MemTotal: 1000 kB\nMemAvailable: 600 kB\n")
            self.assertEqual(checks.memory(p), (40.0, 1024000))

    def test_nfs_escaped_mount(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "mountinfo"
            p.write_text(r"1 2 0:1 / /mnt/my\040share rw - nfs server:/share rw" + "\n")
            self.assertTrue(checks.nfs_mounted(["/mnt/my share"], p))
            self.assertFalse(checks.nfs_mounted(["/mnt/other"], p))

    def test_nfs_missing_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(checks.nfs_mounted(["/mnt/share"], Path(tmp) / "missing"))

    @patch("sentinel.checks.time.sleep")
    @patch("sentinel.checks.cpu_counters", side_effect=[(100, 50), (200, 125)])
    def test_cpu(self, counters, sleep):
        self.assertEqual(checks.cpu_percent(1), 25.0)

    @patch("sentinel.checks.shutil.which", return_value=None)
    def test_missing_dig(self, which):
        self.assertIsNone(checks.dns_local("127.0.0.1", "example.org"))

    @patch("sentinel.checks.shutil.which", return_value=None)
    def test_missing_ip(self, which):
        self.assertIsNone(checks.vip_present("192.0.2.10"))

    @patch("sentinel.checks.tcp_reachable")
    @patch("sentinel.checks.dns_local")
    @patch("sentinel.checks.cpu_percent", return_value=2.5)
    @patch("sentinel.checks.memory", side_effect=OSError)
    @patch("sentinel.checks.disk", return_value=(5, 1000))
    @patch("sentinel.checks.uptime", return_value=42)
    def test_local_only(self, up, disk, mem, cpu, dns, tcp):
        data = collect(Config("test", dns_enabled=True, tcp_host="example.invalid", tcp_ports=(80,)), local_only=True)
        self.assertIsNone(data["metrics"]["ram_pct"])
        self.assertEqual(data["metrics"]["cpu_pct"], 2.5)
        self.assertIsNone(data["infrastructure"]["dns_local"])
        dns.assert_not_called()
        tcp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
