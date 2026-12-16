# Homelab Sentinel for Scriptable (dev6 preview)

A standalone read-only iOS widget for the Sentinel v1 status API. One host is enough. Multiple hosts and DNS redundancy are optional.

## Try without any server

1. Install Scriptable on the iPhone or iPad.
2. Create a new script named Homelab Sentinel OSS Preview. Copy the entire Homelab-Sentinel.js file into it. Do not replace an existing Sentinel script.
3. Run it inside Scriptable, choose Demo · Single host or Demo · Multi host, then Large, Medium or Small. The demo is labeled DEMO, uses synthetic data and needs neither network access nor credentials.

## Connect

Run the script again and choose Configure connection. Enter the HTTPS origin of your own v1 Worker (no path), its dedicated 64-character lowercase hex READ_TOKEN, a host accent color (#RRGGBB), and en or de. The script verifies the read-only API before storing the settings together in a dedicated Scriptable Keychain entry. It never uses write credentials. It rejects redirects and keeps certificate verification enabled. Never paste credentials into source code, a public issue or screenshots.

Choose Live preview to inspect the data. To place it on the home screen, add a Scriptable widget and select your new script. An optional widget parameter equal to a host identifier selects that host. Without a parameter, small displays the first host, medium/large display at most two hosts (remaining hosts are counted). A single-host selection uses the full single-host design. Remove saved connection deletes only this OSS widget's configuration.

## Display semantics

The bottom-right clock shows the time of the last successful API response (local device time), not the collector heartbeat timestamp. The snapshot age is shown separately. Demo mode displays its synthetic response time.

- CPU/RAM display current values alongside independent, locally scaled 24-hour history; missing values are gaps, missing history is not fabricated. SSD is storage usage.
- Fresh heartbeat is not proof of service health; reported failed checks are flagged and unknown checks are not green. Stale snapshots retain their last readings with subdued colors and a stale label. A failed API fetch does not display a cached healthy state.
- The large single-host view lists up to eight container/target checks (failures first) and a count of the remainder; the target and container counters count reported checks, not necessarily running containers across the whole system.
- Optional DNS redundancy and recovery information appear when present and supported by the selected layout.
- Refresh is requested after five minutes, not guaranteed by iOS. Use Pushover for timely alarms.

## Preview limitations

The first host accent is configurable; the second defaults to amber. Per-host customization, hardware labels and custom service aliases are not yet exposed. English is the default, with German display labels as an option; setup menus remain English. Host wordmarks use local vector outlines derived from the default regular instance of Orbitron (SIL OFL 1.1); the full upstream copyright and license are embedded next to the outline data in the standalone script. Source: google/fonts, ofl/orbitron/Orbitron[wght].ttf, blob 1fc54ce7116a6ec549f37358466bcc92f9a72c33. No runtime font download or installation. Long host identifiers or unavailable drawing APIs fall back to the system font. Other text uses system fonts. The original widgets remain separate. Node tests use mocked Scriptable APIs and cannot establish actual iOS typography, fit, refresh or networking behavior.

Run from repository root:

    node --test widget/widget.test.mjs

The same suite is included in Worker CI.
