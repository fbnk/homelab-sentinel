import argparse
import json
import sys
from pathlib import Path
from .agent import collect
from .config import load_config


def main():
    parser = argparse.ArgumentParser(description="Homelab Sentinel core preview")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--dry-run", required=True, action="store_true", help="Print only; never upload")
    parser.add_argument("--local-only", action="store_true", help="Skip network providers and DNS/TCP probes")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("The collector requires Linux. Unit tests can run on macOS.")
    try:
        cfg = load_config(args.config)
        print(json.dumps(collect(cfg, args.local_only), indent=2, allow_nan=False))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
