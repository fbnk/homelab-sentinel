"""Explicit, isolated Docker status helper preview. No service is installed."""
import argparse
import os
import stat
import sys
from pathlib import Path
from .config import load_config
from .containers import docker_status, write_helper_status
from .health import write_health_status


INSTALLED_CONFIG = Path("/etc/homelab-sentinel-oss/agent.toml")
INSTALLED_RUNTIME = "/run/homelab-sentinel-oss"


def validate_installed_path(path):
    if path != INSTALLED_CONFIG or os.geteuid() != 0:
        raise ValueError("Installed helper requires root and the fixed configuration path")
    for parent in reversed(path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("Untrusted installed helper configuration directory")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("Untrusted installed helper configuration")


def validate_installed_config(config):
    if config.helper_directory != INSTALLED_RUNTIME or config.helper_owner_uid != 0:
        raise ValueError("Installed helper requires the fixed root-owned runtime directory")
    if config.recovery.enabled:
        # Privileged recovery reads must remain outside user-controlled trees.
        directory = Path(config.recovery.state_directory)
        if directory == Path("/") or any(part == ".." for part in directory.parts):
            raise ValueError("Invalid installed recovery state directory")
        for parent in [*reversed(directory.parents), directory]:
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError("Untrusted installed recovery state directory")


def main():
    parser = argparse.ArgumentParser(description="Sentinel local Docker status helper")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--write", action="store_true", required=True,
                        help="Write the local helper snapshot")
    parser.add_argument("--installed", action="store_true", help="Enforce installed root service configuration policy")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("The helper requires Linux")
    try:
        if args.installed:
            validate_installed_path(args.config)
        config = load_config(args.config)
        if args.installed:
            validate_installed_config(config)
        if config.container_provider != "helper" and not (config.dns_monitor.enabled or config.recovery.enabled):
            raise ValueError("No helper modules enabled")
        if config.container_provider == "helper":
            states, target = docker_status(config.container_names)
            write_helper_status(config, states, target)
            print("Container helper snapshot written")
        if config.dns_monitor.enabled or config.recovery.enabled:
            write_health_status(config)
            print("Health helper snapshot written")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
