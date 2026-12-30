#!/usr/bin/env bash
set -euo pipefail

[[ "$(hostname -s | tr '[:upper:]' '[:lower:]')" == sa-webserver01 ]]
docker exec -i endpoint-sentinel python manage.py shell <<'PY'
from hashlib import file_digest, sha256

from django.conf import settings
from rest_framework.test import APIRequestFactory, force_authenticate

from dashboard.api_views import download_report, inventory
from dashboard.local_windows_audit import LOCAL_STORAGE_PROVIDER, local_report_path
from dashboard.models import EndpointDevice, EndpointReport, EndpointStatus, LicenseDeviceRecord

if not settings.ENDPOINT_SENTINEL_PRODUCTION:
    raise SystemExit("Expected the production application.")
hostname = "SONALs-MacBook-Air"
device = EndpointDevice.objects.get(
    company_id=settings.WINDOWS_STANDALONE_COMPANY_ID, hostname__iexact=hostname,
    mac_address__iexact="B0:BE:83:11:BD:D0", is_active=True,
)
live = EndpointStatus.objects.filter(endpoint_device=device).order_by("-last_seen").first()
if not live or live.agent_version != "2.1.10":
    raise SystemExit("Waiting for SONALs-MacBook-Air to report agent version 2.1.10.")
print("SONALs-MacBook-Air is reporting version 2.1.10.")
seats = LicenseDeviceRecord.objects.filter(endpoint_device=device, deactivated_at__isnull=True).count()
if seats != 1:
    raise SystemExit(f"Expected one active seat for the Mac pilot, found {seats}.")
print("The enrolled device still uses one active seat.")

report = EndpointReport.objects.filter(
    endpoint_device=device, storage_provider=LOCAL_STORAGE_PROVIDER, os_type="macos",
).order_by("-report_date").first()
if not report:
    raise SystemExit("Waiting for the first local macOS audit.")
path = local_report_path(report)
with path.open("rb") as saved:
    disk_digest = file_digest(saved, "sha256").digest()
if not path.stat().st_size:
    raise SystemExit("The saved report is empty.")
print(f"Local macOS report {report.pk} saved on the server ({path.stat().st_size} bytes).")

company = device.company
user = company.admin_user
if not user or not user.is_active:
    employee = company.employees.filter(status="active", user__is_active=True).select_related("user").first()
    user = employee.user if employee else None
if not user:
    raise SystemExit("An active company account is required to verify dashboard access.")

factory = APIRequestFactory()
request = factory.get("/api/dashboard/inventory/", {"q": hostname}, HTTP_X_ACCOUNT_TYPE="company")
force_authenticate(request, user=user)
result = inventory(request)
machine = next((item for item in result.data.get("machines", []) if item["id"] == report.pk), None)
if result.status_code != 200 or not machine or not all(machine.get(key) for key in ("cpu", "ram", "architecture")):
    raise SystemExit("The local audit hardware data is missing from the dashboard Inventory response.")
print("The local report appears in Inventory with CPU cores, RAM and architecture.")

request = factory.get(f"/api/dashboard/machine/{report.pk}/download/", HTTP_X_ACCOUNT_TYPE="company")
force_authenticate(request, user=user)
result = download_report(request, report.pk)
try:
    if result.status_code != 200:
        raise SystemExit(f"Dashboard audit download returned HTTP {result.status_code}.")
    digest = sha256()
    for chunk in result.streaming_content:
        digest.update(chunk)
    if digest.digest() != disk_digest:
        raise SystemExit("Dashboard download does not match the saved report.")
finally:
    result.close()
print("Dashboard audit download returned HTTP 200 and matched the saved report.")
PY
