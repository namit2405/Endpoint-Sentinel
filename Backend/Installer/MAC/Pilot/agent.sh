#!/bin/bash
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin

origin='https://47.21.197.149'
probe='https://egress.lanzar.co/egress'
state='/var/db/vp-infra-macos'
version='2.1.9'

[[ $(uname -s) == Darwin && $EUID == 0 ]]
[[ -d "$state" && ! -L "$state" && $(stat -f '%u:%Lp' "$state") == 0:700 ]]
work=$(mktemp -d "$state/.request.XXXXXXXX")
trap 'rm -f -- "$work/request.json" "$work/response.json" "$work/identity"; rmdir -- "$work"' EXIT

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
disk=$(df -Pk / | awk 'NR == 2 { sub(/%$/, "", $5); print $5 }')
network=''
if curl -q --noproxy '*' --proto '=https' --max-time 5 --max-filesize 4096 \
    --fail --silent --output "$work/response.json" "$probe" &&
    ip=$(json_string address "$work/response.json" 2>/dev/null) &&
    [[ "$ip" =~ ^[A-Fa-f0-9:.]{1,45}$ ]]; then
    family=ipv4
    if [[ "$ip" == *:* ]]; then family=ipv6; fi
    ptr=$(dig -x "$ip" +short +time=2 +tries=1 2>/dev/null | head -n 1 || true)
    ptr=${ptr%.}
    ptr_json=null
    if [[ "$ptr" =~ ^[A-Za-z0-9.-]{1,253}$ ]]; then ptr_json="\"$ptr\""; fi
    network=$(printf ',"network":{"public_egress":{"observed_at":"%s","%s":{"address":"%s","ptr":%s}}}' \
        "$stamp" "$family" "$ip" "$ptr_json")
fi
disk_json=''
if [[ "$disk" =~ ^[0-9]{1,3}$ ]] && (( disk <= 100 )); then disk_json=",\"disk_percent\":$disk"; fi
printf '{"hostname":"%s","mac_address":"%s","os":"macOS","agent_version":"%s","collection_type":"heartbeat","timestamp":"%s"%s%s}\n' \
    "$host" "$mac" "$version" "$stamp" "$disk_json" "$network" > "$work/request.json"
submit "$token" /api/heartbeat/
