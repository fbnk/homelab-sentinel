"""Initial common collector; no network upload or privileged operations."""
import time
import subprocess
from . import __version__, checks, providers, containers, health


def attempt(func, *args, default=None):
    try:
        return func(*args)
    except (OSError, ValueError, TypeError, KeyError, IndexError, ZeroDivisionError, subprocess.TimeoutExpired):
        return default


def collect(config, local_only=False):
    ram_pct, ram_total = attempt(checks.memory, default=(None, None))
    disk_pct, disk_free = attempt(checks.disk, config.disk_path, default=(None, None))
    now = int(time.time())
    cpu = None
    cpu_history, ram_history = [], []
    if config.prometheus_enabled and not local_only:
        prometheus = providers.Prometheus(config.prometheus_url)
        cpu = attempt(prometheus.current, config.prometheus_cpu_query, now)
        cpu_history = attempt(prometheus.history, config.prometheus_cpu_query, now, default=[])
        ram_history = attempt(prometheus.history, config.prometheus_ram_query, now, default=[])
    if not cpu_history and config.sysstat_enabled:
        cpu_history = attempt(providers.sysstat_history, config.sysstat_directory, now, default=[])
    if cpu is None:
        cpu = attempt(checks.cpu_percent, config.cpu_sample_seconds)
    container_states, targets = {}, {}
    if config.container_provider == "helper":
        container_states, targets["docker"] = containers.read_helper_status(config)
    elif config.container_provider == "cadvisor":
        if local_only:
            container_states = containers.unknown(config.container_names)
            targets["cadvisor"] = None
        else:
            container_states, targets["cadvisor"] = containers.cadvisor_status(
                config, providers.Prometheus(config.prometheus_url), int(time.time()))
    infrastructure = {}
    if config.dns_enabled:
        infrastructure["dns_local"] = (
            None if local_only else
            checks.dns_local(config.dns_server, config.dns_name, config.expected_ipv4)
        )
    if config.vip is not None:
        infrastructure["vip_present"] = None if local_only else checks.vip_present(config.vip)
    if config.nfs_mounts:
        infrastructure["nfs_mounted"] = checks.nfs_mounted(config.nfs_mounts)
    if config.tcp_host:
        infrastructure["nas_reachable"] = None if local_only else checks.tcp_reachable(config.tcp_host, config.tcp_ports)
    recovery = None
    if config.dns_monitor.enabled or config.recovery.enabled:
        fields, health_targets, recovery = health.read_health_status(config)
        infrastructure.update(fields)
        targets.update(health_targets)
    snapshot = {
        "schema_version": 1,
        "agent_version": __version__,
        "host": config.name,
        "generated_at": int(time.time()),
        "metrics": {
            "cpu_pct": cpu,
            "ram_pct": ram_pct,
            "disk_pct": disk_pct,
            "ram_total_bytes": ram_total,
            "disk_free_bytes": disk_free,
            "uptime_seconds": attempt(checks.uptime),
        },
        "history": {"cpu": cpu_history, "ram": ram_history},
        "containers": container_states,
        "targets": targets,
        "infrastructure": infrastructure,
    }
    if config.recovery.enabled:
        snapshot["recovery"] = recovery
    return snapshot
