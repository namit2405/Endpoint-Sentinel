"""Store device-authorized Windows audit uploads on the reports volume."""

import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.http import JsonResponse
from django.urls import reverse
from django.utils.timezone import now
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from parsers import windows_parser

from .models import EndpointDevice, EndpointReport
from .risk import calculate

LOCAL_STORAGE_PROVIDER = "managed-local"
UPLOAD_HEADER = "X-Endpoint-Audit-Upload"
UPLOAD_SALT = "windows-local-audit-v1"
UPLOAD_EXPIRY_SECONDS = 300
PILOT_DEVICES = {"SAPC-089": None, "DELL": "A4:C3:F0:2E:19:09"}


def enabled(device):
    if not device.is_active:
        return False
    if device.mac_address.upper() in {mac.upper() for mac in settings.WINDOWS_LOCAL_AUDIT_MACS}:
        return True
    hostname = device.hostname.upper()
    if not (
        settings.WINDOWS_LOCAL_AUDIT_PILOT_ENABLED
        and hostname in PILOT_DEVICES
        and device.company_id == settings.WINDOWS_STANDALONE_COMPANY_ID
        and (device.os or "").casefold().startswith("windows")
    ):
        return False
    registered_mac = PILOT_DEVICES[hostname]
    if registered_mac:
        return device.mac_address.upper() == registered_mac
    return not EndpointDevice.objects.filter(
        company_id=device.company_id, hostname__iexact=hostname, is_active=True,
    ).exclude(pk=device.pk).exists()


def report_root():
    return settings.REPORTS_BASE_DIR / "managed-windows"


def local_report_path(report):
    path = Path(report.report_file).resolve()
    if not path.is_relative_to(report_root().resolve()):
        raise FileNotFoundError("Invalid local audit report path.")
    return path


def issue_upload(device, audit_id, size):
    token = signing.dumps(
        {"device": str(device.pk), "audit": audit_id, "size": size,
         "agent": credential_binding(device)},
        salt=UPLOAD_SALT,
    )
    url = settings.AGENT_PUBLIC_ORIGIN.rstrip("/") + reverse("dashboard:api_windows_local_audit_upload")
    return JsonResponse({"status": "ok", "url": url, "headers": {UPLOAD_HEADER: token}})


def credential_binding(device):
    if not device.agent_token_digest:
        return None
    return signing.Signer(salt=UPLOAD_SALT + ".device").signature(device.agent_token_digest)


@csrf_exempt
@require_http_methods(["PUT"])
def receive_upload(request):
    try:
        grant = signing.loads(
            request.headers.get(UPLOAD_HEADER, ""), salt=UPLOAD_SALT, max_age=UPLOAD_EXPIRY_SECONDS,
        )
    except signing.BadSignature:
        return JsonResponse({"error": "Unauthorized"}, status=401)
    device = EndpointDevice.objects.filter(pk=grant["device"]).first()
    if not device or not enabled(device) or credential_binding(device) != grant["agent"]:
        return JsonResponse({"error": "Unauthorized"}, status=401)

    size = grant["size"]
    if request.content_type != "text/html" or request.META.get("CONTENT_LENGTH") != str(size):
        return JsonResponse({"error": "Invalid audit request"}, status=400)
    folder = report_root() / str(device.pk)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination = folder / f'{grant["audit"]}.html'
    with NamedTemporaryFile(dir=folder, suffix=".html", delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        with staged.open("wb") as output:
            remaining = size
            while remaining:
                chunk = request.read(min(remaining, 65536))
                if not chunk:
                    return JsonResponse({"error": "Incomplete audit upload"}, status=400)
                output.write(chunk)
                remaining -= len(chunk)
        data = windows_parser.parse(staged)
        with transaction.atomic():
            device = EndpointDevice.objects.select_for_update().get(pk=device.pk)
            if not enabled(device) or credential_binding(device) != grant["agent"]:
                return JsonResponse({"error": "Unauthorized"}, status=401)
            already_imported = EndpointReport.objects.filter(
                report_file=str(destination), endpoint_device=device,
            ).exists()
            if already_imported and destination.is_file():
                return JsonResponse({"status": "ok"})
            os.replace(staged, destination)
            if not already_imported:
                save_report(device, destination, data)
        return JsonResponse({"status": "ok"})
    finally:
        staged.unlink(missing_ok=True)


def save_report(device, destination, data):
    score, level, _ = calculate(data)
    processor = data.get("cpu", "")
    cores = re.search(r"\b(\d+)\s+(?:CPU\s+)?cores?\b", processor, re.IGNORECASE)
    model_fields = {field.name for field in EndpointReport._meta.concrete_fields}
    fields = {key: value for key, value in data.items() if key in model_fields}
    fields.update(
        endpoint_device=device, hostname=device.hostname, mac_address=device.mac_address,
        os_type="windows", report_date=now(), report_file=str(destination),
        storage_provider=LOCAL_STORAGE_PROVIDER, cpu=f"{cores[1]} cores" if cores else "",
        cpu_model=processor.splitlines()[0][:255] if processor else "",
        risk_score=score, risk_level=level,
    )
    EndpointReport.objects.create(**fields)
