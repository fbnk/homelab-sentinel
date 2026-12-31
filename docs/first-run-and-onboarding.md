# First run and optional multi-host onboarding

Start with a local-only snapshot. No Cloudflare account, credential, Docker, second server or privileged helper is needed. The initial supported installation target is **Ubuntu 24.04 LTS with systemd and Python 3.11+**. This guide describes the alpha.2 local installer and v1 status protocol; review the matching release's [installation and lifecycle guide](../deploy/README.md) before performing changes.

## 1. Try it without installing anything

Obtain a reviewed release source tree from the project. Open a terminal at its root as a normal user:

```sh
python3 --version
python3 -B -m sentinel --config deploy/agent.minimal.toml --dry-run --local-only
python3 -B deploy/install.py --host example-host --plan
```

The first command should report Python 3.11 or newer. The collector prints a JSON snapshot (`schema_version: 1`, `host: "example-host"`, metrics, empty optional containers/targets). Some measurements can be `null` when unavailable. The final command lists the proposed paths and ends with `Plan only. No system changes performed.` It does not check the live systemd manager or create files. No services are registered or activated by either command. Do not paste private metric output into issues.

- **Local dry run:** local metrics, no upload or network probes. There is no remote API or push notification built into the Linux collector.
- **Standalone widget demo:** try synthetic single- and multi-host layouts on iOS with no collector or credentials; see [Scriptable demo](../widget/README.md#try-without-any-server).
- **Remote monitoring:** opt in separately to an authenticated HTTPS Worker that receives snapshots; live widgets use a distinct read-only credential. Optional notifications use separate staging configuration and incident state.

If the collector cannot start, confirm Linux, Python version and the working directory. Use a reviewed minimal configuration and an accessible monitored disk path; unavailable optional observations are not evidence of failure. No third-party Python packages are required.

### Check a configuration without collecting anything

On Linux or macOS with Python 3.11+, from the reviewed source directory, run:

```sh
python3 -B -m sentinel --config deploy/agent.minimal.toml --check-config
```

Exit 0 means the supplied TOML file passes the collector's static syntax and configuration policy checks. Exit 2 reports an unreadable file, malformed TOML or a configuration policy error without printing the file path or contents. The check never collects metrics, opens the configured token file, contacts providers or the network, invokes systemd, or creates installation files. It does not validate configured paths, file permissions, credentials, connectivity, or installed units. Use `--dry-run --local-only` on Linux for a separate local collection check. The three modes (`--check-config`, `--dry-run` and `--send`) are mutually exclusive; `--local-only` is only for the dry run.

## 2. Optional managed local-only installation

Only use a clean supported test host, not an existing installation. Before invoking the installer with `sudo`, prepare a reviewed, administrator-controlled copy of the release, for example `/opt/homelab-sentinel-source`. Verify the source files and entire directory ancestry are root-owned, non-symlinked and not group/world writable. Do not run a privileged installer directly from a writable user checkout.

The plan is safe as a normal user. Choose the optional helper **before** fresh installation only if you have reviewed its purpose and risk. `--with-helper` with `--plan` shows the additional inactive helper service/timer; include it in `--install` only when intentionally provisioning those units. The helper is not needed for this baseline and grants root-equivalent Docker access when configured. It does not automatically enable a provider.

From the reviewed, root-controlled source staging directory, the following is an explicit **system-changing** fresh installation (choose a unique, non-secret host identifier):

```sh
cd /opt/homelab-sentinel-source
sudo /usr/bin/python3 -I -B deploy/install.py --host example-host --install
systemctl show homelab-sentinel-oss.service homelab-sentinel-oss.timer \
  -p Id -p ActiveState -p UnitFileState -p DropInPaths
```

Installation creates separate OSS paths, verifies units and reloads systemd. The service should be `inactive/static`, the timer `inactive/disabled`, and no unexpected drop-ins should appear. **Nothing is started or enabled automatically.** If the installer refuses a collision or ownership check, stop and inspect the cause; do not delete unrelated units or configuration to bypass it.

If you explicitly choose to run a one-shot local service after reviewing the effective units, use:

```sh
sudo systemctl start homelab-sentinel-oss.service
systemctl show homelab-sentinel-oss.service -p Result -p ExecMainStatus -p ActiveState
```

Expect `Result=success`, `ExecMainStatus=0` and `inactive` after the one-shot run. Its stdout snapshot is intentionally discarded; use the unprivileged dry run above to inspect metrics. Only enable the timer later as a separate decision (`sudo systemctl enable --now homelab-sentinel-oss.timer`); this makes collection recurring and enabled at boot. Stop and disable it with `sudo systemctl disable --now homelab-sentinel-oss.timer` when finished testing. Do not use another application's unit names.

The alpha.2 installer refuses an occupied configuration directory, does not migrate layouts or add helper units to an existing installation, and retains configuration and credentials on managed uninstall. Normal rollback is best-effort, not crash-durable. Use the matching release's [managed lifecycle instructions](../deploy/README.md#managed-uninstall); do not remove retained configuration merely to make a plan pass.

## 3. Optional authenticated status setup

Create a separate **status-only staging Worker**, with a dedicated KV namespace (default) or dedicated experimental D1 database as described in the [Worker setup](../worker/README.md#setup-separate-staging-resources-only). Select exactly one backend and review the specific account, Worker name, environment, HTTPS origin and storage binding before any remote changes. Leave notifications disabled and `DNS_HOSTS = "[]"` for the first run. No deployment occurs during local preparation.

The Worker expects:

- `READ_TOKEN`: one independent 32-byte random value represented by exactly 64 lowercase hexadecimal characters; only for the authenticated status client/widget.
- `WRITE_TOKENS`: a **JSON object serialized as a secret string**, mapping 1–32 host identifiers to independent tokens of the same format. Every value must be distinct from every other value and from `READ_TOKEN`. Use a trusted password manager or secure random generator; do not use example/placeholding values as real credentials.
- Host identifiers are case-sensitive, 1–63 ASCII characters, first letter/digit, remaining characters letters, digits, dot, underscore or hyphen. The collector's `agent.name` must match the key exactly. Each host gets only its own write token; never copy the read token to a collector or write tokens to the widget.

When **adding a host to an existing staging Worker**, first perform an authenticated `GET /v1/status` and record **all** current `hosts` keys (even unknown or stale hosts). Verify this list against your saved credential inventory. Retrieve the exact existing read and write token values from your trusted local credential store. Keep them unchanged, generate a distinct token for the new host, and submit the complete mapping, not just the new member. The Worker secret is a replacement string, not an incremental merge. If you cannot recover any existing token or prove complete membership, stop; rotation or host removal is separate work. Do not silently change DNS-group membership or reset alert incident state. If alerts were previously enabled, disable them before membership changes and resolve the documented [state-signature limitation](../worker/README.md#optional-scheduled-notifications) before re-enabling them.

### Prepare validated secrets locally (no network)

Rather than hand-assembling JSON in the dashboard, save the following as `prepare-worker-secrets.py` outside the repository. Run `python3 -B /path/to/prepare-worker-secrets.py` in a private interactive terminal, not through a heredoc or pipe. The existing values are entered unchanged; tokens are never printed, logged, passed on a command line or stored in an environment variable. The script refuses invalid hosts, duplicate hosts/tokens and visible-input fallback, then writes a temporary mode-0600 file within a private mode-0700 directory. Keep that file out of Git, backups and synchronized folders.

```python
import getpass
import json
import os
import re
import sys
import tempfile
import warnings
from pathlib import Path

HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}")
TOKEN = re.compile(r"[a-f0-9]{64}")


def hidden(label):
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        value = getpass.getpass(label)
    if not TOKEN.fullmatch(value):
        raise ValueError("Invalid token format")
    return value


def prepare():
    if not sys.stdin.isatty():
        raise ValueError("Interactive terminal required")
    mode = input("New Worker or extend existing (new/extend): ").strip()
    if mode not in ("new", "extend"):
        raise ValueError("Invalid mode")
    old = input("All existing host IDs, space-separated: ").split() if mode == "extend" else []
    new = input("New host IDs, space-separated: ").split()
    hosts = old + new
    if ((mode == "extend" and not old) or not new or not 1 <= len(hosts) <= 32
            or len(set(hosts)) != len(hosts) or not all(HOST.fullmatch(h) for h in hosts)):
        raise ValueError("Invalid or duplicate hosts")
    read = hidden("READ_TOKEN (existing unchanged, or new): ")
    tokens = {}
    for host in old:
        value = hidden(f"Existing write token for {host} (unchanged): ")
        if value != hidden(f"Confirm existing write token for {host}: "):
            raise ValueError("Existing token entries do not match")
        tokens[host] = value
    for host in new:
        tokens[host] = hidden(f"New write token for {host}: ")
    if len(set([read, *tokens.values()])) != len(hosts) + 1:
        raise ValueError("Read/write tokens must be independent")
    # Wrangler secret bulk accepts a map of secret names to string values.
    # WRITE_TOKENS is a serialized JSON string, not a nested object.
    payload = {"WRITE_TOKENS": json.dumps(tokens, separators=(",", ":"))}
    if mode == "new":
        payload["READ_TOKEN"] = read
    os.umask(0o077)
    directory = Path(tempfile.mkdtemp(prefix="sentinel-secrets-"))
    out = directory / "secrets.json"
    try:
        with out.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, separators=(",", ":"))
    except (OSError, ValueError):
        out.unlink(missing_ok=True)
        directory.rmdir()
        raise
    print("Validated hosts:", ", ".join(hosts))
    print("Private secret-bulk file:", out)
    print("No upload or deployment performed.")


if __name__ == "__main__":
    try:
        prepare()
    except (ValueError, OSError, EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        raise SystemExit("Preparation refused or failed; no upload performed. Check inputs safely.")
```

The output path is not a request to display the file. The file contains plaintext secrets; never print or attach it. Compare the printed names to the complete expected membership. In `extend` mode the file contains only `WRITE_TOKENS`, so it does not replace `READ_TOKEN`; all existing registered write values must have been supplied unchanged. The script verifies format and distinctness locally; it cannot prove that the typed values are the ones deployed remotely.

### Explicit remote configuration and readback

After verifying the target staging configuration and credentials, an operator may use the official [Wrangler versioned secret workflow](https://developers.cloudflare.com/workers/wrangler/commands/workers/#versions-secret-bulk). `wrangler versions secret bulk <private-file> --config <reviewed-staging-wrangler.toml>` creates a new Worker version; explicitly select the intended environment if applicable. This is a separate authorized remote change. Review the created version and use the separately documented deployment operation only after approval. Ordinary `wrangler secret put` deploys a new version immediately; do not run it accidentally. Never place either secret in `vars`, Git, command arguments, screenshots or shell history. Remove the temporary secret file and its dedicated directory when configuration and readback are complete; deleting a file is not guaranteed secure erase. Retain the original token values only in the trusted credential store.

Verify the actual deployed HTTPS endpoint with your read token, before changing any collector. Use a trusted status client that validates TLS and does not redirect or forward bearer credentials to proxies. Here is a read-only summary checker, save separately outside the repository as `status-check.py`; run `python3 -B /path/to/status-check.py https://your-worker.example.invalid` with the actual reviewed origin. It prints only host identifiers/states. No endpoint is contacted until you intentionally run it:

```python
import getpass
import json
import re
import sys
import urllib.request as request
import warnings

if (len(sys.argv) != 2 or not sys.stdin.isatty()
        or not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?", sys.argv[1])):
    raise SystemExit("Use a reviewed HTTPS origin and an interactive terminal")


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


try:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        token = getpass.getpass("READ_TOKEN (hidden): ")
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ValueError("Invalid token")
    opener = request.build_opener(request.ProxyHandler({}), NoRedirect())
    req = request.Request(sys.argv[1].rstrip("/") + "/v1/status",
                          headers={"Authorization": "Bearer " + token})
    with opener.open(req, timeout=15) as result:
        if result.status != 200:
            raise ValueError("Unexpected HTTP status")
        raw = result.read(3_145_729)
    if len(raw) > 3_145_728:
        raise ValueError("Response too large")
    data = json.loads(raw)
    hosts = data["hosts"]
    if (type(data["schema_version"]) is not int or data["schema_version"] != 1
            or not isinstance(hosts, dict) or not 1 <= len(hosts) <= 32
            or not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}", h)
                       and isinstance(row, dict) and row.get("state") in ("fresh", "stale", "unknown")
                       for h, row in hosts.items())):
        raise ValueError("Unexpected status view")
    print("HTTP 200; configured hosts:", len(hosts))
    for name in sorted(hosts):
        print(name, hosts[name]["state"])
except (OSError, ValueError, TypeError, KeyError, EOFError, getpass.GetPassWarning):
    raise SystemExit("Status check failed; verify origin, TLS, credentials and Worker configuration.")
```

The deployed status view should include every original host plus each newly registered one (initially `unknown` before upload). On an existing staging Worker, verify previously functioning hosts still accept heartbeats and become/remain `fresh`; GET alone does not prove a write credential stayed unchanged. If old membership is missing, status returns 503, or previous uploads fail, stop; compare the reviewed target/secret map and restore the prior known-good configuration as needed. Do not drop a valid old token or rotate the read token just to get a successful status response.

## 4. Connect each fresh minimal collector explicitly

Use an inactive fresh minimal installation from section 2. If you started a timer, stop and disable it first; stop any installed optional helper units as documented. Verify the origin and ensure the installed configuration is unchanged. From the reviewed root-controlled source:

```sh
sudo /usr/bin/python3 -I -B deploy/install.py --host example-host \
  --configure-upload --origin https://your-worker.example.invalid
```

Replace `example-host` and the origin with this host's registered identifier and actual staging HTTPS origin. Enter only this host's write token at the hidden interactive prompt. The installer stores it as root-only mode 0600, prepares the systemd credential path and explicit upload drop-in, and leaves collector/timer stopped. It does not perform an upload. Existing credentials, customized configs or unexpected drop-ins are refused by this path; follow the [reviewed deployment guide](../deploy/README.md#optional-remote-upload) rather than bypassing those checks. The stored source credential is plaintext protected by permissions; `LoadCredential` is not encryption.

After reviewing the effective service, a deliberate one-shot `sudo systemctl start homelab-sentinel-oss.service` should log `Status snapshot accepted` and exit successfully. Read back the status endpoint using the separate read token; this specific registered host should be `fresh`. Repeat for each new host using only its own credential. Confirm previous hosts remain present. Before choosing recurring upload or live widgets, verify the negative auth cases in an isolated test (wrong/missing read token, another host's write token rejected), and check storage capacity. The widget setup uses the read token in Keychain; no write credential is needed.

A 401 indicates a rejected credential (check host identity and token role); 400 points to a bad/stale/out-of-window snapshot, 409 a non-newer timestamp, and 503 storage/server configuration or temporary failure. Confirm system clock, TLS trust and connectivity; do not disable certificate validation, expose tokens or change a production namespace. The uploader may report some transport failures with a CLI-error exit code in alpha.2. No deployment, network test or automatic recurring timer is included in the offline quick start.

## Verification scope

The alpha.2 installation guide records real Ubuntu 24.04 fresh local installation and managed lifecycle tests. For this onboarding text, the commands that do not require systemd/root were tested against the pinned source with a local Linux/Python fixture, and the secret preparation/readback examples with synthetic inputs and mocked transport. A clean supported Ubuntu systemd run of these exact instructions and any new remote onboarding exercise remain explicit acceptance gates. Do not infer cloud deployment, live alert delivery or automatic iOS refresh timing from these offline checks.
