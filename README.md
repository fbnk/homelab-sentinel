# Homelab Sentinel

Lightweight, privacy-first infrastructure monitoring for self-hosters.

## Development preview: metric providers (0.1.0.dev2)

Python 3.11+ and the standard library only. This is a private development preview, not a production replacement.

### Run

From the project directory on Linux:

```sh
python3 -m sentinel --config examples/agent.toml --dry-run --local-only
```

The example performs no network probes. No status is uploaded, no system service is installed, and no credentials are needed. Linux /proc provides CPU, RAM and uptime; disk usage is read with statvfs. Optional DNS and VIP checks use dig and ip.

### Optional metrics providers

- Prometheus: enable the [prometheus] section and configure its URL. CPU uses a five-minute rate when available; local CPU sampling is the fallback. Current RAM and storage remain local. Customize cpu_query and ram_query to select exactly one series for the monitored host. Multiple series are rejected rather than silently mixed. HTTP(S) only; credentials in URLs, redirects and automatic proxy use are not supported. Prefer loopback or a trusted HTTPS endpoint.
- Sysstat: enable [sysstat] and install/enable your distribution's sysstat collection separately. The agent reads existing daily archives via sadf; it never enables collection itself.
- CPU history prefers Prometheus and falls back to Sysstat if no usable points exist. RAM history is optional and sourced from Prometheus only. The history covers 24 hours on a 30-minute grid (49 points when available). Missing points are null; unavailable history is an empty array. Sysstat averages observed samples within each bucket; Prometheus uses range-query evaluations, so histories are not identical measurement methods.
- --local-only disables Prometheus and DNS/TCP network probes even when configured. Local Sysstat, VIP and mount checks remain available.

### Test

```sh
python3 -m unittest discover -s tests -v
```

### Status semantics

true = observed healthy/present, false = observed failed/absent, null = unavailable, indeterminate or skipped. Disabled checks are omitted. TCP reachability does not imply application health. DNS checks only test whether an IPv4 answer is returned.

### Development & maintenance

Founded and maintained by [fbnk](https://github.com/fbnk). Development is AI-assisted using ChatGPT for architecture, implementation, testing, security review and documentation. The human maintainer is responsible for technical decisions, code quality, security and releases.

### Not implemented in this snapshot

Docker checks, privileged helper, DNS ownership and filter status, synchronization checks, recovery state, remote transport, notifications, widgets and service installation. The draft JSON contract is deliberately not yet compatible with the existing Worker or widgets. Do not deploy in place of an existing collector. Licensing and provenance review is pending; do not publish this preview.
