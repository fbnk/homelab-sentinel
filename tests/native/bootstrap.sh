#!/usr/bin/env bash
set -euo pipefail

# Runs as the ordinary checkout owner. Only pinned, verified archives are
# extracted by root; no writable checkout Python file is executed as root.

if [[ "$UID" -eq 0 ]]; then
  echo "Run this bootstrap without sudo; it elevates only for staging and execution." >&2
  exit 2
fi

MODE="$1"
case "$MODE" in
  rollback|sandbox) ;;
  *) echo "Usage: bash tests/native/bootstrap.sh {rollback|sandbox}" >&2; exit 2 ;;
esac

if [[ "$(hostname -s)" != "test01" ]]; then
  echo "HOLD: this runner is restricted to test01." >&2
  exit 2
fi

for directory in /opt /etc /etc/systemd /etc/systemd/system /run /run/lock; do
  if ! sudo test -d "$directory" || sudo test -L "$directory"; then
    echo "HOLD: unsafe directory path: $directory" >&2
    exit 1
  fi
  owner="$(sudo /usr/bin/stat -c '%u' "$directory")"
  mode="$(sudo /usr/bin/stat -c '%a' "$directory")"
  if [[ "$owner" != "0" ]]; then
    echo "HOLD: unsafe owner on $directory" >&2
    exit 1
  fi
  if (( (8#$mode & 8#022) != 0 )); then
    if [[ "$directory" == "/run/lock" ]] && (( (8#$mode & 8#1000) != 0 )); then
      :
    else
      echo "HOLD: unsafe permissions on $directory" >&2
      exit 1
    fi
  fi
done

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
RUNNER_COMMIT="5f577ae1c7c52b5a631750f80d9e20625de26f34"
RUNNER_TREE="8e197bf52a31c26234a03edea98775b93c6a1b98"
RUNTIME_COMMIT="6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9"
RUNTIME_TREE="f1cdceea1822f53f9a009a726e7b3a1b20b74101"
RUNNER_STAGE="/opt/sentinel-alpha3-native-acceptance-runner"
RUNTIME_STAGE="/opt/sentinel-alpha3-native-acceptance-source"

git -C "$ROOT" cat-file -e "$RUNNER_COMMIT^{commit}"
git -C "$ROOT" cat-file -e "$RUNTIME_COMMIT^{commit}"
test "$(git -C "$ROOT" rev-parse "$RUNNER_COMMIT^{tree}")" = "$RUNNER_TREE"
test "$(git -C "$ROOT" rev-parse "$RUNTIME_COMMIT^{tree}")" = "$RUNTIME_TREE"

verify_blob() {
  local path="$1"
  local expected="$2"
  test "$(git -C "$ROOT" rev-parse "$RUNNER_COMMIT:$path")" = "$expected"
}
verify_blob tests/native/common.py 7335a037b0b40f149f9a03adddccef19aad34350
verify_blob tests/native/rollback_runner.py 4229bf3bd30033cd2df7b43119c2de9572c43668
verify_blob tests/native/sandbox_runner.py a1f2e9eb57b5c698c96537ef10461409c0f7cb70
verify_blob tests/native/README.md 738ddbc2c52582f35dfe491f44cd98772de6f9fa
verify_blob tests/test_native_runners.py 1e057f16f7adad7515dd6c5e430f08cbd40b8031

# Refuse symlinks, executable surprises and non-regular entries in either
# pinned archive. Git tree modes are checked before privileged extraction.
git -C "$ROOT" ls-tree -r "$RUNNER_COMMIT" -- tests/native |
  awk '$1 != "100644" && $1 != "100755" { bad=1 } END { exit bad }'
git -C "$ROOT" ls-tree -r "$RUNTIME_COMMIT" |
  awk '$1 != "100644" && $1 != "100755" { bad=1 } END { exit bad }'

for path in "$RUNNER_STAGE" "$RUNTIME_STAGE"; do
  if sudo test -e "$path" || sudo test -L "$path"; then
    echo "HOLD: pinned staging path already exists: $path" >&2
    exit 1
  fi
done

sudo /usr/bin/install -d -o root -g root -m 0755 "$RUNNER_STAGE" "$RUNTIME_STAGE"

git -C "$ROOT" archive "$RUNNER_COMMIT" tests/native |
  sudo /usr/bin/tar -x --no-same-owner --no-same-permissions --strip-components=2 -C "$RUNNER_STAGE"

git -C "$ROOT" archive "$RUNTIME_COMMIT" |
  sudo /usr/bin/tar -x --no-same-owner --no-same-permissions -C "$RUNTIME_STAGE"

sudo /usr/bin/chown -R root:root "$RUNNER_STAGE" "$RUNTIME_STAGE"
sudo /usr/bin/find "$RUNNER_STAGE" "$RUNTIME_STAGE" -type d -exec /usr/bin/chmod 0755 {} +
sudo /usr/bin/find "$RUNNER_STAGE" "$RUNTIME_STAGE" -type f -exec /usr/bin/chmod 0644 {} +

printf '%s\n%s\n' "$RUNNER_COMMIT" "$RUNNER_TREE" |
  sudo /usr/bin/tee "$RUNNER_STAGE/.native-runner-pin" >/dev/null
printf '%s\n%s\n' "$RUNTIME_COMMIT" "$RUNTIME_TREE" |
  sudo /usr/bin/tee "$RUNTIME_STAGE/.native-runtime-pin" >/dev/null
sudo /usr/bin/chmod 0600 "$RUNNER_STAGE/.native-runner-pin" "$RUNTIME_STAGE/.native-runtime-pin"

case "$MODE" in
  rollback) ENTRY="$RUNNER_STAGE/rollback_runner.py" ;;
  sandbox) ENTRY="$RUNNER_STAGE/sandbox_runner.py" ;;
esac

echo "Pinned runner and runtime staged root-owned; starting $MODE acceptance."
sudo /usr/bin/python3 -I -B "$ENTRY" --confirm-disposable-test01
