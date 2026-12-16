# Changelog

## 0.1.0-alpha.1 (release candidate)

First intended public alpha. Start with one Linux host; every remote or privileged feature is optional.

### Included

- Local CPU, RAM, storage and uptime collection; optional Prometheus and Sysstat history.
- Optional cAdvisor and separate privileged Docker status helper; DNS and recovery observations.
- Authenticated v1 status API on your own Cloudflare Worker and KV namespace.
- Opt-in scheduled Pushover incident and recovery notifications.
- Standalone Scriptable widgets in three sizes, with offline demos and Keychain-based read-only setup.
- Managed systemd installation, optional helper and HTTPS configuration, inventory, adoption, same-layout updates and uninstall preserving configuration and credentials.
- Local-only isolation by default, explicit remote upload, and regression tests for upload setup with stopped helper units.
- Numbered alpha/beta/rc agent versions accepted by the updated Worker alongside historical development labels. Update the Worker before using the alpha agent with a development preview deployment.
- MIT application license, separate OFL notice for embedded glyph outlines.

### Limitations

Ubuntu 24.04 with systemd is the initial tested installation target. Full optional watchdog/sync and redundant DNS combinations, other distributions, long-running notification persistence, live multi-host widget rendering and actual iOS home-screen refresh remain unverified. Rollback is best effort; automatic reinstall with retained config, layout migrations and adding helper units to existing installations are not supported. Docker daemon access is root-equivalent. The API has no built-in rate limiter; KV is eventually consistent. Notification delivery is not guaranteed. Optional unknown recovery checks may prevent incident resolution. See [security review notes](docs/alpha-security-review.md).

The final release candidate acceptance and publication decision are tracked separately.
