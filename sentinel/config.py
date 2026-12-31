"""Strict, local configuration for the initial agent core."""
import tomllib
from dataclasses import dataclass
from pathlib import Path
import ipaddress
import re
from urllib.parse import urlsplit

CPU_QUERY = '100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{job="node",mode="idle"}[5m])))'
RAM_QUERY = '100 * (1 - node_memory_MemAvailable_bytes{job="node"} / node_memory_MemTotal_bytes{job="node"})'


@dataclass(frozen=True)
class DNSMonitor:
    enabled: bool = False
    keepalived_service: str = "keepalived.service"
    watchdog_service: str | None = None
    watchdog_timer: str | None = None
    owners: tuple[str, ...] = ()
    sync_container: str | None = None
    watchdog_max_age_seconds: int = 180
    sync_warn_seconds: int = 600
    sync_critical_seconds: int = 900


@dataclass(frozen=True)
class Recovery:
    enabled: bool = False
    source_host: str | None = None
    state_directory: str | None = None
    backup_service: str | None = None
    backup_timer: str | None = None
    monitor_service: str | None = None
    monitor_timer: str | None = None
    budget_bytes: int = 10737418240
    backup_max_age_hours: int = 26
    integrity_max_age_hours: int = 192


def validate_section(raw, defaults, validators):
    result = {}
    for key, default in defaults.items():
        value = raw.get(key, default)
        if not validators[key](value):
            raise ValueError("Invalid configuration value: " + key)
        result[key] = value
    return result


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}", value) is not None


def service(value, suffix):
    return (isinstance(value, str) and len(value) <= 128 and
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]*\." + suffix, value) is not None)


def bounded_int(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def absolute_path(value):
    return isinstance(value, str) and Path(value).is_absolute() and "\x00" not in value


def load_dns_monitor(raw):
    defaults = DNSMonitor()
    validators = {
        "enabled": lambda x: type(x) is bool,
        "keepalived_service": lambda x: service(x, "service"),
        "watchdog_service": lambda x: x is None or service(x, "service"),
        "watchdog_timer": lambda x: x is None or service(x, "timer"),
        "owners": lambda x: isinstance(x, (list, tuple)) and len(x) <= 64
            and all(identifier(n) for n in x) and len(set(x)) == len(x),
        "sync_container": lambda x: x is None or (isinstance(x, str) and
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", x) is not None),
        "watchdog_max_age_seconds": lambda x: bounded_int(x, 1, 3600),
        "sync_warn_seconds": lambda x: bounded_int(x, 1, 86400),
        "sync_critical_seconds": lambda x: bounded_int(x, 1, 86400),
    }
    values = validate_section(raw, vars(defaults), validators)
    values["owners"] = tuple(values["owners"])
    if bool(values["watchdog_service"]) != bool(values["watchdog_timer"]):
        raise ValueError("Configure both watchdog units")
    if values["watchdog_service"] and not values["owners"]:
        raise ValueError("Configure watchdog owner identifiers")
    if values["sync_warn_seconds"] >= values["sync_critical_seconds"]:
        raise ValueError("Sync warning threshold must precede critical threshold")
    return DNSMonitor(**values)


def load_recovery(raw):
    defaults = Recovery()
    validators = {
        "enabled": lambda x: type(x) is bool,
        "source_host": lambda x: x is None or identifier(x),
        "state_directory": lambda x: x is None or absolute_path(x),
        "backup_service": lambda x: x is None or service(x, "service"),
        "backup_timer": lambda x: x is None or service(x, "timer"),
        "monitor_service": lambda x: x is None or service(x, "service"),
        "monitor_timer": lambda x: x is None or service(x, "timer"),
        "budget_bytes": lambda x: bounded_int(x, 1, 2**53 - 1),
        "backup_max_age_hours": lambda x: bounded_int(x, 1, 8760),
        "integrity_max_age_hours": lambda x: bounded_int(x, 1, 8760),
    }
    values = validate_section(raw, vars(defaults), validators)
    if values["enabled"] and not all(values[k] for k in
            ("source_host", "state_directory", "backup_service", "backup_timer")):
        raise ValueError("Recovery requires source host, state directory and backup units")
    if bool(values["monitor_service"]) != bool(values["monitor_timer"]):
        raise ValueError("Configure both recovery monitor units")
    return Recovery(**values)


@dataclass(frozen=True)
class Transport:
    enabled: bool = False
    url: str | None = None
    token_file: str | None = None


def load_transport(raw):
    enabled = raw.get("enabled", False)
    url = raw.get("url")
    token = raw.get("token_file")
    if type(enabled) is not bool:
        raise ValueError("transport.enabled must be boolean")
    if url is not None:
        if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 or c == "\\" for c in url):
            raise ValueError("Invalid transport URL")
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.query or parts.fragment
                or parts.path not in ("", "/") or parts.port == 0):
            raise ValueError("Transport URL must be an HTTPS origin without credentials or path")
        url = url.rstrip("/")
    if token is not None and not absolute_path(token):
        raise ValueError("transport.token_file must be absolute")
    if enabled and (url is None or token is None):
        raise ValueError("Transport requires URL and token file")
    return Transport(enabled, url, token)


@dataclass(frozen=True)
class Config:
    name: str
    cpu_sample_seconds: float = 1.0
    disk_path: str = "/"
    dns_enabled: bool = False
    dns_server: str = "127.0.0.1"
    dns_name: str = "example.org"
    vip: str | None = None
    nfs_mounts: tuple[str, ...] = ()
    tcp_host: str | None = None
    tcp_ports: tuple[int, ...] = ()
    prometheus_enabled: bool = False
    prometheus_url: str = "http://127.0.0.1:9090"
    prometheus_cpu_query: str = CPU_QUERY
    prometheus_ram_query: str = RAM_QUERY
    sysstat_enabled: bool = False
    sysstat_directory: str = "/var/log/sysstat"
    container_provider: str = "disabled"
    container_names: tuple[str, ...] = ()
    helper_directory: str = "/run/homelab-sentinel-oss"
    helper_owner_uid: int = 0
    helper_max_age_seconds: int = 120
    cadvisor_job: str = "cadvisor"
    cadvisor_instance: str | None = None
    dns_monitor: DNSMonitor = DNSMonitor()
    recovery: Recovery = Recovery()
    transport: Transport = Transport()
    expected_ipv4: str | None = None


def load_config(path: Path) -> Config:
    with path.open("rb") as f:
        raw = tomllib.load(f)
    sections = {"agent": {"name"}, "system": {"cpu_sample_seconds", "disk_path"},
                "dns": {"enabled", "server", "name", "expected_ipv4", "vip"},
                "storage": {"nfs_mounts", "tcp_host", "tcp_ports"},
                "prometheus": {"enabled", "url", "cpu_query", "ram_query"},
                "sysstat": {"enabled", "directory"},
                "containers": {"provider", "names", "helper_directory", "helper_owner_uid",
                               "helper_max_age_seconds", "cadvisor_job", "cadvisor_instance"},
                "dns_monitor": set(vars(DNSMonitor())), "recovery": set(vars(Recovery())),
                "transport": set(vars(Transport()))}
    for key, value in raw.items():
        if key not in sections or not isinstance(value, dict) or set(value) - sections[key]:
            raise ValueError(f"Invalid configuration section or key: {key}")
    a, s, d, t = (raw.get(k, {}) for k in ("agent", "system", "dns", "storage"))
    name = a.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}", name):
        raise ValueError("agent.name must be a non-empty host identifier")
    seconds = s.get("cpu_sample_seconds", 1.0)
    if type(seconds) not in (int, float) or not 0.1 <= seconds <= 10:
        raise ValueError("system.cpu_sample_seconds must be between 0.1 and 10")
    disk = s.get("disk_path", "/")
    if not isinstance(disk, str) or not Path(disk).is_absolute():
        raise ValueError("system.disk_path must be absolute")
    enabled = d.get("enabled", False)
    if type(enabled) is not bool:
        raise ValueError("dns.enabled must be boolean")
    server = d.get("server", "127.0.0.1")
    if not isinstance(server, str):
        raise ValueError("dns.server must be an IP address")
    ipaddress.ip_address(server)
    domain = d.get("name", "example.org")
    if not isinstance(domain, str) or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\.?", domain):
        raise ValueError("dns.name must be a DNS name")
    expected_ipv4 = d.get("expected_ipv4")
    if expected_ipv4 is not None:
        if not isinstance(expected_ipv4, str):
            raise ValueError("dns.expected_ipv4 must be an IPv4 address")
        try:
            expected_ipv4 = str(ipaddress.IPv4Address(expected_ipv4))
        except ipaddress.AddressValueError:
            raise ValueError("dns.expected_ipv4 must be an IPv4 address") from None
    vip = d.get("vip")
    if vip is not None:
        if not isinstance(vip, str):
            raise ValueError("dns.vip must be an IPv4 address")
        vip = str(ipaddress.IPv4Address(vip))
    mounts = t.get("nfs_mounts", [])
    if not isinstance(mounts, list) or not all(isinstance(p, str) and Path(p).is_absolute() for p in mounts):
        raise ValueError("storage.nfs_mounts must be an array of absolute paths")
    host = t.get("tcp_host")
    ports = t.get("tcp_ports", [])
    if host is not None and (not isinstance(host, str) or not host.strip()):
        raise ValueError("storage.tcp_host must be a non-empty string")
    if not isinstance(ports, list) or not all(type(p) is int and 1 <= p <= 65535 for p in ports):
        raise ValueError("storage.tcp_ports must contain valid port numbers")
    if bool(host) != bool(ports):
        raise ValueError("Configure both storage.tcp_host and storage.tcp_ports, or neither")
    p, h = raw.get("prometheus", {}), raw.get("sysstat", {})
    prometheus_enabled = p.get("enabled", False)
    sysstat_enabled = h.get("enabled", False)
    if type(prometheus_enabled) is not bool or type(sysstat_enabled) is not bool:
        raise ValueError("Provider enabled flags must be boolean")
    url = p.get("url", "http://127.0.0.1:9090")
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url):
        raise ValueError("Invalid Prometheus URL")
    parts = urlsplit(url)
    if (parts.scheme not in ("http", "https") or not parts.hostname
            or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment):
        raise ValueError("Prometheus URL must be HTTP(S), without credentials, query or fragment")
    if parts.port == 0:
        raise ValueError("Invalid Prometheus port")
    cpu_query, ram_query = p.get("cpu_query", CPU_QUERY), p.get("ram_query", RAM_QUERY)
    if not all(isinstance(q, str) and 0 < len(q.strip()) <= 4096 for q in (cpu_query, ram_query)):
        raise ValueError("Provider queries must be non-empty strings of at most 4096 characters")
    directory = h.get("directory", "/var/log/sysstat")
    if not isinstance(directory, str) or not Path(directory).is_absolute():
        raise ValueError("sysstat.directory must be absolute")
    c = raw.get("containers", {})
    provider = c.get("provider", "disabled")
    if provider not in ("disabled", "helper", "cadvisor"):
        raise ValueError("Invalid container provider")
    names = c.get("names", [])
    if (not isinstance(names, list) or len(names) > 256
            or not all(isinstance(n, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", n) for n in names)
            or len(set(names)) != len(names)):
        raise ValueError("Container names must be unique valid Docker names (maximum 256)")
    if provider != "disabled" and not names:
        raise ValueError("Configure container names for an enabled provider")
    if provider == "cadvisor" and not prometheus_enabled:
        raise ValueError("cAdvisor requires the Prometheus provider")
    helper_dir = c.get("helper_directory", "/run/homelab-sentinel-oss")
    if not isinstance(helper_dir, str) or not Path(helper_dir).is_absolute() or "\x00" in helper_dir:
        raise ValueError("containers.helper_directory must be absolute")
    owner = c.get("helper_owner_uid", 0)
    age = c.get("helper_max_age_seconds", 120)
    if type(owner) is not int or not 0 <= owner < 4294967295:
        raise ValueError("Invalid helper owner UID")
    if type(age) is not int or not 1 <= age <= 3600:
        raise ValueError("Invalid helper maximum age")
    job = c.get("cadvisor_job", "cadvisor")
    instance = c.get("cadvisor_instance")
    if not isinstance(job, str) or not job or len(job) > 128:
        raise ValueError("Invalid cAdvisor job")
    if instance is not None and (not isinstance(instance, str) or not instance or len(instance) > 256):
        raise ValueError("Invalid cAdvisor instance")
    return Config(name=name, cpu_sample_seconds=float(seconds), disk_path=disk, dns_enabled=enabled,
                  dns_server=server, dns_name=domain, expected_ipv4=expected_ipv4, vip=vip, nfs_mounts=tuple(mounts),
                  tcp_host=host, tcp_ports=tuple(ports), prometheus_enabled=prometheus_enabled,
                  prometheus_url=url.rstrip("/"), prometheus_cpu_query=cpu_query,
                  prometheus_ram_query=ram_query, sysstat_enabled=sysstat_enabled,
                  sysstat_directory=directory, container_provider=provider,
                  container_names=tuple(names), helper_directory=helper_dir, helper_owner_uid=owner,
                  helper_max_age_seconds=age, cadvisor_job=job, cadvisor_instance=instance,
                  dns_monitor=load_dns_monitor(raw.get("dns_monitor", {})),
                  recovery=load_recovery(raw.get("recovery", {})),
                  transport=load_transport(raw.get("transport", {})))
