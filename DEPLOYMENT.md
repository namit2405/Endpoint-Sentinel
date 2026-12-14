# Approved production release procedure

The [release review](RELEASE_REVIEW.md) records the pre-push checks,
outstanding credential exposure, and rollback prerequisites for the
backend-only release. Preserve the existing B2 settings. The release owner
deferred B2 credential rotation. Native Windows 2.1.1 lab acceptance was
confirmed. Production signing and 2.1.2 publication are separate work.

The Ubuntu deployment owns one application service, `endpoint-sentinel`.
PostgreSQL is managed separately. The application uses the existing external
`deployment_endpoint-network`, named report and static volumes, and
`127.0.0.1:8001` behind the existing HTTPS proxy at `https://47.21.197.149`.
Use `/data/endpoint-sentinel/deployment` and the existing Compose project
name. `compose.production.yml` is a deprecated include of the same topology.

## Gate and backup

1. Obtain separate approval for production. Configure the GitHub
   `production` environment with required reviewers and prevent self-review.
   The quality workflow does not merge pull requests. Publication and deployment
   require the configured automatic release path below or separate manual
   authorization. Record the digest of the running,
   known-good application image and keep a locally retained reference.
2. Verify the host's current Compose project label, application and database
   container IDs, app volumes, app environment-file location, loopback port,
   external network, and the database data-directory mount. Resolve the
   approved Compose configuration with an explicit project and file. Its only
   service must be `endpoint-sentinel`. Do not print resolved environment
   variables. Verify the candidate image uses the existing service ownership
   and mounts.
   Retain a known-good application image supporting
   `python manage.py verify_runtime --http` and the post-migration schema.
   The runner refuses a candidate rollout when this rollback readiness
   capability is missing. Prepare and rehearse an approved rollback path
   before using this runner on a host that still runs an older image.
3. Take a protected logical PostgreSQL backup with the approved database
   backup identity using `pg_dump -Fc -d endpoint_sentinel`. Check the
   archive with `pg_restore --list`, and rehearse restoring it into a
   disposable instance. Record counts and sampled device IDs, MACs, company
   assignments, license records, reports, and metrics history. Retain the prior
   app image, application volumes, configuration backup and B2 object versions.
   Keep all development configuration and databases outside production.

## Push-to-production workflow

`ci-cd.yml` runs the quality checks on branch pushes and pull requests. When
automatic production delivery is enabled, a successful push to protected
`main` builds the release for that commit, verifies the signed Windows
baseline, publishes to the private `ghcr.io/namit2405/endpoint-sentinel-production`
package, and hands the immutable digest to the production
workflow. Branch pushes outside `main` run checks only. The production job
uses the `production` environment and checks that the commit is still the head
of `main` before connecting to the host. A separate manual deploy or rollback
remains available through `deploy-production.yml`.

Before setting the repository variable `AUTO_DEPLOY_PRODUCTION=true`:

1. Protect `main` with the four required checks and block force pushes and
   deletions. Restrict the `production` environment to the `main` branch.
   Routine releases use the verified checks and the branch restriction without
   a per-release human approval in GitHub. Keep the flag unset while preparing
   the host. To promote a new commit directly, push the exact commit to a
   review branch, wait for the four checks, then push that same commit to `main`.
2. Make the existing signed Windows 2.1.2 baseline available to GitHub Actions
   via an approved GHCR digest. Set repository variables `WINDOWS_BASELINE_IMAGE`,
   `WINDOWS_BASELINE_CATALOG_SHA256`, and `WINDOWS_BASELINE_BOOTSTRAP_SHA256`.
   Grant the workflow access to the baseline image and the release package.
3. Verify the deployment environment SSH settings, host registry pull access,
   and app-only Compose configuration. Install and rehearse the reviewed runner
   with the existing production credentials and WatchGuard override. It compares
   protected values to the running container without printing them. The first
   rollout requires a compatible retained rollback image referenced by an
   approved GHCR digest, including when the current image was loaded locally.
4. Complete the backup and separately authorized migration below when a release
   needs a schema change. The deployment job cannot migrate PostgreSQL.
   Migration `0028_windows_agent_updates` adds the update-management tables.
   Run `bash docker/backup-before-0028.sh` on SA-WEBSERVER01 or dispatch the
   production workflow on `main` with `backup-before-0028` and `VERIFY BACKUP ONLY`.
   It verifies the archive with a full restore inside a temporary,
   network-isolated PostgreSQL container. The archive, checksum, and full
   restore log stay on the VM. Retain them with the release records.
   Follow [the Windows update runbook](WINDOWS_SCRIPT_UPDATES.md) for the guarded
   preview and apply steps. Keep Windows automatic agent updates off until their
   separate production approval.

## Separate migration authorization

The application entrypoint runs `verify_runtime` and exits if the schema is
unavailable or behind. It never invokes Django migrate. Use an independently
approved migration role and the pinned application image on the existing
network. Use the same Compose project and file as the application.
`ENDPOINT_IMAGE` must be an approved digest in the shell that invokes Compose.
Provide the migration role's `DB_USER` and `DB_PASSWORD` to the approved
invocation environment through the host's secret controls. Keep the running
application environment file unchanged.

```bash
docker compose --project-directory /data/endpoint-sentinel/deployment \
  -p "$VERIFIED_PROJECT" -f /data/endpoint-sentinel/deployment/compose.yml \
  run --no-deps --rm -e DB_USER -e DB_PASSWORD --entrypoint python endpoint-sentinel \
  manage.py migrate_release --expected-database endpoint_sentinel
```

Review the actual plan before approving the same command with `--apply`.
The release migrator identifies the connected PostgreSQL database, checks
existing migration history, takes an advisory lock, uses bounded lock and
statement timeouts, and permits only forward `dashboard.0026_endpoint_telemetry`
when it is the sole pending migration. It refuses initialization, any earlier
pending migrations, backward migration, and mismatched database names.
If 0026 is already applied it reports that state and makes no changes.
The Windows 2.1.1 backend also requires additive migration 0027. After
confirming 0026, separately preview and authorize `--release 0027` with
the same expected database. This adds one nullable JSON column for
per-measurement timestamps and leaves existing rows and relationships in
place. Retain both migrations when rolling back the application.
Afterward run `verify_runtime` with the application credentials and reconcile
the before/after record checks. Verify all seven nullable columns. Migration
0026 adds `last_inventory_check`, `health_sample_at`, `inventory_sample_at`,
`user_sessions` and `network` to endpoint status, and `agent_token_digest` and
`agent_enforced_at` to registered devices. It changes no existing column and
has no data rewrite operation.

## Deploy and roll back the application

A production reviewer may authorize the off-by-default manual deployment
workflow after verifying its image digest. The workflow's inputs are the
operation, image digest and explicit authorization phrase. Provision
`DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`, and the verified
`DEPLOY_HOST_FINGERPRINT` in the protected environment. Provision registry
pull access on the host separately. The workflow does not overwrite the
production environment file or obtain write access to the registry.

Install the reviewed `docker/deploy-app.sh` as
`/data/endpoint-sentinel/deployment/deploy-app.sh` through approved host
change control before enabling the workflow. The runner locks deployment,
validates application-only Compose ownership, verifies the database container
identity, retains the previous application image, preflights the candidate
schema read-only, and uses Compose with `--no-deps`. It preserves the network,
volumes, environment file and bind address. A container or trusted public HTTPS health failure attempts the
previous image through the same Compose service. The rollback action
requires the recorded retained digest.

The production runner reads the existing app environment file. It must not
receive a development dotenv, a lab B2 credential, or a database backup.
The Linux installer sources B2 settings from provisioned environment values
or its private prompts. Existing Linux endpoint configuration stays in place.

```bash
bash /data/endpoint-sentinel/deployment/deploy-app.sh deploy "$APPROVED_IMAGE_DIGEST"
bash /data/endpoint-sentinel/deployment/deploy-app.sh rollback "$RETAINED_IMAGE_DIGEST"
```

After a successful start verify HTTPS, Django login and logout, account
isolation, historic report download, latest audit ingestion, and Windows,
Linux and macOS heartbeat continuity. Do not enroll the Windows canary
until a second device-token-capable backend image is available for app
rollback. A backend that only handles legacy shared keys cannot serve
already-enforced agents. Keep migration 0026 applied during image rollback.
Database restoration is a separate recovery operation.

## Environment

Use [the production example](Backend/.env.production.example) as a variable
list, never as a production secret file. The Ubuntu deployment passes its
existing `.env` with Compose. Production mode requires PostgreSQL, a
non-loopback database host, `DEBUG=False`, scoped hosts, signing and heartbeat
keys, and a valid trusted HTTPS origin. Development may use its separate
example and an isolated database. Frontend builds use an empty
`VITE_API_BASE_URL` for same-origin requests.

| Scope | Variable | Behavior |
|---|---|---|
| Release required | `ENDPOINT_IMAGE` | Compose and the release runner require the approved immutable registry digest. No default. |
| Production switch | `ENDPOINT_SENTINEL_PRODUCTION` | Off in development by default and set to true by production Compose. Enables startup configuration validation. |
| Django required | `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `HEARTBEAT_API_KEY` | No defaults. Retain production signing and legacy heartbeat keys through mixed-agent rollout. |
| PostgreSQL required | `DB_ENGINE`, `DB_NAME`, `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD` | Set PostgreSQL engine explicitly. Without it development defaults to SQLite. Production uses the existing database, Docker DNS and its separately provisioned role. |
| Django environment | `ENDPOINT_SENTINEL_ENV_FILE` | Optional explicit dotenv path. Relative paths resolve under `Backend`. Unset in production Compose, which supplies process variables. |
| Django settings | `DJANGO_SETTINGS_MODULE`, `TIME_ZONE` | Entrypoints use `core.settings`. Time zone defaults to `Asia/Kolkata`. |
| Browser origins | `CORS_ALLOWED_ORIGINS`, `VITE_API_BASE_URL` | Django defaults to local development origins for ports 3000 and 5173. Set the production HTTPS origin. The frontend build defaults to an empty API base for same-origin requests. |
| Agent origins | `AGENT_PUBLIC_ORIGIN`, `AGENT_CURRENT_VERSION` | Public origin defaults to the existing HTTPS IP. Override in the lab. The legacy version label defaults to 2.0. Windows 2.x reads its version from the immutable catalog. |
| Windows provisioning | `WINDOWS_ENROLLMENT_KEY`, `WINDOWS_PACKAGE_SIGNER_THUMBPRINT` | Enrollment disabled when the key is empty. Production enrollment requires a separate bootstrap key and a pinned Authenticode publisher. Supply the same pin independently to the endpoint installer. |
| B2 | `B2_APPLICATION_KEY_ID`, `B2_APPLICATION_KEY`, `B2_BUCKET`, `B2_ENDPOINT`, `B2_REGION` | Blank credentials disable cloud access. Use the approved HTTPS endpoint and an application key restricted to required bucket and prefix permissions. |
| B2 maintenance | `B2_IMPORT_ENABLED`, `B2_IMPORT_INTERVAL_SECONDS` | Production enables automatic imports when B2 credentials, bucket, region, and an HTTPS endpoint are configured. The default interval is 1800 seconds, with a 30–86400 second range. An explicit enable or interval setting overrides the default. |
| Retention | `METRICS_RETENTION_DAYS`, `METRICS_CLEANUP_BATCH_SIZE` | Off by default. Maximum age setting 3650 days. Default batch 1000, capped at 5000. Scheduled cleanup takes one batch per minute. |
| Legacy storage | `REPORT_STORAGE`, `FILEBASE_ENDPOINT`, `FILEBASE_BUCKET`, `FILEBASE_ACCESS_KEY`, `FILEBASE_SECRET_KEY` | Storage defaults to `local`. Filebase defaults are `https://s3.filebase.com`, `endpoint-dashboard-reports` and empty keys. Preserve the provider configuration in use. Windows 2.x uploads use `B2_*`. |
| AWS event compatibility | `AWS_REPORTS_BUCKET` | Empty by default. The optional AWS/SQS ingest path is separate and its additional setting references are not wired to this release. |
| WatchGuard | `WG_API_BASE`, `WG_ACCOUNT_ID`, `WG_ACCESS_ID`, `WG_API_KEY`, `WG_PASSWORD` | All default to empty. Provision through managed secrets if WatchGuard operations are used. |
| Legacy management | `WOL_BROADCAST_IP`, `WOL_PORT`, `COMMAND_POLL_INTERVAL`, `COMMAND_EXPIRATION_SECONDS` | Defaults are `255.255.255.255`, `9`, `60` and `3600`. Provision an approved broadcast target if Wake-on-LAN is used. Windows 2.x polls at its runtime cadence. The old expiration setting is reserved. |
| Windows installer process | `ENDPOINT_SENTINEL_ENROLLMENT_KEY`, `ENDPOINT_SENTINEL_LICENSE_KEY` | Optional secure injection. The installer prompts when unset. 2.x runtime uses the issued device token and no endpoint database or B2 key. |
| Legacy agents | `LOCAL_BASE_URL`, `API_KEY` or `HEARTBEAT_API_KEY`, `DB_*`, `DB_SSLROOTCERT`, `SUPABASE_*`, `LICENSE_KEY`, report/CLI/schedule variables | Keep the installed variant's approved settings. Modern Windows does not use direct DB or B2 credentials. macOS downloadable health uses the configured HTTPS health endpoint. |
| Deprecated frontend | `VITE_SUPABASE_*`, `VITE_B2_*`, `VITE_FILEBASE_*` | Removed from the working tree. Rotate previously exposed credentials through separate approval. Compose deployment does not write secret files. |

## Windows package signing and authentication recovery

The version and hashes in `Backend/Installer/Windows/package/release-lock.json`
are checked before manifest or package delivery. Package files are served by
device-authenticated endpoints outside public static storage. For a production
release, obtain approved Authenticode signatures on the exact PowerShell
artifacts and lock their final bytes. Independently distribute the publisher
certificate thumbprint through endpoint management and use
`-PublisherThumbprint` on installation. A locked version must never be
republished with changed bytes. Local unsigned fixtures only test hashing
and recovery; they do not replace production signature verification.

This backend-only image holds production Windows enrollment, new
enforcement confirmations, and modern package downloads regardless of the
configured pin. It serves the legacy manifest and accepts existing
authorized heartbeats and B2 audits. Preserve the production environment
file, including existing storage settings. Use the
[SA-WEBSERVER01 backend-only preflight](BACKEND_ONLY_PREFLIGHT.md). Windows
signing and the signed 2.1.2 package are a separate release.

Keep protected Windows configuration through retries. Enrollment stores the
candidate token separately from live state. Reusing the same pending token
after a lost enrollment response is idempotent. The first acknowledged
2.x heartbeat and the installer's local confirmation marker allow a separate
enforcement request. The agent retries that request without interrupting
heartbeat. Until enforcement, the legacy agent may still report.

For a lost token or a deliberate legacy rollback, the account's company
administrator or individual owner sends a Django-token-authenticated POST
to `/api/devices/<device-uuid>/windows-auth/recover/` with the selected
`X-Account-Type` and JSON containing `confirm_mac` and `action`.
`rotate` revokes the current device token and retains enforcement where
already active. Run the installer with `-ResetEnrollment -RegisteredMac`
and the existing licensed identity to issue a replacement.
`restore_legacy` revokes the modern token and allows the legacy path for
that device. Restore the known-good legacy tasks deliberately. Both actions
leave activation and ownership records intact and write an admin audit entry.

Later Windows updates stage and verify a package before switching versions.
The launcher verifies a retained package at startup and returns to the
previous verified package if the candidate misses its heartbeat deadline.
Manual `-Action Rollback -RollbackVersion <version>` also rechecks the
retained file hashes and configured signer. Pre-receipt packages cannot be
selected by this rollback action. Rehearse upgrades, signer checks, failed
updates and rollback in the Windows lab before production enrollment.

## Audit and metrics operations

The B2 uploader uses a scoped short-lived PUT URL and a persisted audit ID.
The importer uses the same bucket, region and endpoint. A retry keeps its
audit identity and database uniqueness retains one imported record per
immutable report key or legacy versioned key. The app's optional maintenance
worker retries failed imports. Monitor worker errors separately from web
readiness and confirm both ingestion and authenticated downloads.

At 30-second intervals, each reporting device can produce 2,880 rows/day,
86,400 rows in 30 days, or 8.64 million rows in 30 days for 100 devices.
Monitor actual relation and index sizes, query latency, WAL, and autovacuum.
The existing timestamp and endpoint/timestamp indexes support retention and
history. Use `cleanup_metrics_history` without `--apply` for a preview.
It deletes only expired metrics, one bounded batch at a time when enabled;
audit reports, identities, licenses and business records are outside this
command. Enable retention only with the approved period.

## Windows lifecycle acceptance

Use Windows 10, Windows 11 and Windows Server guests with an isolated HTTPS
API, synthetic licenses, and isolated audit storage. Run the local PowerShell
mock tests first. With a separately approved guest, run the elevated installer
against the lab origin, verify startup before login and after logout, crash
recovery, 30-second cadence, stale and zero-value behavior, startup and
six-hour inventory, RDP session states, Windows Server security providers,
route changes, and daily audit upload. Exercise token recovery, authenticated
package download, candidate heartbeat failure, rollback, stop, and uninstall.
Confirm existing device identity, assignment, license activation and past
reports are unchanged.

1. Create disposable Hyper-V or VMware guests on an internal or host-only
   virtual switch. Keep their production and corporate routes disabled. Use a
   separate lab hostname mapped in guest DNS or the guest hosts file to the
   laptop's private virtual-switch address. Checkpoint each clean guest.
2. On the laptop, use a separate dotenv file with a loopback-only PostgreSQL
   instance, an empty lab database, generated lab keys and the lab HTTPS
   origin. Set `ENDPOINT_SENTINEL_ENV_FILE` to that file. Set
   `ENDPOINT_SENTINEL_PRODUCTION=False`, use Django migrate for the empty lab
   database, and seed a synthetic company, license, device and historical
   report. Use a B2-compatible mock on the lab network for audit tests.
3. Serve the lab application through an HTTPS listener reachable only from
   the virtual switch. Issue its certificate for the exact lab hostname and
   import only the lab CA public certificate into the guest's local-computer
   Trusted Root store. Confirm the guest can reach `/health/ready` over HTTPS
   using the same hostname and that an untrusted certificate is rejected.
4. Copy the reviewed local installer to the guest. In elevated Windows
   PowerShell, substitute the lab origin and synthetic MAC:

   ```powershell
   .\install_endpoint_agent.ps1 -Action Install -ApiBase 'https://sentinel.lab' -RegisteredMac '02:00:00:00:00:01'
   Get-ScheduledTask -TaskName 'EndpointSentinel*'
   Get-ChildItem "$env:ProgramData\EndpointAgent\Logs"
   ```

   Use the lab bootstrap key and license at the prompts. For the signed
   package scenario also supply `-PublisherThumbprint` with the independently
   configured lab signer. Verify on the lab dashboard that the installed
   agent reports before and after an interactive logon. Compare CPU, memory,
   disk, uptime, and console/RDP session state against Windows tools. Capture
   four consecutive 30-second reports and confirm independent inventory and
   audit timestamps.
5. Record guest build, task outcomes, logs, and API timestamps. Exercise
   `-Action Stop`, `-Action Start`, `-Action Rollback -RollbackVersion <version>`
   and `-Action Uninstall` in the guest. Check that stopping leaves the endpoint
   offline after heartbeat expiry and that uninstall leaves server-side
   history and registration in place. Restore the guest checkpoint between
   cases that require a fresh install.
