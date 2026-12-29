# Homelab Sentinel for Scriptable (0.1.0-alpha.2)

A standalone read-only iOS widget for the Sentinel v1 status API. One host is enough. Multiple hosts and DNS redundancy are optional.

## Widget gallery

Actual iOS Scriptable previews using the built-in synthetic demos. Preview chrome removed; widget content unchanged. Click an image to view it at full size.

| Single host · Small | Single host · Medium |
| --- | --- |
| [<img src="../docs/images/single-small.png" width="170" alt="Small single-host demo">](../docs/images/single-small.png) | [<img src="../docs/images/single-medium.png" width="360" alt="Medium single-host demo">](../docs/images/single-medium.png) |

| Single host · Large | Multi host · Large |
| --- | --- |
| [<img src="../docs/images/single-large.png" width="360" alt="Large single-host demo with service checks">](../docs/images/single-large.png) | [<img src="../docs/images/multi-large.png" width="360" alt="Large dual-host demo with DNS and container status">](../docs/images/multi-large.png) |

**Multi host · Medium**

[<img src="../docs/images/multi-medium.png" width="360" alt="Medium dual-host demo">](../docs/images/multi-medium.png)

## Try without any server

1. Install Scriptable on the iPhone or iPad.
2. Create a new script named Homelab Sentinel OSS Preview. Copy the entire Homelab-Sentinel.js file into it. Do not replace an existing Sentinel script.
3. Run it inside Scriptable, choose Demo · Single host or Demo · Multi host, then Large, Medium or Small. The demo is labeled DEMO, uses synthetic data and needs neither network access nor credentials.

## Connect

Run the script again and choose Configure connection. Enter the HTTPS origin of your own v1 Worker (no path), its dedicated 64-character lowercase hex READ_TOKEN, a host accent color (#RRGGBB), and en or de. The script verifies the read-only API before storing the settings together in a dedicated Scriptable Keychain entry. It never uses write credentials. It rejects redirects and keeps certificate verification enabled. Never paste credentials into source code, a public issue or screenshots.

Choose Live preview to inspect the data. To place it on the home screen, add a Scriptable widget and select your new script. An optional widget parameter equal to a host identifier selects that host. Without a parameter, small displays the first host, medium/large display at most two hosts (remaining hosts are counted). A single-host selection uses the full single-host design. Remove saved connection deletes only this OSS widget's configuration.

## Per-host accents

After connecting, run the script in Scriptable and choose **Configure host colors**. The first field is the existing fallback accent. The second field accepts a JSON object mapping exact host identifiers to six-digit hex colors. For example, assign two hosts cyan and amber:

    {"node-a":"#00FFFF","node-b":"#FFB000"}

Replace the example identifiers with the actual identifiers from your own API. Host identifiers are case-sensitive, use 1–63 letters/digits/dots/underscores/hyphens, and must start with a letter or digit. Values must be strings of the form `#RRGGBB`. Up to 32 entries and 8,192 input characters are supported. Unknown/unmapped host identifiers do not affect other hosts. Clear the override field or enter `{}` to restore the previous positional color behavior.

Select **Save colors** to save only your appearance preferences in the same local Keychain entry. You do not need to enter your read token again, and this action does not contact the Worker. Invalid input or cancellation leaves saved settings unchanged. Existing connections without a per-host map remain compatible; reconfiguring the connection retains existing color overrides.

Explicit host colors follow the corresponding identifier in every supported size, regardless of host position and whether a widget parameter selects that host. Unmapped hosts use the existing fallback: the first displayed host (including a selected host) uses the fallback accent, the second displayed host uses amber. Colors affect existing host accent elements (wordmarks and the compact cards' fresh metric bars and CPU chart); status indicators, stale-data muting, and single-host CPU/RAM chart colors remain independent. Host order and layout are unchanged.

## Display semantics

The bottom-right clock shows the time of the last successful API response (local device time), not the collector heartbeat timestamp. The snapshot age is shown separately. Demo mode displays its synthetic response time.

- CPU/RAM display current values alongside independent, locally scaled 24-hour history; missing values are gaps, missing history is not fabricated. SSD is storage usage.
- Fresh heartbeat is not proof of service health; reported failed checks are flagged and unknown checks are not green. Stale snapshots retain their last readings with subdued colors and a stale label. A failed API fetch does not display a cached healthy state.
- The large single-host view lists up to eight container/target checks (failures first) and a count of the remainder; the target and container counters count reported checks, not necessarily running containers across the whole system.
- Optional DNS redundancy and recovery information appear when present and supported by the selected layout.
- Recovery `monitor_status: disabled` is neutral only for the intentionally unconfigured optional monitor. Missing/unknown required recovery fields remain partial; failed required fields remain degraded. See [recovery monitor compatibility](../docs/recovery-monitor-disabled.md).
- Refresh is requested after five minutes, not guaranteed by iOS. Use Pushover for timely alarms.

## Preview limitations

Hardware labels and custom service aliases are not yet exposed. Per-host accent editing and color rendering have offline mocked API coverage; acceptance on actual iOS/Scriptable remains pending. English is the default, with German display labels as an option; setup menus remain English. Host wordmarks use local vector outlines derived from the Orbitron Bold (weight 700) (SIL OFL 1.1); the full upstream copyright and license are embedded next to the outline data in the standalone script. Source: googlefonts/orbitron-vf, fonts/ttf/Orbitron-Bold.ttf, blob 8bb4383b73d0d105383ecd1f1a0b42617107c2e7. No runtime font download or installation. Long host identifiers or unavailable drawing APIs fall back to the system font. Other text uses system fonts. The original widgets remain separate. Node tests use mocked Scriptable APIs and cannot establish actual iOS typography, fit, refresh or networking behavior.

Run from repository root:

    node --test widget/widget.test.mjs

The same suite is included in Worker CI.
