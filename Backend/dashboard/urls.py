"""
Dashboard URL routing for API endpoints.

Dashboard REST API endpoints (for React/TypeScript frontend):
  GET  /api/dashboard/overview/      — fleet summary, charts, stats
  GET  /api/dashboard/inventory/     — filterable machine list
  GET  /api/dashboard/machine/<id>/  — detailed report for one endpoint
  GET  /api/dashboard/compare/       — side-by-side comparison of two machines
  GET  /api/dashboard/search/        — full-text search across fields

Licensing APIs (for license management):
  POST /api/licenses/validate/           — validate a license key
  POST /api/licenses/activate-device/    — activate a device with license
  POST /api/licenses/deactivate-device/  — deactivate a device
  GET  /api/licenses/status/             — get license and device status

Agent APIs (for endpoint agents):
  POST /api/heartbeat/               — receive heartbeat from endpoint agents
  POST /api/agent/health-monitoring/ — receive health metrics from endpoint agents
  GET  /api/endpoints/status/        — return live presence JSON
  GET  /api/agent/commands/<hostname>/           — agent fetches pending commands
  POST /api/agent/commands/<id>/result/          — agent reports command result

Power Management APIs:
  POST /api/endpoints/<hostname>/power/on/        — trigger WoL
  POST /api/endpoints/<hostname>/power/shutdown/  — queue shutdown
  POST /api/endpoints/<hostname>/power/restart/   — queue restart

Real-Time Monitoring APIs:
  GET  /api/endpoints/current/              — latest metrics for all endpoints
  GET  /api/endpoints/<hostname>/history/   — historical metrics for one endpoint
  GET  /api/endpoints/health-history/       — health history for filtered endpoints
  POST /api/endpoints/health-history/       — agents post metric snapshots

WatchGuard Cloud APIs:
  GET  /api/watchguard/devices/      — endpoint devices from WatchGuard Cloud
"""
from django.urls import path
from . import agent_enrollment, windows_package, views, api_views, auth_api, licensing_api, views_realtime_monitoring, watchguard_api, views_health_monitoring
from . import local_macos_audit, local_windows_audit, windows_update_api

app_name = "dashboard"

urlpatterns = [
    # ── Authentication APIs ────────────────────────────────────────────────
    path("api/auth/login/",    auth_api.login,      name="api_auth_login"),
    path("api/auth/verify-login/", auth_api.verify_login, name="api_auth_verify_login"),
    path("api/auth/logout/",   auth_api.logout,     name="api_auth_logout"),
    path("api/auth/user/",     auth_api.get_user,   name="api_auth_user"),

    # ── Dashboard REST API (for React frontend) ───────────────────────────
    path("api/dashboard/overview/",            api_views.overview,        name="api_overview"),
    path("api/dashboard/inventory/",           api_views.inventory,       name="api_inventory"),
    path("api/dashboard/fetch-latest/",        api_views.fetch_latest_reports, name="api_fetch_latest_reports"),
    path("api/dashboard/machine/<int:pk>/",    api_views.machine_detail,  name="api_machine_detail"),
    path("api/dashboard/machine/<int:pk>/download/", api_views.download_report, name="api_download_report"),
    path("api/dashboard/compare/",             api_views.compare,         name="api_compare"),
    path("api/dashboard/search/",              api_views.search,          name="api_search"),

    # ── Licensing APIs ─────────────────────────────────────────────────────
    path("api/licenses/validate/",             licensing_api.validate_license,        name="api_license_validate"),
    path("api/licenses/activate-device/",      licensing_api.activate_device,         name="api_license_activate"),
    path("api/licenses/deactivate-device/",    licensing_api.deactivate_device,       name="api_license_deactivate"),
    path("api/licenses/status/",               licensing_api.license_status,          name="api_license_status"),

    # ── Agent APIs ─────────────────────────────────────────────────────────
    path("api/agent/windows/package/<str:name>", windows_package.windows_package_file, name="api_windows_package"),
    path("api/agent/windows/releases/<str:version>/<str:name>", windows_update_api.package_file),
    path("api/agent/windows/updates/", windows_update_api.agent_update),
    path("api/agent/windows/egress/", windows_update_api.agent_egress),
    path("api/dashboard/agent-updates/", windows_update_api.dashboard_updates),
    path("api/agent/windows/audit-upload/", windows_package.windows_audit_upload, name="api_windows_audit_upload"),
    path("api/agent/windows/audit-upload/local/", local_windows_audit.receive_upload,
         name="api_windows_local_audit_upload"),
    path("api/agent/windows/confirm/", agent_enrollment.confirm_windows, name="api_windows_confirm"),
    path("api/devices/<uuid:device_id>/windows-auth/recover/", agent_enrollment.recover_windows, name="api_windows_recover"),
    path("api/agent/windows/enroll/", agent_enrollment.enroll_windows, name="api_windows_enroll"),
    path("api/agent/macos/enroll/", agent_enrollment.enroll_macos, name="api_macos_enroll"),
    path("api/agent/macos/audit/", local_macos_audit.receive_audit, name="api_macos_audit"),
    path("api/heartbeat/",                     views.heartbeat,                       name="api_heartbeat"),
    path("api/agent/heartbeat",                views.heartbeat,                       name="api_agent_heartbeat_compat"),
    path("api/agent/heartbeat/",               views.heartbeat,                       name="api_agent_heartbeat_compat_slash"),
    path("api/agent/health-monitoring/",       views_health_monitoring.health_monitoring, name="api_health_monitoring"),
    path("api/endpoints/status/",              views.endpoints_status,                name="api_endpoints_status"),
    path("api/agent/commands/<str:hostname>/", views.agent_fetch_commands,            name="api_agent_fetch_commands"),
    path("api/agent/commands/<int:command_id>/result/", views.agent_report_command_result, name="api_agent_report_result"),

    # ── Power Management APIs ──────────────────────────────────────────────
    path("api/endpoints/<str:hostname>/power/on/",       views.power_on_wol,      name="api_power_on"),
    path("api/endpoints/<str:hostname>/power/shutdown/", views.power_shutdown,    name="api_power_shutdown"),
    path("api/endpoints/<str:hostname>/power/restart/",  views.power_restart,     name="api_power_restart"),

    # ── Script Update APIs ─────────────────────────────────────────────────
    path("api/agent/manifest/",                              views.agent_manifest,          name="api_agent_manifest"),
    path("api/endpoints/update-scripts/all/",                views.update_scripts_all,      name="api_update_scripts_all"),
    path("api/endpoints/<str:hostname>/update-scripts/",     views.update_scripts_action,   name="api_update_scripts"),

    # ── Real-Time Monitoring APIs ──────────────────────────────────────────
    path("api/endpoints/current/",             views_realtime_monitoring.current_metrics,        name="api_current_metrics"),
    path("api/endpoints/<str:hostname>/history/", views_realtime_monitoring.historical_metrics, name="api_historical_metrics"),
    path("api/endpoints/health-history/",     views_realtime_monitoring.health_history,         name="api_health_history"),

    # ── WatchGuard Cloud APIs ──────────────────────────────────────────────
    path("api/watchguard/devices/",            watchguard_api.watchguard_devices,               name="watchguard_devices"),
]


