#!/bin/bash
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin

[[ $(uname -s) == Darwin && $EUID == 0 ]]
source_dir=$(cd -- "$(dirname -- "$0")" && pwd)
state='/var/db/vp-infra-macos'
support='/Library/Application Support/VP-INFRA Pilot'
agent="$support/agent.sh"
label='com.pyle.vp-infra.pilot'
plist="/Library/LaunchDaemons/$label.plist"
[[ -d "$state" && ! -L "$state" && $(stat -f '%u:%Lp' "$state") == 0:700 ]]
[[ -f "$state/enrolled" && -f "$state/identity" && ! -L "$state/identity" ]]
[[ -d "$support" && ! -L "$support" && $(stat -f '%u:%Lp' "$support") == 0:755 ]]
[[ -f "$agent" && ! -L "$agent" && -f "$plist" && ! -L "$plist" ]]
launchctl print "system/$label" >/dev/null

staged=$(mktemp -d "$support/.upgrade.XXXXXXXX")
stopped=false
replaced=false
finish() {
    result=$?
    trap - EXIT
    if (( result != 0 )) && [[ "$stopped" == true ]]; then
        if [[ "$replaced" == true ]]; then mv -f -- "$staged/previous.sh" "$agent"; fi
        launchctl bootstrap system "$plist" || echo 'Could not reload the previous service.' >&2
    fi
    rm -f -- "$staged/previous.sh" "$staged/agent.sh"
    rmdir -- "$staged"
    exit "$result"
}
trap finish EXIT
install -o root -g wheel -m 0755 "$agent" "$staged/previous.sh"
install -o root -g wheel -m 0755 "$source_dir/agent.sh" "$staged/agent.sh"
/bin/bash -n "$staged/agent.sh"
launchctl bootout "system/$label"
stopped=true
"$staged/agent.sh" --refresh-audit
mv -f -- "$staged/agent.sh" "$agent"
replaced=true
launchctl bootstrap system "$plist"
echo 'VP-INFRA macOS agent upgraded and audit accepted using the existing enrollment.'
