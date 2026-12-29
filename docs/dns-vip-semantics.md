# DNS and VIP status semantics

This document describes the alpha.2 wire contract and the isolated alpha.3
regression scope. It does not change the v1 schema or imply a live DNS/VIP
failover test.

## Evidence sources

The collector reports direct local observations in `infrastructure`:

- `vip_present`: whether the configured IPv4 VIP is present on this host.
- `dns_local`: whether the configured resolver returned at least one IPv4
  address in the configured domain's A-query response. The current probe
  accepts any IPv4 answer; it does **not** compare the answer with a configured
  expected VIP address.
- `keepalived`: whether the configured Keepalived service is active.

Each value is boolean when observed and `null` when unavailable. In local-only
mode, network-dependent DNS and VIP observations remain unknown. Missing
fields are also unknown, never an implicit false or success.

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
