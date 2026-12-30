"""Ingest a macOS hardware and security snapshot from an enrolled device."""

import os
from ipaddress import ip_address
from tempfile import NamedTemporaryFile

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.utils.html import format_html, format_html_join
from django.utils.timezone import now
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .agent_telemetry import device_authorized, object_body, read_text, resolve_device
from .local_windows_audit import LOCAL_STORAGE_PROVIDER
from .models import EndpointDevice, EndpointReport
from .risk import calculate
from .services.power import normalize_mac

BOOLEAN_FIELDS = ("firewall_enabled", "encryption_enabled", "gatekeeper_enabled", "sip_enabled", "ssh_enabled")


@csrf_exempt
@require_POST
def receive_audit(request):
    try:
        body = object_body(request)
        device = resolve_device(normalize_mac(read_text(body, "mac_address", 32, required=True)))
    except (ValueError, UnicodeError):
        return JsonResponse({"error": "Invalid device identity"}, status=400)
    if not device or not (device.os or "").lower().startswith(("mac", "darwin")) or not device_authorized(
        request, device, device_only=True,
    ):
        return JsonResponse({"error": "Unauthorized"}, status=401)

    try:
        fields = {
            field: read_text(body, field, length) or ""
            for field, length in (("cpu_model", 255), ("os_version", 100), ("architecture", 50))
        }
        cores = body.get("cpu_cores")
        memory = body.get("memory_bytes")
        if type(cores) is not int or not 1 <= cores <= 4096:
            raise ValueError("Invalid CPU core count")
        if type(memory) is not int or not 0 < memory <= 2**50:
            raise ValueError("Invalid installed memory")
        address = read_text(body, "ip_address", 60)
        if address:
            fields["ip_address"] = str(ip_address(address))
        for field in BOOLEAN_FIELDS:
            value = body.get(field)
            if value is not None and type(value) is not bool:
                raise ValueError("Invalid security measurement")
            fields[field] = value
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    collected = now()
    folder = settings.REPORTS_BASE_DIR / "managed-macos" / str(device.pk)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination = folder / f"{collected.date().isoformat()}.html"
    fields.update(cpu=f"{cores} cores", ram=f"{memory / 2**30:g} GB", os_name="macOS", os_type="macos")
    score, level, _ = calculate(fields)
    values = {"Computer": device.hostname, "Collected (UTC)": collected.isoformat(), **fields}
    rows = format_html_join("", "<tr><th>{}</th><td>{}</td></tr>", values.items())
    html = format_html('<!doctype html><meta charset="utf-8"><title>macOS audit</title><h1>macOS audit</h1><table>{}</table>', rows)

    with transaction.atomic():
        device = EndpointDevice.objects.select_for_update().filter(pk=device.pk).first()
        if not device or not device_authorized(request, device, device_only=True):
            return JsonResponse({"error": "Unauthorized"}, status=401)
        with NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as output:
            output.write(html)
        try:
            os.replace(output.name, destination)
        finally:
            if os.path.exists(output.name):
                os.unlink(output.name)
        EndpointReport.objects.update_or_create(
            report_file=str(destination), endpoint_device=device,
            defaults={
                **fields, "hostname": device.hostname, "mac_address": device.mac_address,
                "report_date": collected,
                "storage_provider": LOCAL_STORAGE_PROVIDER, "risk_score": score, "risk_level": level,
            },
        )
    return JsonResponse({"status": "ok"})
