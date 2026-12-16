"""Explicit, isolated Docker status helper preview. No service is installed."""
import argparse
import sys
from pathlib import Path
from .config import load_config
from .containers import docker_status, write_helper_status


def main():
    parser = argparse.ArgumentParser(description="Sentinel local Docker status helper")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--write", action="store_true", required=True,
                        help="Write the local helper snapshot")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("The helper requires Linux")
    try:
        config = load_config(args.config)
        if config.container_provider != "helper":
            raise ValueError("Select the helper container provider")
        states, target = docker_status(config.container_names)
        write_helper_status(config, states, target)
        print("Helper snapshot written")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
