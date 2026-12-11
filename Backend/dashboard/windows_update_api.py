"""Scoped update controls and the enrolled Windows update protocol."""
import hashlib
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import IsAuthenticated

from .agent_telemetry import device_authorized, object_body
from .models import (
    EndpointDevice, EndpointStatus, WindowsAgentRelease, WindowsUpdateAssignment,
    WindowsUpdateEvent, WindowsUpdatePolicy, WindowsUpdateStatus,
)
from .windows_package import request_device, windows_package_enabled
from . import windows_updates as updates


def failure(message, status=400):
    return JsonResponse({"error": message}, status=status)


def device_for_updates(request):
    device = request_device(request)
    if device and device.company_id and windows_package_enabled(device):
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
        if not device_authorized(request, device, device_only=True) or not windows_package_enabled(device):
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


def eligible(company):
    return EndpointDevice.objects.filter(
        company=company, is_active=True, os__icontains="windows", agent_token_digest__isnull=False,
        status__isnull=False,
    ).exclude(agent_token_digest="")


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
    devices = list(eligible(company).select_related("status"))
    states = WindowsUpdateStatus.objects.in_bulk([d.pk for d in devices], field_name="device_id")
    assignments = WindowsUpdateAssignment.objects.filter(
        company=company, device__in=devices,
    ).prefetch_related("attempts").order_by("-pk")
    latest, successes = {}, {}
    for item in assignments:
        latest.setdefault(item.device_id, item)
        if item.verified_at:
            successes.setdefault(item.device_id, item.verified_at)
    for device in devices:
        if not windows_package_enabled(device):
            continue
        state = states.get(device.pk)
        item = latest.get(device.pk)
        payload["devices"].append({
            "id": str(device.pk), "hostname": device.hostname,
            "installed": (state.installed_version if state else "") or device.status.agent_version,
            "verified": state.verified_version if state else None,
            "pilot": bool(state and state.pilot),
            "last_check": state.checked_at if state else None,
            "last_success": successes.get(device.pk),
            "assignment": export_assignment(item, list(item.attempts.all())) if item else None,
        })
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
    query = eligible(company).select_for_update(of=("self",)).select_related("status").order_by("pk")
    if data.get("all") is not True:
        selected = {UUID(item) for item in selected}
        query = query.filter(pk__in=selected)
    devices = [device for device in query if windows_package_enabled(device)]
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
