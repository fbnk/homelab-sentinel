"""Offline tests of the standalone status-check CLI and urllib boundary."""
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
import getpass
import http.client
import io
import json
import os
from pathlib import Path
import runpy
import ssl
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request as request
from urllib.response import addinfourl
import warnings


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools/status-check.py"
ORIGIN = "https://example.invalid"
TOKEN = "a" * 64
PRIVATE = "synthetic-private-marker"
MAX_RESPONSE = 3_145_728
USAGE = "Use a reviewed HTTPS DNS origin and an interactive terminal.\n"
FAILURE = "Status check failed; verify origin, TLS, credentials and Worker configuration.\n"
VIEW = {"schema_version": 1, "hosts": {
    "node-z": {"state": "unknown", "snapshot": {"private": PRIVATE}},
    "node-a": {"state": "fresh"},
    "node-m": {"state": "stale"},
}}


def encoded(data):
    return json.dumps(data).encode("utf-8")


class StatusCheckTests(unittest.TestCase):
    def invoke(self, *args, tty=True, token=TOKEN, prompt_error=None):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", [str(SCRIPT), *args]), \
             patch.object(sys.stdin, "isatty", return_value=tty), \
             patch.object(getpass, "getpass", return_value=token, side_effect=prompt_error) as prompt, \
             patch("socket.create_connection", side_effect=AssertionError("network forbidden")), \
             redirect_stdout(out), redirect_stderr(err):
            try:
                runpy.run_path(str(SCRIPT), run_name="__main__")
            except SystemExit as exc:
                code = exc.code
            else:
                code = 0
        self.assertNotIn(TOKEN, out.getvalue() + err.getvalue())
        self.assertNotIn(PRIVATE, out.getvalue() + err.getvalue())
        self.assertNotIn(ORIGIN, out.getvalue() + err.getvalue())
        return (code, out.getvalue(), err.getvalue()), prompt

    def fake_open(self, build, body, status=200):
        response = Mock(status=status)
        response.read.return_value = body
        opened = build.return_value.open
        opened.return_value.__enter__.return_value = response
        return opened, response

    @patch.object(request, "build_opener")
    def test_summary_from_one_explicit_get_with_hidden_token(self, build):
        opened, response = self.fake_open(build, encoded(VIEW))
        result, prompt = self.invoke(ORIGIN + ":65535/")
        self.assertEqual(result, (0, "HTTP 200; configured hosts: 3\nnode-a fresh\n"
                                     "node-m stale\nnode-z unknown\n", ""))
        prompt.assert_called_once_with("READ_TOKEN (hidden): ")
        opened.assert_called_once()
        req = opened.call_args.args[0]
        self.assertEqual(opened.call_args.kwargs, {"timeout": 15})
        self.assertEqual(req.full_url, ORIGIN + ":65535/v1/status")
        self.assertEqual(req.get_method(), "GET")
        self.assertIsNone(req.data)
        self.assertEqual(req.get_header("Authorization"), "Bearer " + TOKEN)
        self.assertEqual(req.get_header("Accept"), "application/json")
        self.assertEqual(req.get_header("User-agent"), "Homelab-Sentinel-StatusCheck/1")
        response.read.assert_called_once_with(MAX_RESPONSE + 1)
        proxy, redirect, https = build.call_args.args
        self.assertEqual(proxy.proxies, {})
        self.assertIsNone(redirect.redirect_request(None, None, 302, "", {}, ""))
        self.assertEqual(https._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(https._context.check_hostname)

    @patch.object(request, "build_opener")
    def test_maximum_valid_response_and_host_count(self, build):
        hosts = {f"node-{i}": {"state": "fresh"} for i in range(32)}
        raw = encoded({"schema_version": 1, "hosts": hosts})
        raw += b" " * (MAX_RESPONSE - len(raw))
        opened, response = self.fake_open(build, raw)
        result, _ = self.invoke(ORIGIN)
        self.assertEqual((result[0], result[2]), (0, ""))
        self.assertEqual(result[1].splitlines(), ["HTTP 200; configured hosts: 32"] +
                         [name + " fresh" for name in sorted(hosts)])
        opened.assert_called_once()
        response.read.assert_called_once_with(MAX_RESPONSE + 1)

    @patch.object(request, "build_opener")
    def test_usage_rejected_before_prompt_or_connection(self, build):
        for args, tty in (
            ((), True),
            ((ORIGIN, PRIVATE), True),
            ((ORIGIN,), False),
            (("http://example.invalid",), True),
            ((f"https://{PRIVATE}@example.invalid",), True),
            ((f"https://example.invalid/{PRIVATE}",), True),
            ((f"https://example.invalid/?{PRIVATE}",), True),
            ((f"https://example.invalid/#{PRIVATE}",), True),
            (("https://example.invalid:0",), True),
            (("https://example.invalid:65536",), True),
            (("https://example.invalid:999999",), True),
            (("https://example..invalid",), True),
            (("https://-example.invalid",), True),
            (("https://127.0.0.1",), True),
            (("https://localhost",), True),
        ):
            with self.subTest(args=args, tty=tty):
                result, prompt = self.invoke(*args, tty=tty)
                self.assertEqual(result, (2, "", USAGE))
                prompt.assert_not_called()
        build.assert_not_called()

    @patch.object(request, "build_opener")
    def test_token_format_and_hidden_input_refusal(self, build):
        def visible_fallback(_prompt):
            warnings.warn(PRIVATE, getpass.GetPassWarning)

        for token, prompt_error in ((PRIVATE, None), (TOKEN, EOFError(PRIVATE)),
                                    (TOKEN, KeyboardInterrupt()), (TOKEN, visible_fallback)):
            with self.subTest(error=type(prompt_error).__name__):
                result, prompt = self.invoke(ORIGIN, token=token, prompt_error=prompt_error)
                self.assertEqual(result, (1, "", FAILURE))
                prompt.assert_called_once()
        build.assert_not_called()

    @patch.object(request, "build_opener")
    def test_invalid_or_oversize_responses_do_not_print_partial_summary(self, build):
        views = (
            b"not-json " + PRIVATE.encode(), b"\xff", b" " * (MAX_RESPONSE + 1),
            b'{"schema_version":1,"schema_version":1,"hosts":{}}',
            b'{"schema_version":1,"hosts":{"node":{"state":"fresh"},"node":{"state":"stale"}}}',
            b'{"schema_version":1,"hosts":{"node":{"state":"fresh","x":NaN}}}',
            encoded([]), encoded({"schema_version": True, "hosts": VIEW["hosts"]}),
            encoded({"schema_version": 1.0, "hosts": VIEW["hosts"]}),
            encoded({"schema_version": "1", "hosts": VIEW["hosts"]}),
            encoded({"schema_version": 2, "hosts": VIEW["hosts"]}),
            encoded({"schema_version": 1, "hosts": {}}),
            encoded({"schema_version": 1, "hosts": {
                f"host-{i}": {"state": "fresh"} for i in range(33)}}),
            encoded({"schema_version": 1, "hosts": {
                PRIVATE + "\n": {"state": "fresh"}}}),
            encoded({"schema_version": 1, "hosts": {"x" * 64: {"state": "fresh"}}}),
            encoded({"schema_version": 1, "hosts": {"node": {"state": PRIVATE}}}),
            encoded({"schema_version": 1, "hosts": {"node": []}}),
        )
        for index, raw in enumerate(views):
            with self.subTest(index=index):
                build.reset_mock(return_value=True)
                opened, response = self.fake_open(build, raw)
                result, _ = self.invoke(ORIGIN)
                self.assertEqual(result, (1, "", FAILURE))
                opened.assert_called_once()
                response.read.assert_called_once_with(MAX_RESPONSE + 1)

    @patch.object(request, "build_opener")
    def test_http_response_with_premature_eof_is_refused(self, build):
        body = encoded(VIEW)

        class MemorySocket:
            def __init__(self, wire):
                self.wire = wire

            def makefile(self, *args, **kwargs):
                return io.BytesIO(self.wire)

        for declared_length in (None, len(body), len(body) + 10):
            with self.subTest(content_length=declared_length):
                build.reset_mock(return_value=True)
                wire = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                if declared_length is not None:
                    wire += f"Content-Length: {declared_length}\r\n".encode("ascii")
                wire += b"\r\n" + body
                response = http.client.HTTPResponse(MemorySocket(wire))
                response.begin()
                opened = build.return_value.open
                opened.return_value = response
                result, _ = self.invoke(ORIGIN)
                opened.assert_called_once()
                if declared_length == len(body) + 10:
                    self.assertEqual(response.length, 10)
                    self.assertEqual(result, (1, "", FAILURE))
                else:
                    self.assertIn(response.length, (0, None))
                    self.assertEqual(result, (0, "HTTP 200; configured hosts: 3\nnode-a fresh\n"
                                                 "node-m stale\nnode-z unknown\n", ""))

    @patch.object(request, "build_opener")
    def test_http_and_network_failures_are_sanitized_without_body_reads(self, build):
        for code in (401, 403, 503):
            with self.subTest(code=code):
                build.reset_mock(return_value=True)
                body = Mock()
                opened = build.return_value.open
                opened.side_effect = urllib.error.HTTPError(ORIGIN, code, PRIVATE, {"X-Private": PRIVATE}, body)
                result, _ = self.invoke(ORIGIN)
                self.assertEqual(result, (1, "", f"Status check failed; HTTP {code}.\n"))
                opened.assert_called_once()
                body.read.assert_not_called()
                body.close.assert_called_once()
        for error in (urllib.error.URLError(PRIVATE), ssl.SSLError(PRIVATE),
                      http.client.HTTPException(PRIVATE), TimeoutError(PRIVATE)):
            with self.subTest(error=type(error).__name__):
                build.reset_mock(return_value=True)
                opened = build.return_value.open
                opened.side_effect = error
                result, _ = self.invoke(ORIGIN)
                self.assertEqual(result, (1, "", FAILURE))
                opened.assert_called_once()
        build.reset_mock(return_value=True)
        opened, body = self.fake_open(build, encoded(VIEW), status=201)
        result, _ = self.invoke(ORIGIN)
        self.assertEqual(result, (1, "", FAILURE))
        opened.assert_called_once()
        body.read.assert_not_called()

    def test_real_opener_ignores_proxy_env_and_refuses_redirects(self):
        calls = []
        contexts = []
        original_https = request.HTTPSHandler

        class MemoryHTTPS(original_https):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                contexts.append(kwargs.get("context"))

            def https_open(self, req):
                calls.append((req.full_url, req.host, req.has_proxy(),
                              req.get_method(), req.get_header("Authorization")))
                headers = Message()
                if status in (301, 302, 303, 307, 308):
                    headers["Location"] = redirect_to
                response = addinfourl(io.BytesIO(encoded(VIEW)), headers, req.full_url, status)
                response.msg = "synthetic response"
                return response

        env = {key: f"http://{PRIVATE}.invalid:8080" for key in
               ("http_proxy", "https_proxy", "all_proxy",
                "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")}
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        keylog = Path(temp.name) / "tls-keys.log"
        env.update({"no_proxy": "", "NO_PROXY": "", "SSLKEYLOGFILE": str(keylog)})
        with patch.object(request, "HTTPSHandler", MemoryHTTPS), patch.dict(os.environ, env):
            for status, redirect_to in (
                (200, None), (301, "https://other.invalid/new"),
                (302, ORIGIN + "/different"), (303, "http://other.invalid/new"),
                (307, "https://other.invalid/new"), (308, "https://other.invalid/new"),
            ):
                with self.subTest(status=status):
                    calls.clear()
                    contexts.clear()
                    result, _ = self.invoke(ORIGIN)
                    self.assertEqual(result[0], 0 if status == 200 else 1)
                    if status != 200:
                        self.assertEqual(result, (1, "", f"Status check failed; HTTP {status}.\n"))
                    self.assertEqual(calls, [(ORIGIN + "/v1/status", "example.invalid", False,
                                              "GET", "Bearer " + TOKEN)])
                    self.assertEqual(len(contexts), 1)
                    self.assertEqual(contexts[0].verify_mode, ssl.CERT_REQUIRED)
                    self.assertTrue(contexts[0].check_hostname)
                    self.assertIsNone(contexts[0].keylog_filename)
                    self.assertFalse(keylog.exists())

    def test_real_cli_noninteractive_refuses_without_disclosing_arguments(self):
        for args in ((ORIGIN,), (f"https://{PRIVATE}@example.invalid",)):
            with self.subTest(args=args):
                run = subprocess.run([sys.executable, "-B", str(SCRIPT), *args],
                                     cwd=ROOT, stdin=subprocess.DEVNULL,
                                     capture_output=True, text=True, timeout=10)
                self.assertEqual((run.returncode, run.stdout, run.stderr), (2, "", USAGE))


if __name__ == "__main__":
    unittest.main()
