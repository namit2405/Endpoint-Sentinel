# VP-INFRA macOS 2.1.10 pilot

The macOS pilot sends a heartbeat each minute, samples live CPU, memory, disk,
network, and console activity, and submits a daily hardware and security audit
and system application inventory. Test it on one approved company-managed Mac
before expanding deployment.

## Upgrade an enrolled Mac

Deploy the macOS audit endpoint first. Use the upgrade ZIP from an approved
source, extract it, and run from the extracted folder:

```bash
sudo /bin/bash ./upgrade-pilot.sh
sudo launchctl print system/com.pyle.vp-infra.pilot
```

Verify version 2.1.10, live measurements, hardware, and the downloadable
audit on the existing Mac device. The upgrade uses the enrolled device's
credential and does not require an enrollment ZIP or another license seat.

## Issue a Terminal installer ZIP

Deploy the macOS enrollment API and enable `MACOS_STANDALONE_ENROLLMENT_ENABLED`.
From the production backend, issue a one-seat ZIP for the first test.

```bash
python manage.py windows_deployment_grant issue-macos-zip \
    --license-id 6 --devices 1 --hours 24 --output /tmp/VP-INFRA-macOS-2.1.10.zip
```

On the Mac, extract the server-issued ZIP and run this from the extracted folder.

```bash
sudo /bin/bash ./install-pilot.sh
sudo launchctl print system/com.pyle.vp-infra.pilot
```

Anyone with the issued ZIP can enroll a new Mac while its batch has capacity
and remains active. The license seat limit still applies. Each Mac registers
its own heartbeat credential on its first run. Revoke an issued ZIP using
`windows_deployment_grant revoke-batch BATCH_ID`. Existing enrolled devices
retain their own heartbeat credentials after revocation or expiry.

## Build the signed package

Run these commands on a Mac with Xcode command-line tools, the organization’s Developer ID Installer identity, and a configured `notarytool` keychain profile.

```bash
bash build.sh 'Developer ID Installer: Your Company (TEAMID)' \
  vp-infra-notary "$PWD/VP-INFRA-macOS-Pilot-2.1.10.pkg"
```

The script verifies the signature and staples the notarization ticket before it writes the output package. It does not put authorization files in the package.

## Prepare one approved pilot

Deploy the accompanying backend change and enable `MACOS_STANDALONE_ENROLLMENT_ENABLED` for the authorized pilot. The server uses the active license selected by the operator for the company configured in `WINDOWS_STANDALONE_COMPANY_ID`. The existing seat cap applies. Use the protected production grant process with the new `issue --platform macos` option and the intended Mac’s hardware adapter MAC. Keep the short-lived authorization file private.

Stage the per-device grant outside the package. On the pilot Mac, from an approved administrator or MDM session:

```bash
sudo install -d -o root -g wheel -m 0700 /var/db/vp-infra-macos
sudo install -o root -g wheel -m 0600 /path/to/authorization.json \
  /var/db/vp-infra-macos/authorization.json
sudo installer -pkg /path/to/VP-INFRA-macOS-Pilot-2.1.10.pkg -target /
sudo launchctl print system/com.pyle.vp-infra.pilot
```

Verify the same device and seat IDs on retry. Confirm the Mac’s version and fresh IP, PTR when present, and approximate network location on its endpoint details page in VP-INFRA. The LaunchDaemon contacts `https://egress.lanzar.co/egress` without enrollment credentials and sends the reading to VP-INFRA using the enrolled device credential. It starts automatically without a user login.
