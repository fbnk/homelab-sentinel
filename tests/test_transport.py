import json
import os
import stat
from types import SimpleNamespace
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

from sentinel import __version__
from sentinel.config import Config, Transport, load_config
from sentinel.transport import read_token, send_snapshot, managed_credential, SYSTEMD_DIRECTORY, SYSTEMD_TOKEN


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "token"
        self.path.write_text("a" * 64 + "\n")
        self.path.chmod(0o600)
        self.cfg = Config("example", transport=Transport(True, "https://example.invalid", str(self.path)))

    def test_credential_modes(self):
        self.assertEqual(read_token(self.path), "a" * 64)
        self.path.chmod(0o640)
        with self.assertRaises(ValueError):
            read_token(self.path)

    def test_symlink_credential(self):
        alias = self.path.with_name("alias")
        alias.symlink_to(self.path)
        with self.assertRaises(OSError):
            read_token(alias)

    @patch("sentinel.transport.urllib.request.build_opener")
    def test_upload(self, build):
        opener = build.return_value
        opener.open.return_value.__enter__.return_value.status = 204
        send_snapshot(self.cfg, {"host":"example"})
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.invalid/v1/status/example")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("User-agent"), f"Homelab-Sentinel/{__version__}")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + "a"*64)
        self.assertEqual(json.loads(request.data), {"host":"example"})

    @patch("sentinel.transport.urllib.request.build_opener")
    def test_reject_redirect(self, build):
        build.return_value.open.side_effect = urllib.error.HTTPError(
            "https://example.invalid", 302, "redirect", {}, None)
        with self.assertRaisesRegex(ValueError, "HTTP 302"):
            send_snapshot(self.cfg, {"host":"example"})

    @patch("sentinel.transport.urllib.request.build_opener")
    def test_disabled_wrong_host_and_oversize(self, build):
        for cfg, data in [(Config("example"), {"host":"example"}),
                          (self.cfg, {"host":"other"}),
                          (self.cfg, {"host":"example","x":"x"*65536})]:
            with self.assertRaises(ValueError):
                send_snapshot(cfg, data)
        build.assert_not_called()

    def test_invalid_transport_config(self):
        p = self.path.with_name("agent.toml")
        for body in ('enabled=true', 'url="http://example.invalid"',
                     'url="https://user:pass@example.invalid"', 'url="https://example.invalid/status"',
                     'token_file="relative"'):
            p.write_text('[agent]\nname="example"\n[transport]\n'+body)
            with self.subTest(body=body), self.assertRaises(ValueError):
                load_config(p)
        p.write_text('[agent]\nname="example"\n[transport]\nenabled=true\nurl="https://example.invalid"\ntoken_file="/run/token"\n')
        self.assertTrue(load_config(p).transport.enabled)

    def test_ordinary_0440_is_still_rejected(self):
        self.path.chmod(0o440)
        with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": SYSTEMD_DIRECTORY}):
            with self.assertRaises(ValueError):
                read_token(self.path)

    def test_managed_credential_requires_exact_context_and_acl(self):
        info = SimpleNamespace(st_uid=0, st_gid=0, st_mode=stat.S_IFREG | 0o440)
        parent = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o750)
        with patch("sentinel.transport.sys.platform", "linux"), \
             patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": SYSTEMD_DIRECTORY}), \
             patch("sentinel.transport.os.lstat", return_value=parent), \
             patch("sentinel.transport.os.listxattr", create=True,
                   return_value=["system.posix_acl_access"]) as acl:
            self.assertTrue(managed_credential(SYSTEMD_TOKEN, info, 42))
            acl.assert_called_once_with(42)
            self.assertFalse(managed_credential("/tmp/write_token", info, 42))
            for mode in (0o444, 0o460, 0o640):
                info.st_mode = stat.S_IFREG | mode
                self.assertFalse(managed_credential(SYSTEMD_TOKEN, info, 42))
            info.st_mode = stat.S_IFREG | 0o440
            info.st_uid = 123
            self.assertFalse(managed_credential(SYSTEMD_TOKEN, info, 42))
            info.st_uid = 0
            info.st_gid = 123
            self.assertFalse(managed_credential(SYSTEMD_TOKEN, info, 42))
            info.st_gid = 0
            parent.st_mode = stat.S_IFDIR | 0o770
            self.assertFalse(managed_credential(SYSTEMD_TOKEN, info, 42))
            parent.st_mode = stat.S_IFLNK | 0o750
            self.assertFalse(managed_credential(SYSTEMD_TOKEN, info, 42))
            parent.st_mode = stat.S_IFDIR | 0o750
            acl.return_value = []
            self.assertFalse(managed_credential(SYSTEMD_TOKEN, info, 42))
            acl.return_value = ["system.posix_acl_access"]
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": "/tmp"}):
                self.assertFalse(managed_credential(SYSTEMD_TOKEN, info, 42))
