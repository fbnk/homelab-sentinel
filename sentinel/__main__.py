import argparse
import json
import sys
import tomllib
from pathlib import Path
from .agent import collect
from .config import load_config
from .transport import UploadError, send_snapshot


def check_config(path, parser):
    try:
        load_config(path)
    except OSError:
        parser.exit(2, "sentinel: Cannot read configuration file\n")
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, RecursionError):
        parser.exit(2, "sentinel: Malformed TOML configuration\n")
    except ValueError:
        # Validators and TOML parsers may include private input in exceptions.
        parser.exit(2, "sentinel: Configuration policy validation failed\n")
    print("Configuration syntax and policy valid")


def main():
    parser = argparse.ArgumentParser(description="Homelab Sentinel core preview")
    parser.add_argument("--config", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="Print only; never upload")
    mode.add_argument("--send", action="store_true", help="Explicitly upload to configured HTTPS API")
    mode.add_argument("--check-config", action="store_true", help="Validate configuration syntax and policy only")
    parser.add_argument("--local-only", action="store_true", help="Skip network providers and DNS/TCP probes")
    args = parser.parse_args()
    if args.check_config:
        if args.local_only:
            parser.error("--local-only cannot be combined with --check-config")
        if not (sys.platform.startswith("linux") or sys.platform == "darwin"):
            parser.error("Configuration checks require Linux or macOS")
        check_config(args.config, parser)
        return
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
