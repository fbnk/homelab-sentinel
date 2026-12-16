# Installation and hardening (dev7 development preview)

Start with one Linux server. No Docker, second server, cloud account or notification service is required for the local-only collector. For remote status and widgets, use a separately configured HTTPS Worker. This directory contains reviewable templates, not an automatic installer. Do not install over an existing Sentinel deployment.

## Prerequisites and planned layout

Linux with systemd (target Ubuntu 24.04 LTS initially), Python 3.11+ at /usr/bin/python3, administrator access, trusted reviewed code. No Python dependencies. Remote mode also needs a working system CA trust store, DNS and outbound HTTPS.

| Path | Purpose |
| --- | --- |
| /opt/homelab-sentinel-oss/sentinel/ | Root-controlled Python package |
| /etc/homelab-sentinel-oss/agent.toml | Root-controlled, non-secret configuration |
| /etc/homelab-sentinel-oss/write-token | Optional root-only write credential (0600) |
| /etc/systemd/system/homelab-sentinel-oss.service | Collector service |
| /etc/systemd/system/homelab-sentinel-oss.timer | Collector timer |
| /etc/systemd/system/homelab-sentinel-oss.service.d/10-upload.conf | Optional remote upload drop-in |

All installed code, unit files and their parent directories must be controlled by the administrator. Never run privileged installation code from an unreviewed checkout. The collector does not need a permanent user account, sudo, Docker group membership or a listening network port.

## Local baseline

From a reviewed checkout, copy deploy/agent.minimal.toml to a private test configuration, set agent.name to a unique identifier and run:

    python3 -m sentinel --config /path/to/test-agent.toml --dry-run --local-only

The output is a local snapshot. Do not publish private metric data. The local-only service template runs the same command with a dynamic, unprivileged user, no Internet address families, a private network namespace, no ambient capabilities and a read-only system filesystem. Snapshot stdout is discarded in the service to avoid persistent copies in journald; inspect the manual dry run for values. The timer starts after activation and runs again three minutes after each completed invocation, with a five-second accuracy window. A 90-second service timeout bounds a stuck collection.

The service masks the usual system Docker, containerd and Podman socket paths. This is defense in depth, not a complete sandbox against every possible local socket or kernel vulnerability. Home directories are inaccessible; choose a monitored disk path accessible to the service. Additional providers may need explicit permissions and separate isolation review.

## Optional remote upload

Follow ../worker/README.md to create a dedicated preview Worker and per-host write token. Configure [transport] in agent.toml with enabled = true, the Worker HTTPS origin and token_file = "/run/credentials/homelab-sentinel-oss.service/write_token". Keep the original write token in the root-only source file above; never put it in a command argument, environment variable, Git or the TOML file. The optional drop-in uses systemd LoadCredential to supply the service-readable credential copy, replaces the local-only command with explicit --send, and permits network access. The network-online target is not a guarantee of internet connectivity.

Remote mode can contact configured network probes as well as the Worker; it is not an egress allowlist. No inbound service is added. Only enable the optional drop-in after testing the dedicated endpoint and reviewing the data sent. The read token belongs on the widget device, not on the collector.

## Acceptance gates (not installation commands yet)

- Verify units and effective drop-ins on the target distribution, including credential ownership/mode and root-controlled paths.
- Run a one-shot local baseline, confirm non-root execution and isolation, then exercise actual timer recurrence.
- Test the optional upload mode against a separate synthetic or isolated staging host and credentials; never modify production.
- Verify stop, uninstall and rollback behavior; preserve existing configuration and unrelated services.
- Review the privileged helper separately. Docker status and DNS/recovery helpers are not installed by these templates.

No service has been installed by this repository change. Automated installation, collision checks, credential provisioning, helper units, rollback and runtime validation are still pending. Do not enable the timer from this document alone.
