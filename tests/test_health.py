import datetime
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sentinel import health
from sentinel.agent import collect
from sentinel.config import Config, DNSMonitor, Recovery, load_config

NOW = 1800000000


def date(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).isoformat()


class DNSHealthTests(unittest.TestCase):
    def test_watchdog(self):
        message = "Owner: peer | Healthy: True | " + repr({v: True for v in health.WATCHDOG_FIELDS.values()})
        text = json.dumps({"__REALTIME_TIMESTAMP": str(NOW * 1000000), "MESSAGE": message})
        status, fields = health.parse_watchdog(text, ("peer",), NOW, 180)
        self.assertIs(status, True)
        self.assertEqual(fields["dns_owner"], "peer")
        self.assertIsNone(health.parse_watchdog(text, ("peer",), NOW + 181, 180)[0])
        self.assertEqual(health.parse_watchdog(text, ("other",), NOW, 180)[1]["dns_owner"], "unknown")

    def test_incomplete_watchdog(self):
        text = json.dumps({"__REALTIME_TIMESTAMP": str(NOW * 1000000),
                           "MESSAGE": "Owner: peer | Healthy: True | {'IPv4 DNS': True}"})
        self.assertIsNone(health.parse_watchdog(text, ("peer",), NOW, 180)[0])

    def test_failed_watchdog(self):
        text = json.dumps({"__REALTIME_TIMESTAMP": str(NOW * 1000000),
                           "MESSAGE": "Owner: peer | Healthy: True | {'IPv4 DNS': False}"})
        self.assertIs(health.parse_watchdog(text, ("peer",), NOW, 180)[0], False)

    def test_sync(self):
        text = f"{date(NOW-30)} INFO Sync done\n{date(NOW-10)} WARN Sync done\n{date(NOW+1)} INFO Sync done"
        self.assertEqual(health.parse_sync(text, NOW, 3600), NOW-30)
        cfg = DNSMonitor()
        self.assertEqual([health.sync_status(x, NOW, cfg) for x in
                          (None, NOW, NOW-601, NOW-901)], ["unknown", "ok", "warning", "error"])

    @patch("sentinel.health.service_active", return_value=False)
    @patch("sentinel.health.command")
    def test_inactive_watchdog(self, command, active):
        cfg = DNSMonitor(enabled=True, watchdog_service="test.service",
                         watchdog_timer="test.timer", owners=("peer",))
        fields, targets = health.dns_observations(cfg, NOW)
        self.assertFalse(targets["dns_monitor"])
        self.assertIsNone(fields["dns_owner"])
        command.assert_not_called()

    @patch("sentinel.health.unit")
    def test_systemd_states(self, unit):
        unit.return_value = {"LoadState": "loaded", "ActiveState": "inactive", "Result": "success"}
        self.assertFalse(health.service_active("test.service"))
        self.assertEqual(health.unit_status("test.service"), "ok")
        self.assertEqual(health.unit_status("test.timer", timer=True), "error")
        unit.return_value = {}
        self.assertIsNone(health.service_active("test.service"))
        self.assertEqual(health.unit_status("test.service"), "unknown")


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.cfg = Recovery(enabled=True, source_host="peer", state_directory=str(self.path),
                            backup_service="test.service", backup_timer="test.timer", budget_bytes=100)

    def write(self, name, value):
        # Fixture permissions must not depend on the caller's umask.
        path = self.path / name
        path.write_text(value)
        path.chmod(0o600)

    @patch("sentinel.health.unit_status", return_value="ok")
    def test_recovery(self, unit):
        self.write("last-success", date(NOW-3600))
        self.write("last-full-check", date(NOW-193*3600))
        self.write("repository-bytes", "80")
        data = health.recovery_observations(self.cfg, "test", NOW)
        self.assertEqual(data["freshness_status"], "ok")
        self.assertEqual(data["integrity_status"], "warning")
        self.assertEqual(data["storage_status"], "warning")
        self.assertEqual(data["backup_status"], "ok")
        self.assertIsNone(data["last_maintenance_success"])

    @patch("sentinel.health.unit_status", return_value="ok")
    def test_recovery_under_group_writable_umask(self, unit):
        original_umask = os.umask(0o002)
        try:
            self.write("last-success", date(NOW-3600))
            self.write("repository-bytes", "50")
        finally:
            os.umask(original_umask)
        self.assertEqual((self.path / "last-success").stat().st_mode & 0o777, 0o600)
        data = health.recovery_observations(self.cfg, "test", NOW)
        self.assertEqual(data["freshness_status"], "ok")
        self.assertEqual(data["storage_status"], "ok")
        (self.path / "last-success").chmod(0o664)
        self.assertIsNone(health.recovery_observations(self.cfg, "test", NOW)["last_success"])

    def test_optional_monitor_disabled_and_legacy_unknown(self):
        current = health.recovery_defaults(self.cfg, "test")
        self.assertEqual(current["monitor_status"], "disabled")
        # Alpha.2 helper snapshots used unknown when the optional monitor was absent.
        legacy = dict(current, monitor_status="unknown")
        self.assertTrue(health.validate_observations(
            Config("test", recovery=self.cfg), {}, {}, legacy, NOW))
        self.assertEqual(legacy["monitor_status"], "unknown")

    def test_disabled_monitor_rejected_when_monitor_is_configured(self):
        configured = Recovery(
            enabled=True, source_host="peer", state_directory=str(self.path),
            backup_service="test.service", backup_timer="test.timer", budget_bytes=100,
            monitor_service="monitor.service", monitor_timer="monitor.timer")
        data = health.recovery_defaults(configured, "test")
        self.assertEqual(data["monitor_status"], "unknown")
        self.assertFalse(health.validate_observations(
            Config("test", recovery=configured), {}, {}, dict(data, monitor_status="disabled"), NOW))
        self.assertTrue(health.validate_observations(
            Config("test", recovery=configured), {}, {}, data, NOW))

    def test_monitor_status_uses_explicit_local_enum(self):
        data = health.recovery_defaults(self.cfg, "test")
        config = Config("test", recovery=self.cfg)
        for value in ("warning", "running", "budget-exceeded", "invalid", None):
            with self.subTest(value=value):
                self.assertFalse(health.validate_observations(
                    config, {}, {}, dict(data, monitor_status=value), NOW))
        for value in ("ok", "error", "unknown", "disabled"):
            with self.subTest(value=value):
                self.assertTrue(health.validate_observations(
                    config, {}, {}, dict(data, monitor_status=value), NOW))

    def test_missing_required_recovery_field_is_rejected(self):
        data = health.recovery_defaults(self.cfg, "test")
        data.pop("backup_status")
        self.assertFalse(health.validate_observations(
            Config("test", recovery=self.cfg), {}, {}, data, NOW))

    def test_budget_boundaries(self):
        self.assertEqual([health.storage_status(n, 100) for n in (None, 79, 80, 100)],
                         ["unknown", "ok", "warning", "budget-exceeded"])

    def test_bad_dates(self):
        for value in (None, "bad", "2020-01-01", date(NOW+1)):
            self.assertIsNone(health.date_value(value, NOW))

    @patch("sentinel.health.unit_status", return_value="unknown")
    def test_untrusted_files(self, unit):
        self.write("other", "123")
        (self.path / "repository-bytes").symlink_to(self.path / "other")
        self.write("last-success", date(NOW))
        (self.path / "last-success").chmod(0o666)
        data = health.recovery_observations(self.cfg, "test", NOW)
        self.assertIsNone(data["repository_bytes"])
        self.assertIsNone(data["last_success"])


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.cfg = Config("test", helper_directory=str(self.path), helper_owner_uid=os.geteuid(),
                          dns_monitor=DNSMonitor(enabled=True))
        self.file = self.path / health.STATUS_NAME

    @patch("sentinel.health.service_active", return_value=True)
    def test_roundtrip(self, active):
        health.write_health_status(self.cfg, NOW)
        fields, targets, recovery = health.read_health_status(self.cfg, NOW)
        self.assertEqual(fields, {"keepalived": True})
        self.assertEqual(targets, {"keepalived": True})
        self.assertIsNone(recovery)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o644)
        self.assertEqual(list(self.path.iterdir()), [self.file])
        self.assertEqual(health.read_health_status(self.cfg, NOW+121), health.defaults(self.cfg))

    @patch("sentinel.health.unit_status", return_value="ok")
    def test_alpha2_unknown_is_not_normalized_until_helper_refresh(self, unit):
        recovery = Recovery(enabled=True, source_host="peer", state_directory=str(self.path),
                            backup_service="backup.service", backup_timer="backup.timer")
        cfg = Config("test", helper_directory=str(self.path), helper_owner_uid=os.geteuid(),
                     recovery=recovery)
        health.write_health_status(cfg, NOW)
        legacy = json.loads(self.file.read_text())
        legacy["recovery"]["monitor_status"] = "unknown"
        self.file.write_text(json.dumps(legacy))
        _, _, observed = health.read_health_status(cfg, NOW)
        self.assertEqual(observed["monitor_status"], "unknown")
        health.write_health_status(cfg, NOW + 1)
        _, _, refreshed = health.read_health_status(cfg, NOW + 1)
        self.assertEqual(refreshed["monitor_status"], "disabled")

    @patch("sentinel.health.unit_status", return_value="ok")
    def test_stale_helper_snapshot_keeps_required_recovery_unknown(self, unit):
        recovery = Recovery(enabled=True, source_host="peer", state_directory=str(self.path),
                            backup_service="backup.service", backup_timer="backup.timer")
        cfg = Config("test", helper_directory=str(self.path), helper_owner_uid=os.geteuid(),
                     recovery=recovery)
        health.write_health_status(cfg, NOW)
        original = json.loads(self.file.read_text())
        self.assertEqual(original["recovery"]["monitor_status"], "disabled")
        original["generated_at"] = NOW - 121
        self.file.write_text(json.dumps(original))
        fields, targets, data = health.read_health_status(cfg, NOW)
        self.assertEqual(data["monitor_status"], "disabled")
        self.assertEqual(data["storage_status"], "unknown")
        self.assertEqual(data["backup_status"], "unknown")
        self.assertEqual(data["freshness_status"], "unknown")

    def test_retained_failed_watchdog_target_after_detail_expiry(self):
        cfg = Config(
            "test", helper_directory=str(self.path), helper_owner_uid=os.geteuid(),
            dns_monitor=DNSMonitor(enabled=True, watchdog_service="test.service",
                                   watchdog_timer="test.timer", owners=("peer",)))
        fields, targets = health.dns_defaults(cfg.dns_monitor)
        fields["dns_ipv4"] = False
        fields["dns_owner"] = "peer"
        fields["dns_observed_at"] = NOW - cfg.dns_monitor.watchdog_max_age_seconds - 1
        targets["dns_monitor"] = False
        payload = {"schema_version": 1, "host": "test", "generated_at": NOW,
                   "infrastructure": fields, "targets": targets, "recovery": None}
        self.file.write_text(json.dumps(payload))
        self.file.chmod(0o644)

        actual_fields, actual_targets, _ = health.read_health_status(cfg, NOW)
        self.assertIs(actual_targets["dns_monitor"], False)
        self.assertIsNone(actual_fields["dns_ipv4"])
        self.assertIsNone(actual_fields["dns_owner"])
        self.assertIsNone(actual_fields["dns_observed_at"])

    def test_stale_helper_snapshot_returns_unknown_defaults(self):
        health.write_health_status(self.cfg, NOW)
        expired_at = NOW + self.cfg.helper_max_age_seconds + 1
        self.assertEqual(health.read_health_status(self.cfg, expired_at),
                         health.defaults(self.cfg))

    @patch("sentinel.health.service_active", return_value=True)
    def test_invalid_snapshot(self, active):
        health.write_health_status(self.cfg, NOW)
        original = json.loads(self.file.read_text())
        for patch_data in ({"host": "other"}, {"schema_version": True}, {"targets": {"keepalived": 1}},
                           {"infrastructure": {"keepalived": True, "extra": False}}):
            self.file.write_text(json.dumps({**original, **patch_data}))
            self.assertEqual(health.read_health_status(self.cfg, NOW), health.defaults(self.cfg))
        self.file.write_text(json.dumps(original))
        self.file.chmod(0o666)
        self.assertEqual(health.read_health_status(self.cfg, NOW), health.defaults(self.cfg))

    @patch("sentinel.health.service_active", return_value=True)
    def test_symlink(self, active):
        health.write_health_status(self.cfg, NOW)
        other = self.path / "other.json"
        self.file.rename(other)
        self.file.symlink_to(other)
        self.assertEqual(health.read_health_status(self.cfg, NOW), health.defaults(self.cfg))

    @patch("sentinel.health.command")
    @patch("sentinel.agent.checks.cpu_percent", return_value=2)
    def test_collector_does_not_run_helper(self, cpu, command):
        data = collect(self.cfg, local_only=True)
        self.assertIsNone(data["targets"]["keepalived"])
        self.assertNotIn("recovery", data)
        command.assert_not_called()

    def test_disabled_defaults(self):
        self.assertEqual(health.defaults(Config("test")), ({}, {}, None))


class ConfigTests(unittest.TestCase):
    def test_invalid_health_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.toml"
            for bad in ('[recovery]\nenabled=true', '[recovery]\nbudget_bytes=0',
                        '[dns_monitor]\nwatchdog_service="test.service"',
                        '[dns_monitor]\nsync_warn_seconds=900\nsync_critical_seconds=600',
                        '[dns_monitor]\nkeepalived_service="--help"'):
                p.write_text('[agent]\nname="test"\n' + bad)
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    load_config(p)
            p.write_text('[agent]\nname="test"\n[dns_monitor]\nenabled=true\n')
            self.assertTrue(load_config(p).dns_monitor.enabled)
