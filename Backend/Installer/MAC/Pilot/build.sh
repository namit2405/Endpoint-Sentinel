#!/bin/bash
set -euo pipefail

if [[ $# != 3 || $1 != 'Developer ID Installer: '* ]]; then
    echo 'Usage: build.sh "Developer ID Installer: Company (TEAMID)" notary-keychain-profile /absolute/path/output.pkg' >&2
    exit 2
fi
[[ $(uname -s) == Darwin && "$3" == /*.pkg && ! -e "$3" ]]
source_dir=$(cd -- "$(dirname -- "$0")" && pwd)
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT

support="$stage/root/Library/Application Support/VP-INFRA Pilot"
launch="$stage/root/Library/LaunchDaemons"
mkdir -p "$support" "$launch" "$stage/scripts"
/usr/bin/install -m 0755 "$source_dir/agent.sh" "$support/agent.sh"
/usr/bin/install -m 0644 "$source_dir/com.pyle.vp-infra.pilot.plist" "$launch/"
/usr/bin/install -m 0755 "$source_dir/postinstall" "$stage/scripts/postinstall"
/usr/bin/plutil -lint "$launch/com.pyle.vp-infra.pilot.plist"

/usr/bin/pkgbuild --root "$stage/root" --scripts "$stage/scripts" \
    --identifier com.pyle.vp-infra.pilot --version 2.1.10 --install-location / \
    --ownership recommended --sign "$1" "$stage/pilot.pkg"
/usr/bin/xcrun notarytool submit "$stage/pilot.pkg" --keychain-profile "$2" --wait
/usr/bin/xcrun stapler staple "$stage/pilot.pkg"
/usr/bin/xcrun stapler validate "$stage/pilot.pkg"
/usr/sbin/pkgutil --check-signature "$stage/pilot.pkg"
mv -- "$stage/pilot.pkg" "$3"
/usr/bin/shasum -a 256 "$3"
