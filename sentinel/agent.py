"""Initial common collector; no network upload or privileged operations."""
import time
import subprocess
from . import __version__, checks


def attempt(func, *args, default=None):
    try:
        return func(*args)
    except (OSError, ValueError, TypeError, KeyError, IndexError, ZeroDivisionError, subprocess.TimeoutExpired):
        return default


def collect(config, local_only=False):
    ram_pct, ram_total = attempt(checks.memory, default=(None, None))
    disk_pct, disk_free = attempt(checks.disk, config.disk_path, default=(None, None))
    infrastructure = {}
    if config.dns_enabled:
        infrastructure["dns_local"] = None if local_only else checks.dns_local(config.dns_server, config.dns_name)
    if config.vip is not None:
        infrastructure["vip_present"] = checks.vip_present(config.vip)
    if config.nfs_mounts:
        infrastructure["nfs_mounted"] = checks.nfs_mounted(config.nfs_mounts)
    if config.tcp_host:
        infrastructure["nas_reachable"] = None if local_only else checks.tcp_reachable(config.tcp_host, config.tcp_ports)
    return {
        "schema_version": 1,
        "agent_version": __version__,
        "host": config.name,
        "generated_at": int(time.time()),
        "metrics": {
            "cpu_pct": attempt(checks.cpu_percent, config.cpu_sample_seconds),
            "ram_pct": ram_pct,
            "disk_pct": disk_pct,
            "ram_total_bytes": ram_total,
            "disk_free_bytes": disk_free,
            "uptime_seconds": attempt(checks.uptime),
        },
        "infrastructure": infrastructure,
    }
