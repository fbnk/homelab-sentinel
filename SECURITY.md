# Security policy

Homelab Sentinel is an early alpha. It is not independently security audited and should not be the only source of critical alerts. Only the latest published alpha is intended to receive security fixes; no support or response-time guarantee is made.

## Report a vulnerability

Use GitHub's private vulnerability reporting feature on the repository Security tab when it is available. If it is unavailable, open a public issue requesting a private contact channel, without including vulnerability details, proof-of-concept payloads, credentials or private infrastructure information. Wait for the maintainer to establish a private channel before sharing sensitive details.

Include the affected version, component, impact, prerequisites and a minimal reproducible example using synthetic data. Do not test against third-party deployments without permission. Please allow the maintainer a reasonable opportunity to investigate and coordinate disclosure.

## Deployment boundaries

- Review source before running privileged installation code. Keep the optional Docker helper disabled unless needed; Docker socket access is root-equivalent.
- Use dedicated remote resources and independent per-host write tokens and a read-only widget token. Never commit secrets, private configuration, raw logs or real monitoring snapshots.
- Local-only is the default. Remote mode sends configured observations to your Worker; notifications disclose host identifiers and incident categories to Pushover.
- The API has no built-in request rate limiter. Review account-side abuse controls and resource usage.
- The installation manifest is an integrity inventory, not a signature; rollback is best effort, not crash-durable.

See [installation guidance](deploy/README.md) and [security review notes](docs/alpha-security-review.md) for additional limitations.
