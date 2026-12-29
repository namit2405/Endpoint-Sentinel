import re
from secrets import compare_digest, token_urlsafe

from django.conf import settings
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.utils.timezone import now
from django.utils.dateparse import parse_datetime
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import IsAuthenticated

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .agent_telemetry import bearer_token, device_authorized, matching_mac, object_body, read_text, resolve_device, token_digest
from .models import (
    EndpointDevice, EndpointStatus, License, LicenseDeviceRecord, LicenseUsageLog,
    WindowsDeploymentBatch, WindowsDeploymentGrant,
)
from .services.power import normalize_mac
from .health import TELEMETRY_MAX_AGE
from .api_views import _account_type
from .package_catalog import PackageIntegrityError
from .windows_package import WINDOWS_PILOT_VERSION, windows_bootstrap_enabled, windows_package_enabled, windows_release_catalog


@csrf_exempt
@require_POST
def enroll_windows(request):
    """Enroll an authorized Windows device without exposing a database account."""
    return _enroll_endpoint(request, macos=False)


@csrf_exempt
@require_POST
def enroll_macos(request):
    if not settings.MACOS_STANDALONE_ENROLLMENT_ENABLED:
        return JsonResponse({"error": "macOS enrollment is disabled"}, status=503)
    return _enroll_endpoint(request, macos=True)


def _enroll_endpoint(request, *, macos):
    key = settings.WINDOWS_ENROLLMENT_KEY
    supplied = bearer_token(request)
    pattern = r"es[mn]_[A-Za-z0-9_-]{43}" if macos else r"es[wb]_[A-Za-z0-9_-]{43}"
    scoped = bool(supplied and re.fullmatch(pattern, supplied))
    if macos and not scoped:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    batch_enrollment = scoped and supplied.startswith(("esb_", "esn_"))
    if not scoped and (not supplied or not key or not compare_digest(token_digest(supplied), token_digest(key))):
        return JsonResponse({"error": "Unauthorized"}, status=401)
    production = settings.ENDPOINT_SENTINEL_PRODUCTION
    if scoped and not settings.WINDOWS_STANDALONE_COMPANY_ID:
        return JsonResponse({"error": "Standalone enrollment is disabled"}, status=503)
    if not scoped and production and not settings.WINDOWS_PILOT_DEVICE_ID:
        return JsonResponse({"error": "Windows enrollment is paused for this production release"}, status=503)
    try:
        data = object_body(request)
        hostname = read_text(data, "hostname", 100, required=True)
        key = None if scoped else read_text(data, "license_key", 50, required=True)
        token = read_text(data, "device_token", 64, required=True)
        if not re.fullmatch(r"[A-Za-z0-9_-]{43,64}", token):
            raise ValueError("Invalid device token")
        proposed_mac = read_text(data, "mac_address", 32)
        if proposed_mac:
            proposed_mac = normalize_mac(proposed_mac)
        recover = data.get("existing_install") is True
    except (ValueError, UnicodeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    if scoped and (recover or not proposed_mac):
        return JsonResponse({"error": "Standalone enrollment requires the authorized device MAC"}, status=403)
    if not scoped and production and not (recover and proposed_mac):
        return JsonResponse({"error": "The Windows pilot requires an existing device and its registered MAC"}, status=403)

    try:
        with transaction.atomic():
            grant = None
            unapproved_batch = None
            licenses = License.objects.select_for_update(of=("self",))
            if scoped:
                if batch_enrollment:
                    batch = WindowsDeploymentBatch.objects.select_for_update().filter(
                        token_digest=token_digest(supplied),
                    ).first()
                    if not batch or batch.revoked_at or (batch.expires_at and batch.expires_at <= now()):
                        return JsonResponse({"error": "Invalid deployment authorization"}, status=401)
                    batch_grants = WindowsDeploymentGrant.objects.filter(batch=batch)
                    grant = batch_grants.select_for_update().filter(mac_address=proposed_mac).first()
                    if grant and grant.revoked_at:
                        return JsonResponse({"error": "Invalid deployment authorization"}, status=401)
                    if not grant or grant.activation_id is None:
                        has_approval = grant and grant.expires_at and grant.expires_at > now()
                        if not macos and not has_approval and batch.token_digest != settings.WINDOWS_BATCH_APPROVAL_EXEMPT_DIGEST:
                            return JsonResponse({"error": "Invalid deployment authorization"}, status=401)
                        if batch_grants.filter(activation__isnull=False).count() >= batch.device_limit:
                            return JsonResponse({"error": "Rollout device limit reached"}, status=409)
                        if grant is None:
                            unapproved_batch = batch
                    authorized_license = batch.license_id
                else:
                    grant = WindowsDeploymentGrant.objects.select_for_update().filter(
                        token_digest=token_digest(supplied), batch__isnull=True,
                    ).first()
                    if (not grant or grant.revoked_at or not grant.expires_at or grant.expires_at <= now()
                            or grant.mac_address != proposed_mac):
                        return JsonResponse({"error": "Invalid deployment authorization"}, status=401)
                    authorized_license = grant.license_id
                licenses = licenses.filter(pk=authorized_license, company_id=settings.WINDOWS_STANDALONE_COMPANY_ID,
                                           company__status="active")
                if production and not macos:
                    if not settings.WINDOWS_PILOT_CATALOG_SHA256 or not settings.WINDOWS_PACKAGE_SIGNER_THUMBPRINT:
                        return JsonResponse({"error": "The approved Windows bootstrap catalog is unavailable"}, status=503)
                    windows_release_catalog()
            else:
                licenses = licenses.filter(license_key=key)
            license_obj = licenses.first()
            if not license_obj or not license_obj.is_valid():
                return JsonResponse({"error": "Invalid license"}, status=403)
            records = LicenseDeviceRecord.objects.select_for_update(of=("self",)).filter(
                license=license_obj, deactivated_at__isnull=True,
            )
            if recover and not proposed_mac:
                previous_macs = EndpointStatus.objects.filter(hostname__iexact=hostname).values("mac_address")
                matches = list(records.filter(
                    Q(endpoint_device__hostname__iexact=hostname)
                    | Q(endpoint__hostname__iexact=hostname)
                    | Q(mac_address__in=previous_macs)
                )[:2])
                if len(matches) != 1:
                    return JsonResponse({"error": "Supply the registered MAC for this upgrade"}, status=409)
                proposed_mac = normalize_mac(matches[0].mac_address)
            if not proposed_mac:
                raise ValueError("mac_address is required")

            activations = list(records.filter(matching_mac(proposed_mac))[:2])
            if len(activations) > 1:
                return JsonResponse({"error": "Ambiguous license activation"}, status=409)
            activation = activations[0] if activations else None
            if grant and grant.activation_id and (not activation or activation.pk != grant.activation_id):
                return JsonResponse({"error": "Deployment authorization was already used"}, status=409)
            if recover and not activation:
                return JsonResponse({"error": "MAC is not registered under this license"}, status=409)
            if not activation and not license_obj.can_add_device():
                return JsonResponse({"error": "License device limit reached"}, status=409)

            foreign_activation = LicenseDeviceRecord.objects.filter(
                matching_mac(proposed_mac), deactivated_at__isnull=True,
            ).exclude(license=license_obj).exists()
            if not activation and foreign_activation:
                return JsonResponse({"error": "Device is registered to another account"}, status=409)
            endpoints = list(EndpointStatus.objects.filter(matching_mac(proposed_mac))[:2])
            if len(endpoints) > 1:
                return JsonResponse({"error": "Ambiguous endpoint MAC identity"}, status=409)
            endpoint = endpoints[0] if endpoints else None
            device = resolve_device(proposed_mac, lock=True)
            digest = token_digest(token)
            if (macos and batch_enrollment and (activation or endpoint or device)
                    and (not device or device.agent_token_digest != digest)):
                return JsonResponse({"error": "Device is already registered"}, status=409)
            if production and not scoped:
                if not activation or not windows_package_enabled(device, activation):
                    return JsonResponse({"error": "Device and activation are outside the Windows pilot"}, status=403)
                windows_release_catalog()
            if device is None:
                identity = (activation.mac_address if activation else None) or (
                    endpoint.mac_address if endpoint else proposed_mac
                )
                device, _ = EndpointDevice.objects.get_or_create(
                    mac_address=identity,
                    defaults={"hostname": hostname, "os": "macOS" if macos else "Windows", "company": license_obj.company},
                )
                device = EndpointDevice.objects.select_for_update().get(pk=device.pk)
            foreign_owner = (
                device.company_id is not None and device.company_id != license_obj.company_id
            ) or (activation and activation.endpoint_device_id and activation.endpoint_device_id != device.pk)
            if (not device.is_active or foreign_owner
                    or (scoped and device.company_id != license_obj.company_id)):
                return JsonResponse({"error": "Device is registered to another account"}, status=409)
            if macos and not device.os.casefold().startswith(("mac", "darwin")):
                return JsonResponse({"error": "Device belongs to another platform"}, status=409)

            if grant and grant.activation_id and device.agent_token_digest != digest:
                return JsonResponse({"error": "Deployment authorization was already used"}, status=409)
            if device.agent_token_digest and device.agent_token_digest != digest:
                return JsonResponse({"error": "Device is already enrolled"}, status=409)
            device.agent_token_digest = digest
            device_fields = ["agent_token_digest", "updated_at"]
            if macos and device.agent_enforced_at is None:
                device.agent_enforced_at = now()
                device_fields.append("agent_enforced_at")
            device.save(update_fields=device_fields)
            if activation is None:
                activation = LicenseDeviceRecord.objects.create(
                    license=license_obj, mac_address=device.mac_address,
                    endpoint_device=device, endpoint=endpoint,
                )
                LicenseUsageLog.objects.create(
                    license=license_obj, action="activated", mac_address=device.mac_address,
                    status_code="SUCCESS", message="macOS agent enrolled" if macos else "Windows agent enrolled",
                )
            elif activation.endpoint_device_id is None:
                activation.endpoint_device = device
                activation.save(update_fields=["endpoint_device"])
            if unapproved_batch is not None:
                WindowsDeploymentGrant.objects.create(
                    batch=unapproved_batch, license=license_obj, mac_address=proposed_mac,
                    token_digest=token_digest(token_urlsafe(32)), activation=activation,
                )
            elif grant and grant.activation_id is None:
                grant.activation = activation
                grant.save(update_fields=["activation"])
        return JsonResponse({"status": "ok", "mac_address": device.mac_address})
    except (IntegrityError, ValueError):
        return JsonResponse({"error": "Device identity could not be enrolled"}, status=409)
    except PackageIntegrityError:
        return JsonResponse({"error": "Windows pilot package failed integrity validation"}, status=503)


@csrf_exempt
@require_POST
def confirm_windows(request):
    """Commit enforcement only after the installer has recorded a successful cutover."""
    try:
        mac = normalize_mac(request.headers.get("X-Endpoint-MAC", ""))
    except ValueError:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    with transaction.atomic():
        try:
            device = resolve_device(mac, lock=True)
        except ValueError:
            return JsonResponse({"error": "Ambiguous device identity"}, status=409)
        if device is None or not device_authorized(request, device, device_only=True):
            return JsonResponse({"error": "Unauthorized"}, status=401)
        if device.agent_enforced_at is None:
            if not windows_bootstrap_enabled(device):
                return JsonResponse({"error": "Windows enrollment is paused for this production release"}, status=503)
            if settings.ENDPOINT_SENTINEL_PRODUCTION:
                try:
                    windows_release_catalog()
                except PackageIntegrityError:
                    return JsonResponse({"error": "Windows pilot package failed integrity validation"}, status=503)
            endpoint = EndpointStatus.objects.filter(
                endpoint_device=device,
                last_seen__gte=now() - TELEMETRY_MAX_AGE,
            )
            if settings.ENDPOINT_SENTINEL_PRODUCTION:
                endpoint = endpoint.filter(agent_version=WINDOWS_PILOT_VERSION).first()
            else:
                endpoint = endpoint.filter(agent_version__startswith="2.").first()
            observed = (endpoint.telemetry_observed_at or {}) if endpoint else {}
            validated = parse_datetime(observed["validated_at"]) if observed.get("validated_at") else None
            if not (endpoint and validated and validated >= now() - TELEMETRY_MAX_AGE
                    and observed.get("validated_version") == endpoint.agent_version):
                return JsonResponse({"error": "Recent device-authenticated telemetry is required"}, status=409)
            device.agent_enforced_at = now()
            device.save(update_fields=["agent_enforced_at", "updated_at"])
    return JsonResponse({"status": "ok"})


@api_view(["POST"])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def recover_windows(request, device_id):
    """Revoke one device token with an explicit, account-authorized transition."""
    action = request.data.get("action") if isinstance(request.data, dict) else None
    confirmed = request.data.get("confirm_mac") if isinstance(request.data, dict) else None
    if action not in ("rotate", "restore_legacy") or not isinstance(confirmed, str):
        return JsonResponse({"error": "Action and mac_address confirmation are required"}, status=400)
    account = _account_type(request)
    with transaction.atomic():
        device = EndpointDevice.objects.select_for_update().filter(pk=device_id, is_active=True).first()
        if device is None:
            return JsonResponse({"error": "Device not found"}, status=404)
        records = LicenseDeviceRecord.objects.filter(
            Q(endpoint_device=device) | matching_mac(normalize_mac(device.mac_address)),
            deactivated_at__isnull=True,
        )
        if account == "company":
            company = getattr(request.user, "company_admin", None)
            allowed = company is not None and (
                device.company_id == company.pk
                or (device.company_id is None and records.filter(license__company_id=company.pk).exists())
            )
        else:
            allowed = account == "individual" and device.company_id is None and records.filter(
                license__individual__user=request.user,
            ).exists()
        if not allowed:
            return JsonResponse({"error": "Device not found"}, status=404)
        try:
            matches = normalize_mac(confirmed) == normalize_mac(device.mac_address)
        except ValueError:
            matches = False
        if not matches:
            return JsonResponse({"error": "MAC confirmation does not match the device"}, status=400)
        device.agent_token_digest = None
        if action == "restore_legacy":
            device.agent_enforced_at = None
        device.save(update_fields=["agent_token_digest", "agent_enforced_at", "updated_at"])
        for endpoint in EndpointStatus.objects.select_for_update().filter(endpoint_device=device):
            observed = endpoint.telemetry_observed_at or {}
            if observed.pop("validated_at", None):
                observed.pop("validated_version", None)
                endpoint.telemetry_observed_at = observed
                endpoint.save(update_fields=["telemetry_observed_at"])
        LogEntry.objects.log_action(
            user_id=request.user.pk,
            content_type_id=ContentType.objects.get_for_model(EndpointDevice).pk,
            object_id=str(device.pk), object_repr=device.hostname[:200],
            action_flag=CHANGE, change_message=f"Windows authentication transition: {action}",
        )
    return JsonResponse({"status": "ok"})
