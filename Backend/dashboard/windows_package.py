"""Versioned Windows package and device-scoped audit upload."""

import re

from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.http import FileResponse, JsonResponse
from django.utils.timezone import now
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .agent_telemetry import device_authorized, matching_mac, object_body, resolve_device
from .models import LicenseDeviceRecord
from .package_catalog import PackageIntegrityError, WINDOWS_FILES, verified_catalog
from .services.power import normalize_mac
from .services.b2 import B2Unavailable, b2_client
from . import local_windows_audit
from .windows_updates import LEGACY, bridge_for_device


WINDOWS_PILOT_VERSION = "2.1.2"


def request_device(request):
    try:
        device = resolve_device(normalize_mac(request.headers.get("X-Endpoint-MAC", "")))
    except ValueError:
        return None
    return device if device and device_authorized(request, device, device_only=True) else None


def windows_package_enabled(device=None, activation=None):
    if not settings.ENDPOINT_SENTINEL_PRODUCTION:
        return True
    if (device is None or not device.is_active
            or not settings.WINDOWS_PILOT_CATALOG_SHA256
            or not settings.WINDOWS_PACKAGE_SIGNER_THUMBPRINT):
        return False
    device_id = str(device.pk)
    if device_id == settings.WINDOWS_PILOT_DEVICE_ID:
        activation_id = settings.WINDOWS_PILOT_ACTIVATION_ID
    elif device.company_id == settings.WINDOWS_ROLLOUT_COMPANY_ID:
        activation_id = settings.WINDOWS_ROLLOUT_ACTIVATIONS.get(device_id)
    else:
        return False
    if not activation_id:
        return False
    if activation is None:
        activation = LicenseDeviceRecord.objects.select_related("license").filter(
            pk=activation_id, endpoint_device=device,
            deactivated_at__isnull=True,
        ).first()
    if (activation is None or activation.pk != activation_id
            or activation.endpoint_device_id != device.pk or activation.deactivated_at is not None
            or activation.license.company_id != device.company_id or not activation.license.is_valid()):
        return False
    try:
        return normalize_mac(activation.mac_address) == normalize_mac(device.mac_address)
    except ValueError:
        return False


def windows_release_catalog():
    if not settings.ENDPOINT_SENTINEL_PRODUCTION:
        return verified_catalog()
    release = verified_catalog(expected_sha256=settings.WINDOWS_PILOT_CATALOG_SHA256)
    if release["version"] != WINDOWS_PILOT_VERSION:
        raise PackageIntegrityError("Unexpected Windows pilot package version")
    return release


def windows_bootstrap_enabled(device):
    if windows_package_enabled(device):
        return True
    if (not device or not device.is_active or not settings.WINDOWS_STANDALONE_COMPANY_ID
            or device.company_id != settings.WINDOWS_STANDALONE_COMPANY_ID
            or not settings.WINDOWS_PACKAGE_SIGNER_THUMBPRINT
            or not settings.WINDOWS_PILOT_CATALOG_SHA256):
        return False
    return any(
        record.license.is_valid()
        for record in LicenseDeviceRecord.objects.filter(
            matching_mac(device.mac_address), endpoint_device=device, deactivated_at__isnull=True,
            license__company_id=device.company_id, license__company__status="active",
            windowsdeploymentgrant__isnull=False,
        ).select_related("license").distinct()
    )


def windows_package_manifest():
    release = windows_release_catalog()
    return {
        "version": release["version"],
        "signer_thumbprint": settings.WINDOWS_PACKAGE_SIGNER_THUMBPRINT,
        "files": {
            name: {"path": f"/api/agent/windows/package/{name}", "sha256": checksum}
            for name, checksum in release["sha256"].items()
        },
    }



@require_GET
def windows_package_file(request, name):
    device = request_device(request)
    if device is None:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    if not windows_bootstrap_enabled(device):
        return JsonResponse({"error": "Windows package publication is paused for this production release"}, status=503)
    if request.headers.get("X-Agent-Version", LEGACY) == LEGACY:
        bridge = bridge_for_device(device)
        if bridge:
            from .windows_update_api import package_response
            return package_response(bridge.release, name)
    path = WINDOWS_FILES.get(name)
    if path is None:
        return JsonResponse({"error": "Unknown package file"}, status=404)
    try:
        windows_release_catalog()
    except PackageIntegrityError:
        return JsonResponse({"error": "Windows release failed integrity validation"}, status=503)
    response = FileResponse(path.open("rb"), as_attachment=True, filename=name)
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def windows_audit_upload(request):
    device = request_device(request)
    if device is None:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    try:
        data = object_body(request)
        size = data.get("size")
        audit_id = data.get("audit_id", "")
        if not isinstance(audit_id, str) or (audit_id and not re.fullmatch(r"[0-9a-f]{32}", audit_id)):
            raise ValueError("Invalid audit ID")
        if type(size) is not int or not 0 < size <= 20 * 1024 * 1024:
            raise ValueError("Invalid report size")
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    if local_windows_audit.enabled(device):
        if not audit_id:
            return JsonResponse({"error": "An audit ID is required for local uploads"}, status=400)
        return local_windows_audit.issue_upload(device, audit_id, size)
    hostname = device.hostname
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", hostname):
        return JsonResponse({"error": "Invalid registered hostname"}, status=409)
    suffix = f"-{audit_id}" if audit_id else ""
    key = f"Windows/{hostname}/{hostname}-{device.pk}{suffix}.html"
    try:
        client = b2_client()
    except (B2Unavailable, BotoCoreError, ClientError):
        return JsonResponse({"error": "Audit storage unavailable"}, status=503)
    headers = {"x-amz-meta-endpoint-mac": device.mac_address, "x-amz-meta-collected-at": now().isoformat()}
    if audit_id:
        headers["x-amz-meta-audit-id"] = audit_id
    url = client.generate_presigned_url(
        "put_object",
        Params={
            "Bucket": settings.B2_BUCKET, "Key": key,
            "ContentType": "text/html", "ContentLength": size,
            "Metadata": {name.removeprefix("x-amz-meta-"): value for name, value in headers.items()},
        },
        ExpiresIn=300,
    )
    return JsonResponse({"status": "ok", "url": url, "headers": headers})
