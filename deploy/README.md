# Installation and hardening (0.1.0-alpha.3)

Start with one Linux server. No Docker, second server, cloud account or notification service is required for the local-only collector. For remote status and widgets, use a separately configured HTTPS Worker. This directory contains reviewable templates and an explicit fresh local-only installer. Do not install over an existing Sentinel deployment.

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

The output is a local snapshot. Do not publish private metric data. The local-only service template runs the same command with a dynamic, unprivileged user, no Internet address families, a private network namespace, no ambient capabilities and a read-only system filesystem. The base service also protects the clock and hostname, hides other users' processes while retaining system-wide proc metrics, denies writable executable memory transitions and restricts system call architectures to native. Optional providers must be checked for compatibility with these restrictions. Snapshot stdout is discarded in the service to avoid persistent copies in journald; inspect the manual dry run for values. The timer starts after activation and runs again three minutes after each completed invocation, with a five-second accuracy window. A 90-second service timeout bounds a stuck collection.

The service masks the usual system Docker, containerd and Podman socket paths. This is defense in depth, not a complete sandbox against every possible local socket or kernel vulnerability. Home directories are inaccessible; choose a monitored disk path accessible to the service. Additional providers may need explicit permissions and separate isolation review.

## Optional remote upload

Follow ../worker/README.md to create a dedicated preview Worker and per-host write token. Configure [transport] in agent.toml with enabled = true, the Worker HTTPS origin and token_file = "/run/credentials/homelab-sentinel-oss.service/write_token". Keep the original write token in the root-only source file above; never put it in a command argument, environment variable, Git or the TOML file. The optional drop-in uses systemd LoadCredential to supply the service-readable credential copy, replaces the local-only command with explicit --send, and permits network access. The network-online target is not a guarantee of internet connectivity.

With `--send`, exit 0 and `Status snapshot accepted` mean the API returned HTTP 204. A network/TLS failure, HTTP rejection, or unexpected response returns exit 1 with a short message on stderr, not command-line usage. HTTP rejections include only the status code, not the response body. Invalid arguments or configuration still return exit 2. A failed upload is not retried within that invocation; an enabled timer schedules another run normally.

Remote mode can contact configured network probes as well as the Worker; it is not an egress allowlist. It allows AF_NETLINK for host interface observation via ip; local-only mode deliberately reports configured host VIP status as unknown. No inbound service is added. Only enable the optional drop-in after reviewing the data sent. The read token belongs on the widget device, not on the collector.

For an unchanged fresh minimal local installation, the installer also provides explicit --configure-upload with --host and --origin. Run from a reviewed root-controlled source staging directory with an interactive terminal. If intentionally changing the host identifier, supply --previous-host with the original identifier. All installed collector and optional helper units must be inactive, timers disabled and services static; effective unit fragments, drop-ins and the managed inventory (if present) must match the reviewed local layout. These checks are repeated after the hidden token prompt. Exclude concurrent administrator changes. Existing tokens, drop-ins and customized configuration are refused. The write token is entered with echo disabled (no fallback to visible input), saved root-only with mode 0600 and never included in the config, command line or logs. systemd receives only the credential path. Configuration is atomically replaced, units verified, and systemd reloaded; no service is started and no upload is attempted. On a normal failure the original config is restored and newly created files removed on a best-effort basis. The source credential is plaintext at rest, protected by file permissions; LoadCredential is not encryption. On Ubuntu systemd 255, the dynamic-user credential may be a root-owned 0440 file with a POSIX ACL. The transport reader accepts this only at the fixed installed service credential path, with matching CREDENTIALS_DIRECTORY, root-owned non-writable parent directories and the ACL present. Ordinary token files retain the strict owner-only policy. Actual network transport must still be tested separately.

## Installer plan and fresh installation

From the repository root, on macOS or Linux:

    python3 deploy/install.py --host example-host --plan

The plan lists intended paths only. It does not check the live systemd manager, create files, use credentials or contact the network. The host identifier must match the eventual Worker configuration if remote upload is added later.

The separate --install mode is intentionally not an automatic start. It requires a running Linux systemd manager, root, Python 3.11+ and a reviewed, administrator-controlled copy of the source tree (including its parent directories). Do not invoke an installer with sudo directly from a writable user checkout. The installer refuses existing destination directories, unit definitions, conflicting drop-ins and enablement links found in the manager's unit search paths. It writes new files exclusively, verifies units with systemd-analyze, and reloads the manager. It does not start or enable either unit, configure secrets or turn on networking. Existing installations are not upgraded.

On a normal installation error, the installer attempts to remove only paths it created during that run. It cannot guarantee recovery after power loss, SIGKILL or concurrent administrator changes. Inspect any rollback warning before retrying. Do not remove unrelated units or configuration to bypass collision checks. Global/prefix-wide drop-ins are deliberately rejected until their effects can be reviewed. Root installation and subsequent one-shot and recurring service activation have been exercised on Ubuntu 24.04 with systemd 255.

## Optional privileged helper (development preview)

The separate homelab-sentinel-oss-helper.service and .timer templates are not installed by the default installer. For a fresh installation, explicitly add --with-helper to --plan or --install to include both inactive units. This does not enable any provider or start a service. Enable only if the helper container provider or DNS/recovery observations are explicitly configured. The helper uses the same root-controlled agent.toml, requires root and the fixed /run/homelab-sentinel-oss output directory (owner UID 0), and refuses symlinked or writable configuration ancestry. Installed recovery state directories must also have root-controlled, non-symlinked ancestry and be outside protected home directories. Existing manual helper invocations remain available.

Recovery monitor status compatibility and upgrade ordering are documented in [recovery monitor disabled-state semantics](../docs/recovery-monitor-disabled.md). Alpha.2 helper snapshots with `monitor_status: unknown` remain conservative until the helper publishes a fresh snapshot; they are not normalized into a healthy/disabled observation.

The helper runs one-shot with a separate 45-second completion-relative timer, five-second accuracy and 90-second service timeout. RuntimeDirectory is root-owned 0755 and preserved between invocations; snapshots are atomically published 0644. These snapshots are readable by local users, contain configured identifiers/statuses, and must not contain secrets. A stale snapshot is not reported as healthy; long helper executions can exceed the default 120-second freshness window. The collector does not depend on the helper and retains its Docker socket restrictions.

The helper has a read-only system filesystem, no Linux capabilities, private network, Unix sockets only, protected home directories and masked source write-token/collector credential paths. It never uploads. The Docker socket remains intentionally accessible to the helper: access to the Docker daemon is effectively root-equivalent and these systemd restrictions do not constrain actions the daemon can perform on its behalf. Do not treat this as a Docker API authorization boundary. Fixed read-only commands in reviewed helper code are essential. Prefer cAdvisor when it meets your needs without local privileged Docker access. DNS/recovery providers and the Docker CLI require actual target compatibility testing.

Before installing optional units, verify the runtime directory is absent or exclusively managed by this helper, the source and installed package are reviewed/root-controlled, and there are no unit, drop-in or enablement collisions. Do not reuse another application's runtime directory. Fresh optional helper provisioning is implemented but remains explicitly opt-in. No helper unit is automatically started or enabled. Adding helper units to an existing installation remains pending.

## Managed installation inventory

Fresh installations record a schema-versioned SHA-256 inventory at /opt/homelab-sentinel-oss/install-manifest.json. It covers the installed Python modules, exact collector units and optional helper units. Upload setup adds the managed upload drop-in to the inventory as part of the same rollback scope. Configuration and source credentials are deliberately excluded; neither their content nor their hashes are stored in the inventory.

The inventory parser accepts only canonical managed paths and valid digests, requires the core module/unit set and a complete helper unit pair, and rejects duplicate keys, arbitrary paths and traversal. The inventory verification routine checks trusted root-owned file ancestry and content hashes and rejects unexpected package entries. This is a local integrity and ownership aid, not a signed release manifest or proof against a compromised root account.

Existing installations without an inventory are not silently adopted. From a reviewed root-controlled source tree matching all installed managed files exactly, use --adopt --host example-host. Explicitly add --with-helper and/or --with-upload when these units/drop-in already exist. Adoption verifies the existing host identifier, transport selection, source credential permissions (without reading its contents), exact package contents and trusted file ancestry. The manager must report the expected loaded fragments and drop-ins, no pending reload, all installed units inactive, timers disabled and services static. Other reserved unit definitions, inherited drop-ins and activation links are refused. Adoption only creates the manifest; configuration, credential, service state and runtime snapshots remain unchanged. It does not repair or upgrade mismatched installations. Exclude concurrent administrator changes. Manifest-based uninstall is described below.

## Managed updates

From a reviewed root-controlled source tree, run deploy/install.py --update --host example-host after manually stopping both collector/helper services and timers and disabling any enabled timers. The updater verifies the existing inventory, effective unit definitions and trusted paths; any modified managed file or unexpected drop-in is refused. It validates the existing configuration using the reviewed candidate config parser, without running a collection or reading the write token. The original host, optional helper/remote selection and user files are preserved.

This initial updater supports identical managed path sets only. It replaces only changed files atomically, verifies the units, reloads systemd, checks effective stopped units again and commits the new inventory last. A normal failure triggers best-effort rollback of changed files and a manager reload if needed. No service is started or enabled. If no file has changed, no write or manager reload is performed. The rollback is not crash-durable and does not guarantee recovery after power loss, SIGKILL or concurrent administrator changes. Keep an independent reviewed backup. Layout migrations and adding helper units to existing installations are separate work.

## Managed uninstall

From a reviewed root-controlled source tree, manually stop all installed Sentinel OSS services and timers and disable the timers if enabled. First run deploy/install.py --uninstall-plan --host example-host. This performs live preflight and lists the exact paths to be removed without modifying anything. Then explicitly use --uninstall with the same host if the plan is correct.

Uninstall checks the managed inventory, stopped/static/disabled unit state and effective fragments/drop-ins. It refuses modified managed files, unknown entries in the application, upload drop-in or helper runtime directories, unexpected ownership/modes and mounted removal directories. It removes only the managed files, manifest, known helper snapshots (containers.json and health.json, when the helper is installed), and their now-empty dedicated directories. No recursive deletion is used. It reloads systemd and checks that the reserved units are absent. Normal failures trigger best-effort restoration of removed files/directories and a manager reload if needed. This is not a crash-durable transaction; keep a reviewed backup and exclude concurrent administrator changes.

The entire /etc/homelab-sentinel-oss directory is retained, including agent.toml, write-token and any additional user files. Cloudflare resources, remote snapshots, journal history and external monitoring are not removed. The token remains valid remotely until independently revoked or rotated. Fresh install deliberately refuses existing configuration directories. Use the explicit reinstall mode below for a supported retained configuration; full purge is not implemented. Do not remove unrelated services or data.

## Configuration-preserving reinstall

After a successful managed uninstall, keep the retained configuration directory in place. Reinstall requires effective UID and GID 0. From a reviewed root-controlled source staging directory, first run:

    /usr/bin/python3 -I -B deploy/install.py --host example-host --reinstall-plan

Then use `--reinstall` instead of `--reinstall-plan` to create the reviewed managed files and a new inventory. Use exactly the retained host identifier. For a previously configured managed HTTPS upload, explicitly add `--with-upload` to both commands; use `--with-helper` when the prior installation included the optional helper units. Upload selection must match the validated retained transport setting, including the fixed systemd credential path. Local-only reinstall requires no existing source write-token. Helper-backed settings require the explicit helper selection and the installed helper's configuration policy. Without the old inventory (removed by uninstall), the installer cannot reconstruct previous optional helper membership when the configuration does not require the helper, or independently prove the prior managed file set. The administrator must select the previously used layout; this is not a layout migration or repair tool.

Reinstall requires the complete old managed application, all reserved units, effective drop-ins, activation links and helper runtime directory to be absent. It refuses any residual application directory (including an old or malformed inventory), collisions or unexpected systemd manager state. The retained configuration directory must be root:root 0755 with trusted non-symlink ancestry; agent.toml must be a regular, single-link root:root 0644 file. Managed upload additionally requires a regular, single-link root:root 0600 source write-token with valid bounded hexadecimal contents. Existing configuration and token bytes are never rewritten, normalized, copied to another file or printed. Additional files in the retained directory are untouched. The reviewed candidate's actual CLI and runtime dependencies are imported without running the collector, and its parser validates the retained configuration using a temporary code-only staging directory under /opt, removed on normal completion/failure. Validation details are suppressed to avoid exposing malformed user input. The plan performs live read-only manager checks and does not create managed paths; the operation repeats preflight.

Installation creates new managed files only, restores the reviewed upload drop-in when explicitly selected, verifies the type, root ownership and exact modes (directories 0755, files 0644), verifies the unit definitions, reloads systemd and checks that the effective units remain stopped/static/disabled. Created path ownership, types and modes are rechecked before success. No service is started or enabled and no collection or upload is attempted. On ordinary failure only paths created by this invocation are rolled back; the retained directory is not changed. As with other installer operations, exclude concurrent administrator changes, inspect any rollback warning and keep an independent backup. Sudden interruption or power loss can leave partial managed paths or temporary validation files; no automatic recovery, crash durability or purge is implemented. Offline lifecycle tests use temporary paths and a simulated systemd manager. Actual target reinstall and provider operation remain separate acceptance checks.

## Acceptance gates

- Verify units and effective drop-ins on the target distribution, including credential ownership/mode and root-controlled paths.
- Run a one-shot local baseline, confirm non-root execution and isolation, then exercise actual timer recurrence.
- Test the optional upload mode against a separate synthetic or isolated staging host and credentials; never modify production.
- Verify stop, uninstall, configuration-preserving reinstall and rollback behavior; preserve existing configuration and unrelated services.
- Review the privileged helper separately. Optional helper templates exist but are not installed by the default installer; validate each provider separately.

Target acceptance across dev7 candidates: fresh minimal installation, local and HTTPS timer runs, managed systemd credentials, sandbox probes, optional helper publication and consumption, helper timer recurrence, baseline DNS/recovery observations, adoption, update, no-op update, post-update HTTPS upload, uninstall and independent configuration/credential preservation all passed on Ubuntu 24.04. Rollback failure cases have offline coverage only. Integrated fresh helper installation, local one-shot, transient VIP isolation/network-mode probes and final installed HTTPS upload also passed on the final candidate. Final uninstall and restoration of the retained original configuration/credential passed. Full watchdog/sync coverage, actual redundant DNS operation under the final sandbox and other Linux distributions remain unverified. Do not enable the timer from this document alone.
