"""Read-only Linux checks. None means unavailable or indeterminate."""
import ipaddress
import json
import math
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path


def cpu_counters(path=Path("/proc/stat")):
    values = list(map(int, path.read_text().splitlines()[0].split()[1:9]))
    return sum(values), values[3] + values[4]


def cpu_percent(seconds):
    total1, idle1 = cpu_counters()
    time.sleep(seconds)
    total2, idle2 = cpu_counters()
    total, idle = total2 - total1, idle2 - idle1
    if total <= 0 or not 0 <= idle <= total:
        return None
    return round(100 * (1 - idle / total), 2)


def memory(path=Path("/proc/meminfo")):
    values = {}
    for line in path.read_text().splitlines():
        key, value = line.split(":", 1)
        if key in {"MemTotal", "MemAvailable"}:
            values[key] = int(value.split()[0]) * 1024
    total, available = values["MemTotal"], values["MemAvailable"]
    if not 0 <= available <= total or total <= 0:
        raise ValueError("Invalid memory counters")
    return round(100 * (1 - available / total), 2), total


def disk(path):
    fs = os.statvfs(path)
    used, available = fs.f_blocks - fs.f_bfree, fs.f_bavail
    if used < 0 or available < 0 or used + available <= 0:
        raise ValueError("Invalid disk counters")
    return math.ceil(100 * used / (used + available)), available * fs.f_frsize


def uptime(path=Path("/proc/uptime")):
    return int(float(path.read_text().split()[0]))


def command(args, timeout=5):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def dns_local(server, domain, expected_ipv4=None):
    expected = str(ipaddress.IPv4Address(expected_ipv4)) if expected_ipv4 is not None else None
    dig = shutil.which("dig")
    if not dig:
        return None
    try:
        result = command([dig, "@" + server, domain, "A", "+short", "+time=2", "+tries=1"])
        if result.returncode:
            return False
        for line in result.stdout.splitlines():
            try:
                address = ipaddress.ip_address(line.strip())
                if address.version == 4 and (expected is None or str(address) == expected):
                    return True
            except ValueError:
                continue
        return False
    except subprocess.TimeoutExpired:
        return False
    except (OSError, ValueError):
        return None


def vip_present(vip):
    ip = shutil.which("ip")
    if not ip:
        return None
    try:
        result = command([ip, "-j", "-4", "addr", "show"])
        if result.returncode:
            return None
        return any(addr.get("local") == vip for interface in json.loads(result.stdout)
                   for addr in interface.get("addr_info", []))
    except (OSError, ValueError, TypeError, AttributeError, subprocess.TimeoutExpired):
        return None


def nfs_mounted(expected, path=Path("/proc/self/mountinfo")):
    if not expected:
        return None
    try:
        mounted = set()
        for line in path.read_text().splitlines():
            left, right = line.split(" - ", 1)
            if right.split()[0] in ("nfs", "nfs4"):
                mountpoint = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), left.split()[4])
                mounted.add(mountpoint)
        return set(expected).issubset(mounted)
    except (OSError, ValueError, IndexError):
        return None


def tcp_reachable(host, ports):
    for port in ports:
        try:
            with socket.create_connection((host, port), timeout=2):
                return True
        except socket.gaierror:
            return None
        except OSError:
            continue
    return False
