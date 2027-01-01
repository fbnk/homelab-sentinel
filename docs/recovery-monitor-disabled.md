# Recovery monitor disabled-state semantics

Wire schema remains v1. The optional recovery monitor is represented by
`monitor_status` only:

- `ok`: the configured service/timer pair was observed healthy.
- `error`: a configured monitor was observed failed.
- `unknown`: the monitor is configured but its state is unavailable, incomplete,
  stale, malformed or otherwise indeterminate.
- `disabled`: no optional monitor service/timer pair is configured.

The value `disabled` is not a general status. It is invalid for storage,
backup, timer, freshness, integrity, infrastructure and target fields. A
configured monitor pair must never emit `disabled`; a malformed or partial
pair is rejected by configuration validation. The local helper also rejects a
snapshot claiming `disabled` when the current configuration includes the
monitor pair.

## Conservative helper upgrade behavior

Alpha.2 helper snapshots used `unknown` when the optional monitor was not
configured. They remain accepted as `unknown` after this change. They are
not silently rewritten to `disabled`, because a stored snapshot does not
prove which helper version produced it. Such a snapshot cannot resolve an
active recovery incident. The next successful helper run writes an explicit
`disabled` observation. Missing, stale, malformed or incompatible helper
snapshots fall back to unknown required recovery observations; they never
produce a healthy recovery result.

If the monitor is later configured, the collector requires a newly generated
helper snapshot matching that configuration. An old snapshot containing
`disabled` is rejected and treated as unknown until the helper publishes
fresh configured-monitor observations.
After changing either configured monitor unit, run the helper successfully and
verify a fresh observation before attributing status to the new monitor pair.

## Consumer behavior

The Worker accepts `disabled` only for `recovery.monitor_status`. Recovery
aggregation ignores that one field only. Every other required recovery field
must independently be `ok`; `unknown` blocks resolution and failures remain
degraded. The Scriptable widget treats disabled monitor as neutral, while
missing or unsupported required values remain partial/degraded. The widget can
display a running backup as healthy, but this does not clear an alert incident.

## Upgrade and rollback order

The alpha.2 Worker rejects `monitor_status: "disabled"`. Upgrade consumers
before enabling the new collector/helper output:

1. Update the Scriptable widget so it understands the explicit disabled value.
2. Update the Worker and verify the new Worker accepts both legacy
   `unknown` and new `disabled` recovery snapshots.
3. Upgrade the collector/helper and verify a fresh helper snapshot reports
   `disabled` only when the optional monitor is not configured.
4. Confirm required recovery fields remain present and healthy before relying
   on automatic incident resolution.

Rollback in reverse compatibility order:

1. Roll back the collector/helper first, so it stops emitting `disabled`.
2. For **every affected host**, publish a newly generated alpha.2-compatible
   snapshot through the still-upgraded Worker. A local helper run alone is not
   sufficient evidence: the compatible snapshot must be accepted by the
   Worker POST endpoint.
3. Read the status API back and verify that each affected host returns the
   exact newly posted compatible observation: its `generated_at` and recovery
   values must match the accepted POST, its API state must be `fresh`, and no
   recovery field may contain `disabled`. Verify this from the actual GET
   response, not only from local files or a successful POST response. Repeat
   for every configured host; do not assume KV expiry will remove older
   values.
4. Only after all hosts pass POST acceptance and the matching fresh GET
   readback may the Worker be rolled back to alpha.2. If any host is missing,
   stale, inaccessible, returns an older observation, or still returns a
   disabled value, **do not downgrade the Worker**.
5. The widget can be rolled back after the collector/Worker rollback; doing so
   only restores the older conservative partial-health display.

This readback gate is required because alpha.2 `validEnvelope()` rejects a
stored snapshot containing `monitor_status: "disabled"` when serving GET,
even if the record is old/stale. KV has no TTL in this deployment, so an old
disabled record must not be assumed to disappear. The new Worker must remain
in place until every host's stored value has been replaced and verified.

Do not roll back the Worker while any stored snapshot can still contain
`disabled`; alpha.2 rejects that input. No schema-key migration, history
backfill or synthetic recovery observation is performed.
