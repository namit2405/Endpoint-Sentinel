# Source-only readiness checklist

At resumption, database and deployment guards, agent telemetry, and protected
package delivery were partially implemented. The remaining work included the
upgrade recovery path, B2 workflow, regression suites, frontend fixtures and
disposable database cleanup. Existing valid working-tree changes were retained.

| Section | State | Local verification and remaining gates |
|---|---|---|
| 1. Database safety | Verified locally | Startup is read-only. The explicit PostgreSQL migrator accepts only 0026. A populated 0025-to-0026 rehearsal preserved all original fields on seven representative records. CI repeats the rehearsal. |
| 2. Docker and CI/CD | Verified locally | Both Compose entry points resolve to only the application service. The Linux amd64 image built and started healthy on Docker Desktop. Mocked deployment covered approval guards. Real lab Compose restored a retained image after a failed candidate and preserved PostgreSQL. Production Ubuntu and GitHub approval configuration remain separate gates. |
| 3. Configuration | Source reviewed | Environment examples and deployment variables are documented. Docker excludes dotenv files, keys and data. Frontend uses a single public API origin variable. The local bundle built successfully. The existing production environment must be reconciled during preflight. |
| 4. Agents and authentication | API and mocked behavior verified | Tests exercised mixed Windows/Linux/macOS heartbeats, lost enrollment acknowledgments, account-scoped recovery and preservation of device registration and license activation. The macOS shell test checked route, payload, and HTTP error propagation. Native lifecycle and installed-version acceptance remain pending. |
| 5. B2 and audit ingestion | Verified with mocks | PowerShell retry keeps the audit identity. Backend tests covered presigning, scheduled import, duplicate delivery, account association and report download. The full Windows audit on a real guest and a scoped B2 bucket smoke test remain pending. |
| 6. Package integrity | Hash and recovery checks verified | Version 2.1.0 catalog validated. PowerShell verified tamper rejection, version selection, missed-heartbeat rollback and retained-file revalidation. Production Authenticode signing, independent pin distribution and lifecycle acceptance remain pending. |
| 7. Frontend | Automated coverage restored | Django session and account fixtures replaced obsolete authentication mocks. The 75-test suite covers login/logout, scoped data, monitoring, inventory, device details, protected audit download and confirmed power requests. Native browser widget layout remains outside jsdom coverage. |
| 8. Metrics | Verified locally | Retention is disabled by default. PostgreSQL tests covered safe preview, bounded deletion, retained business records and constant query counts as fixture fleet size increased from one to five. Production-sized query timings and retention sizing remain to be measured. |
| 9. Verification | Local suites run, release gates open | Linux Docker build and isolated PostgreSQL 17, readiness, authenticated HTTP, Chromium and rollback tests passed. Real Windows lifecycle and authorized production preflight remain open. |

Read the environment variable table, migration procedure, lab steps and
deployment/rollback runbook in [DEPLOYMENT.md](DEPLOYMENT.md).

## Recorded results

- Django on isolated PostgreSQL: 45 passed. Migration drift check reported no changes.
- Frontend: 75 passed in 22 suites. TypeScript and Vite production build passed.
- Windows PowerShell: 23 mocked checks passed. Windows package catalog 2.1.0 verified.
- macOS shell fixture: passed. Bash syntax, both offline Compose resolutions,
  and the mocked application deployment/rollback suite passed.
- Disposable PostgreSQL on `127.0.0.1:55492`: identity verified and stopped.

## Docker acceptance on the local Windows laptop

- Docker Desktop 29.8.2 and Compose 5.6.0 verified on the local
  `desktop-linux` context. The Linux amd64 build succeeded.
- PostgreSQL 17.12: migration history and database identity refusals, dry-run,
  0026 application, exact pre/post fixture comparison, and idempotent rerun
  passed. The full Django suite in Linux passed all 46 tests.
- The build exposed a mixed line ending in the entrypoint and a readiness Host
  header mismatch behind Nginx. The rebuilt image booted healthy with the
  lab-only Django host configuration.
- The final app passed 39 live HTTP checks, including three legacy heartbeat
  variants, session and tenant isolation, enrollment, and protected Windows
  package hashes. BuildKit excluded independent backend and frontend dotenv
  canaries from the build context.
- Chromium verified accessible sign-in labels, company login, Inventory, and
  logout using the built frontend. The focused authentication suite passed all
  seven tests after the label fix, and TypeScript passed.
- Real lab Compose rollback restored the retained image to healthy after a
  candidate exited with code 42. PostgreSQL container identity, mount, network,
  affected row data and migration history matched before and after.
- Lab resources were removed. The original Docker inventory of five stopped
  containers, ten image entries, five networks and two volumes matched the
  saved baseline.

## Native Windows 2.1.0 findings and 2.1.1 acceptance

The Windows 11 lab enrolled under SYSTEM, reported about every 30 seconds,
and stored 236 installed applications. Direct telemetry completed in 6.23
seconds and a valid PowerShell background sample completed in 17.89 seconds.
The monitor's 14-second job deadline discarded the latter. It reported
unavailable CPU, RAM, disk, uptime and security with an unknown OS. The
backend advanced health timestamps on all-NULL requests and reported a
perfect health score. A route to localhost chose the loopback interface,
which was absent from the adapter provider. CIM CPU failures were observed.
Inventory initially returned 404 and management 403 before endpoint status
was available. PowerShell parsing also found a malformed variable reference
in the legacy Windows heartbeat script. The installer publisher check was
verified with matching and different simulated certificates.

| Corrected criterion | Evidence |
|---|---|
| Presence continues while a slow collector runs, with independent delivery, sanitized failure diagnostics, and bounded cancellation | PowerShell 5.1 concurrency fixture completed a collector over 14 seconds, delivered zero early, logged a failed lane, and timed out another without blocking the successful lanes. Cadence under the installed SYSTEM tasks is still a native gate. |
| CPU, RAM, disk, uptime, processes and adapter metadata survive CIM failures | Read-only Windows 11 PowerShell 5.1 source sample returned CPU, RAM, disk/per-drive details, uptime, OS, a console session, processes and a separately selected local interface in 22.69 seconds. A separate two-snapshot native check obtained 153 valid process CPU percentages. Security-provider output under SYSTEM remains a native gate. |
| Missing, stale and real zero health values appear accurately | PostgreSQL regression checks cover empty/partial observations and expiry. Frontend tests cover status and metric freshness, including genuine zero. The additive 0027 migration was rehearsed on isolated PostgreSQL 17.12. |
| Early inventory is stored without presence and early authenticated management returns no work | The API regression checks both operations, rejects unauthorized polling and requires accepted core telemetry before enrollment confirmation. |
| Loopback, VPN, sessions and package recovery | PowerShell fixtures verify IPv4/IPv6 loopback selection and a remote VPN, no sessions and console/RDP serialization, publisher validation, integrity, and rollback. Verify the same scenarios end to end on the authorized native lab. |

Automated verification passed 48 Django/PostgreSQL tests, 75 frontend tests
in 22 suites, TypeScript, 32 PowerShell 5.1 checks, and the separate parse
audit of eight Windows scripts. Django detected no migration drift and the
2.1.1 catalog matched the release bytes. The test-only PostgreSQL, Docker
network, and tagged images were removed after testing.

The 2.1.1 catalog supersedes 2.1.0 for the unsigned lab. The user confirmed
native Windows lab acceptance complete. The final source review did not
rerun those installed-agent operations. Signed-package acceptance remains
required before a Windows production rollout. No installed agent, existing
lab database, or production service was changed during the final review.

## Final pre-push verification

The [release review](RELEASE_REVIEW.md) records the required prior credential
remediation, signing, and production rollback readiness. The final backend
suite passed 51 tests on PostgreSQL 17.12 and the frontend suite passed 77
tests in 22 files. Windows PowerShell passed 14 installer and 32 agent tests.
Docker verified the exact installer bytes and successful production-mode
readiness on the isolated fixture. The final candidate excludes the
previously tracked frontend dotenv, lab configuration and artifacts.

## File inventory

This is the exact allowlist for the proposed backend-only branch. In
production, this candidate holds Windows enrollment and modern package
distribution even if a pin is configured. It preserves existing B2 audit
behavior. The release owner deferred B2 credential rotation. See the
[push assessment](RELEASE_REVIEW.md) for the remaining credential decisions
and the legacy main-branch workflow transition.

The 2.1.1 installer bootstrap was subsequently corrected for unsigned lab
upgrades. It resolves the saved publisher pin separately from the annotated
PowerShell parameter, validates non-empty pins as exactly 40 hexadecimal
characters, and keeps the production origin pinned. The parameter-binding
and lifecycle tests use a scratch installer with simulated network, ACL, and
Task Scheduler calls. This installer correction does not change the four
artifacts in the immutable 2.1.1 release catalog.

The list excludes unrelated pre-existing workspace files and disposable test
data. Paths are relative to the repository root.

### Modified

- `.dockerignore`
- `.github/workflows/ci-cd.yml`
- `Backend/Installer/Linux/install_endpoint_agent.sh`
- `Backend/Installer/MAC/install_endpoint_agent.sh`
- `Backend/Installer/Windows/install_endpoint_agent.ps1`
- `Backend/Installer/Windows/windows_audit.ps1`
- `Backend/core/settings.py`
- `Backend/core/urls.py`
- `Backend/dashboard/api_views.py`
- `Backend/dashboard/health.py`
- `Backend/dashboard/management/commands/fetch_b2_reports.py`
- `Backend/dashboard/management/commands/start_scheduler.py`
- `Backend/dashboard/models.py`
- `Backend/dashboard/static/agents/health-monitor-macos.sh`
- `Backend/dashboard/static/agents/health-monitor-windows.ps1`
- `Backend/dashboard/static/agents/heartbeat-agent-windows.ps1`
- `Backend/dashboard/tests.py`
- `Backend/dashboard/urls.py`
- `Backend/dashboard/views.py`
- `Backend/dashboard/views_health_monitoring.py`
- `Backend/dashboard/views_realtime_monitoring.py`
- `Backend/heartbeat/windows/heartbeat.ps1`
- `Backend/sync_static_agents.py`
- `Backend/test_health.py`
- `Backend/test_watchguard.py`
- `DEPLOYMENT.md`
- `Dockerfile`
- `compose.production.yml`
- `compose.yml`
- `docker/entrypoint.sh`
- `docker/nginx.conf`
- `docker/supervisord.conf`
- `frontend/src/frontend/src/__tests__/app.test.tsx`
- `frontend/src/frontend/src/__tests__/auth.test.tsx`
- `frontend/src/frontend/src/__tests__/compare.test.tsx`
- `frontend/src/frontend/src/__tests__/dashboardShell.test.tsx`
- `frontend/src/frontend/src/__tests__/debug.test.tsx`
- `frontend/src/frontend/src/__tests__/debug2.test.tsx`
- `frontend/src/frontend/src/__tests__/diag.test.tsx`
- `frontend/src/frontend/src/__tests__/diag2.test.tsx`
- `frontend/src/frontend/src/__tests__/diag4.test.tsx`
- `frontend/src/frontend/src/__tests__/endpointDetail.test.tsx`
- `frontend/src/frontend/src/__tests__/inventory.test.tsx`
- `frontend/src/frontend/src/__tests__/liveStatus.test.tsx`
- `frontend/src/frontend/src/__tests__/overview.test.tsx`
- `frontend/src/frontend/src/__tests__/sidebar.test.tsx`
- `frontend/src/frontend/src/components/MetricsChart.tsx`
- `frontend/src/frontend/src/hooks/useLiveMetrics.ts`
- `frontend/src/frontend/src/lib/api-client.ts`
- `frontend/src/frontend/src/lib/endpoints.ts`
- `frontend/src/frontend/src/lib/format.ts`
- `frontend/src/frontend/src/lib/types.ts`
- `frontend/src/frontend/src/lib/useAuth.ts`
- `frontend/src/frontend/src/pages/ComparePage.tsx`
- `frontend/src/frontend/src/pages/EndpointDetailPage.tsx`
- `frontend/src/frontend/src/pages/InventoryPage.tsx`
- `frontend/src/frontend/src/pages/LiveMonitoring.tsx`
- `frontend/src/frontend/src/pages/LiveStatusPage.tsx`
- `frontend/src/frontend/src/pages/OverviewPage.tsx`
- `frontend/src/frontend/src/pages/PowerManagementPage.tsx`
- `frontend/src/frontend/src/pages/SignInPage.tsx`
- `frontend/src/frontend/src/test/authMock.ts`
- `frontend/src/frontend/src/test/setup.ts`

### New

- `.gitignore`
- `.gitattributes`
- `.github/workflows/deploy-production.yml`
- `Backend/.env.production.example`
- `Backend/Installer/Windows/package/release-lock.json`
- `Backend/Installer/Windows/package/windows-agent.ps1`
- `Backend/Installer/Windows/package/windows-integrity.ps1`
- `Backend/Installer/Windows/package/windows-version.txt`
- `Backend/Installer/Windows/test_windows_agent.ps1`
- `Backend/Installer/Windows/test_windows_installer.ps1`
- `Backend/dashboard/agent_enrollment.py`
- `Backend/dashboard/agent_telemetry.py`
- `Backend/dashboard/management/commands/cleanup_metrics_history.py`
- `Backend/dashboard/management/commands/migrate_release.py`
- `Backend/dashboard/management/commands/verify_runtime.py`
- `Backend/dashboard/migrations/0026_endpoint_telemetry.py`
- `Backend/dashboard/migrations/0027_endpoint_measurement_freshness.py`
- `Backend/dashboard/package_catalog.py`
- `Backend/dashboard/presence.py`
- `Backend/dashboard/readiness.py`
- `Backend/dashboard/services/b2.py`
- `Backend/dashboard/test_agent_telemetry.py`
- `Backend/dashboard/test_readiness.py`
- `Backend/dashboard/windows_package.py`
- `Backend/heartbeat/test_macos_health.sh`
- `READINESS_CHECKLIST.md`
- `RELEASE_REVIEW.md`
- `BACKEND_ONLY_PREFLIGHT.md`
- `NATIVE_WINDOWS_LAB.md`
- `docker/deploy-app.sh`
- `docker/test_deploy_app.sh`
- `frontend/src/frontend/.env.example`
- `frontend/src/frontend/src/__tests__/endpointTelemetry.test.tsx`
- `frontend/src/frontend/src/__tests__/powerManagement.test.tsx`
- `frontend/src/frontend/src/test/selectMock.tsx`

### Removed

- `frontend/src/frontend/.env`
