"""Manual/CI integration: real TLS and Python transport, Worker with in-memory KV."""
import json
import os
import secrets
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from sentinel.config import Config, Transport
from sentinel.transport import send_snapshot

ROOT = Path(__file__).resolve().parents[1]


def private_file(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(data)


def require(condition, label):
    if not condition:
        raise RuntimeError(label)
    print("PASS | " + label, flush=True)


def expect_rejection(config, snapshot, status):
    try:
        send_snapshot(config, snapshot)
    except ValueError as exc:
        require(str(exc) == f"Status API rejected upload (HTTP {status})",
                f"Upload rejected with HTTP {status}")
    else:
        raise RuntimeError("Unexpected upload acceptance")


def get_status(url, token, context):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=context))
    request = urllib.request.Request(url + "/v1/status", headers={"Authorization": "Bearer " + token})
    try:
        with opener.open(request, timeout=10) as response:
            return response.status, response.headers, json.loads(response.read(2 * 1024 * 1024))
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers, None


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Usage: PYTHONPATH=. python3 tests/e2e_transport.py SNAPSHOT.json [SNAPSHOT.json ...]")
    snapshots = [json.loads(Path(p).read_text()) for p in sys.argv[1:]]
    names = [s["host"] for s in snapshots]
    if len(set(names)) != len(names) or not 1 <= len(names) <= 32:
        raise ValueError("Provide 1–32 distinct host snapshots")

    with tempfile.TemporaryDirectory(prefix="sentinel-https-") as directory:
        work = Path(directory)
        cert, key = work / "cert.pem", work / "key.pem"
        tls_config = work / "openssl.cnf"
        private_file(tls_config, """[req]
distinguished_name = dn
prompt = no
x509_extensions = extensions
[dn]
CN = Sentinel local test
[extensions]
subjectAltName = IP:127.0.0.1
basicConstraints = critical,CA:TRUE
keyUsage = critical,digitalSignature,keyEncipherment,keyCertSign
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
""")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-days", "1", "-config", str(tls_config),
                        "-keyout", str(key), "-out", str(cert)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        key.chmod(0o600)
        read_token = secrets.token_hex(32)
        writers = {name: secrets.token_hex(32) for name in names}
        private_file(work / "worker.json", json.dumps({
            "READ_TOKEN": read_token, "WRITE_TOKENS": json.dumps(writers),
            "DNS_HOSTS": json.dumps(names if len(names) >= 2 else [])
        }))
        read_path = work / "read-token"
        private_file(read_path, read_token)
        paths = []
        for i, name in enumerate(names):
            path = work / f"writer-{i}"
            private_file(path, writers[name])
            paths.append(path)
        port = work / "port"
        server = subprocess.Popen(["node", str(ROOT / "worker/test-server.mjs"),
            str(work / "worker.json"), str(cert), str(key), str(port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 10
            while not port.exists() and time.monotonic() < deadline and server.poll() is None:
                time.sleep(0.05)
            if not port.exists():
                raise RuntimeError("Local HTTPS test server did not start")
            url = "https://127.0.0.1:" + port.read_text().strip()
            configs = [Config(name, transport=Transport(True, url, str(path)))
                       for name, path in zip(names, paths)]
            # The newly generated certificate is not trusted by the default trust store.
            try:
                send_snapshot(configs[0], snapshots[0])
            except ValueError as exc:
                require(str(exc) == "Status API unavailable", "Untrusted TLS certificate rejected")
            else:
                raise RuntimeError("Untrusted TLS certificate accepted")
            context = ssl.create_default_context(cafile=str(cert))
            with patch.dict(os.environ, {"SSL_CERT_FILE": str(cert)}):
                code, _, initial = get_status(url, read_token, context)
                require(code == 200 and all(h["state"] == "unknown" for h in initial["hosts"].values()),
                        "Empty KV returns unknown for all hosts")
                expect_rejection(Config(names[0], transport=Transport(True, url, str(read_path))),
                                 snapshots[0], 401)
                if len(names) >= 2:
                    expect_rejection(Config(names[0], transport=Transport(True, url, str(paths[1]))),
                                     snapshots[0], 401)
                for i, (config, snapshot) in enumerate(zip(configs, snapshots), 1):
                    send_snapshot(config, snapshot)
                    print(f"PASS | Real HTTPS transport accepted snapshot {i}", flush=True)
                code, headers, status = get_status(url, read_token, context)
                require(code == 200 and "no-store" in headers.get("Cache-Control", ""),
                        "Authenticated read with no-store")
                require(set(status["hosts"]) == set(names) and all(
                    status["hosts"][s["host"]]["state"] == "fresh" and
                    status["hosts"][s["host"]]["data"] == s for s in snapshots),
                    "Every stored snapshot matches the original JSON")
                if len(names) >= 2:
                    require(status["dns"]["state"] in ("healthy", "degraded", "unknown"),
                            "DNS group summary available")
                require(get_status(url, writers[names[0]], context)[0] == 401,
                        "Write credential cannot read status")
                expect_rejection(configs[0], snapshots[0], 409)
                invalid = {**snapshots[0], "unexpected": True}
                expect_rejection(configs[0], invalid, 400)
                code, _, final = get_status(url, read_token, context)
                require(code == 200 and all(final["hosts"][s["host"]]["data"] == s for s in snapshots),
                        "Rejected uploads did not overwrite stored data")
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
    print("END-TO-END HTTPS TEST PASSED (loopback only; no Cloudflare access)")


if __name__ == "__main__":
    main()
