#!/bin/bash
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin

if [[ $(uname -s) != Darwin || $EUID != 0 ]]; then
    echo 'Run this on the pilot Mac using sudo /bin/bash ./install-pilot.sh.' >&2
    exit 1
fi

source_dir=$(cd -- "$(dirname -- "$0")" && pwd)
state='/var/db/vp-infra-macos'
support='/Library/Application Support/VP-INFRA Pilot'
label='com.pyle.vp-infra.pilot'
plist="/Library/LaunchDaemons/$label.plist"
batch='VP_INFRA_MACOS_BATCH_TOKEN'

if [[ ! "$batch" =~ ^esn_[A-Za-z0-9_-]{43}$ ]]; then
    echo 'Use a pilot ZIP issued by the VP-INFRA server.' >&2
    exit 1
fi

if launchctl print "system/$label" >/dev/null 2>&1; then
    echo 'The VP-INFRA pilot service is already loaded.'
    exit 0
fi

if [[ -L "$state" || ( -e "$state" && ( ! -d "$state" || $(stat -f '%u:%Lp' "$state") != 0:700 ) ) ]]; then
    echo 'The pilot state directory must be root-owned with permissions 0700.' >&2
    exit 1
fi
if [[ -L "$support" || -L "$support/agent.sh" || -L "$plist" ]]; then
    echo 'A pilot installation path is a symbolic link.' >&2
    exit 1
fi

plutil -lint "$source_dir/$label.plist"
install -d -o root -g wheel -m 0700 "$state"
install -d -o root -g wheel -m 0755 "$support"
install -o root -g wheel -m 0755 "$source_dir/agent.sh" "$support/agent.sh"
printf '%s\n' "$batch" | "$support/agent.sh" --install-batch
install -o root -g wheel -m 0644 "$source_dir/$label.plist" "$plist"
launchctl bootstrap system "$plist"
echo 'VP-INFRA pilot enrolled, reported a heartbeat, and loaded its service.'
