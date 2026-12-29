"""Optional local DNS and recovery observations, exported via a trusted helper."""
import ast
import datetime
import json
import os
import re
import secrets
import stat
import subprocess
import time

from .containers import open_directory, valid_state, MAX_BYTES

STATUS_NAME = "health.json"
COMMAND_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
STATE_VALUES = {"ok", "warning", "error", "unknown", "running", "budget-exceeded"}
WATCHDOG_FIELDS = {"dns_ipv4": "IPv4 DNS", "dns_ipv6": "IPv6 DNS",
                   "filter_ipv4": "IPv4 Filter", "filter_ipv6": "IPv6 Filter"}


def command(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=10,
                                env=COMMAND_ENV, check=False)
        return result.stdout if result.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def unit(name):
    result = command(["/usr/bin/systemctl", "show", "--property=LoadState,ActiveState,Result", "--", name])
    return dict(line.split("=", 1) for line in (result or "").splitlines() if "=" in line)


def service_active(name):
    values = unit(name)
    if values.get("LoadState") != "loaded":
        return None
    state = values.get("ActiveState")
    return True if state == "active" else False if state in ("inactive", "failed") else None


def unit_status(name, timer=False):
    if name is None:
        return "unknown"
    values = unit(name)
    if not values:
        return "unknown"
    if values.get("LoadState") != "loaded":
        return "error"
    active = values.get("ActiveState")
    if timer:
        return "ok" if active == "active" else "error" if active in ("inactive", "failed") else "unknown"
    if active in ("active", "activating", "reloading"):
        return "running"
    if active == "failed":
        return "error"
    result = values.get("Result")
    return "unknown" if not result else "ok" if result == "success" else "error"


def parse_watchdog(text, owners, now, max_age):
    """Adapt the existing watchdog journal format; never evaluate executable code."""
    for line in reversed(text.splitlines()):
        try:
            if len(line) > 16384:
                continue
            entry = json.loads(line)
            stamp = int(entry["__REALTIME_TIMESTAMP"]) // 1000000
            if not 0 <= now - stamp <= max_age:
                continue
            match = re.fullmatch(r"Owner: (.*?) \| Healthy: (True|False) \| (\{.*\})", entry["MESSAGE"])
            if not match:
                continue
            checks = ast.literal_eval(match.group(3))
            if not isinstance(checks, dict):
                continue
            fields = {key: checks.get(label) if type(checks.get(label)) is bool else None
                      for key, label in WATCHDOG_FIELDS.items()}
            fields["dns_owner"] = match.group(1).strip() if match.group(1).strip() in owners else "unknown"
            fields["dns_observed_at"] = stamp
            reported = match.group(2) == "True"
            health = False if not reported or any(fields[k] is False for k in WATCHDOG_FIELDS) else (
                True if all(fields[k] is True for k in WATCHDOG_FIELDS) else None)
            return health, fields
        except (ValueError, SyntaxError, KeyError, TypeError, RecursionError):
            continue
    return None, {**dict.fromkeys(WATCHDOG_FIELDS), "dns_owner": None, "dns_observed_at": None}


def parse_sync(text, now, max_age):
    latest = None
    for line in text.splitlines():
        if "Sync done" not in line:
            continue
        level = re.search(r"\b(INFO|ERROR|WARN|DEBUG)\b", line, re.IGNORECASE)
        if not level or level.group(1).upper() != "INFO":
            continue
        try:
            dt = datetime.datetime.fromisoformat(line.split()[0].replace("Z", "+00:00"))
            if dt.tzinfo is None:
                continue
            stamp = int(dt.timestamp())
            if 0 <= now - stamp <= max_age and (latest is None or stamp > latest):
                latest = stamp
        except (ValueError, IndexError, OverflowError, OSError):
            continue
    return latest


def sync_last_success(config, now):
    # Fixed local Unix socket; no arbitrary commands, environment or shell.
    try:
        lookback = max(3600, config.sync_critical_seconds * 2)
        result = subprocess.run(
            ["/usr/bin/docker", "--host=unix:///var/run/docker.sock", "logs", "--timestamps",
             "--since", str(lookback) + "s", "--tail", "2000", "--", config.sync_container],
            capture_output=True, text=True, timeout=10, env=COMMAND_ENV, check=False)
        if result.returncode:
            return None
        return parse_sync(result.stdout + "\n" + result.stderr, now, lookback)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def sync_status(stamp, now, config):
    if stamp is None or not 0 <= now - stamp:
        return "unknown"
    age = now - stamp
    return "error" if age > config.sync_critical_seconds else "warning" if age > config.sync_warn_seconds else "ok"


def dns_defaults(config):
    if not config.enabled:
        return {}, {}
    fields, targets = {"keepalived": None}, {"keepalived": None}
    if config.watchdog_service:
        fields.update(dict.fromkeys(WATCHDOG_FIELDS))
        fields.update(dns_owner=None, dns_observed_at=None)
        targets["dns_monitor"] = None
    if config.sync_container:
        fields.update(sync_last_success=None, sync_status="unknown")
    return fields, targets


def dns_observations(config, now):
    fields, targets = dns_defaults(config)
    if not config.enabled:
        return fields, targets
    fields["keepalived"] = targets["keepalived"] = service_active(config.keepalived_service)
    if config.watchdog_service:
        active = service_active(config.watchdog_timer)
        targets["dns_monitor"] = active if active is not True else None
        if active is True:
            result = command(["/usr/bin/journalctl", "-u", config.watchdog_service,
                              "--since", str(config.watchdog_max_age_seconds) + " seconds ago",
                              "--output=json", "--no-pager", "--quiet", "-n", "200"])
            if result is not None:
                health, observations = parse_watchdog(result, config.owners, now, config.watchdog_max_age_seconds)
                fields.update(observations)
                targets["dns_monitor"] = health
    if config.sync_container:
        stamp = sync_last_success(config, now)
        fields.update(sync_last_success=stamp, sync_status=sync_status(stamp, now, config))
    return fields, targets


def read_state_file(directory, name):
    """Read only fixed, small regular files from an administrator-controlled directory."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                    or info.st_mode & 0o022 or info.st_size > 4096):
                return None
            raw = stream.read(4097)
        return raw.decode("utf-8").strip() if len(raw) <= 4096 else None
    except (OSError, ValueError):
        return None


def date_value(value, now):
    try:
        dt = datetime.datetime.fromisoformat(value)
        if dt.tzinfo is None or not 0 < dt.timestamp() <= now:
            return None
        return dt.isoformat()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def age_status(value, now, hours):
    if value is None:
        return "unknown"
    try:
        age = now - datetime.datetime.fromisoformat(value).timestamp()
        return "ok" if 0 <= age <= hours * 3600 else "warning"
    except (ValueError, TypeError, OverflowError, OSError):
        return "unknown"


def recovery_defaults(config, host):
    if not config.enabled:
        return None
    return {
        "source_host": config.source_host, "repository_host": host,
        "last_success": None, "last_full_check": None, "last_maintenance_success": None,
        "repository_bytes": None, "budget_bytes": config.budget_bytes,
        "storage_status": "unknown", "backup_status": "unknown", "timer_status": "unknown",
        "monitor_status": "unknown" if config.monitor_service else "disabled",
        "freshness_status": "unknown", "integrity_status": "unknown",
    }


def storage_status(size, budget):
    if size is None:
        return "unknown"
    return "budget-exceeded" if size >= budget else "warning" if size * 5 >= budget * 4 else "ok"


def recovery_observations(config, host, now):
    data = recovery_defaults(config, host)
    if data is None:
        return None
    # The configured parent chain must be trusted by the administrator.
    directory = None
    try:
        directory = os.open(config.state_directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        info = os.fstat(directory)
        if info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o022:
            raise PermissionError("Untrusted recovery directory")
        for key, filename in (("last_success", "last-success"), ("last_full_check", "last-full-check"),
                              ("last_maintenance_success", "last-maintenance-success")):
            data[key] = date_value(read_state_file(directory, filename), now)
        raw = read_state_file(directory, "repository-bytes")
        if raw is not None and re.fullmatch(r"[0-9]{1,16}", raw):
            size = int(raw)
            if size <= 2**53 - 1:
                data["repository_bytes"] = size
    except OSError:
        pass
    finally:
        if directory is not None:
            os.close(directory)
    data["storage_status"] = storage_status(data["repository_bytes"], config.budget_bytes)
    data["freshness_status"] = age_status(data["last_success"], now, config.backup_max_age_hours)
    data["integrity_status"] = age_status(data["last_full_check"], now, config.integrity_max_age_hours)
    data["backup_status"] = unit_status(config.backup_service)
    data["timer_status"] = unit_status(config.backup_timer, timer=True)
    if config.monitor_service:
        service = unit_status(config.monitor_service)
        timer = unit_status(config.monitor_timer, timer=True)
        data["monitor_status"] = ("error" if "error" in (service, timer) else
                                  "unknown" if "unknown" in (service, timer) else "ok")
    return data


def defaults(config):
    fields, targets = dns_defaults(config.dns_monitor)
    return fields, targets, recovery_defaults(config.recovery, config.name)


def valid_timestamp(value, now):
    return value is None or (type(value) is int and 0 < value <= now)


def validate_observations(config, fields, targets, recovery, now):
    expected_fields, expected_targets, expected_recovery = defaults(config)
    if (not isinstance(fields, dict) or set(fields) != set(expected_fields)
            or not isinstance(targets, dict) or set(targets) != set(expected_targets)
            or not all(valid_state(v) for v in targets.values())):
        return False
    for key, value in fields.items():
        if key == "dns_owner":
            if value is not None and value not in (*config.dns_monitor.owners, "unknown"):
                return False
        elif key in ("dns_observed_at", "sync_last_success"):
            if not valid_timestamp(value, now):
                return False
        elif key == "sync_status":
            if value not in ("unknown", "ok", "warning", "error"):
                return False
        elif not valid_state(value):
            return False
    if expected_recovery is None:
        return recovery is None
    if not isinstance(recovery, dict) or set(recovery) != set(expected_recovery):
        return False
    for key in ("source_host", "repository_host", "budget_bytes"):
        if recovery[key] != expected_recovery[key] or type(recovery[key]) is not type(expected_recovery[key]):
            return False
    for key in ("last_success", "last_full_check", "last_maintenance_success"):
        if recovery[key] is not None and date_value(recovery[key], now) is None:
            return False
    size = recovery["repository_bytes"]
    if size is not None and (type(size) is not int or not 0 <= size <= 2**53 - 1):
        return False
    for key in (k for k in expected_recovery if k.endswith("_status")):
        value = recovery[key]
        if key == "monitor_status":
            if not isinstance(value, str) or value not in {"ok", "error", "unknown", "disabled"}:
                return False
            if value == "disabled" and config.recovery.monitor_service is not None:
                return False
        elif not isinstance(value, str) or value not in STATE_VALUES:
            return False
    return True


def write_health_status(config, now=None):
    if not (config.dns_monitor.enabled or config.recovery.enabled):
        raise ValueError("No health helper modules enabled")
    if os.geteuid() != config.helper_owner_uid:
        raise PermissionError("Helper must run as configured status owner")
    now = int(time.time() if now is None else now)
    fields, targets = dns_observations(config.dns_monitor, now)
    recovery = recovery_observations(config.recovery, config.name, now)
    if not validate_observations(config, fields, targets, recovery, now):
        raise ValueError("Invalid health observations")
    payload = json.dumps({"schema_version": 1, "host": config.name, "generated_at": now,
                          "infrastructure": fields, "targets": targets, "recovery": recovery},
                         allow_nan=False).encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise ValueError("Snapshot too large")
    directory = open_directory(config.helper_directory, config.helper_owner_uid)
    name = ".health-" + secrets.token_hex(16)
    created = False
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        created = True
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
            os.fsync(stream.fileno())
        os.replace(name, STATUS_NAME, src_dir_fd=directory, dst_dir_fd=directory)
        created = False
    finally:
        try:
            if created:
                os.unlink(name, dir_fd=directory)
        finally:
            os.close(directory)


def read_health_status(config, now=None):
    now = time.time() if now is None else now
    try:
        directory = open_directory(config.helper_directory, config.helper_owner_uid)
        try:
            fd = os.open(STATUS_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != config.helper_owner_uid
                        or info.st_mode & 0o022 or info.st_size > MAX_BYTES):
                    raise ValueError("Untrusted health snapshot")
                raw = stream.read(MAX_BYTES + 1)
        finally:
            os.close(directory)
        if len(raw) > MAX_BYTES:
            raise ValueError("Snapshot too large")
        data = json.loads(raw)
        if (not isinstance(data, dict) or set(data) != {"schema_version", "host", "generated_at",
                                                       "infrastructure", "targets", "recovery"}
                or type(data["schema_version"]) is not int or data["schema_version"] != 1
                or data["host"] != config.name or type(data["generated_at"]) is not int
                or not 0 <= now - data["generated_at"] <= config.helper_max_age_seconds
                or not validate_observations(config, data["infrastructure"], data["targets"], data["recovery"], now)):
            raise ValueError("Invalid health snapshot")
        fields, targets, recovery = data["infrastructure"], data["targets"], data["recovery"]
        if config.dns_monitor.enabled and config.dns_monitor.watchdog_service:
            stamp = fields["dns_observed_at"]
            if stamp is None or now - stamp > config.dns_monitor.watchdog_max_age_seconds:
                for key in (*WATCHDOG_FIELDS, "dns_owner", "dns_observed_at"):
                    fields[key] = None
                if targets["dns_monitor"] is True:
                    targets["dns_monitor"] = None
        if config.dns_monitor.enabled and config.dns_monitor.sync_container:
            fields["sync_status"] = sync_status(fields["sync_last_success"], now, config.dns_monitor)
        if recovery is not None:
            recovery["freshness_status"] = age_status(recovery["last_success"], now, config.recovery.backup_max_age_hours)
            recovery["integrity_status"] = age_status(recovery["last_full_check"], now, config.recovery.integrity_max_age_hours)
            recovery["storage_status"] = storage_status(recovery["repository_bytes"], config.recovery.budget_bytes)
        return fields, targets, recovery
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return defaults(config)
