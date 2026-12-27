"""
Views for agent-related APIs and power management operations.

Frontend dashboard views have been moved to api_views.py as REST endpoints.

Agent APIs:
  POST /api/heartbeat/              — receive heartbeat from endpoint agents
  GET  /api/endpoints/status/       — return live presence JSON for AJAX polling
  GET  /api/agent/commands/<hostname>/       — agent fetches pending commands
  POST /api/agent/commands/<id>/result/      — agent reports command result

Power Management:
  POST /api/endpoints/<hostname>/power/on/        — trigger WoL
  POST /api/endpoints/<hostname>/power/shutdown/  — queue shutdown
  POST /api/endpoints/<hostname>/power/restart/   — queue restart
"""
import json
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q, Window
from django.db.models.functions import RowNumber
from django.http import JsonResponse
from django.utils.timezone import now
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_http_methods
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import IsAuthenticated

from .models import EndpointDevice, EndpointReport, EndpointStatus, EndpointCommand, PowerActionLog
from .api_views import _scope_reports, _scope_statuses
from .agent_telemetry import PRESENCE_EPOCH, device_authorized, ingest, legacy_authorized, object_body, resolve_device
from .health import (
    DASHBOARD_FIELDS, LAST_COMPLETE_HEALTH, assess_health, fresh_value, observed_at,
    refresh_recorded_windows_health, utilization_averages,
)
from .presence import presence_at
from .public_egress import public_egress_for_dashboard
from .windows_package import request_device, windows_bootstrap_enabled, windows_package_enabled, windows_package_manifest
from .package_catalog import PackageIntegrityError
from .risk import calculate, DEDUCTIONS
from .services.power import normalize_mac, send_wol
from . import windows_updates


# ── Helpers ──────────────────────────────────────────────────────────────────

def _get_client_ip(request):
    """Extract client IP from request (for audit logging)."""
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        return x_forwarded_for.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '0.0.0.0')


def _check_api_key(request):
    """Return True if the request carries the correct Bearer token."""
    return legacy_authorized(request)


# ── Agent Heartbeat API ──────────────────────────────────────────────────────

@csrf_exempt
@require_POST
def heartbeat(request):
    return ingest(request, heartbeat=True, source_ip=_get_client_ip(request))



@api_view(["GET"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def endpoints_status(request):
    """
    GET /api/endpoints/status/
    Returns JSON array with status and health metrics for AJAX live-refresh.
    Returns only endpoint data owned by the authenticated account.
    """
    _now = now()

    rows = []
    statuses = list(_scope_statuses(request, EndpointStatus.objects.all()).select_related(
        "endpoint_device"
    ).order_by("hostname"))
    reports = _scope_reports(request, EndpointReport.objects.all()).order_by()
    by_device, by_mac = {}, {}
    for field, identities, grouped in (
        ("endpoint_device_id", {ep.endpoint_device_id for ep in statuses if ep.endpoint_device_id}, by_device),
        ("mac_address", {ep.mac_address for ep in statuses if ep.mac_address and not ep.endpoint_device_id}, by_mac),
    ):
        if not identities:
            continue
        ranked = reports.filter(**{f"{field}__in": identities}).annotate(
            readiness_rank=Window(
                expression=RowNumber(), partition_by=[F(field)],
                order_by=[F("report_date").desc(), F("pk").desc()],
            ),
        ).filter(readiness_rank__lte=3).order_by(field, "readiness_rank")
        for report in ranked:
            grouped.setdefault(getattr(report, field), []).append(report)
    averages = utilization_averages([ep.pk for ep in statuses if presence_at(ep.last_seen, _now) != "offline"], _now)
    for ep in statuses:
        delta = _now - ep.last_seen
        secs = int(delta.total_seconds())

        status = presence_at(ep.last_seen, _now)
        selected = by_device.get(ep.endpoint_device_id, []) if ep.endpoint_device_id else by_mac.get(ep.mac_address, [])
        latest_report = selected[0] if selected else None
        health = assess_health(ep, _now, averages.get(ep.pk)) if status != "offline" else None
        readings = {
            name: fresh_value(ep, name, _now)
            for name in ("cpu_percent", "memory_percent", "disk_percent", "uptime_seconds",
                         "user_sessions", "network", "process_count", "firewall_active",
                         "antivirus_active", "firewall_products", "antivirus_products",
                         "disk_details", "running_apps")
        }
        last_reported_health = None
        sample_at = ep.health_sample_at or ep.last_health_check
        if status == "offline" and sample_at is not None:
            recorded = (ep.telemetry_observed_at or {}).get(LAST_COMPLETE_HEALTH)
            if not recorded:
                evaluated_at = ep.last_health_check or sample_at
                recorded = assess_health(ep, evaluated_at)
            else:
                recorded = refresh_recorded_windows_health(recorded)
            timestamps = {name: observed_at(ep, name) for name in DASHBOARD_FIELDS}
            last_reported_health = {
                "sample_at": sample_at.isoformat(),
                "health_score": recorded["score"],
                "health_status": recorded["status"],
                "breakdown": recorded,
                "observed_at": {name: stamp.isoformat() for name, stamp in timestamps.items() if stamp},
                **{
                    name: getattr(ep, name) if timestamps[name] else None for name in DASHBOARD_FIELDS
                },
            }

        if secs < 60:
            last_seen_str = f"{secs} sec ago"
        elif secs < 3600:
            last_seen_str = f"{secs // 60} min ago"
        else:
            last_seen_str = f"{secs // 3600} hr ago"

        rows.append({
            "hostname": ep.hostname,
            "endpoint_device_id": str(ep.endpoint_device_id) if ep.endpoint_device_id else None,
            "location": ep.endpoint_device.location if ep.endpoint_device_id else None,
            "mac_address": ep.mac_address or "N/A",
            "status": status,
            "os": ep.os,
            "ip_address": str(ep.ip_address) if ep.ip_address else None,
            "username": ep.username,
            "last_active_user": (ep.telemetry_observed_at or {}).get("last_active_user") or ep.username or None,
            "agent_version": ep.agent_version,
            "last_seen": ep.last_seen.isoformat(),
            "last_seen_display": last_seen_str,
            "health_score": health["score"] if health else None,
            "health_status": health["status"] if health else "unknown",
            "health_breakdown": health,
            "last_reported_health": last_reported_health,
            **readings,
            "public_egress": public_egress_for_dashboard(readings["network"], _now),
            "metric_states": {
                name: "fresh" if value is not None else "stale" if getattr(ep, name) is not None
                and ep.last_health_check else "unavailable"
                for name, value in readings.items()
            },
            "connection_started_at": ep.connection_started_at.isoformat() if ep.connection_started_at else None,
            "last_health_check": ep.last_health_check.isoformat() if ep.last_health_check else None,
            "health_sample_at": ep.health_sample_at.isoformat() if ep.health_sample_at else None,
            "last_inventory_check": ep.last_inventory_check.isoformat() if ep.last_inventory_check else None,
            "wol_enabled": ep.wol_enabled,
            "device_type": getattr(ep.endpoint_device, "device_type", "physical") if ep.endpoint_device else "physical",
            "installed_apps": ep.installed_apps if ep.installed_apps else [],
        })

        if selected:
            report_data = {
                field: getattr(latest_report, field)
                for field in (
                    "firewall_enabled", "antivirus_installed", "antivirus_tamper",
                    "encryption_enabled", "secure_boot_enabled", "tpm_present",
                    "ssh_enabled", "auditd_enabled", "passwordless_sudo",
                    "sip_enabled", "gatekeeper_enabled", "anydesk_running",
                    "teamviewer_running", "chrome_remote_desktop", "rdp_open",
                    "usb_storage_enabled", "screen_lock_enabled", "pending_updates",
                    "pass_max_days", "lockout_threshold",
                )
            }
            report_data["os_type"] = latest_report.os_type
            _, _, finding_keys = calculate(report_data)
            finding_labels = {
                "firewall_off": "Firewall disabled",
                "antivirus_missing": "Antivirus not installed",
                "tamper_protection_off": "Tamper protection disabled",
                "encryption_off": "Disk encryption disabled",
                "secure_boot_off": "Secure Boot disabled",
                "tpm_missing": "TPM not present",
                "ssh_enabled": "SSH service running",
                "auditd_missing": "Audit daemon not installed",
                "passwordless_sudo": "Passwordless sudo allowed",
                "sip_disabled": "SIP disabled",
                "gatekeeper_disabled": "Gatekeeper disabled",
                "updates_6_20": "6-20 pending updates",
                "updates_20_plus": "More than 20 pending updates",
            }
            history = [
                {
                    "report_id": report.id,
                    "report_date": report.report_date.isoformat(),
                    "s3_object_key": report.s3_object_key,
                }
                for report in selected
            ]
            rows[-1]["audit"] = {
                "report_id": latest_report.id,
                "cpu": latest_report.cpu,
                "cpu_model": latest_report.cpu_model,
                "ram": latest_report.ram,
                "architecture": latest_report.architecture,
                "disk_percent": latest_report.raw_data.get("disk_usage_percent") if latest_report.raw_data else None,
                "report_date": latest_report.report_date.isoformat(),
                "pending_updates": latest_report.pending_updates,
                "last_patch_date": latest_report.last_patch_date.isoformat() if latest_report.last_patch_date else None,
                "pass_max_days": latest_report.pass_max_days,
                "risk_score": latest_report.risk_score,
                "risk_level": latest_report.risk_level,
                "firewall_enabled": latest_report.firewall_enabled,
                "encryption_enabled": latest_report.encryption_enabled,
                "antivirus_installed": latest_report.antivirus_installed,
                "antivirus_realtime": latest_report.antivirus_realtime,
                "secure_boot_enabled": latest_report.secure_boot_enabled,
                "tpm_present": latest_report.tpm_present,
                "ssh_enabled": latest_report.ssh_enabled,
                "auditd_enabled": latest_report.auditd_enabled,
                "passwordless_sudo": latest_report.passwordless_sudo,
                "sip_enabled": latest_report.sip_enabled,
                "gatekeeper_enabled": latest_report.gatekeeper_enabled,
                "anydesk_running": latest_report.anydesk_running,
                "teamviewer_running": latest_report.teamviewer_running,
                "chrome_remote_desktop": latest_report.chrome_remote_desktop,
                "rdp_open": latest_report.rdp_open,
                "usb_storage_enabled": latest_report.usb_storage_enabled,
                "screen_lock_enabled": latest_report.screen_lock_enabled,
                "risk_findings": [
                    {
                        "key": key,
                        "label": finding_labels.get(key, key.replace("_", " ").title()),
                        "points": DEDUCTIONS[key],
                    }
                    for key in finding_keys
                ],
                "history": history,
            }

    return JsonResponse({"endpoints": rows})


# ── Agent Command API ────────────────────────────────────────────────────────

def _command_endpoint(request, hostname):
    endpoints = EndpointStatus.objects.select_related("endpoint_device").filter(hostname__iexact=hostname)
    mac = request.headers.get("X-Endpoint-MAC")
    if mac:
        device = resolve_device(normalize_mac(mac))
        if device is None:
            return None
        endpoints = endpoints.filter(endpoint_device=device)
    matches = list(endpoints[:2])
    if len(matches) != 1:
        return None
    endpoint = matches[0]
    return endpoint if device_authorized(request, endpoint.endpoint_device) else None


@csrf_exempt
@require_http_methods(["GET"])
def agent_fetch_commands(request, hostname):
    try:
        endpoint = _command_endpoint(request, hostname)
        if endpoint is None:
            device = request_device(request)
            if device and device.hostname.casefold() == hostname.casefold() and not EndpointStatus.objects.filter(
                endpoint_device=device,
            ).exists():
                return JsonResponse({"commands": [], "ready": False})
    except ValueError:
        endpoint = None
    if endpoint is None:
        return JsonResponse({"error": "Unauthorized"}, status=403)
    if endpoint.last_seen == PRESENCE_EPOCH:
        return JsonResponse({"commands": [], "ready": False})

    with transaction.atomic():
        if (windows_updates.enabled() and endpoint.endpoint_device_id
                and request.headers.get("X-Agent-Version") == windows_updates.LEGACY):
            device = EndpointDevice.objects.select_for_update().get(pk=endpoint.endpoint_device_id)
            if device.company_id and device_authorized(request, device, device_only=True) and windows_package_enabled(device):
                windows_updates.offer_bridge(device, endpoint, now())
        retryable = Q(command="update_scripts")
        if endpoint.endpoint_device and endpoint.endpoint_device.agent_enforced_at:
            retryable = Q()
        available = Q(status__in=["pending", "delivering"]) | (
            Q(status="delivered", sent_at__lt=now() - timedelta(minutes=2)) & retryable
        )
        commands = list(
            EndpointCommand.objects.select_for_update()
            .filter(available, endpoint=endpoint).order_by("created_at")
            .values("id", "command")[:20]
        )
        EndpointCommand.objects.filter(id__in=[command["id"] for command in commands]).update(
            status="delivered", sent_at=now(),
        )
    return JsonResponse({"commands": commands})


@csrf_exempt
@require_POST
def agent_report_command_result(request, command_id):
    command = EndpointCommand.objects.select_related("endpoint__endpoint_device").filter(pk=command_id).first()
    if command is None or not device_authorized(request, command.endpoint.endpoint_device):
        return JsonResponse({"error": "Unauthorized"}, status=403)
    try:
        data = object_body(request)
        status = data.get("status")
        message = data.get("message", "")
        if status not in ("success", "failed") or not isinstance(message, str):
            raise ValueError("Invalid command result")
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    with transaction.atomic():
        finished = now()
        if (windows_updates.enabled() and command.endpoint.endpoint_device_id
                and command.command == "update_scripts"):
            device = EndpointDevice.objects.select_for_update().get(pk=command.endpoint.endpoint_device_id)
            if device_authorized(request, device, device_only=True):
                windows_updates.record_bridge_result(device, command_id, status, finished)
        EndpointCommand.objects.filter(pk=command_id, status="delivered").update(
            status=status, result_message=message[:2000], completed_at=finished,
        )
    return JsonResponse({"status": "ok"})


@api_view(["POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def power_on_wol(request, hostname):
    """
    POST /api/endpoints/<hostname>/power/on/
    Trigger Wake-on-LAN for an offline endpoint.
    """
    try:
        endpoint = _management_endpoints(request).get(hostname=hostname)
    except (EndpointStatus.DoesNotExist, EndpointStatus.MultipleObjectsReturned):
        return JsonResponse(
            {"success": False, "message": f"Endpoint '{hostname}' not found"},
            status=404
        )

    if not endpoint.mac_address:
        PowerActionLog.objects.create(
            user=request.user,
            endpoint=endpoint,
            operation='power_on',
            status='failed',
            message='MAC address not available for WoL',
            source_ip=_get_client_ip(request),
        )
        return JsonResponse({
            "success": False,
            "message": "MAC address unavailable for this endpoint. "
                       "Ensure the agent has reported it during heartbeat.",
        }, status=400)

    if endpoint.wol_enabled is False:
        PowerActionLog.objects.create(
            user=request.user,
            endpoint=endpoint,
            operation='power_on',
            status='failed',
            message='WoL not enabled on endpoint',
            source_ip=_get_client_ip(request),
        )
        return JsonResponse({
            "success": False,
            "message": "WoL is not enabled on this endpoint. "
                       "Check BIOS/UEFI settings or network configuration.",
        }, status=400)

    result = send_wol(endpoint.mac_address)

    if result["success"]:
        PowerActionLog.objects.create(
            user=request.user,
            endpoint=endpoint,
            operation='power_on',
            status='success',
            message=result["message"],
            source_ip=_get_client_ip(request),
        )
        return JsonResponse({
            "success": True,
            "message": result["message"],
            "mac_address": result.get("mac_normalized"),
        })
    else:
        PowerActionLog.objects.create(
            user=request.user,
            endpoint=endpoint,
            operation='power_on',
            status='failed',
            message=result["message"],
            source_ip=_get_client_ip(request),
        )
        return JsonResponse({
            "success": False,
            "message": result["message"],
        }, status=500)


@api_view(["POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def power_shutdown(request, hostname):
    """
    POST /api/endpoints/<hostname>/power/shutdown/
    Queue a shutdown command for the endpoint.
    """
    try:
        endpoint = _management_endpoints(request).get(hostname=hostname)
    except (EndpointStatus.DoesNotExist, EndpointStatus.MultipleObjectsReturned):
        return JsonResponse(
            {"success": False, "message": f"Endpoint '{hostname}' not found"},
            status=404
        )

    if endpoint.presence == 'offline':
        PowerActionLog.objects.create(
            user=request.user,
            endpoint=endpoint,
            operation='shutdown',
            status='failed',
            message='Endpoint offline — cannot queue command',
            source_ip=_get_client_ip(request),
        )
        return JsonResponse({
            "success": False,
            "message": "Endpoint is offline. Command cannot be delivered.",
        }, status=400)

    cmd = EndpointCommand.objects.create(
        endpoint=endpoint,
        command='shutdown',
        requested_by=request.user,
    )

    PowerActionLog.objects.create(
        user=request.user,
        endpoint=endpoint,
        operation='shutdown',
        status='requested',
        message=f'Shutdown command queued (ID: {cmd.id})',
        source_ip=_get_client_ip(request),
    )

    return JsonResponse({
        "success": True,
        "message": f"Shutdown command queued (ID: {cmd.id}). "
                   f"Agent will execute within {settings.COMMAND_POLL_INTERVAL} seconds.",
        "command_id": cmd.id,
    })


@api_view(["POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def power_restart(request, hostname):
    """
    POST /api/endpoints/<hostname>/power/restart/
    Queue a restart command for the endpoint.
    """
    try:
        endpoint = _management_endpoints(request).get(hostname=hostname)
    except (EndpointStatus.DoesNotExist, EndpointStatus.MultipleObjectsReturned):
        return JsonResponse(
            {"success": False, "message": f"Endpoint '{hostname}' not found"},
            status=404
        )

    if endpoint.presence == 'offline':
        PowerActionLog.objects.create(
            user=request.user,
            endpoint=endpoint,
            operation='restart',
            status='failed',
            message='Endpoint offline — cannot queue command',
            source_ip=_get_client_ip(request),
        )
        return JsonResponse({
            "success": False,
            "message": "Endpoint is offline. Command cannot be delivered.",
        }, status=400)

    cmd = EndpointCommand.objects.create(
        endpoint=endpoint,
        command='restart',
        requested_by=request.user,
    )

    PowerActionLog.objects.create(
        user=request.user,
        endpoint=endpoint,
        operation='restart',
        status='requested',
        message=f'Restart command queued (ID: {cmd.id})',
        source_ip=_get_client_ip(request),
    )

    return JsonResponse({
        "success": True,
        "message": f"Restart command queued (ID: {cmd.id}). "
                   f"Agent will execute within {settings.COMMAND_POLL_INTERVAL} seconds.",
        "command_id": cmd.id,
    })


# ── Agent Manifest ───────────────────────────────────────────────────────────

@csrf_exempt
def agent_manifest(request):
    """
    GET /api/agent/manifest/
    Headers: Authorization: Bearer <HEARTBEAT_API_KEY>
    Returns the current agent version and download URLs for each OS/script.
    """
    device = request_device(request)
    if not _check_api_key(request) and device is None:
        return JsonResponse({"error": "Unauthorized"}, status=401)

    package = None
    if device is not None and request.headers.get("X-Agent-Version") and windows_bootstrap_enabled(device):
        try:
            bridge = (windows_updates.bridge_for_device(device)
                      if request.headers["X-Agent-Version"] == windows_updates.LEGACY else None)
            package = windows_updates.public_manifest(bridge.release, alias=True) if bridge else windows_package_manifest()
        except PackageIntegrityError:
            return JsonResponse({"error": "Windows release failed integrity validation"}, status=503)
    version = getattr(settings, 'AGENT_CURRENT_VERSION', '1.4')

    base = settings.AGENT_PUBLIC_ORIGIN.rstrip('/')

    return JsonResponse({
        "current_version": version,
        "windows_package": package,
        "scripts": {
            "linux": {
                "heartbeat": f"{base}/static/agents/heartbeat-agent-linux.sh",
                "health":    f"{base}/static/agents/health-monitor-linux.sh",
                "supabase":  f"{base}/static/agents/supabase_agent.py",
            },
            "windows": {
                "heartbeat": f"{base}/static/agents/heartbeat-agent-windows.ps1",
                "health":    f"{base}/static/agents/health-monitor-windows.ps1",
                "supabase":  f"{base}/static/agents/supabase_agent.py",
            },
            "macos": {
                "heartbeat": f"{base}/static/agents/heartbeat-agent-macos.sh",
                "health":    f"{base}/static/agents/health-monitor-macos.sh",
                "supabase":  f"{base}/static/agents/supabase_agent.py",
            },
        },
    })


# ── Update Scripts — single endpoint ─────────────────────────────────────────

@api_view(["POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def update_scripts_action(request, hostname):
    """
    POST /api/endpoints/<hostname>/update-scripts/
    Queue an update_scripts command for one endpoint.
    """
    try:
        endpoint = _management_endpoints(request).get(hostname=hostname)
    except (EndpointStatus.DoesNotExist, EndpointStatus.MultipleObjectsReturned):
        return JsonResponse(
            {"success": False, "message": f"Endpoint '{hostname}' not found"},
            status=404,
        )

    if endpoint.presence == 'offline':
        return JsonResponse(
            {"success": False, "message": "Endpoint is offline. Command cannot be delivered."},
            status=400,
        )

    cmd = EndpointCommand.objects.create(
        endpoint=endpoint,
        command='update_scripts',
        requested_by=request.user,
    )

    return JsonResponse({
        "success": True,
        "message": (
            f"Script update command queued (ID: {cmd.id}). "
            f"Agent will execute within {settings.COMMAND_POLL_INTERVAL} seconds."
        ),
        "command_id": cmd.id,
    })


# ── Update Scripts — all online endpoints ────────────────────────────────────

@api_view(["POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def update_scripts_all(request):
    """
    POST /api/endpoints/update-scripts/all/
    Queue an update_scripts command for every currently online endpoint.
    """
    # Preserve the stricter heartbeat window for bulk management commands.
    cutoff = now() - timedelta(minutes=1)
    online_endpoints = _management_endpoints(request).filter(last_seen__gte=cutoff)

    queued = []
    for endpoint in online_endpoints:
        cmd = EndpointCommand.objects.create(
            endpoint=endpoint,
            command='update_scripts',
            requested_by=request.user,
        )
        queued.append({"hostname": endpoint.hostname, "command_id": cmd.id})

    return JsonResponse({
        "success": True,
        "queued": len(queued),
        "endpoints": queued,
        "message": (
            f"Script update queued for {len(queued)} online endpoint(s). "
            f"Agents will execute within {settings.COMMAND_POLL_INTERVAL} seconds."
        ),
    })



def _management_endpoints(request):
    endpoints = EndpointStatus.objects.filter(Q(endpoint_device__isnull=True) | Q(endpoint_device__is_active=True))
    if request.user.is_superuser:
        return endpoints
    return _scope_statuses(request, endpoints)

