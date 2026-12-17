import json
import os
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from dashboard import windows_updates as updates
from dashboard.health import session_reading
from dashboard.models import Company, WindowsAgentRelease, WindowsUpdateAssignment, WindowsUpdateEvent, WindowsUpdatePolicy
from dashboard.windows_package import windows_package_enabled
from dashboard.windows_update_api import eligible


COMPANY = 4
TARGET = "2.1.6"
mode = os.environ["SOUND_AROUND_ROLLOUT_MODE"]
if (
    not settings.ENDPOINT_SENTINEL_PRODUCTION
    or settings.DATABASES["default"]["NAME"] != "endpoint_sentinel"
    or settings.AGENT_PUBLIC_ORIGIN.rstrip("/") != "https://47.21.197.149"
    or settings.WINDOWS_ROLLOUT_COMPANY_ID != COMPANY
    or settings.WINDOWS_STANDALONE_COMPANY_ID != COMPANY
):
    raise SystemExit("Unexpected production tenant or configuration.")

company = Company.objects.get(pk=COMPANY, name__iexact="Sound Around", status="active")
pilot = eligible(company).get(hostname__iexact="MINIPC-0C57A").status
now = timezone.now()
if (
    pilot.agent_version != TARGET
    or not pilot.last_seen
    or (now - pilot.last_seen).total_seconds() > 90
    or session_reading(pilot, "windows_signatures_current", now) is not True
):
    raise SystemExit("Pilot lost its fresh Current reading. No assignments authorized.")

if WindowsUpdatePolicy.objects.exclude(company=company).filter(automatic=True, paused=False).exists():
    raise SystemExit("Another tenant has an enabled automatic policy.")
if WindowsUpdateAssignment.objects.exclude(company=company).filter(state__in=WindowsUpdateAssignment.ACTIVE).exists():
    raise SystemExit("Another tenant has an open assignment.")

def approved_releases():
    for target in (updates.BRIDGE, TARGET):
        path = Path(os.environ["SOUND_AROUND_RELEASE_DIR"]) / f"{target}.json"
        signed = json.loads(path.read_bytes())
        manifest, digest = updates.verify_release(signed["envelope"], signed["artifacts"])
        if manifest["version"] != target:
            raise SystemExit("Release version did not match the approved package.")
        retained = WindowsAgentRelease.objects.filter(pk=target).first()
        if retained and retained.manifest_sha256 != digest:
            raise SystemExit(f"Different immutable release already exists for {target}.")
        yield target, signed, manifest, digest, retained

def cohort(lock=False):
    devices = eligible(company).select_related("status").order_by("pk")
    if lock:
        devices = devices.select_for_update(of=("self",))
    for device in devices:
        running = device.status.agent_version
        try:
            outdated = updates.version(running) < updates.version(TARGET)
        except ValueError:
            print(f"MANUAL {device.hostname}: version unavailable", flush=True)
            continue
        if not outdated:
            print(f"ALREADY {device.hostname}: {running}", flush=True)
            continue
        if not windows_package_enabled(device):
            print(f"MANUAL {device.hostname}: outside existing update allowlist", flush=True)
            continue
        if updates.version(running) < updates.version(updates.LEGACY):
            print(f"MANUAL {device.hostname}: unsupported compatibility baseline", flush=True)
            continue
        yield device, running, updates.BRIDGE if running == updates.LEGACY else TARGET

if mode == "preflight":
    if updates.enabled():
        raise SystemExit("Expected the disabled production update flag for initial approval.")
    list(approved_releases())
    if WindowsUpdateAssignment.objects.filter(company=company, state__in=WindowsUpdateAssignment.ACTIVE).exists():
        raise SystemExit("Sound Around already has an open deployment.")
    targets = list(cohort())
    if not targets:
        raise SystemExit("No supported Sound Around endpoints need a central assignment.")
    for device, running, target in targets:
        print(f"PLAN {device.hostname}: {running} -> {target}", flush=True)
elif mode == "assign":
    if not updates.enabled():
        raise SystemExit("Production update flag is still disabled.")
    with transaction.atomic():
        policy, _ = WindowsUpdatePolicy.objects.select_for_update().get_or_create(company=company)
        for target, signed, manifest, digest, retained in approved_releases():
            if not retained:
                WindowsAgentRelease.objects.create(
                    version=target, envelope=signed["envelope"], artifacts=signed["artifacts"],
                    notes=manifest["notes"], manifest_sha256=digest,
                )
        policy.automatic = False
        policy.paused = False
        policy.stable_release_id = TARGET
        policy.save(update_fields=["automatic", "paused", "stable_release"])
        WindowsUpdateEvent.objects.create(company=company, kind="policy_changed", detail={"target": TARGET})
        for device, running, target in cohort(lock=True):
            if updates.open_assignment(device):
                raise SystemExit(f"An open assignment already exists for {device.hostname}.")
            updates.create_assignment(device, WindowsAgentRelease.objects.get(pk=target), "stable", running)
            print(f"QUEUED {device.hostname}: {running} -> {target}", flush=True)
    print("Verified scoped rollout assignments committed.", flush=True)
elif mode == "followup":
    if not updates.enabled():
        raise SystemExit("Production update flag is disabled.")
    with transaction.atomic():
        for device, running, target in cohort(lock=True):
            if target != TARGET or updates.open_assignment(device):
                continue
            bridge = WindowsUpdateAssignment.objects.filter(
                device=device, company=company, release_id=updates.BRIDGE, state="verified",
            ).exists()
            if bridge and not WindowsUpdateAssignment.objects.filter(device=device, company=company, release_id=TARGET).exists():
                updates.create_assignment(device, WindowsAgentRelease.objects.get(pk=TARGET), "stable", running)
                print(f"QUEUED {device.hostname}: {running} -> {TARGET}", flush=True)
    open_count = 0
    failed_count = 0
    for row in WindowsUpdateAssignment.objects.filter(company=company, release_id__in=(updates.BRIDGE, TARGET)).select_related("device").order_by("pk"):
        print(f"ASSIGNMENT {row.device.hostname}: {row.release_id} {row.state}", flush=True)
        open_count += row.state in WindowsUpdateAssignment.ACTIVE
        failed_count += row.state in ("failed", "rolled_back")
    print(f"SUMMARY OPEN={open_count} FAILED={failed_count}", flush=True)
else:
    raise SystemExit("Unknown rollout operation.")
