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


def load_config(path: Path) -> Config:
    with path.open("rb") as f:
        raw = tomllib.load(f)
    sections = {"agent": {"name"}, "system": {"cpu_sample_seconds", "disk_path"},
                "dns": {"enabled", "server", "name", "vip"},
                "storage": {"nfs_mounts", "tcp_host", "tcp_ports"},
                "prometheus": {"enabled", "url", "cpu_query", "ram_query"},
                "sysstat": {"enabled", "directory"}}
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
    return Config(name, float(seconds), disk, enabled, server, domain, vip, tuple(mounts), host, tuple(ports),
                  prometheus_enabled, url.rstrip("/"), cpu_query, ram_query, sysstat_enabled, directory)
