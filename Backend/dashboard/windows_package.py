"""Versioned Windows package and device-scoped audit upload."""

import re

from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.http import FileResponse, JsonResponse
from django.utils.timezone import now
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .agent_telemetry import device_authorized, object_body, resolve_device
from .services.power import normalize_mac
from .services.b2 import B2Unavailable, b2_client


from .package_catalog import PackageIntegrityError, WINDOWS_FILES, verified_catalog


def request_device(request):
    try:
        device = resolve_device(normalize_mac(request.headers.get("X-Endpoint-MAC", "")))
    except ValueError:
        return None
    return device if device and device_authorized(request, device, device_only=True) else None


def windows_package_enabled():
    # This backend-only release carries the unsigned 2.1.1 lab catalog.
    # Production publication needs a separate signed release and review.
    return not settings.ENDPOINT_SENTINEL_PRODUCTION


def windows_package_manifest():
    release = verified_catalog()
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
    if request_device(request) is None:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    if not windows_package_enabled():
        return JsonResponse({"error": "Windows package publication is paused for this production release"}, status=503)
    path = WINDOWS_FILES.get(name)
    if path is None:
        return JsonResponse({"error": "Unknown package file"}, status=404)
    try:
        verified_catalog()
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
