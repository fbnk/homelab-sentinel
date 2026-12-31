# DNS and VIP status semantics

This document describes the alpha.2 wire contract and the isolated alpha.3
regression scope. It does not change the v1 schema or imply a live DNS/VIP
failover test.

## Evidence sources

The collector reports direct local observations in `infrastructure`:

- `vip_present`: whether the configured IPv4 VIP is present on this host.
- `dns_local`: whether the configured resolver returned an IPv4 address in
  the configured domain's A-query response. By default, the probe accepts any
  IPv4 answer and preserves the historical behavior.
- Optional `[dns].expected_ipv4` configures one exact IPv4 address to require
  in that A response. When set, the probe is true only if the response contains
  that address; a different or missing IPv4 answer is false. The setting is
  strictly validated as IPv4 during configuration loading. It is independent
  of `[dns].vip`: the expected DNS answer is not inferred from the local VIP.
  The configured address is used only for the local comparison. It is not
  included in the snapshot, wire schema, or logs.
- `keepalived`: whether the configured Keepalived service is active.

Each value is boolean when observed and `null` when unavailable. In local-only
mode, network-dependent DNS and VIP observations remain unknown, including when
an expected DNS address is configured. Missing fields are also unknown, never
an implicit false or success.

The optional watchdog adds per-host `dns_monitor` target status and
`dns_ipv4`, `dns_ipv6`, `filter_ipv4`, `filter_ipv6`, `dns_owner` and
`dns_observed_at` metadata. A reported watchdog failure or any explicit
failed check (`false`) makes the watchdog target a failure even when other
check fields are missing. If no failure is observed but one or more checks are
missing or malformed, the target is unknown. A watchdog owner outside the
configured owner set is represented as `unknown`. The Worker does not use
watchdog owner metadata to override direct VIP observations.

When a stored helper snapshot is still fresh but its watchdog observation age
has expired, the helper clears the watchdog detail fields to unknown. A
previously observed failed `dns_monitor` target remains false; expiry does not
erase a known failure. A previously healthy target is reset to unknown. If the
entire helper snapshot exceeds its own maximum age, the whole helper snapshot
is rejected and defaults are returned.

## Group DNS evaluation

The Worker evaluates the configured DNS members as one group. All members must
have a fresh status snapshot before the group can be declared healthy or
evaluated as a complete VIP election.

| Evidence | Group result | Owner |
| --- | --- | --- |
| Any configured member missing, unknown or stale | `unknown` (`missing_or_stale_host`) | none |
| Two or more fresh members report the VIP present | `degraded` (`vip_conflict`) | none |
| All fresh members have complete VIP observations and all report VIP absent | `degraded` (`vip_conflict`) | none |
| All VIP observations are complete with exactly one owner; any observed DNS or Keepalived check is false | `degraded` (`dns_or_keepalived_failed`) | unique VIP owner |
| VIP observations are incomplete, with no observed DNS or Keepalived failure | `unknown` (`missing_observation`) | none; uniqueness is unproven |
| VIP observations are complete with exactly one owner, but a DNS or Keepalived observation is missing or null | `unknown` (`missing_observation`) | unique VIP owner |
| VIP observations are complete with exactly one owner and every member reports DNS and Keepalived true | `healthy` | unique VIP owner |

An explicitly failed DNS or Keepalived check makes the group degraded even if
VIP evidence is incomplete; an owner is returned only when all VIP observations
prove exactly one owner. Two observed VIP owners are a decisive conflict even
if another fresh member's VIP observation is unavailable. By contrast, one
observed owner plus an unobserved member cannot establish uniqueness and
remains unknown, with no owner returned. Staleness takes precedence over
partial-group conflict inference: if any member snapshot is not fresh, the
group is unknown.

A missing DNS probe is not a failed DNS probe. With complete VIP evidence and
one unique VIP owner, a missing or null `dns_local` observation (or
`keepalived` observation) produces unknown while retaining that known owner.
A false DNS or Keepalived observation is degraded. Missing evidence is never
treated as healthy.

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

Offline Worker tests cover the status API decision table, including missing
DNS probe evidence. Targeted helper tests cover retained failed watchdog
status after watchdog-detail expiry and rejection of an expired whole helper
snapshot. Existing helper tests already cover watchdog parsing of incomplete
and failed checks, including failure taking precedence over missing fields;
those tests are reused, not newly added by this PR.

These tests do not exercise real DNS propagation, VRRP/Keepalived election,
packet loss, physical failover, Cloudflare deployment, or live push delivery.
Such tests require isolated infrastructure and separate authorization.
