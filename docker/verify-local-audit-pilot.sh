#!/usr/bin/env bash
set -euo pipefail

[[ "$(hostname -s | tr '[:upper:]' '[:lower:]')" == sa-webserver01 ]]
endpoint=${AUDIT_PILOT_ENDPOINT:-SAPC-089}
[[ "$endpoint" == SAPC-089 || "$endpoint" == DELL ]]
docker exec -i -e "AUDIT_PILOT_ENDPOINT=$endpoint" endpoint-sentinel python manage.py shell <<'PY'
import os
from hashlib import file_digest, sha256

from django.conf import settings
from rest_framework.test import APIRequestFactory, force_authenticate

from dashboard.api_views import download_report, inventory
from dashboard.local_windows_audit import LOCAL_STORAGE_PROVIDER, PILOT_DEVICES, enabled, local_report_path
from dashboard.models import EndpointDevice, EndpointReport

if not settings.ENDPOINT_SENTINEL_PRODUCTION:
    raise SystemExit("Expected the production application.")
endpoint = os.environ["AUDIT_PILOT_ENDPOINT"]
devices = EndpointDevice.objects.filter(
    company_id=settings.WINDOWS_STANDALONE_COMPANY_ID, hostname__iexact=endpoint, is_active=True,
)
if PILOT_DEVICES[endpoint]:
    devices = devices.filter(mac_address__iexact=PILOT_DEVICES[endpoint])
device = devices.get()
if not enabled(device):
    raise SystemExit(f"{endpoint} is not enabled for local audit storage.")
print(f"Local audit storage enabled for {endpoint}.")
report = EndpointReport.objects.filter(
    endpoint_device=device, storage_provider=LOCAL_STORAGE_PROVIDER,
).order_by("-report_date").first()
if not report:
    raise SystemExit(f"Waiting for {endpoint} to upload its first local report.")
path = local_report_path(report)
with path.open("rb") as saved:
    disk_digest = file_digest(saved, "sha256").digest()
if not path.stat().st_size:
    raise SystemExit("The saved report is empty.")
print(f"Local report {report.pk} saved on the server ({path.stat().st_size} bytes).")

user = device.company.admin_user
if not user or not user.is_active:
    raise SystemExit("An active company dashboard account is required to verify download access.")
factory = APIRequestFactory()
request = factory.get("/api/dashboard/inventory/", {"q": endpoint}, HTTP_X_ACCOUNT_TYPE="company")
force_authenticate(request, user=user)
result = inventory(request)
if result.status_code != 200 or not any(machine["id"] == report.pk for machine in result.data["machines"]):
    raise SystemExit("The local report is not in the dashboard Inventory response.")
print("The local report appears in Inventory.")

request = factory.get(f"/api/dashboard/machine/{report.pk}/download/", HTTP_X_ACCOUNT_TYPE="company")
force_authenticate(request, user=user)
result = download_report(request, report.pk)
try:
    if result.status_code != 200:
        raise SystemExit(f"Dashboard download returned HTTP {result.status_code}.")
    digest = sha256()
    for chunk in result.streaming_content:
        digest.update(chunk)
    if digest.digest() != disk_digest:
        raise SystemExit("The dashboard download does not match the saved report.")
finally:
    result.close()
print("Dashboard download returned HTTP 200 and matched the saved report.")
PY
