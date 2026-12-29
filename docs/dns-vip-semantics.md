# DNS and VIP status semantics

This document describes the alpha.2 wire contract and the isolated alpha.3
regression scope. It does not change the v1 schema or imply a live DNS/VIP
failover test.

## Evidence sources

The collector reports direct local observations in `infrastructure`:

- `vip_present`: whether the configured IPv4 VIP is present on this host.
- `dns_local`: whether the configured resolver returns the expected A record.
- `keepalived`: whether the configured Keepalived service is active.

Each value is boolean when observed and `null` when unavailable. In local-only
mode, network-dependent DNS and VIP observations remain unknown. Missing
fields are also unknown, never an implicit false or success.

The optional watchdog adds per-host `dns_monitor` target status and
`dns_ipv4`, `dns_ipv6`, `filter_ipv4`, `filter_ipv6`, `dns_owner` and
`dns_observed_at` metadata. Incomplete, malformed, absent or expired watchdog
evidence remains unknown. A failed watchdog check is a failed target. A
watchdog owner outside the configured owner set is represented as `unknown`.
The Worker does not use watchdog owner metadata to override direct VIP
observations.

## Group DNS evaluation

The Worker evaluates the configured DNS members as one group. All members must
have a fresh status snapshot before the group can be declared healthy or
evaluated as a complete VIP election.

| Evidence | Group result | Owner |
| --- | --- | --- |
| Any configured member missing, unknown or stale | `unknown` (`missing_or_stale_host`) | none |
| Two or more fresh members report the VIP present | `degraded` (`vip_conflict`) | none |
| Every fresh member reports VIP absent | `degraded` (`vip_conflict`) | none |
| Exactly one VIP owner, but any observed DNS or Keepalived check is false | `degraded` (`dns_or_keepalived_failed`) | observed VIP owner |
| Exactly one VIP owner, but any required VIP/DNS/Keepalived observation is missing or null | `unknown` (`missing_observation`) | none (uniqueness is unproven) |
| Exactly one VIP owner and every member reports DNS and Keepalived true | `healthy` | observed VIP owner |

A conflict with two observed VIP owners is decisive even if another fresh
member's VIP observation is unavailable. By contrast, one observed owner plus
an unobserved member cannot establish uniqueness and remains unknown, with no
owner returned. Staleness takes precedence over partial-group conflict
inference: if any member snapshot is not fresh, the group is unknown.

A false DNS or Keepalived check is degraded even when VIP ownership is
otherwise unambiguous. Missing evidence is never treated as healthy.

## Notifications

The notification policy consumes the Worker status view, not raw helper files.
A group DNS incident is emitted only when every configured member has a fresh
snapshot and the group status is degraded. It requires two distinct newer
observations, with every member's snapshot advancing, before opening. An
unknown or stale group observation interrupts confirmation and cannot resolve
an active incident. Resolution requires a later healthy group observation
with fresh, advanced snapshots from all members.

Per-host `dns_monitor` target failures remain separate host-level target
observations. They do not replace or silently override the group VIP/DNS
result.

## Scope and limitations

Offline tests cover the Worker wire/API evaluation and notification policy,
plus the helper's watchdog parsing and age boundaries. They do not exercise
real DNS propagation, VRRP/Keepalived election, packet loss, physical failover,
Cloudflare deployment, or live push delivery. Such tests require isolated
infrastructure and separate authorization.
