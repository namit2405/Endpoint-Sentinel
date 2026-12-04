#!/usr/bin/env bash
set -euo pipefail

base=$(cd -- "$(dirname -- "$0")/.." && pwd)
scratch=$(mktemp -d)
trap 'rm -f -- "$scratch/curl" "$scratch/request.json"; rmdir -- "$scratch"' EXIT

scutil() { printf '%s\n' 'Fixture "Mac"'; }
ipconfig() { printf '%s\n' '192.0.2.10'; }
ifconfig() { printf '%s\n' 'ether 02:01:02:03:04:05'; }
top() { return 1; }
vm_stat() { return 1; }
df() { return 1; }
sysctl() { return 1; }
python3() { if [[ -n "${MAC_FIXTURE_PYTHON:-}" ]]; then "$MAC_FIXTURE_PYTHON" "$@"; else command python3 "$@"; fi; }
export -f scutil ipconfig ifconfig top vm_stat df sysctl python3

cat > "$scratch/curl" <<'SHIM'
#!/usr/bin/env bash
set -eu
[[ "$*" == *'https://lab.invalid/api/agent/health-monitoring/'* ]]
[[ "$*" == *'Authorization: Bearer isolated-mac-fixture'* ]]
while (($#)); do
    if [[ "$1" == -d ]]; then printf '%s' "$2" > "$MAC_FIXTURE_REQUEST"; break; fi
    shift
done
exit "${MAC_FIXTURE_STATUS:-0}"
SHIM
chmod +x "$scratch/curl"
export PATH="$scratch:$PATH"
export MAC_FIXTURE_REQUEST="$scratch/request.json"
export LOCAL_BASE_URL=https://lab.invalid
export HEARTBEAT_API_KEY=isolated-mac-fixture
script="$base/dashboard/static/agents/health-monitor-macos.sh"
bash "$script"
python3 - "$MAC_FIXTURE_REQUEST" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as stream:
    payload = json.load(stream)
assert payload["hostname"] == 'Fixture "Mac"'
assert payload["mac_address"] == "02:01:02:03:04:05"
assert payload["ip_address"] == "192.0.2.10"
assert all(payload[name] is None for name in ("cpu_percent", "memory_percent", "disk_percent", "uptime_seconds"))
PY
rc=0
MAC_FIXTURE_STATUS=22 bash "$script" || rc=$?
[[ "$rc" == 22 ]]
echo 'macOS health route, JSON and failed HTTP status verified with mocked commands'

