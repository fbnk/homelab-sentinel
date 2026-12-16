"""Read-only container checks; the collector never contacts the Docker socket."""
import json
import math
import os
import re
import secrets
import shutil
import stat
import subprocess
import time

MAX_BYTES = 65536
STATUS_NAME = "containers.json"
DOCKER_STATES = {"running", "created", "restarting", "removing", "paused", "exited", "dead"}


def unknown(names):
    return {name: None for name in names}


def docker_status(names):
    """Run only a fixed Docker listing against the local Unix socket."""
    docker = shutil.which("docker", path="/usr/bin:/bin:/usr/local/bin")
    if not docker:
        return unknown(names), None
    try:
        result = subprocess.run(
            [docker, "--host=unix:///var/run/docker.sock", "container", "ls", "-a",
             "--format", "{{.Names}}\t{{.State}}"],
            capture_output=True, text=True, timeout=10, check=False,
            env={"PATH": "/usr/bin:/bin:/usr/local/bin", "LC_ALL": "C"},
        )
        if result.returncode:
            return unknown(names), False
        observed = {}
        for line in result.stdout.splitlines():
            name, state = line.split("\t")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name) or name in observed:
                raise ValueError("Malformed Docker response")
            observed[name] = state
        return {name: (False if name not in observed else
                       observed[name] == "running" if observed[name] in DOCKER_STATES else None)
                for name in names}, True
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return unknown(names), None


def open_directory(path, owner):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != owner or info.st_mode & 0o022:
            raise PermissionError("Untrusted helper directory")
        return fd
    except BaseException:
        os.close(fd)
        raise


def write_helper_status(config, states, target, now=None):
    """Publish a small atomic snapshot in a pre-created trusted directory."""
    if config.container_provider != "helper":
        raise ValueError("Helper provider is not enabled")
    if os.geteuid() != config.helper_owner_uid:
        raise PermissionError("Helper must run as configured status owner")
    if not valid_states(states, config.container_names) or not valid_state(target):
        raise ValueError("Invalid helper state")
    payload = json.dumps({
        "schema_version": 1, "host": config.name,
        "generated_at": int(time.time() if now is None else now),
        "containers": states, "docker": target,
    }, allow_nan=False).encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise ValueError("Helper snapshot too large")
    directory = open_directory(config.helper_directory, config.helper_owner_uid)
    temporary = ".containers-" + secrets.token_hex(16)
    created = False
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        created = True
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
            os.fsync(stream.fileno())
        os.replace(temporary, STATUS_NAME, src_dir_fd=directory, dst_dir_fd=directory)
        created = False
    finally:
        try:
            if created:
                os.unlink(temporary, dir_fd=directory)
        finally:
            os.close(directory)


def valid_state(value):
    return value is None or type(value) is bool


def valid_states(states, names):
    return (isinstance(states, dict) and set(states) == set(names)
            and all(valid_state(value) for value in states.values()))


def read_helper_status(config, now=None):
    now = time.time() if now is None else now
    try:
        directory = open_directory(config.helper_directory, config.helper_owner_uid)
        try:
            fd = os.open(STATUS_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != config.helper_owner_uid
                        or info.st_mode & 0o022 or info.st_size > MAX_BYTES):
                    raise ValueError("Untrusted helper snapshot")
                data = stream.read(MAX_BYTES + 1)
        finally:
            os.close(directory)
        if len(data) > MAX_BYTES:
            raise ValueError("Helper snapshot too large")
        payload = json.loads(data)
        if (not isinstance(payload, dict)
                or set(payload) != {"schema_version", "host", "generated_at", "containers", "docker"}
                or type(payload["schema_version"]) is not int or payload["schema_version"] != 1
                or payload["host"] != config.name
                or type(payload["generated_at"]) is not int
                or not 0 <= now - payload["generated_at"] <= config.helper_max_age_seconds
                or not valid_states(payload["containers"], config.container_names)
                or not valid_state(payload["docker"])):
            raise ValueError("Invalid or stale helper snapshot")
        if payload["docker"] is not True:
            return unknown(config.container_names), payload["docker"]
        return payload["containers"], True
    except (OSError, ValueError, TypeError, KeyError):
        return unknown(config.container_names), None


def vector_query(provider, expression, now, multiple=False):
    return provider.query("query", {"query": expression, "time": int(now)}, "vector", multiple=multiple)


def sample(row, now):
    stamp, value = row["value"]
    if isinstance(stamp, bool) or isinstance(value, bool):
        raise ValueError("Invalid sample")
    stamp, value = float(stamp), float(value)
    if not math.isfinite(stamp) or not 0 <= now - stamp <= 120 or not math.isfinite(value):
        raise ValueError("Invalid sample")
    return value


def cadvisor_status(config, provider, now):
    names = config.container_names
    job = json.dumps(config.cadvisor_job, ensure_ascii=False)
    selector = "job=" + job
    if config.cadvisor_instance is not None:
        selector += ",instance=" + json.dumps(config.cadvisor_instance, ensure_ascii=False)
    up = "up{" + selector + "}"
    try:
        target = vector_query(provider, up + " and (time() - timestamp(" + up + ") < 120)", now)
        if target is None:
            return unknown(names), None
        instance = target["metric"]["instance"]
        if not isinstance(instance, str) or not instance:
            raise ValueError("Missing target instance")
        if config.cadvisor_instance is not None and instance != config.cadvisor_instance:
            raise ValueError("Unexpected target instance")
        value = sample(target, now)
        if value not in (0, 1):
            raise ValueError("Invalid up value")
        if value == 0:
            return unknown(names), False
    except (OSError, KeyError, TypeError, ValueError, IndexError, OverflowError):
        return unknown(names), None
    selector = "job=" + job + ",instance=" + json.dumps(instance, ensure_ascii=False) + ',name!=""'
    metric = "container_last_seen{" + selector + "}"
    try:
        rows = vector_query(provider, "time() - " + metric, now, multiple=True)
        if not rows:
            return unknown(names), True
        observed = {}
        for row in rows:
            labels = row["metric"]
            name = labels.get("name")
            if name not in names:
                continue
            age = sample(row, now)
            if age < 0:
                raise ValueError("Invalid last-seen age")
            observed[name] = observed.get(name, False) or age <= 120
        # A completely unmatched list can indicate a label/configuration mismatch.
        if not observed:
            return unknown(names), True
        return {name: observed.get(name, False) for name in names}, True
    except (OSError, KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError):
        return unknown(names), True
