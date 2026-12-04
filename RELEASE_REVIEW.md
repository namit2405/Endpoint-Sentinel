# Endpoint Sentinel backend-only release review

**Disposition:** The source candidate passed isolated release testing.
This assessment covers the backend-only rollout. The user confirmed native
Windows 2.1.1 lab acceptance and deferred B2 rotation and Windows signing.
No branch, commit, push, publication, deployment, or production connection
was made.

## Deferred credential risk and push ancestry

- The Backblaze B2 application key pair was embedded in earlier installers
  and a frontend dotenv. Rotation is **deferred by the release owner** so
  existing audit reporting remains operational. If the pair is still
  active, exposure and misuse risk persist. The backend release retains
  the production storage configuration exactly as provisioned. There is
  no approval to change B2 credentials or Git history.
- The **Filebase key pair** appeared in the historical frontend dotenv. It
  may still affect legacy storage consumers if active. The **historical
  PostgreSQL password** was embedded in older installers and could still
  affect direct-SQL agents or other database clients if reused. The
  **legacy heartbeat key** also appeared in old installer and heartbeat
  sources and could still authorize older agents if reused. These are
  separate owner decisions. The backend-only release does not require
  substituting any of these values, and no rotation is included.
- GitHub repository metadata identified `namit2405/Endpoint-Sentinel` as
  **public**, with default branch `main`. Read-only ref discovery on
  December 5, 2026 verified live `main` and local `HEAD` were both
  `7502d5f99b39c6fd29a4092aa306b2036d012ecd`. The proposed branch
  `codex/endpoint-sentinel-backend-only` did not exist on the remote. One
  new commit directly on this verified base would add no previously
  unpublished ancestral commits. Known exposed values were found on that
  already-public history. The reviewed new tree has no exact known
  credential matches or sensitive artifact paths. Recheck live refs and
  the staged tree immediately before any approved push.

## Remaining release gates

1. **GitHub transition.** The workflow on the currently published main
   revision can auto-merge PRs and publish/deploy on main pushes. The
   proposed non-main branch-only push matches neither trigger. Do not
   push directly to main or open a PR until an authorized administrator
   has suspended or otherwise safely isolated the old automation. Verify
   repository rules, required reviewers, and the SSH host fingerprint
   separately. The candidate workflows contain a quality-only CI path
   and an explicitly authorized manual deployment path.
2. **Windows distribution hold.** The production backend withholds unsigned
   2.1.1 manifests/downloads and rejects Windows enrollment even when a
   publisher pin is already configured. Existing device-authenticated
   heartbeat and audit activity is independent of the hold. The unsigned
   catalog and the corrected bootstrap are retained in the image for the
   verified local release. Sign and publish 2.1.2 under separate approval.
3. **Ubuntu preflight.** Run the [SA-WEBSERVER01 checks](BACKEND_ONLY_PREFLIGHT.md)
   only when production access is approved. Verify PostgreSQL identity,
   migrations, mounts, current storage configuration, and an existing
   compatible rollback image before proposing an app replacement.

## Verification

| Area | Result |
|---|---|
| Working-tree scope | Reviewed tracked changes and untracked release files. The only staged deletion proposed is the previously tracked frontend dotenv. Local lab dotenv, scratch, private keys, certificate files and database backups are excluded. Pre-existing agent workflow notes are outside the file plan. |
| Installer and package | Corrected PublisherThumbprint and AuditHour logic included. Final production-shaped Docker image contains byte-for-byte the reviewed installer. All four 2.1.1 package hashes verified. |
| Backend | 51 tests passed on a disposable PostgreSQL 17.12 fixture. Production-mode regressions cover the distribution hold with a configured pin, existing agent access, and mocked B2 upload, import, and download. Migration drift check passed. The fixture rehearsed separate 0026 and 0027 operations. |
| Frontend | TypeScript and the Docker Vite build passed. 77 tests passed in 22 suites. |
| Windows and shells | Windows PowerShell 5.1 passed 14 installer checks and 32 Windows agent checks. Final Docker shell syntax, macOS fixtures and mocked deployment checks passed. Shell checkout line endings are enforced as LF. |
| Compatibility | Legacy Windows, Linux and macOS API fixtures passed. Existing installations keep their identity and authentication path. New Linux installer runs require explicitly provisioned B2 values or valid entries at the protected prompts. No production endpoint was contacted. |
| Deployment | Both Compose entry points resolve to `endpoint-sentinel` only. Production-mode Nginx and Django readiness passed on the isolated fixture. Production workflow uses manual dispatch, the main ref, an authorization phrase, a protected environment and a pinned SSH host fingerprint. The quality workflow performs no deployment. Local Compose mocks exercised DB exclusion, lock contention, incompatible rollback refusal, and application rollback. |

## Proposed commit

`Prepare Endpoint Sentinel 2.1.1 backend-only release`

The [exact file inventory](READINESS_CHECKLIST.md#file-inventory) includes
modified, new, and deleted paths. It excludes the local dotenv and unrelated
`.agents/pipeline/` notes. Run the following from the repository root only
after explicit approval of the final push assessment and the remaining
credential risks. Review the staged paths before committing.

```powershell
git status --short
$base = '7502d5f99b39c6fd29a4092aa306b2036d012ecd'
$target = 'codex/endpoint-sentinel-backend-only'
if ((git config --get remote.origin.url) -ne 'https://github.com/namit2405/Endpoint-Sentinel.git') { throw 'Unexpected remote' }
$remoteRefs = git ls-remote --heads origin refs/heads/main "refs/heads/$target"
if ($LASTEXITCODE -ne 0 -or @($remoteRefs).Count -ne 1 -or $remoteRefs -ne "$base`trefs/heads/main") { throw 'Remote ancestry or branch availability changed' }
if ((git rev-parse HEAD) -ne $base -or (git diff --cached --name-only)) { throw 'Expected reviewed base and empty index' }
git switch -c $target
if ($LASTEXITCODE) { throw 'Could not create the review branch' }

$releaseFiles = Get-Content -LiteralPath READINESS_CHECKLIST.md |
    Where-Object { $_ -match '^- `[^\x60]+`$' } |
    ForEach-Object { $_.Substring(3, $_.Length - 4) }
if (-not $releaseFiles -or @($releaseFiles | Where-Object { $_ -like '.agents/*' -or $_ -eq 'Backend/.env.native-lab.local' }).Count) {
    throw 'Unsafe or missing release file inventory'
}
$releaseFiles | git add --pathspec-from-file=-
if ($LASTEXITCODE) { throw 'Release staging failed' }
git diff --cached --check
if ($LASTEXITCODE) { throw 'Staged whitespace check failed' }
$staged = @(git diff --cached --name-only --no-renames | Sort-Object)
if (Compare-Object $staged @($releaseFiles | Sort-Object)) { throw 'Staged paths differ from allowlist' }
git diff --cached --name-status
git diff --cached --stat
```

Confirm the staged paths exactly equal the inventory, including the single
dotenv deletion. Then run the explicitly authorized commit and push:

```powershell
git commit -m "Prepare Endpoint Sentinel 2.1.1 backend-only release"
if ($LASTEXITCODE -or (git rev-parse 'HEAD^') -ne $base) { throw 'Expected one commit directly on the reviewed base' }
$remoteRefs = git ls-remote --heads origin refs/heads/main "refs/heads/$target"
if ($LASTEXITCODE -ne 0 -or @($remoteRefs).Count -ne 1 -or $remoteRefs -ne "$base`trefs/heads/main") { throw 'Remote ancestry or branch availability changed' }
git push --no-follow-tags -u origin "HEAD:refs/heads/$target"
```

## Recommended production sequence

1. Approve the backend-only scope and residual credential risks. Push the
   single reviewed branch. Address the old GitHub automation before
   opening a PR or merging. Require the revised quality gates.
2. Build and publish an approved immutable backend digest under separate
   authorization. Back up the current application configuration and
   PostgreSQL, and verify a disposable restore.
3. Verify the production database name, current migration history, service
   and mount identity, external network, existing environment, Nginx TLS
   path and retained rollback image. Keep the existing B2 configuration.
4. Run the read-only migration plan. If 0026 and 0027 are recorded, no
   migration is required. Stop for separate review if either is missing.
   Application startup does not migrate production.
5. Dispatch the approved application-only deployment for the reviewed
   digest. Verify readiness, authenticated UI, representative old agents,
   existing device/license associations, and a scoped B2 audit round trip.
6. Keep Windows enrollment and upgrades held for this release. Signed 2.1.2
   is separate change control. If backend rollback is needed, keep both
   additive migrations and restore only the compatible app image.

See the [production runbook](DEPLOYMENT.md) for the migration and rollback
commands, and [native Windows lab runbook](NATIVE_WINDOWS_LAB.md) for the
separate localhost environment.
