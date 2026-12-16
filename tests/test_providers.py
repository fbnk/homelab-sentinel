import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from sentinel import providers
from sentinel.agent import collect
from sentinel.config import Config, load_config

NOW = 1800 * 100000


class ProviderTests(unittest.TestCase):
    def test_percentage(self):
        for value in (None, True, "NaN", "inf", -1, 101, {}):
            self.assertIsNone(providers.percentage(value))
        self.assertEqual(providers.percentage("0"), 0)
        self.assertEqual(providers.percentage("12.345"), 12.35)

    def test_history_grid(self):
        grid = providers.history_grid(NOW + 100)
        self.assertEqual(len(grid), 49)
        self.assertEqual(grid[-1], NOW)
        self.assertEqual(grid[0], NOW - 86400)

    def test_current(self):
        p = providers.Prometheus("http://127.0.0.1:9090")
        with patch.object(p, "query", return_value={"value": [NOW, "0"]}):
            self.assertEqual(p.current("q", NOW), 0)
        with patch.object(p, "query", return_value={"value": [NOW - 121, "10"]}):
            self.assertIsNone(p.current("q", NOW))
        with patch.object(p, "query", return_value=None):
            self.assertIsNone(p.current("q", NOW))

    def test_multiple_series_rejected(self):
        p = providers.Prometheus("http://127.0.0.1:9090")
        response = Mock()
        response.read.return_value = json.dumps({
            "status": "success", "data": {"resultType": "vector", "result": [{}, {}]}
        }).encode()
        with patch.object(p.opener, "open") as opener:
            opener.return_value.__enter__.return_value = response
            self.assertIsNone(p.query("query", {"query": "q"}, "vector"))

    def test_invalid_response(self):
        p = providers.Prometheus("http://127.0.0.1:9090")
        with patch.object(p.opener, "open", side_effect=OSError):
            self.assertIsNone(p.query("query", {}, "vector"))

    def test_history_preserves_gaps(self):
        p = providers.Prometheus("http://127.0.0.1:9090")
        with patch.object(p, "query", return_value={"values": [
            [NOW - 3600, "0"], [NOW - 1800, "NaN"], [NOW, "10"], [NOW + 1800, "80"]
        ]}):
            history = p.history("q", NOW)
            self.assertEqual(len(history), 49)
            self.assertEqual(history[-3:], [[NOW-3600, 0], [NOW-1800, None], [NOW, 10]])

    def test_empty_history(self):
        p = providers.Prometheus("http://127.0.0.1:9090")
        with patch.object(p, "query", return_value={"values": [[NOW, "NaN"]]}):
            self.assertEqual(p.history("q", NOW), [])

    def test_sysstat_parse(self):
        sample = "# hostname;interval;timestamp;CPU;%idle\n"
        sample += f"host;600;{NOW-600};all;97.5\n"
        sample += f"host;600;{NOW-300};0;1\n"
        sample += f"host;600;{NOW+1};all;1\n"
        self.assertEqual(providers.parse_sysstat(sample, NOW), {NOW-600: 2.5})

    @patch("sentinel.providers.shutil.which", return_value=None)
    def test_sysstat_missing(self, which):
        self.assertEqual(providers.sysstat_history("/unused", NOW), [])

    def test_local_only(self):
        cfg = Config("test", prometheus_enabled=True, sysstat_enabled=True)
        with patch("sentinel.agent.providers.Prometheus") as p, \
             patch("sentinel.agent.providers.sysstat_history", return_value=[[NOW, 4]]) as s, \
             patch("sentinel.agent.checks.cpu_percent", return_value=2):
            data = collect(cfg, local_only=True)
        p.assert_not_called()
        s.assert_called_once()
        self.assertEqual(data["history"]["cpu"], [[NOW, 4]])
        self.assertEqual(data["metrics"]["cpu_pct"], 2)

    def test_provider_fallback(self):
        cfg = Config("test", prometheus_enabled=True, sysstat_enabled=True)
        with patch("sentinel.agent.providers.Prometheus") as p, \
             patch("sentinel.agent.providers.sysstat_history", return_value=[[NOW, 4]]) as s, \
             patch("sentinel.agent.checks.cpu_percent", return_value=2) as cpu:
            p.return_value.current.return_value = None
            p.return_value.history.side_effect = [[], [[NOW, 50]]]
            data = collect(cfg)
        s.assert_called_once()
        cpu.assert_called_once()
        self.assertEqual(data["history"], {"cpu": [[NOW, 4]], "ram": [[NOW, 50]]})

    def test_valid_zero_does_not_fallback(self):
        cfg = Config("test", prometheus_enabled=True, sysstat_enabled=True)
        with patch("sentinel.agent.providers.Prometheus") as p, \
             patch("sentinel.agent.providers.sysstat_history") as s, \
             patch("sentinel.agent.checks.cpu_percent") as cpu:
            p.return_value.current.return_value = 0
            p.return_value.history.side_effect = [[[NOW, 0]], []]
            data = collect(cfg)
        s.assert_not_called()
        cpu.assert_not_called()
        self.assertEqual(data["metrics"]["cpu_pct"], 0)

    def test_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            for bad in ('[prometheus]\nenabled="yes"', '[prometheus]\nurl="ftp://localhost"',
                        '[prometheus]\nurl="https://user:pass@example.invalid"',
                        '[sysstat]\ndirectory="relative"', '[prometheus]\ncpu_query=""'):
                path.write_text('[agent]\nname="test"\n' + bad)
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    load_config(path)
            path.write_text('[agent]\nname="test"\n[prometheus]\nenabled=true\n[sysstat]\nenabled=true\n')
            cfg = load_config(path)
            self.assertTrue(cfg.prometheus_enabled)
            self.assertTrue(cfg.sysstat_enabled)
