"""Opt-in HTTPS snapshot delivery. Never log credentials or response bodies."""
import http.client
import json
import os
import re
import stat
import urllib.error
import urllib.request
from urllib.parse import quote

from . import __version__
from .config import identifier, load_transport
from .providers import NoRedirect

MAX_BODY = 65536


def read_token(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or info.st_mode & 0o077 or info.st_size > 128):
            raise ValueError("Untrusted transport credential file")
        token = stream.read(129).strip()
    if not re.fullmatch(rb"[a-f0-9]{64}", token):
        raise ValueError("Invalid transport credential")
    return token.decode("ascii")


def send_snapshot(config, snapshot):
    settings = load_transport(vars(config.transport))
    if not settings.enabled or not identifier(config.name) or snapshot.get("host") != config.name:
        raise ValueError("Transport disabled or host mismatch")
    body = json.dumps(snapshot, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(body) > MAX_BODY:
        raise ValueError("Snapshot exceeds transport size limit")
    try:
        token = read_token(settings.token_file)
    except OSError:
        raise ValueError("Transport credential unavailable") from None
    request = urllib.request.Request(
        settings.url + "/v1/status/" + quote(config.name, safe=""),
        data=body, method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                 "Accept": "application/json", "User-Agent": f"Homelab-Sentinel/{__version__}"},
    )
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10) as response:
            if response.status != 204:
                raise ValueError("Unexpected status API response")
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        raise ValueError(f"Status API rejected upload (HTTP {code})") from None
    except (OSError, http.client.HTTPException):
        raise ValueError("Status API unavailable") from None
