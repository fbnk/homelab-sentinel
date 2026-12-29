import argparse
import json
import sys
from pathlib import Path
from .agent import collect
from .config import load_config
from .transport import UploadError, send_snapshot


def main():
    parser = argparse.ArgumentParser(description="Homelab Sentinel core preview")
    parser.add_argument("--config", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="Print only; never upload")
    mode.add_argument("--send", action="store_true", help="Explicitly upload to configured HTTPS API")
    parser.add_argument("--local-only", action="store_true", help="Skip network providers and DNS/TCP probes")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("The collector requires Linux. Unit tests can run on macOS.")
    if args.send and args.local_only:
        parser.error("--local-only cannot be combined with --send")
    try:
        cfg = load_config(args.config)
        if args.send and not cfg.transport.enabled:
            parser.error("Transport is disabled")
        snapshot = collect(cfg, args.local_only)
        if args.send:
            send_snapshot(cfg, snapshot)
            print("Status snapshot accepted")
        else:
            print(json.dumps(snapshot, indent=2, allow_nan=False))
    except UploadError as exc:
        parser.exit(1, f"sentinel: {exc}\n")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
