# Endpoint Sentinel 2.1.1 native lab

These are operator steps for a separately approved lab upgrade. The existing
standalone containers are `es-native-lab-app`, `es-native-lab-postgres` and
`es-native-lab-https`. The internal network is `es-native-lab-net`. The
application and PostgreSQL aliases are `lab-app` and `lab-postgres`.

## Back up and migrate

Run from the repository root in Windows PowerShell. Retain the existing database
container and volume. Backup and dotenv files contain lab data and belong in
a private local directory outside the repository.

```powershell
$docker = 'desktop-linux'
$net = 'es-native-lab-net'
$app = 'es-native-lab-app'
$db = 'es-native-lab-postgres'
$proxy = 'es-native-lab-https'
$image = 'endpoint-sentinel:2.1.1-native-lab'
$backupApp = 'es-native-lab-app-rollback-2.1.0'
$archive = 'endpoint-sentinel-lab-pre-0027-' + (Get-Date -Format yyyyMMdd-HHmmss) + '.dump'
$privateLab = Join-Path $env:LOCALAPPDATA ('EndpointSentinelLab-' + [guid]::NewGuid().ToString('N'))
$envFile = Join-Path $privateLab 'app.env'

if ((docker context show) -ne $docker) { throw 'Expected the local Docker Desktop context' }
if ((docker context inspect $docker --format '{{.Endpoints.docker.Host}}') -ne 'npipe:////./pipe/dockerDesktopLinuxEngine') { throw 'Unexpected engine' }
if ((docker --context $docker network inspect $net --format '{{.Internal}}') -ne 'true') { throw 'Expected the native lab internal network' }
New-Item -ItemType Directory -Path $privateLab -ErrorAction Stop | Out-Null
$lines = docker --context $docker inspect $app --format '{{json .Config.Env}}' | ConvertFrom-Json
if ($LASTEXITCODE -or 'DB_NAME=endpoint_sentinel_lab' -notin $lines -or 'DB_HOST=lab-postgres' -notin $lines -or 'AGENT_PUBLIC_ORIGIN=https://localhost:8443' -notin $lines -or @($lines | Where-Object { $_ -match '[\r\n]' }).Count) { throw 'Unexpected native lab environment' }
[IO.File]::WriteAllLines($envFile, [string[]]$lines, [Text.UTF8Encoding]::new($false))
Remove-Variable lines

docker --context $docker exec -e "LAB_BACKUP=/tmp/$archive" $db sh -ec 'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -h 127.0.0.1 -U "${POSTGRES_USER:-postgres}" -Fc -f "$LAB_BACKUP" endpoint_sentinel_lab; pg_restore --list "$LAB_BACKUP" >/dev/null'
if ($LASTEXITCODE) { throw 'Lab backup failed' }
docker --context $docker cp "${db}:/tmp/$archive" (Join-Path $privateLab $archive)
if ($LASTEXITCODE) { throw 'Lab backup copy failed' }
docker --context $docker exec $db rm -- "/tmp/$archive"

docker --context $docker build --tag $image --build-arg VITE_API_BASE_URL= .
if ($LASTEXITCODE) { throw 'Lab image build failed' }
docker --context $docker run --rm --network none --entrypoint python $image sync_static_agents.py
if ($LASTEXITCODE) { throw 'Package verification failed' }
docker --context $docker run --rm --network $net --env-file $envFile --entrypoint python $image manage.py migrate_release --expected-database endpoint_sentinel_lab --release 0027
if ($LASTEXITCODE) { throw 'Review the migration refusal before proceeding' }
```

After reviewing the plan, explicitly apply 0027 with the approved lab schema
role. This adds one nullable JSON column, `telemetry_observed_at`, to
`dashboard_endpointstatus` with no backfill or data rewrite. If 0026 is
pending, approve and apply it separately first.

```powershell
docker --context $docker run --rm --network $net --env-file $envFile --entrypoint python $image manage.py migrate_release --expected-database endpoint_sentinel_lab --release 0027 --apply
if ($LASTEXITCODE) { throw 'Lab migration failed' }
docker --context $docker run --rm --network $net --env-file $envFile --entrypoint python $image manage.py verify_runtime
if ($LASTEXITCODE) { throw 'Lab image requires an unavailable schema' }
```

## Swap only the lab application

Retain the old container and image. Reload the existing lab HTTPS proxy so it
resolves the new `lab-app` address. The TLS configuration stays in place.

```powershell
if (@(docker --context $docker ps -a --format '{{.Names}}') -contains $backupApp) { throw 'An existing rollback container must be retained' }
docker --context $docker stop $app
if ($LASTEXITCODE) { throw 'Lab application did not stop' }
docker --context $docker rename $app $backupApp
if ($LASTEXITCODE) { throw 'Lab application was not retained' }
docker --context $docker run -d --name $app --network $net --network-alias lab-app --env-file $envFile $image
if ($LASTEXITCODE) { throw 'Replacement failed to start. Use the rollback procedure below.' }
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    docker --context $docker exec $app python manage.py verify_runtime --http
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep -Seconds 2
}
if ($LASTEXITCODE) { throw 'Replacement failed readiness. Roll back before upgrading the agent.' }
docker --context $docker exec $proxy nginx -s reload
if ($LASTEXITCODE) { throw 'Lab proxy reload failed' }
Invoke-RestMethod -Uri 'https://localhost:8443/health/ready' -ErrorAction Stop
Remove-Item -LiteralPath $envFile
```

## Upgrade and validate the existing endpoint

In a separately authorized elevated Windows PowerShell 5.1 window, run the
installer against the unchanged lab origin. Use the existing trusted publisher
pin if configured. The installer reuses the stored enrollment for that origin.
Keep the registered MAC and license.

For an existing unsigned lab upgrade that stopped on the publisher parameter
validation error, use the corrected repository installer. Omit
`-PublisherThumbprint` when the saved lab pin is empty. From an already
healthy 2.1.1 lab backend with 0027 applied, retry only the agent upgrade
step. The earlier exception occurred after directory and ACL preparation but
before package download, task changes, or enrollment writes.

```powershell
& .\Backend\Installer\Windows\install_endpoint_agent.ps1 -Action Install -ApiBase 'https://localhost:8443'
Get-ScheduledTask -TaskName 'EndpointSentinel*' | Select-Object TaskName, State, @{n='Account';e={$_.Principal.UserId}}
Get-Content -LiteralPath "$env:ProgramData\EndpointAgent\active-version.txt"
Get-Content -LiteralPath "$env:ProgramData\EndpointAgent\Logs\Monitor.log" -Tail 45
```

Capture at least five roughly 30-second presence acknowledgments including
during a slow collector. Compare `last_seen`, `health_sample_at` and per-field
timestamps. Compare CPU, RAM, disk and per-drive capacity, uptime, and
security providers against Windows. Exercise genuine zeros, stale expiration,
console and RDP sessions, and no logged-in user. Test IPv4 and IPv6 loopback
and a lab route through VPN or virtual networking using a correctly trusted
certificate for each origin. Verify machine-wide and supported user-profile
inventory and poll an empty management queue. Compare the same registered
device UUID, MAC, license activation and historical report rows before and
after. Rehearse a failed package trial in a disposable Windows guest or on
the expressly approved lab endpoint.

## Roll back

If 2.1.1 was installed, restore 2.1.0 while the newer backend is still
running. If the installer already restored the prior tasks and package,
verify the active version. Leave additive migration 0027 applied.

```powershell
& .\Backend\Installer\Windows\install_endpoint_agent.ps1 -Action Rollback -RollbackVersion '2.1.0'
docker --context $docker stop $app
docker --context $docker rename $app 'es-native-lab-app-failed-2.1.1'
docker --context $docker rename $backupApp $app
docker --context $docker start $app
docker --context $docker exec $proxy nginx -s reload
Invoke-RestMethod -Uri 'https://localhost:8443/health/ready' -ErrorAction Stop
```

If a replacement container was never created, restore the retained container
without stopping or renaming a replacement.
