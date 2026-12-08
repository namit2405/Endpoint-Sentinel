# Signed Windows script updates

Windows PowerShell updates use the existing SYSTEM tasks. Enrollment and legacy agent routes retain their current configuration. The update feature flag defaults to false.

## Build and publication

1. Build from reviewed source with the nonsecret FRONTEND_VERSION and BACKEND_VERSION build arguments.
2. For rollout use docker/Dockerfile.windows-compat. Pass verified local image references as CANDIDATE_IMAGE and BASELINE_IMAGE, and the reviewed BASELINE_CATALOG_SHA256 and BASELINE_BOOTSTRAP_SHA256. It verifies the baked 2.1.2 bootstrap, version, catalog and four package hashes. Keep the baked enrollment package separate from the deployment release catalog.
3. On the approved signing workstation, stage windows-agent.ps1, windows-integrity.ps1, windows-audit.ps1 and windows-version.txt under a new directory. Sign all three scripts with the existing publisher and RFC 3161 timestamps. Verify Authenticode, timestamps and checksums before uploading. Leave the private key on the workstation.
4. Run the packaging command below. It verifies the existing signatures, then signs an exact-byte manifest covering the four hashes, version and release notes. Upload the resulting JSON from Agent Updates using a release-publisher account. Publishing does not schedule any device.

~~~powershell
.\New-WindowsAgentRelease.ps1 -PackageDirectory .\staged-release -PublisherThumbprint <existing-pin> -NotesFile .\notes.txt -OutputFile .\release.json
~~~

Use -LocalMachineStore when the signing key is in the machine's personal store. The installed agent verifies the RSA/SHA256 manifest and independently checks the package hashes and Authenticode. Only the fixed 2.1.3 bridge is served through the old unversioned URLs, and only to devices with an active authorized bridge attempt. Subsequent deployments use version-specific URLs.

## Isolated acceptance

Use lab Windows 10, Windows 11 and Windows Server endpoints with a lab signer, database and credentials. Include Server 2019 with the domain controller configuration. Never install lab trust on production endpoints.

1. Capture fixture device UUID, MAC, company, a private token comparison, activation ID, license ID, seat count and report IDs. Migrate the isolated database to 0028. Check HTTPS, authentication and tenant scope, all six public assets, baseline hashes and valid metadata-only telemetry.
2. Publish a signed 2.1.3 package. Set it as the Pilot target and explicitly assign one enrolled 2.1.2 fixture. Its existing update_scripts command stages the bridge. Wait for accepted target core telemetry before considering the assignment verified.
3. Publish a signed 2.1.4 package. Select it as the Pilot target, add the fixture to Pilot and turn on automatic updates. Observe the independent check, timeout and reconnect behavior. Capture rollout progress. Validate the configured poll interval plus jitter.
4. Exercise invalid signatures and hashes, a different signer, cross-tenant and unassigned downloads, and competing update commands. Interrupt a download and reboot before and after activation. Suppress accepted telemetry long enough to exercise the existing verified rollback. Check the recorded recovery and identity, associations and seat counts.
5. Sample CPU and RAM over comparable unattended windows before, during and after updates. Verify the existing tasks, telemetry cadence, inventory and audit upload across deployments.

Maintenance windows are UTC and end-exclusive, including those that cross midnight. A pause stops new offers and modern activation authorization. A legacy bridge command already delivered to the 2.1.2 client can continue. Update now queues the selected device for its next check. Pilot automatic deployment requires explicit device membership. Stable is tenant-wide. Leave automatic updates disabled during the bridge.

## Production approval and rollback

1. Obtain approval after Windows acceptance. Preserve the production environment, credentials, database container and mounts, network, B2 and WatchGuard settings, existing allowlists and rollback image.
2. Take and verify a fresh database backup. Run the guarded migrator with the expected database name. Add the apply flag only after separate approval. Verify the schema and identity associations, then deploy the app-only candidate with the update flag off.
3. Verify the baseline signatures, readiness, HTTPS, dashboard access, agent heartbeats and audit uploads and downloads. Enable WINDOWS_AGENT_UPDATES_ENABLED separately and perform one 2.1.3 bridge before expanding. Promote 2.1.4 only after update and rollback acceptance.
4. To roll back the backend, pause, disable updates and restart only the retained app image with its preserved configuration. Leave 0028 applied to preserve deployment history. Reversing 0028 drops only the update tables and their data. Automatic endpoint rollback selects the previously verified package on disk. To roll back an already verified endpoint through the dashboard, publish its previous signed release first if it is missing from the catalog.

~~~bash
python manage.py migrate_release --expected-database endpoint_sentinel --release 0028
python manage.py migrate_release --expected-database endpoint_sentinel --release 0028 --apply
~~~

## Files changed by this implementation

- Windows agent: Backend/Installer/Windows/package/windows-agent.ps1, Backend/Installer/Windows/package/windows-version.txt, Backend/Installer/Windows/package/release-lock.json
- Windows release tooling and tests: Backend/Installer/Windows/New-WindowsAgentRelease.ps1, Backend/Installer/Windows/test_signed_release_offer.ps1, Backend/Installer/Windows/test_windows_agent.ps1
- Backend settings: Backend/core/settings.py
- Backend release management: Backend/dashboard/windows_updates.py, Backend/dashboard/windows_update_api.py, Backend/dashboard/models.py, Backend/dashboard/urls.py, Backend/dashboard/views.py, Backend/dashboard/windows_package.py
- Backend compatibility and migration: Backend/dashboard/agent_enrollment.py, Backend/dashboard/agent_telemetry.py, Backend/dashboard/management/commands/migrate_release.py, Backend/dashboard/migrations/0028_windows_agent_updates.py
- Backend tests: Backend/dashboard/test_windows_updates.py, Backend/dashboard/test_readiness.py
- Frontend: frontend/src/frontend/src/App.tsx, frontend/src/frontend/src/components/Sidebar.tsx, frontend/src/frontend/src/lib/api-client.ts, frontend/src/frontend/src/pages/AgentUpdatesPage.tsx, frontend/src/frontend/src/__tests__/agentUpdates.test.tsx
- Build and rollout: Dockerfile, docker/Dockerfile.windows-compat, WINDOWS_SCRIPT_UPDATES.md

## Acceptance handoff for the signed 2.1.3 and 2.1.4 releases

The local working folder is C:\Projects\Endpoint-Sentinel\Endpoint-Sentinel\.local-validation\windows-update-acceptance-d07. It contains the signed release directories, lab Compose files and process sampler. The 2.1.4 acceptance release uses the same reviewed script source as 2.1.3 with the package version advanced.

### Reproduce signing on the approved workstation

Use a fresh staging directory with the same unsigned directory layout. The supplied signing script refuses to overwrite either finalized signed release. It selects the existing certificate by thumbprint, applies SignTool SHA256 and RFC 3161 signing, verifies each script, produces the signed manifest and compares the embedded and on-disk artifact hashes.

~~~powershell
$repo = 'C:\Projects\Endpoint-Sentinel\Endpoint-Sentinel'
$lab = Join-Path $repo '.local-validation\windows-update-acceptance-d07'
$sdk = 'C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x64\signtool.exe'
& "$lab\Sign-UpdateAcceptance.ps1" -SignTool $sdk -PackageSigner "$repo\Backend\Installer\Windows\New-WindowsAgentRelease.ps1" -TimestampUrl 'http://timestamp.digicert.com'
~~~

The equivalent commands for one file are:

~~~powershell
& $sdk sign /s My /sha1 F4E1CEA1D8B49B2247697AA28F90F84C28A52F66 /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $scriptFile
if ($LASTEXITCODE) { throw 'Signing or timestamp failed' }
& $sdk verify /pa /tw $scriptFile
if ($LASTEXITCODE) { throw 'Signature or timestamp verification failed' }
~~~

Add -LocalMachineStore to the wrapper or /sm to the SignTool sign command only if the approved key lives in the machine personal store.

### Connect one dedicated Windows guest

Run Get-VM in an elevated Hyper-V PowerShell session. Identify an isolated test VM and attach it only to a dedicated internal or host-only virtual switch. Use a guest without an existing Sentinel installation. Keep a checkpoint before enrollment. From the VM console, set the hostname to ES-WIN-LAB. The lab defaults to the static guest MAC 02:81:02:13:00:21. Assign that MAC to the test adapter, or initialize an untouched lab using the actual test adapter MAC. Record the isolated host and guest IPv4 addresses on the same subnet. Give the VM no production network route.

~~~powershell
$vm = Read-Host 'Name of the dedicated powered-off acceptance VM'
$switch = Read-Host 'Name of the existing host-only Hyper-V switch'
if ((Get-VM -Name $vm -ErrorAction Stop).State -ne 'Off') { throw 'Confirm the test VM is powered off' }
if ((Get-VMSwitch -Name $switch -ErrorAction Stop).SwitchType -ne 'Internal') { throw 'Select a dedicated internal switch' }
if (@(Get-VMNetworkAdapter -VMName $vm).Count -ne 1) { throw 'The lab guest needs exactly one network adapter' }
Set-VMNetworkAdapter -VMName $vm -StaticMacAddress 028102130021
Connect-VMNetworkAdapter -VMName $vm -SwitchName $switch
Start-VM -Name $vm
vmconnect.exe localhost $vm
~~~

The prepared lab binds to loopback. Once a host-only adapter is available, the following command changes only the lab TLS proxy binding. Set the private address of that adapter before invoking it.

~~~powershell
$hostOnly = Read-Host 'IPv4 address of the approved host-only lab adapter'
if ($hostOnly -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)') { throw 'Use a dedicated private IPv4 address' }
Get-NetIPAddress -AddressFamily IPv4 -IPAddress $hostOnly -ErrorAction Stop
$engine = 'npipe:////./pipe/dockerDesktopLinuxEngine'
Set-Location $lab
$lines = Get-Content lab.env | ForEach-Object { if ($_ -match '^ES_LAB_BIND_IP=') { "ES_LAB_BIND_IP=$hostOnly" } else { $_ } }
[IO.File]::WriteAllLines((Join-Path $lab 'lab.env'), [string[]]$lines, [Text.UTF8Encoding]::new($false))
docker --host $engine compose -p es-win-accept-d07 --env-file lab.env up -d --no-deps tls
~~~

Copy the four files in guest-files to a guest-only folder. Compare the lab TLS root SHA256 against the host copy before trusting it. Keep the signing key on its workstation. Transfer the lab enrollment and license values privately from WINDOWS_ENROLLMENT_KEY and LAB_LICENSE_KEY in lab.env, and enter them at the installer prompts.

Run from an elevated Windows PowerShell 5.1 session in that guest folder:

~~~powershell
if ($env:COMPUTERNAME -ne 'ES-WIN-LAB') { throw 'Wrong Windows host' }
$hostOnly = Read-Host 'IPv4 address of the approved host-only lab adapter'
$hosts = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts'
Add-Content -LiteralPath $hosts -Encoding Ascii -Value "$hostOnly sentinel-acceptance.test"
$pin = 'F4E1CEA1D8B49B2247697AA28F90F84C28A52F66'
if ((Get-FileHash .\endpoint-sentinel-pilot.cer).Hash -ne '02BFB98768E79093DADEBF61C82DC8A2641AE98B008D4BA4D383263A4168EC30') { throw 'Publisher certificate hash mismatch' }
if ((Get-FileHash .\install_endpoint_agent.ps1).Hash -ne '3FE122C12FF18381666E9A636CC9E8FB7381CE7C02F95B0752F4509453752B23') { throw 'Original installer hash mismatch' }
Import-Certificate -FilePath .\lab-root.cer -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
foreach ($store in 'Root','TrustedPublisher') {
    Import-Certificate -FilePath .\endpoint-sentinel-pilot.cer -CertStoreLocation "Cert:\LocalMachine\$store" | Out-Null
}
$sig = Get-AuthenticodeSignature -LiteralPath .\install_endpoint_agent.ps1
if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Thumbprint -ne $pin -or -not $sig.TimeStamperCertificate) { throw 'Original installer signature mismatch' }
Invoke-RestMethod 'https://sentinel-acceptance.test:18443/health/ready'
.\install_endpoint_agent.ps1 -Action Install -ApiBase 'https://sentinel-acceptance.test:18443' -RegisteredMac '02:81:02:13:00:21' -PublisherThumbprint $pin -ResetEnrollment
~~~

### Run and record the sequence

1. After 2.1.2 acknowledges core telemetry, save the backend identity snapshot. Use lab.env to open the dashboard as acceptance-admin, select Company Account and enter LAB_DASHBOARD_PASSWORD. Test the audit before updating with Start-ScheduledTask -TaskName EndpointSentinelAudit from the guest. The audit evidence command below lists the actual uploaded objects with their sizes and timestamps.
2. On Agent Updates, select 2.1.3 as the Pilot release, clear Pause deployment and leave Automatic updates off. Save the policy. Select Pilot as the deployment channel and click Update now for the lab device. Wait for the verified target and record the timestamp. The 2.1.2 command success only indicates staging.
3. Publish 2.1.4 with the host command below. Select 2.1.4 as the Pilot release, add only the lab device to Pilot, select Pilot as the automatic channel and enable automatic updates. Leave the guest alone. The expected result is 2.1.4 installed and verified with a deployment event and accepted telemetry. Use the default interval of 300 seconds and jitter of 60 seconds for this run.
4. To exercise recovery, turn off automatic updates and use the dashboard to roll the test device back to the approved 2.1.3 package. Before retrying 2.1.4, create the interrupt-download fault marker on the host. Confirm no version change and a failed staging attempt. Remove it and retry or wait for the retry delay. Test offline recovery by disconnecting the guest network before assigning the release, then reconnecting it. Check that the pending assignment survives.
5. To exercise automatic rollback, place the suppress-health marker before assigning 2.1.4 from the 2.1.3 baseline. Confirm that the local pointer changed to 2.1.4. Leave the marker until the local pointer returns to 2.1.3. Remove it so the previous version can report telemetry. Wait for the backend grace period before judging the rollback record. In separate attempts, restart the guest while staging and immediately after the pointer switches. Confirm it either finishes the authorized trial or restores the verified previous version.
6. Run a new scheduled audit after each verified version and check that a fresh object is present. Save the final identity snapshot and compare its first line against the one taken after initial enrollment. It covers device UUID, registered MAC, company, activation, license, seat count and a combined identity and credential fingerprint. Measure CPU and working set in separate equal sampling windows.

On the host in the lab directory:

~~~powershell
$engine = 'npipe:////./pipe/dockerDesktopLinuxEngine'
$compose = @('--host',$engine,'compose','-p','es-win-accept-d07','--env-file','lab.env')
function Read-LabEvidence($mode) { docker @compose exec -T app python /lab/verify-lab.py $mode }
Read-LabEvidence snapshot | Set-Content identity-before.txt
Read-LabEvidence audit-evidence
Read-LabEvidence publish-2.1.4
New-Item -Path .\faults\interrupt-download -ItemType File
Remove-Item -LiteralPath .\faults\interrupt-download
New-Item -Path .\faults\suppress-health -ItemType File
Remove-Item -LiteralPath .\faults\suppress-health
Read-LabEvidence snapshot | Set-Content identity-after.txt
if ((Get-Content identity-before.txt -First 1) -cne (Get-Content identity-after.txt -First 1)) { throw 'Identity, credentials or seat count changed' }
~~~

Set only one fault marker at a time. Remove it only at the point specified by the procedure. Run the identity comparison after testing is complete.

For offline and reboot cases, use the following commands at the indicated points in the procedure:

~~~powershell
# On the Hyper-V host, disconnect before assigning the next update.
Disconnect-VMNetworkAdapter -VMName $vm
# Reconnect the same isolated adapter once the assignment is pending.
Connect-VMNetworkAdapter -VMName $vm -SwitchName $switch

# On the guest, verify the active pointer and reboot for a recovery test.
Get-Content (Join-Path $env:ProgramData 'EndpointAgent\active-version.txt')
Restart-Computer
~~~

On the guest, run the sampler once per phase in a separate PowerShell window:

~~~powershell
.\Measure-AgentAcceptance.ps1 -Phase baseline -Seconds 180 -Output .\baseline.csv
.\Measure-AgentAcceptance.ps1 -Phase bridge -Seconds 420 -Output .\bridge.csv
.\Measure-AgentAcceptance.ps1 -Phase automatic -Seconds 420 -Output .\automatic.csv
.\Measure-AgentAcceptance.ps1 -Phase rollback -Seconds 540 -Output .\rollback.csv
~~~

Use the phase commands at the corresponding deployment step. The sampler records two-second intervals, aggregate working set, observed version, and CPU for processes present at both sample points. Check process churn when interpreting the CPU lower bound during activation.

When the acceptance evidence is saved, run the following from the lab directory. The disposable PostgreSQL and S3 data are held in tmpfs.

~~~powershell
docker @compose down
~~~
