#!/bin/bash
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin

origin='https://47.21.197.149'
probe='https://egress.lanzar.co/egress'
state='/var/db/vp-infra-macos'
version='2.1.10'

[[ $(uname -s) == Darwin && $EUID == 0 ]]
[[ -d "$state" && ! -L "$state" && $(stat -f '%u:%Lp' "$state") == 0:700 ]]
work=$(mktemp -d "$state/.request.XXXXXXXX")
trap 'rm -f -- "$work/request.json" "$work/response.json" "$work/identity" "$work/sample.plist"; rmdir -- "$work"' EXIT

json_string() {
    plutil -extract "$1" raw -expect string -o - -- "$2"
}

submit() {
    # Pass the credential on stdin so it does not appear in process arguments.
    printf 'header = "Authorization: Bearer %s"\n' "$1" |
        curl -q --config - --proto '=https' --fail --silent --show-error --max-time 20 \
            -H 'Content-Type: application/json' --data-binary "@$work/request.json" \
            --output "$work/response.json" "$origin$2"
    [[ $(json_string status "$work/response.json") == ok ]]
}

host=$(hostname -s | tr -cd 'A-Za-z0-9._-' | cut -c1-100)
[[ -n "$host" ]]

if [[ ! -f "$state/enrolled" ]]; then
    case "${1:-}" in
        --install-batch)
            IFS= read -r grant
            [[ "$grant" =~ ^esn_[A-Za-z0-9_-]{43}$ ]]
            if [[ -f "$state/identity" ]]; then
                IFS=' ' read -r mac _ < "$state/identity"
            else
                iface=$(route -n get default | awk '$1=="interface:" {print $2; exit}')
                mac=$(networksetup -listallhardwareports | awk -v iface="$iface" '
                    $1=="Device:" {matched=($2==iface)}
                    matched && $1=="Ethernet" && $2=="Address:" {print toupper($3); exit}
                ')
            fi
            ;;
        --install)
            grant_file="$state/authorization.json"
            [[ -f "$grant_file" && ! -L "$grant_file" && $(stat -f '%u:%Lp' "$grant_file") == 0:600 ]]
            [[ $(json_string origin "$grant_file") == "$origin" ]]
            grant=$(json_string grant "$grant_file")
            [[ "$grant" =~ ^esm_[A-Za-z0-9_-]{43}$ ]]
            mac=$(json_string mac "$grant_file" | tr '[:lower:]' '[:upper:]')
            ;;
        *) exit 1 ;;
    esac
    if [[ ! "$mac" =~ ^([0-9A-F]{2}:){5}[0-9A-F]{2}$ ]] ||
        ! networksetup -listallhardwareports |
            awk -v wanted="$mac" '$1=="Ethernet" && $2=="Address:" && toupper($3)==wanted {found=1} END {exit !found}'; then
        echo 'A hardware MAC address is required. Use a Wi-Fi or Ethernet default route.' >&2
        exit 1
    fi

    if [[ -f "$state/identity" ]]; then
        IFS=' ' read -r saved_mac token < "$state/identity"
        [[ "$saved_mac" == "$mac" && "$token" =~ ^[0-9a-f]{64}$ ]]
    else
        token=$(openssl rand -hex 32)
        [[ "$token" =~ ^[0-9a-f]{64}$ ]]
        printf '%s %s\n' "$mac" "$token" > "$work/identity"
        ln -- "$work/identity" "$state/identity"
    fi
    printf '{"hostname":"%s","mac_address":"%s","device_token":"%s"}\n' \
        "$host" "$mac" "$token" > "$work/request.json"
    submit "$grant" /api/agent/macos/enroll/
    [[ "$(json_string mac_address "$work/response.json" | tr '[:lower:]' '[:upper:]' | tr '-' ':')" == "$mac" ]]
    touch "$state/enrolled"
    if [[ -n "${grant_file:-}" ]]; then rm -- "$grant_file"; fi
    unset grant
fi

IFS=' ' read -r mac token < "$state/identity"
[[ "$mac" =~ ^([0-9A-F]{2}:){5}[0-9A-F]{2}$ && "$token" =~ ^[0-9a-f]{64}$ ]]
stamp=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
printf '{"hostname":"%s","mac_address":"%s","os":"macOS","agent_version":"%s","collection_type":"heartbeat","timestamp":"%s"}\n' \
    "$host" "$mac" "$version" "$stamp" > "$work/request.json"
submit "$token" /api/heartbeat/

sample="$work/sample.plist"
new_sample() {
    rm -f -- "$sample"
    plutil -create xml1 "$sample"
    plutil -insert hostname -string "$host" "$sample"
    plutil -insert mac_address -string "$mac" "$sample"
    plutil -insert os -string macOS "$sample"
    plutil -insert agent_version -string "$version" "$sample"
    plutil -insert timestamp -string "$stamp" "$sample"
}

put_integer() {
    if [[ "$2" =~ ^[0-9]+$ ]]; then plutil -insert "$1" -integer "$2" "$sample"; fi
}

put_string() {
    if [[ -n "$2" ]]; then plutil -insert "$1" -string "$2" "$sample"; fi
}

put_state() {
    case "$2" in
        on) plutil -insert "$1" -bool YES "$sample" ;;
        off) plutil -insert "$1" -bool NO "$sample" ;;
    esac
}

send_sample() {
    rm -f -- "$work/request.json"
    plutil -convert json -o "$work/request.json" "$sample" && submit "$token" "$1"
}

export LC_ALL=C
physical_cores=$(sysctl -n hw.physicalcpu 2>/dev/null || true)
installed_memory=$(sysctl -n hw.memsize 2>/dev/null || true)
firewall=$(/usr/libexec/ApplicationFirewall/socketfilterfw --getglobalstate 2>/dev/null || true)
case "$firewall" in
    *'State = 1'*|*'State = 2'*) firewall=on ;;
    *'State = 0'*) firewall=off ;;
    *) firewall='' ;;
esac

new_sample
plutil -insert collection_type -string telemetry "$sample"
disk_sample=$(df -Pk / | awk 'NR==2 {sub(/%$/, "", $5); print $5, $2, $3, $4}' || true)
read -r disk disk_total disk_used disk_free <<< "$disk_sample"
cpu=$(top -l 2 -n 0 -s 1 2>/dev/null | awk '/^CPU usage:/ {
    for (i=2; i<=NF; i++) if ($i ~ /^idle/) {
        idle=$(i-1); sub(/%$/, "", idle)
        if (idle ~ /^[0-9]+([.][0-9]+)?$/ && idle <= 100) used=100-idle
    }
} END {if (used != "") printf "%.0f", used}' || true)
memory=$(vm_stat 2>/dev/null | awk -v total="$installed_memory" '
    NR==1 {for (i=1;i<NF;i++) if ($i=="size" && $(i+1)=="of") page=$(i+2)}
    /^Pages (free|inactive|speculative):/ {available+=$NF+0}
    END {if (total > 0 && page > 0 && available*page <= total)
             printf "%.0f", 100*(total-available*page)/total}
' || true)
boot=$(sysctl -n kern.boottime 2>/dev/null |
    sed -nE 's/^[{][[:space:]]*sec = ([0-9]+),.*/\1/p' || true)
epoch=$(date +%s)
if [[ "$boot" =~ ^[0-9]+$ ]] && (( epoch >= boot )); then
    put_integer uptime_seconds "$((epoch - boot))"
fi
put_integer cpu_percent "$cpu"
put_integer memory_percent "$memory"
put_integer disk_percent "$disk"
if [[ "$disk" =~ ^[0-9]+$ && "$disk_total" =~ ^[0-9]+$ && "$disk_used" =~ ^[0-9]+$ && "$disk_free" =~ ^[0-9]+$ ]]; then
    plutil -insert disk_details -array "$sample"
    plutil -insert disk_details.0 -dictionary "$sample"
    put_string disk_details.0.drive /
    put_integer disk_details.0.percent "$disk"
    put_integer disk_details.0.total_gb "$((disk_total / 1048576))"
    put_integer disk_details.0.used_gb "$((disk_used / 1048576))"
    put_integer disk_details.0.free_gb "$((disk_free / 1048576))"
fi
put_state firewall_active "$firewall"
process_count=$(ps -A -o pid= 2>/dev/null | awk 'NF {n++} END {if (n) print n}' || true)
put_integer process_count "$process_count"
console_user=$(stat -f '%Su' /dev/console 2>/dev/null || true)
case "$console_user" in
    root|loginwindow|_mbsetupuser) plutil -insert user_sessions -array "$sample" ;;
    '')
        ;;
    *)
        plutil -insert user_sessions -array "$sample"
        plutil -insert user_sessions.0 -dictionary "$sample"
        plutil -insert user_sessions.0.id -integer 0 "$sample"
        plutil -insert user_sessions.0.state -string active "$sample"
        plutil -insert user_sessions.0.type -string console "$sample"
        put_string user_sessions.0.username "$console_user"
        ;;
esac

iface=$(route -n get default 2>/dev/null | awk '$1=="interface:" {print $2; exit}' || true)
local_ip=''
plutil -insert network -dictionary "$sample"
if [[ -n "$iface" ]]; then
    local_ip=$(ipconfig getifaddr "$iface" 2>/dev/null || true)
    local_mac=$(ifconfig "$iface" 2>/dev/null | awk '$1=="ether" {print $2; exit}' || true)
    put_string network.interface "$iface"
    put_string network.local_mac "$local_mac"
    put_string network.address "$local_ip"
    put_string ip_address "$local_ip"
fi
if curl -q --noproxy '*' --proto '=https' --max-time 5 --max-filesize 4096 \
    --fail --silent --output "$work/response.json" "$probe" &&
    ip=$(json_string address "$work/response.json" 2>/dev/null) &&
    [[ "$ip" =~ ^[A-Fa-f0-9:.]{1,45}$ ]]; then
    family=ipv4
    if [[ "$ip" == *:* ]]; then family=ipv6; fi
    ptr=$(dig -x "$ip" +short +time=2 +tries=1 2>/dev/null | head -n 1 || true)
    ptr=${ptr%.}
    plutil -insert network.public_egress -dictionary "$sample"
    put_string network.public_egress.observed_at "$stamp"
    plutil -insert "network.public_egress.$family" -dictionary "$sample"
    put_string "network.public_egress.$family.address" "$ip"
    if [[ "$ptr" =~ ^[A-Za-z0-9.-]{1,253}$ ]]; then
        put_string "network.public_egress.$family.ptr" "$ptr"
    fi
fi
send_sample /api/agent/health-monitoring/

if [[ -f "$state/audit.ok" && "${1:-}" != --refresh-audit ]]; then
    last_audit=$(stat -f '%m' "$state/audit.ok")
    if (( epoch - last_audit < 86400 )); then exit 0; fi
fi

new_sample
put_integer cpu_cores "$physical_cores"
put_integer memory_bytes "$installed_memory"
put_string os_version "$(sw_vers -productVersion)"
put_string architecture "$(uname -m)"
put_string cpu_model "$(sysctl -n machdep.cpu.brand_string 2>/dev/null || true)"
put_string ip_address "$local_ip"
put_state firewall_enabled "$firewall"
case "$(fdesetup status 2>/dev/null || true)" in
    'FileVault is On.'*) put_state encryption_enabled on ;;
    'FileVault is Off.'*) put_state encryption_enabled off ;;
esac
case "$(spctl --status 2>/dev/null || true)" in
    'assessments enabled') put_state gatekeeper_enabled on ;;
    'assessments disabled') put_state gatekeeper_enabled off ;;
esac
case "$(csrutil status 2>/dev/null || true)" in
    'System Integrity Protection status: enabled.'*) put_state sip_enabled on ;;
    'System Integrity Protection status: disabled.'*) put_state sip_enabled off ;;
esac
case "$(systemsetup -getremotelogin 2>/dev/null || true)" in
    'Remote Login: On') put_state ssh_enabled on ;;
    'Remote Login: Off') put_state ssh_enabled off ;;
esac
send_sample /api/agent/macos/audit/

new_sample
plutil -insert collection_type -string inventory "$sample"
plutil -insert installed_apps -array "$sample"
app_index=0
while IFS= read -r -d '' app; do
    app_name=${app##*/}
    plutil -insert "installed_apps.$app_index" -dictionary "$sample"
    put_string "installed_apps.$app_index.name" "${app_name%.app}"
    put_string "installed_apps.$app_index.version" "$(json_string CFBundleShortVersionString "$app/Contents/Info.plist" 2>/dev/null || true)"
    app_index=$((app_index + 1))
    if (( app_index >= 200 )); then break; fi
done < <(find /Applications /System/Applications -type d -name '*.app' -prune -print0 2>/dev/null)
send_sample /api/agent/health-monitoring/
touch "$state/audit.ok"
