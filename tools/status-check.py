#!/usr/bin/env python3
"""Read-only authenticated status summary; no deployment or configuration writes."""
import getpass
import http.client
import json
import re
import ssl
import sys
import urllib.error
import urllib.request as request
import warnings
from urllib.parse import urlsplit


MAX_RESPONSE = 3_145_728
HOST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}")
TOKEN = re.compile(r"[a-f0-9]{64}")


def reviewed_origin(value):
    # Match the installer's HTTPS DNS-origin policy, not arbitrary URLs.
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?", value):
        raise ValueError("Invalid origin")
    parts = urlsplit(value)
    labels = parts.hostname.split(".")
    if (len(parts.hostname) > 253 or len(labels) < 2
            or not any(c.isalpha() for c in labels[-1])
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                       for label in labels)
            or parts.port == 0):
        raise ValueError("Invalid origin")
    return value.rstrip("/")


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def invalid_constant(_value):
    raise ValueError("Invalid JSON constant")


def status_hosts(raw):
    if len(raw) > MAX_RESPONSE:
        raise ValueError("Response too large")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_constant=invalid_constant)
    if not isinstance(data, dict):
        raise ValueError("Unexpected status view")
    version = data.get("schema_version")
    hosts = data.get("hosts")
    if (type(version) is not int or version != 1
            or not isinstance(hosts, dict) or not 1 <= len(hosts) <= 32
            or not all(HOST_ID.fullmatch(name) and isinstance(row, dict)
                       and row.get("state") in ("fresh", "stale", "unknown")
                       for name, row in hosts.items())):
        raise ValueError("Unexpected status view")
    return {name: row["state"] for name, row in hosts.items()}


def fetch_status(origin, token):
    # Unlike create_default_context(), a client context does not honor
    # SSLKEYLOGFILE and therefore does not write TLS session secrets.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs(ssl.Purpose.SERVER_AUTH)
    opener = request.build_opener(
        request.ProxyHandler({}), NoRedirect(),
        request.HTTPSHandler(context=context),
    )
    req = request.Request(origin + "/v1/status", method="GET",
                          headers={"Authorization": "Bearer " + token,
                                   "Accept": "application/json",
                                   "User-Agent": "Homelab-Sentinel-StatusCheck/1"})
    try:
        with opener.open(req, timeout=15) as result:
            if result.status != 200:
                raise ValueError("Unexpected HTTP status")
            raw = result.read(MAX_RESPONSE + 1)
            # HTTPResponse.read(amt) may return early at EOF even when a
            # declared Content-Length has not been satisfied.
            remaining = getattr(result, "length", None)
            if type(remaining) is int and remaining > 0:
                raise ValueError("Incomplete HTTP response")
            return status_hosts(raw)
    except urllib.error.HTTPError as error:
        # Never read or log an error response body, headers or URL.
        error.close()
        raise


def main():
    try:
        if len(sys.argv) != 2 or not sys.stdin.isatty():
            raise ValueError("Interactive terminal required")
        origin = reviewed_origin(sys.argv[1])
    except (OSError, ValueError):
        print("Use a reviewed HTTPS DNS origin and an interactive terminal.", file=sys.stderr)
        return 2

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            token = getpass.getpass("READ_TOKEN (hidden): ")
        if not TOKEN.fullmatch(token):
            raise ValueError("Invalid token")
        hosts = fetch_status(origin, token)
        print("HTTP 200; configured hosts:", len(hosts))
        for name in sorted(hosts):
            print(name, hosts[name])
    except urllib.error.HTTPError as error:
        print(f"Status check failed; HTTP {error.code}.", file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, RecursionError, EOFError,
            KeyboardInterrupt, getpass.GetPassWarning, http.client.HTTPException):
        # Exception messages may contain the origin, token, or private snapshot.
        print("Status check failed; verify origin, TLS, credentials and Worker configuration.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
