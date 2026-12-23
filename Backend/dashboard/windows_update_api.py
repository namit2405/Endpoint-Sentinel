"""Scoped update controls and the enrolled Windows update protocol."""
import hashlib
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import IsAuthenticated

from .agent_telemetry import device_authorized, object_body
from .services.power import normalize_mac
from .models import (
    EndpointDevice, EndpointStatus, LicenseDeviceRecord, WindowsAgentRelease, WindowsUpdateAssignment,
    WindowsUpdateEvent, WindowsUpdatePolicy, WindowsUpdateStatus,
)
from .public_egress import observed_egress, public_egress_for_dashboard
from .windows_package import request_device, windows_package_enabled
from . import windows_updates as updates


def failure(message, status=400):
    return JsonResponse({"error": message}, status=status)


def device_for_updates(request):
    device = request_device(request)
    if device and managed_updates_allowed(device):
        return device
    return None


def package_response(release, name):
    manifest = updates.public_manifest(release)
    entry = manifest["files"].get(name)
    if not entry:
        return failure("Unknown package file", 404)
    data = updates.b64(release.artifacts[name], 256 * 1024)
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        return failure("Release integrity check failed", 503)
    response = HttpResponse(data, content_type="application/octet-stream")
    response["Cache-Control"] = "private, no-store"
    return response


@require_GET
def agent_egress(request):
    if not request_device(request):
        return failure("Unauthorized", 401)
    address = observed_egress(request)
    response = JsonResponse({"address": str(address) if address else None})
    response["Cache-Control"] = "private, no-store"
    return response


@require_GET
def package_file(request, version, name):
    if not updates.enabled():
        return failure("Windows updates disabled", 404)
    device = device_for_updates(request)
    if not device:
        return failure("Unauthorized", 401)
    assignment = WindowsUpdateAssignment.objects.select_related("release").filter(
        device=device, company_id=device.company_id, release_id=version,
        state__in=("offered", "installing"),
    ).first()
    if not assignment:
        return failure("Release not assigned", 404)
    return package_response(assignment.release, name)


@csrf_exempt
@require_POST
def agent_update(request):
    if not updates.enabled():
        return failure("Windows updates disabled", 404)
    device = device_for_updates(request)
    if not device:
        return failure("Unauthorized", 401)
    try:
        data = object_body(request)
        running = request.headers.get("X-Agent-Version", "")
        if updates.version(running) < updates.version(updates.BRIDGE):
            raise ValueError("Agent protocol not supported")
        action = data.get("action")
        if action not in ("check", "begin", "failed"):
            raise ValueError("Invalid update action")
    except ValueError as exc:
        return failure(str(exc))

    at = timezone.now()
    with transaction.atomic():
        device = EndpointDevice.objects.select_for_update().get(pk=device.pk)
        if not device_authorized(request, device, device_only=True) or not managed_updates_allowed(device):
            return failure("Unauthorized", 401)
        policy = WindowsUpdatePolicy.objects.filter(company_id=device.company_id).first()
        assignment = updates.open_assignment(device)
        if action == "check":
            state, _ = WindowsUpdateStatus.objects.get_or_create(device=device)
            state.checked_at, state.installed_version = at, running
            state.save(update_fields=["checked_at", "installed_version"])
            response = {
                "status": "ok", "offer": None,
                "interval_seconds": policy.interval_seconds if policy else 300,
                "jitter_seconds": policy.jitter_seconds if policy else 60,
            }
            if not updates.policy_allows(policy, at):
                return JsonResponse(response)
            if not assignment and policy.automatic and (policy.channel != "pilot" or state.pilot):
                target = getattr(policy, f"{policy.channel}_release")
                if (target and updates.version(target.pk) > updates.version(running)
                        and not WindowsUpdateAssignment.objects.filter(
                            device=device, release=target, company_id=device.company_id,
                            state__in=("failed", "rolled_back"),
                        ).exists()):
                    assignment = updates.create_assignment(device, target, policy.channel, running)
            if assignment and running == assignment.previous_version:
                attempt = updates.offer(assignment, at)
                if attempt:
                    response["offer"] = {
                        "assignment": assignment.pk, "attempt": attempt.number,
                        "operation": assignment.operation, "package": updates.public_manifest(assignment.release),
                        "envelope": assignment.release.envelope,
                    }
            return JsonResponse(response)

        if not assignment or data.get("assignment") != assignment.pk:
            return failure("Active assignment required", 409)
        attempt = assignment.attempts.order_by("-number").first()
        if not attempt or attempt.number != data.get("attempt") or attempt.finished_at:
            return failure("Active attempt required", 409)
        if running != assignment.previous_version:
            return failure("Unexpected running version", 409)
        if action == "begin":
            if assignment.state == "installing":
                return JsonResponse({"status": "ok"})
            if not updates.policy_allows(policy, at) or at >= attempt.offered_at + updates.OFFER_LEASE:
                return failure("Update authorization paused or expired", 409)
            attempt.started_at = at
            attempt.save(update_fields=["started_at"])
            updates.transition(assignment, "installing")
        else:
            attempt.finished_at = at
            reason = data.get("reason")
            attempt.outcome = reason if reason in (
                "manifest_verification_failed", "package_staging_failed", "activation_failed",
            ) else "agent_update_failed"
            attempt.save(update_fields=["finished_at", "outcome"])
            if attempt.number >= updates.MAX_ATTEMPTS:
                updates.transition(assignment, "failed", reason=attempt.outcome)
            else:
                updates.transition(assignment, "pending", reason=attempt.outcome)
        return JsonResponse({"status": "ok"})


def current_company(request):
    if request.headers.get("X-Account-Type") == "company":
        return getattr(request.user, "company_admin", None)
    return None


def active_seats():
    return LicenseDeviceRecord.objects.filter(deactivated_at__isnull=True).select_related("license")


def registered_devices(company):
    registered_ids = active_seats().filter(license__company=company).values("endpoint_device_id")
    return EndpointDevice.objects.filter(
        Q(company=company) | Q(company__isnull=True, pk__in=registered_ids), is_active=True,
    ).select_related(
        "company", "status",
    ).prefetch_related(Prefetch("license_records", queryset=active_seats(), to_attr="update_seats"))


def normalized_mac(value):
    try:
        return normalize_mac(value)
    except ValueError:
        return None


def managed_updates_allowed(device):
    if (not device.is_active or not device.company_id or device.company.status != "active"
            or "windows" not in (device.os or "").lower() or not device.agent_token_digest):
        return False
    if settings.ENDPOINT_SENTINEL_PRODUCTION:
        if not settings.WINDOWS_PACKAGE_SIGNER_THUMBPRINT:
            return False
        if device.company_id != settings.WINDOWS_STANDALONE_COMPANY_ID and not windows_package_enabled(device):
            return False

    seats = getattr(device, "update_seats", None)
    if seats is None:
        seats = active_seats().filter(endpoint_device=device, license__company_id=device.company_id)
    mac = normalized_mac(device.mac_address)
    return mac is not None and any(
        seat.license.company_id == device.company_id
        and normalized_mac(seat.mac_address) == mac
        and seat.license.is_valid()
        for seat in seats
    )


def unavailable_reason(device):
    if "windows" not in (device.os or "").lower():
        return "Managed updates require Windows"
    if not device.company_id or not device.agent_token_digest:
        return "Authenticated agent enrollment required"
    status = getattr(device, "status", None)
    try:
        running = updates.version(status.agent_version if status else "")
    except ValueError:
        return "Agent version has not reported"
    if running < updates.version(updates.LEGACY):
        return "Agent must be upgraded locally"
    if running == updates.version(updates.LEGACY) and not windows_package_enabled(device):
        return "Compatibility bridge requires an approved Windows pilot device"
    if not managed_updates_allowed(device):
        return "No eligible Windows license activation"
    return ""


def legacy_device_rows(company, devices):
    # Some registrations predate the canonical device link. Keep them visible
    # by their registered MAC, with the last reported version where available.
    seen = {normalized_mac(device.mac_address) or device.mac_address for device in devices}
    seats = list(active_seats().filter(
        license__company=company, endpoint_device__isnull=True,
    ).select_related("endpoint__endpoint_device").order_by("-pk"))
    statuses = {row.mac_address: row for row in EndpointStatus.objects.filter(
        endpoint_device__isnull=True, mac_address__in=[seat.mac_address for seat in seats],
    )}
    for seat in seats:
        mac = normalized_mac(seat.mac_address) or seat.mac_address
        if mac in seen:
            continue
        linked = seat.endpoint.endpoint_device if seat.endpoint else None
        if linked and (not linked.is_active or linked.company_id not in (None, company.pk)):
            continue
        seen.add(mac)
        status = seat.endpoint or statuses.get(seat.mac_address)
        yield {
            "id": f"seat-{seat.pk}", "hostname": status.hostname if status and status.hostname else mac,
            "installed": status.agent_version if status else "", "verified": None, "pilot": False,
            "last_check": None, "last_success": None, "assignment": None, "updatable": False,
            "unavailable_reason": "Authenticated agent enrollment required",
        }


def export_release(item):
    return {"version": item.pk, "notes": item.notes, "published_at": item.published_at}


def export_assignment(item, attempts):
    return {
        "id": item.pk, "target": item.release_id, "previous": item.previous_version,
        "state": item.state, "reason": item.reason, "operation": item.operation,
        "retry_count": max(0, len(attempts) - 1), "verified_at": item.verified_at,
    }


def dashboard_state(request, company):
    releases = list(WindowsAgentRelease.objects.defer("artifacts", "envelope"))
    releases.sort(key=lambda item: updates.version(item.pk), reverse=True)
    payload = {
        "enabled": updates.enabled(), "can_publish": request.user.is_superuser,
        "backend_version": settings.ENDPOINT_SENTINEL_BACKEND_VERSION,
        "releases": [export_release(item) for item in releases],
        "policy": None, "devices": [], "events": [],
    }
    if not company:
        return payload
    policy = WindowsUpdatePolicy.objects.filter(company=company).first() or WindowsUpdatePolicy()
    fields = ("automatic", "paused", "channel", "interval_seconds", "jitter_seconds",
              "window_start", "window_end", "pilot_release_id", "stable_release_id")
    payload["policy"] = {key: getattr(policy, key) for key in fields}
    devices = list(registered_devices(company))
    states = WindowsUpdateStatus.objects.in_bulk([d.pk for d in devices], field_name="device_id")
    assignments = WindowsUpdateAssignment.objects.filter(
        company=company, device__in=devices,
    ).prefetch_related("attempts").order_by("-pk")
    latest, successes = {}, {}
    for item in assignments:
        latest.setdefault(item.device_id, item)
        if item.verified_at:
            successes.setdefault(item.device_id, item.verified_at)
    at = timezone.now()
    for device in devices:
        reason = unavailable_reason(device)
        status = getattr(device, "status", None)
        state = states.get(device.pk)
        item = latest.get(device.pk)
        payload["devices"].append({
            "id": str(device.pk), "hostname": device.hostname,
            "installed": (status.agent_version if status else "") or (state.installed_version if state else ""),
            "verified": state.verified_version if state else None,
            "pilot": bool(state and state.pilot),
            "last_check": state.checked_at if state else None,
            "last_success": successes.get(device.pk),
            "updatable": not reason, "unavailable_reason": reason,
            "public_egress": public_egress_for_dashboard(status.network if status else None, at),
            "assignment": export_assignment(item, list(item.attempts.all())) if item else None,
        })
    payload["devices"].extend(legacy_device_rows(company, devices))
    payload["devices"].sort(key=lambda row: row["hostname"].casefold())
    payload["events"] = list(WindowsUpdateEvent.objects.filter(company=company)
        .order_by("-pk").values("kind", "created_at", "assignment_id", "actor_id", "detail")[:100])
    return payload


def set_policy(company, actor, data):
    policy, _ = WindowsUpdatePolicy.objects.select_for_update().get_or_create(company=company)
    for key in ("automatic", "paused"):
        if key in data:
            if type(data[key]) is not bool:
                raise ValueError("Invalid policy switch")
            setattr(policy, key, data[key])
    if "channel" in data:
        if data["channel"] not in ("pilot", "stable"):
            raise ValueError("Invalid channel")
        policy.channel = data["channel"]
    for key, minimum, maximum in (("interval_seconds", 60, 3600), ("jitter_seconds", 0, 300),
                                   ("window_start", 0, 1439), ("window_end", 0, 1439)):
        if key in data:
            value = data[key]
            if not (key.startswith("window_") and value is None) and (
                type(value) is not int or not minimum <= value <= maximum
            ):
                raise ValueError("Invalid scheduling policy")
            setattr(policy, key, value)
    if ((policy.window_start is None) != (policy.window_end is None)
            or policy.window_start is not None and policy.window_start == policy.window_end):
        raise ValueError("Specify a start and end for the UTC maintenance window")
    for key in ("pilot_release_id", "stable_release_id"):
        if key in data:
            if data[key] is not None:
                updates.version(data[key])
                if not WindowsAgentRelease.objects.filter(pk=data[key]).exists():
                    raise ValueError("Unknown release")
            setattr(policy, key, data[key])
    policy.save()
    WindowsUpdateEvent.objects.create(company=company, actor=actor, kind="policy_changed")


def assign_devices(company, actor, data):
    action = data["action"]
    selected = data.get("devices")
    if data.get("all") is not True and (
        not isinstance(selected, list) or not selected or len(selected) > 500
        or any(not isinstance(item, str) for item in selected)
    ):
        raise ValueError("Select eligible endpoints")
    query = registered_devices(company).select_for_update(of=("self",)).order_by("pk")
    if data.get("all") is not True:
        selected = {UUID(item) for item in selected}
        query = query.filter(pk__in=selected)
    devices = [device for device in query if not unavailable_reason(device)]
    if data.get("all") is not True and len(devices) != len(set(selected)):
        raise ValueError("One or more selected endpoints is unavailable")
    policy = WindowsUpdatePolicy.objects.filter(company=company).first()
    if not policy:
        raise ValueError("Configure the rollout policy first")
    channel = data.get("channel", policy.channel)
    if channel not in ("stable", "pilot"):
        raise ValueError("Invalid channel")
    if action == "pilot" and type(data.get("pilot")) is not bool:
        raise ValueError("Invalid pilot membership")
    for device in devices:
        if action == "pilot":
            WindowsUpdateStatus.objects.update_or_create(device=device, defaults={"pilot": data["pilot"]})
            WindowsUpdateEvent.objects.create(company=company, actor=actor, kind="pilot_membership_changed",
                                              detail={"device": str(device.pk), "pilot": data["pilot"]})
            continue
        if updates.open_assignment(device):
            if data.get("all") is True:
                continue
            raise ValueError("Endpoint already has an open deployment")
        previous = device.status.agent_version
        try:
            updates.version(previous)
        except ValueError:
            if data.get("all") is True:
                continue
            raise
        operation = "update"
        target = getattr(policy, f"{channel}_release")
        history = WindowsUpdateAssignment.objects.filter(device=device, company=company).order_by("-pk")
        if action == "retry":
            last = history.first()
            if not last or last.state not in ("failed", "rolled_back"):
                raise ValueError("Endpoint has no failed deployment to retry")
            target, operation = last.release, last.operation
        elif action == "rollback":
            last = history.filter(state="verified", release_id=previous).first()
            target = WindowsAgentRelease.objects.filter(pk=last.previous_version).first() if last else None
            operation = "rollback"
        if not target:
            raise ValueError("No approved release for this deployment")
        if previous == updates.LEGACY and target.pk != updates.BRIDGE:
            if data.get("all") is True:
                continue
            raise ValueError("Windows 2.1.2 must receive the compatibility bridge first")
        if (operation == "update" and updates.version(target.pk) <= updates.version(previous)
                or operation == "rollback" and updates.version(target.pk) >= updates.version(previous)):
            if data.get("all") is True:
                continue
            raise ValueError("Release version does not match the requested operation")
        updates.create_assignment(device, target, last.channel if action == "retry" else channel,
                                  previous, actor=actor, operation=operation)


@api_view(["GET", "POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def dashboard_updates(request):
    company = current_company(request)
    if not company and not request.user.is_superuser:
        return failure("Company update administrator required", 403)
    if not updates.enabled():
        if request.method == "GET":
            return JsonResponse({"enabled": False})
        return failure("Windows updates disabled", 404)
    if request.method == "GET":
        return JsonResponse(dashboard_state(request, company))
    try:
        # DRF parses the body once and applies the configured request limits.
        data = request.data
        action = data.get("action") if isinstance(data, dict) else None
        with transaction.atomic():
            if action == "publish":
                if not request.user.is_superuser:
                    return failure("Release publisher required", 403)
                envelope, artifacts = data.get("envelope"), data.get("artifacts")
                manifest, digest = updates.verify_release(envelope, artifacts)
                WindowsAgentRelease.objects.create(
                    version=manifest["version"], envelope=envelope, artifacts=artifacts,
                    notes=manifest["notes"], manifest_sha256=digest, published_by=request.user,
                )
            elif not company:
                return failure("Company update administrator required", 403)
            elif action == "policy":
                set_policy(company, request.user, data)
            elif action in ("deploy", "retry", "rollback", "pilot"):
                assign_devices(company, request.user, data)
            else:
                return failure("Invalid update action")
    except IntegrityError:
        return failure("Release or assignment already exists", 409)
    except (ValueError, TypeError):
        return failure("Invalid release, policy, or deployment request")
    return JsonResponse({"status": "ok"})
