"""Regression coverage for VIP observation in isolated collector mode."""
import unittest
from unittest.mock import patch

from sentinel.agent import collect
from sentinel.config import Config


class VIPModeTests(unittest.TestCase):
    def test_local_only_skips_host_vip_observation(self):
        with patch("sentinel.agent.checks.vip_present") as probe, \
             patch("sentinel.agent.checks.cpu_percent", return_value=0):
            snapshot = collect(Config(name="example-host", vip="192.0.2.1"), local_only=True)
        probe.assert_not_called()
        self.assertIsNone(snapshot["infrastructure"]["vip_present"])

    def test_network_mode_preserves_vip_observation(self):
        with patch("sentinel.agent.checks.vip_present", return_value=True) as probe, \
             patch("sentinel.agent.checks.cpu_percent", return_value=0):
            snapshot = collect(Config(name="example-host", vip="192.0.2.1"))
        probe.assert_called_once_with("192.0.2.1")
        self.assertIs(snapshot["infrastructure"]["vip_present"], True)
