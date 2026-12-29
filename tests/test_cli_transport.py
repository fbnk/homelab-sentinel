"""Run the module entry point with a real config and a simulated HTTPS boundary."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error


class UploadExitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        token = root / "writer"
        token.write_text("b" * 64)
        token.chmod(0o600)
        self.config = root / "agent.toml"
        self.config.write_text(
            '[agent]\nname="example"\n[transport]\nenabled=true\n'
            'url="https://example.invalid"\n'
            f'token_file="{token}"\n'
        )

    def invoke(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sentinel", "--config", str(self.config), *args]), \
             patch.object(sys, "platform", "linux"), \
             patch("sentinel.agent.collect", return_value={"host": "example"}), \
             redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                runpy.run_module("sentinel", run_name="__main__")
            except SystemExit as exc:
                code = exc.code
            else:
                code = 0
        return code, stdout.getvalue(), stderr.getvalue()

    @patch("sentinel.transport.urllib.request.build_opener")
    def test_api_and_network_failures_are_runtime_errors(self, build):
        opener = build.return_value
        for error, expected in (
            (urllib.error.HTTPError("https://example.invalid", 503, "private reason",
                                    {}, io.BytesIO(b"private body")),
             "Status API rejected upload (HTTP 503)"),
            (urllib.error.URLError("private network detail"), "Status API unavailable"),
        ):
            with self.subTest(expected=expected):
                opener.open.side_effect = error
                self.assertEqual(self.invoke("--send"), (1, "", f"sentinel: {expected}\n"))
        opener.open.side_effect = None
        opener.open.return_value.__enter__.return_value.status = 200
        self.assertEqual(self.invoke("--send"), (1, "", "sentinel: Unexpected status API response\n"))

    @patch("sentinel.transport.urllib.request.build_opener")
    def test_accepted_upload_remains_successful(self, build):
        build.return_value.open.return_value.__enter__.return_value.status = 204
        self.assertEqual(self.invoke("--send"), (0, "Status snapshot accepted\n", ""))

    @patch("sentinel.transport.urllib.request.build_opener")
    def test_invalid_usage_and_config_remain_usage_errors(self, build):
        code, stdout, stderr = self.invoke("--local-only", "--send")
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("usage:", stderr)
        self.config.write_text('[agent]\nname=""\n')
        code, stdout, stderr = self.invoke("--send")
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("usage:", stderr)
        build.assert_not_called()
