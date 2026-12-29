"""Opt-in HTTPS snapshot delivery. Never log credentials or response bodies."""
import http.client
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.request
from urllib.parse import quote

from . import __version__
from .config import identifier, load_transport
from .providers import NoRedirect

MAX_BODY = 65536
SYSTEMD_DIRECTORY = "/run/credentials/homelab-sentinel-oss.service"
SYSTEMD_TOKEN = SYSTEMD_DIRECTORY + "/write_token"


class UploadError(ValueError):
    """An attempted HTTPS upload failed. Messages must be safe to log."""


def managed_credential(path, info, fd):
    # Ubuntu systemd 255 may use a root-owned 0440 file with a POSIX ACL
    # for the dynamic service UID. Never allow this mode on ordinary files.
    if (sys.platform != "linux" or os.fspath(path) != SYSTEMD_TOKEN
            or os.environ.get("CREDENTIALS_DIRECTORY") != SYSTEMD_DIRECTORY
            or info.st_uid != 0 or info.st_gid != 0
            or stat.S_IMODE(info.st_mode) != 0o440):
        return False
    # The environment alone is not evidence of trusted provenance. Check
    # the fixed, administrator-controlled path and the opened file's ACL.
    for directory in ("/run", "/run/credentials", SYSTEMD_DIRECTORY):
        parent = os.lstat(directory)
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0
                or parent.st_mode & 0o022):
            return False
    return "system.posix_acl_access" in os.listxattr(fd)


def read_token(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or info.st_size > 128
                or (info.st_mode & 0o077 and not managed_credential(path, info, stream.fileno()))):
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
                raise UploadError("Unexpected status API response")
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        raise UploadError(f"Status API rejected upload (HTTP {code})") from None
    except (OSError, http.client.HTTPException):
        raise UploadError("Status API unavailable") from None
