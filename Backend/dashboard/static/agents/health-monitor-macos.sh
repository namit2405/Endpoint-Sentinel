#!/bin/bash
# Legacy HTTP health monitor for macOS. The installed direct-SQL variant is separate.

base=${LOCAL_BASE_URL:-https://47.21.197.149}
case "$base" in https://*) ;; *) printf '%s\n' 'Health API requires HTTPS' >&2; exit 2;; esac
key=${HEARTBEAT_API_KEY:-${API_KEY:-}}
[ -n "$key" ] || { printf '%s\n' 'Health API token is missing' >&2; exit 2; }

host=$(scutil --get ComputerName 2>/dev/null || hostname)
address=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null)
mac=$(ifconfig | awk '/ether / {print toupper($2); exit}')
[ -n "$mac" ] || { printf '%s\n' 'Endpoint MAC is unavailable' >&2; exit 2; }

cpu=$(top -l 1 -s 0 2>/dev/null | awk '/^CPU usage:/ {gsub(/%,/,"",$3); print $3}')
memory=$(vm_stat 2>/dev/null | python3 -c '
import re, sys
pages = {name: int(value) for name, value in re.findall(r"Pages ([\w ]+):\s+(\d+)", sys.stdin.read())}
used = sum(pages.get(name, 0) for name in ("active", "wired down", "occupied by compressor"))
free = sum(pages.get(name, 0) for name in ("free", "inactive", "speculative"))
if used + free:
    print(100 * used / (used + free))
')
disk=$(df / 2>/dev/null | awk 'NR == 2 {gsub(/%/,"",$5); print $5}')
uptime=$(sysctl -n kern.boottime 2>/dev/null | python3 -c '
import re, sys, time
boot = re.search(r"sec = (\d+)", sys.stdin.read())
if boot:
    print(max(0, int(time.time()) - int(boot.group(1))))
')

payload=$(python3 - "$host" "$mac" "$address" "$cpu" "$memory" "$disk" "$uptime" <<'PYTHON'
import json
import sys
host, mac, address, cpu, memory, disk, uptime = sys.argv[1:]
def metric(value, convert):
    try:
        return convert(value)
    except ValueError:
        return None
data = {"hostname": host, "mac_address": mac, "os_type": "macos",
        "cpu_percent": metric(cpu, float), "memory_percent": metric(memory, float),
        "disk_percent": metric(disk, float), "uptime_seconds": metric(uptime, int)}
if address:
    data["ip_address"] = address
print(json.dumps(data, allow_nan=False))
PYTHON
) || exit 1

exec curl --fail --silent --show-error --retry 1 --retry-max-time 25 --max-time 10 \
    -X POST "${base%/}/api/agent/health-monitoring/" \
    -H "Authorization: Bearer $key" \
    -H "Content-Type: application/json" \
    -d "$payload" -o /dev/null
