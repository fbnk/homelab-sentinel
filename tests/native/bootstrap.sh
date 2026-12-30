#!/usr/bin/env bash
set -euo pipefail
[[ "$UID" -ne 0 ]] || { echo "Run without sudo." >&2; exit 2; }
[[ "$(uname -s)" == Linux && "$(hostname -s)" == test01 ]] || { echo "HOLD: expected Linux test01." >&2; exit 2; }
[[ "$(cat /proc/1/comm)" == systemd ]] || { echo "HOLD: systemd must be PID 1." >&2; exit 2; }
MODE="${1:-}"
case "$MODE" in rollback|sandbox) ;; *) echo "Usage: bash tests/native/bootstrap.sh {rollback|sandbox}" >&2; exit 2;; esac
printf 'Disposable test01 only. Type TEST01-NATIVE-ACCEPTANCE to continue: '
read -r CONSENT
[[ "$CONSENT" == TEST01-NATIVE-ACCEPTANCE ]] || { echo "HOLD: consent not given."; exit 2; }

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
RUNNER_COMMIT="319cdbcee53bee0eebe5f2963b350711631783c0"
RUNNER_TREE="e14facf32342b9760b51bfdf0b50f2eaa529baa4"
RUNTIME_COMMIT="6acfd6416ccff1efa07c1a0f925ca6584a8d5cf9"
RUNTIME_TREE="f1cdceea1822f53f9a009a726e7b3a1b20b74101"
RUNNER_STAGE="/opt/sentinel-alpha3-native-acceptance-runner"
RUNTIME_STAGE="/opt/sentinel-alpha3-native-acceptance-source"
LOCK="/run/lock/homelab-sentinel-native-acceptance.lock"

sudo -v
[[ "$(sudo /usr/bin/id -u)" == 0 && "$(sudo /usr/bin/id -g)" == 0 ]] || { echo "HOLD: privileged staging identity is not root:root." >&2; exit 1; }
for directory in /opt /etc /etc/systemd /etc/systemd/system /run /run/systemd /run/systemd/system /run/lock /tmp; do
  sudo test -d "$directory" && ! sudo test -L "$directory" || { echo "HOLD: unsafe parent $directory" >&2; exit 1; }
  [[ "$(sudo /usr/bin/stat -c '%u' "$directory")" == 0 ]] || { echo "HOLD: non-root parent $directory" >&2; exit 1; }
  mode="$(sudo /usr/bin/stat -c '%a' "$directory")"
  if (( (8#$mode & 8#022) != 0 )); then
    if [[ "$directory" == /run/lock || "$directory" == /tmp ]] && (( (8#$mode & 8#1000) != 0 )); then :;
    else echo "HOLD: writable parent $directory" >&2; exit 1; fi
  fi
done
for directory in /etc/systemd /etc/systemd/system /run/systemd /run/systemd/system; do
  mount_target="$(/usr/bin/findmnt -n -o TARGET --target "$directory")"
  [[ "$mount_target" != "$directory" ]] || { echo "HOLD: unexpected mountpoint $directory" >&2; exit 1; }
done
if sudo test -L "$LOCK"; then echo "HOLD: lock symlink." >&2; exit 1; fi
if sudo test -e "$LOCK"; then
  [[ "$(sudo /usr/bin/stat -c '%u:%g:%h:%a:%F' "$LOCK")" == "0:0:1:600:regular file" ]] || { echo "HOLD: unsafe lock metadata." >&2; exit 1; }
fi
sudo /usr/bin/flock --no-fork -n "$LOCK" /usr/bin/sleep 86400 &
LOCK_PID=$!
cleanup_lock() { sudo /usr/bin/kill "$LOCK_PID" 2>/dev/null || true; wait "$LOCK_PID" 2>/dev/null || true; }
trap cleanup_lock EXIT
sleep 0.2
sudo /usr/bin/kill -0 "$LOCK_PID" 2>/dev/null || { echo "HOLD: lock busy." >&2; exit 1; }
sudo test -f "$LOCK" && ! sudo test -L "$LOCK"
[[ "$(sudo /usr/bin/stat -c '%u:%h:%F' "$LOCK")" == "0:1:regular file" ]] || { echo "HOLD: lock identity changed." >&2; exit 1; }
sudo /usr/bin/chmod 0600 "$LOCK"

git -C "$ROOT" cat-file -e "$RUNNER_COMMIT^{commit}"
git -C "$ROOT" cat-file -e "$RUNTIME_COMMIT^{commit}"
[[ "$(git -C "$ROOT" rev-parse "$RUNNER_COMMIT^{tree}")" == "$RUNNER_TREE" ]]
[[ "$(git -C "$ROOT" rev-parse "$RUNTIME_COMMIT^{tree}")" == "$RUNTIME_TREE" ]]
for path in "$RUNNER_STAGE" "$RUNTIME_STAGE"; do
  if sudo test -e "$path" || sudo test -L "$path"; then echo "HOLD: stage exists, preserving: $path" >&2; exit 1; fi
done
sudo /usr/bin/mkdir -m 0755 -- "$RUNNER_STAGE"
sudo /usr/bin/mkdir -m 0755 -- "$RUNTIME_STAGE"

stage_tree() {
  local commit="$1" prefix="$2" destination="$3" manifest_name="$4"
  local record meta path mode type sha size rel target parent actual
  local manifest="COMMIT\t$commit\n"
  if [[ "$prefix" == "." ]]; then manifest+="TREE\t$RUNTIME_TREE\n"; else manifest+="TREE\t$RUNNER_TREE\n"; fi
  local count=0 total=0
  while IFS= read -r -d '' record; do
    meta="${record%%$'\t'*}"
    path="${record#*$'\t'}"
    read -r mode type sha <<< "$meta"
    [[ "$type" == blob && ( "$mode" == 100644 || "$mode" == 100755 ) ]] || { echo "HOLD: non-regular Git entry." >&2; return 1; }
    [[ "$path" != /* && "$path" != *$'\n'* && "$path" != *$'\t'* && "$path" != *'\\'* ]] || { echo "HOLD: non-canonical Git path." >&2; return 1; }
    [[ "/$path/" != *"/../"* && "/$path/" != *"/./"* ]] || { echo "HOLD: traversal path." >&2; return 1; }
    if [[ "$prefix" != "." ]]; then
      [[ "$path" == "$prefix/"* ]] || continue
      rel="${path#"$prefix/"}"
      case "$rel" in common.py|rollback_runner.py|sandbox_runner.py) ;; *) continue;; esac
    else
      case "$path" in
        deploy/install.py|deploy/systemd/homelab-sentinel-oss.service|deploy/systemd/homelab-sentinel-oss.timer|deploy/systemd/homelab-sentinel-oss-helper.service|deploy/systemd/homelab-sentinel-oss-helper.timer|deploy/systemd/upload.conf.example|sentinel/*.py) ;;
        *) continue;;
      esac
      rel="$path"
    fi
    size="$(git -C "$ROOT" cat-file -s "$sha")"
    (( size <= 4194304 )) || { echo "HOLD: oversized blob." >&2; return 1; }
    total=$((total + size)); count=$((count + 1))
    (( total <= 33554432 && count <= 160 )) || { echo "HOLD: staging budget exceeded." >&2; return 1; }
    target="$destination/$rel"; parent="$(dirname "$target")"
    [[ "$parent" == "$destination" ]] || sudo /usr/bin/mkdir -p -m 0755 -- "$parent"
    git -C "$ROOT" cat-file blob "$sha" | sudo /usr/bin/python3 -I -c '
import os, sys
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
with os.fdopen(fd, "wb") as output:
    while True:
        chunk = sys.stdin.buffer.read(65536)
        if not chunk:
            break
        output.write(chunk)
    output.flush()
    os.fsync(output.fileno())
' "$target"
    sudo /usr/bin/chmod 0644 -- "$target"
    actual="$(git hash-object "$target")"
    [[ "$actual" == "$sha" ]] || { echo "HOLD: staged blob mismatch." >&2; return 1; }
    [[ "$(sudo /usr/bin/stat -c '%u:%g:%h:%a:%F' "$target")" == "0:0:1:644:regular file" ]] || { echo "HOLD: staged file metadata mismatch." >&2; return 1; }
    manifest+="FILE\t$rel\t$sha\t$size\n"
  done < <(git -C "$ROOT" ls-tree -r -z --full-tree "$commit")
  if [[ "$prefix" == "." ]]; then (( count == 16 )) || { echo "HOLD: runtime manifest incomplete." >&2; return 1; }; else (( count == 3 )) || { echo "HOLD: runner manifest incomplete." >&2; return 1; }; fi
  printf '%b' "$manifest" | sudo /usr/bin/dd of="$destination/$manifest_name" oflag=excl status=none
  sudo /usr/bin/chmod 0600 "$destination/$manifest_name"
}
stage_tree "$RUNNER_COMMIT" "tests/native" "$RUNNER_STAGE" ".native-manifest"
stage_tree "$RUNTIME_COMMIT" "." "$RUNTIME_STAGE" ".native-manifest"
for manifest in "$RUNNER_STAGE/.native-manifest" "$RUNTIME_STAGE/.native-manifest"; do
  [[ "$(sudo /usr/bin/stat -c '%u:%g:%h:%a:%F' "$manifest")" == "0:0:1:600:regular file" ]]
done
case "$MODE" in rollback) ENTRY="$RUNNER_STAGE/rollback_runner.py";; sandbox) ENTRY="$RUNNER_STAGE/sandbox_runner.py";; esac
sudo /usr/bin/python3 -I -B "$ENTRY" --confirm-disposable-test01
