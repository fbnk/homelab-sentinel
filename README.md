# Homelab Sentinel

Lightweight infrastructure monitoring for self-hosters.

## Development preview: common collector core

This isolated development snapshot extracts the common Linux metrics and optional network/storage probes from two existing collectors. It uses Python 3.11+ and the standard library only. It is not a public release or a replacement for existing installations.

### Run

From the project directory on Linux:

```sh
python3 -m sentinel --config examples/agent.toml --dry-run --local-only
```

The default example performs no network probes. `--local-only` skips DNS and TCP probes even if configured; the local VIP and mount checks remain available. No status is uploaded, no system service is installed, and no credentials are needed. Optional DNS and VIP checks use `dig` and `ip` respectively. Linux `/proc` provides CPU, RAM and uptime; disk usage is read with `statvfs`.

### Test

On Linux or macOS with Python 3.11+:

```sh
python3 -m unittest discover -s tests -v
```

### Status semantics

`true` = observed healthy/present, `false` = observed failed/absent, `null` = unavailable, indeterminate or skipped. Disabled checks are omitted. TCP reachability does not imply application health. DNS checks only test whether an IPv4 answer is returned. The CPU metric is a short local sample, not the existing Prometheus five-minute rate.

### Not implemented in this snapshot

Prometheus, Sysstat history, Docker checks, privileged helper, DNS ownership and filter status, synchronization checks, recovery state, remote transport, notifications, widgets and service installation. The draft JSON contract is deliberately not yet compatible with the existing Worker or widgets. Do not deploy in place of an existing collector. Licensing and provenance review is pending; do not publish this preview.
