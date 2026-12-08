"""Windows update release validation and transactional deployment state."""
import base64
import binascii
import hashlib
import json
import re
import subprocess
from datetime import timedelta, timezone as utc_timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.utils import timezone

from .models import (
    EndpointCommand, WindowsUpdateAssignment, WindowsUpdateAttempt, WindowsUpdateEvent,
    WindowsUpdatePolicy, WindowsUpdateStatus,
)
from .package_catalog import WINDOWS_FILES

BRIDGE = "2.1.3"
LEGACY = "2.1.2"
MAX_ATTEMPTS = 3
OFFER_LEASE = timedelta(minutes=3)
TRIAL_GRACE = timedelta(minutes=8)
RETRY_DELAY = timedelta(minutes=5)


def enabled():
    return settings.WINDOWS_AGENT_UPDATES_ENABLED


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})", value):
        raise ValueError("Invalid release version")
    return tuple(map(int, value.split(".")))


def b64(value, size):
    if not isinstance(value, str) or len(value) > ((size + 2) // 3) * 4:
        raise ValueError("Invalid release attachment size")
    try:
        result = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid release attachment encoding") from exc
    if not result or len(result) > size:
        raise ValueError("Invalid release attachment size")
    return result


def unique_fields(pairs):
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("Duplicate manifest field")
    return document


def verify_release(envelope, artifacts):
    if not isinstance(envelope, dict) or set(envelope) != {"manifest", "certificate", "signature"}:
        raise ValueError("Invalid signed manifest envelope")
    manifest_bytes = b64(envelope["manifest"], 65536)
    cert = b64(envelope["certificate"], 16384)
    signature = b64(envelope["signature"], 2048)
    try:
        manifest = json.loads(manifest_bytes, object_pairs_hook=unique_fields)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Invalid release manifest") from exc
    if not isinstance(manifest, dict) or set(manifest) != {
        "kind", "version", "sha256", "signer_thumbprint", "notes",
    }:
        raise ValueError("Invalid release manifest fields")
    version(manifest["version"])
    pin = settings.WINDOWS_PACKAGE_SIGNER_THUMBPRINT
    if (manifest["kind"] != "EndpointSentinel.WindowsRelease.v1" or not pin
            or manifest["signer_thumbprint"] != pin or hashlib.sha1(cert).hexdigest().upper() != pin):
        raise ValueError("Manifest does not use the approved publisher")
    checksums, notes = manifest["sha256"], manifest["notes"]
    if not isinstance(notes, str) or len(notes) > 8000:
        raise ValueError("Invalid release notes")
    if not isinstance(checksums, dict) or not isinstance(artifacts, dict) or set(checksums) != set(WINDOWS_FILES) or set(artifacts) != set(WINDOWS_FILES):
        raise ValueError("Invalid release file set")
    for name, digest in checksums.items():
        raw = b64(artifacts[name], 256 * 1024)
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Release artifact checksum mismatch")
        if name == "windows-version.txt" and raw.decode("ascii").strip() != manifest["version"]:
            raise ValueError("Release artifact version mismatch")

    def openssl(*args):
        return subprocess.run(
            ["openssl", *map(str, args)], capture_output=True, check=True, timeout=5,
        ).stdout

    try:
        with TemporaryDirectory() as folder:
            root = Path(folder)
            certificate = root / "certificate.der"
            certificate.write_bytes(cert)
            key = root / "key.pem"
            key.write_bytes(openssl("x509", "-inform", "DER", "-in", certificate, "-pubkey", "-noout"))
            (root / "manifest").write_bytes(manifest_bytes)
            (root / "signature").write_bytes(signature)
            openssl("dgst", "-sha256", "-verify", key, "-signature", root / "signature", root / "manifest")
    except subprocess.CalledProcessError as exc:
        raise ValueError("Release signature verification failed") from exc
    return manifest, hashlib.sha256(manifest_bytes).hexdigest()


def public_manifest(release, *, alias=False):
    document = json.loads(base64.b64decode(release.envelope["manifest"]))
    prefix = "/api/agent/windows/package/" if alias else f"/api/agent/windows/releases/{release.pk}/"
    return {
        "version": release.pk,
        "signer_thumbprint": document["signer_thumbprint"],
        "files": {name: {"path": prefix + name, "sha256": digest} for name, digest in document["sha256"].items()},
    }


def open_assignment(device):
    return WindowsUpdateAssignment.objects.select_for_update().select_related("release").filter(
        device=device, company_id=device.company_id, state__in=WindowsUpdateAssignment.ACTIVE,
    ).first()


def event(assignment, kind, *, actor=None, detail=None):
    WindowsUpdateEvent.objects.create(
        company_id=assignment.company_id, assignment=assignment, kind=kind, actor=actor, detail=detail or {},
    )


def policy_allows(policy, at):
    if not policy or policy.paused:
        return False
    if policy.window_start is None:
        return True
    utc = at.astimezone(utc_timezone.utc)
    minute = utc.hour * 60 + utc.minute
    start, end = policy.window_start, policy.window_end
    return start <= minute < end if start < end else minute >= start or minute < end


def create_assignment(device, release, channel, previous, *, actor=None, operation="update"):
    assignment = WindowsUpdateAssignment.objects.create(
        device=device, company_id=device.company_id, release=release, channel=channel,
        previous_version=previous, operation=operation,
    )
    event(assignment, "assigned", actor=actor, detail={"operation": operation})
    return assignment


def transition(assignment, state, *, reason="", at=None):
    assignment.state = state
    assignment.reason = reason
    if state == "verified":
        assignment.verified_at = at
    assignment.save(update_fields=["state", "reason", "verified_at"])
    event(assignment, state, detail={"reason": reason} if reason else None)


def offer(assignment, at):
    attempt = assignment.attempts.order_by("-number").first()
    if assignment.state == "installing":
        return None
    if attempt:
        if not attempt.finished_at and at < attempt.offered_at + OFFER_LEASE:
            return attempt
        if not attempt.finished_at:
            attempt.finished_at = at
            attempt.outcome = "offer_expired"
            attempt.save(update_fields=["finished_at", "outcome"])
        if attempt.number >= MAX_ATTEMPTS:
            transition(assignment, "failed", reason=attempt.outcome)
            return None
        if at < attempt.finished_at + RETRY_DELAY:
            return None
    attempt = WindowsUpdateAttempt.objects.create(
        assignment=assignment, number=attempt.number + 1 if attempt else 1, offered_at=at,
    )
    transition(assignment, "offered")
    return attempt


def bridge_for_device(device):
    if not enabled() or not device or not device.company_id:
        return None
    return WindowsUpdateAssignment.objects.select_related("release").filter(
        device=device, company_id=device.company_id, previous_version=LEGACY, release_id=BRIDGE,
        state__in=("offered", "installing"),
    ).first()


def offer_bridge(device, endpoint, at):
    check, _ = WindowsUpdateStatus.objects.get_or_create(device=device)
    check.checked_at, check.installed_version = at, LEGACY
    check.save(update_fields=["checked_at", "installed_version"])
    assignment = open_assignment(device)
    if not assignment or assignment.release_id != BRIDGE or assignment.previous_version != LEGACY:
        return
    policy = WindowsUpdatePolicy.objects.filter(company_id=device.company_id).first()
    if not policy_allows(policy, at):
        return
    attempt = offer(assignment, at)
    if not attempt:
        return
    old_command = assignment.bridge_command
    if old_command and old_command.created_at >= attempt.offered_at:
        return
    assignment.bridge_command = EndpointCommand.objects.create(
        endpoint=endpoint, endpoint_device=device, command="update_scripts",
    )
    assignment.save(update_fields=["bridge_command"])


def record_bridge_result(device, command_id, result, at):
    assignment = open_assignment(device)
    if not assignment or assignment.bridge_command_id != command_id:
        return
    attempt = assignment.attempts.order_by("-number").first()
    if not attempt or attempt.finished_at or attempt.started_at:
        return
    if result == "success":
        attempt.started_at = at
        attempt.save(update_fields=["started_at"])
        transition(assignment, "installing")
    else:
        attempt.finished_at, attempt.outcome = at, "bridge_command_failed"
        attempt.save(update_fields=["finished_at", "outcome"])
        transition(assignment, "failed" if attempt.number >= MAX_ATTEMPTS else "pending",
                   reason=attempt.outcome)


def record_core_telemetry(device, running, sample, received_at):
    if not enabled() or not device or not device.company_id or not device.agent_token_digest:
        return
    try:
        if version(running) < version(LEGACY):
            return
    except ValueError:
        return
    state, _ = WindowsUpdateStatus.objects.get_or_create(device=device)
    if state.verified_at and sample <= state.verified_at:
        return
    state.verified_version = running
    state.verified_at = sample
    state.save(update_fields=["verified_version", "verified_at"])
    assignment = open_assignment(device)
    if not assignment:
        return
    attempt = assignment.attempts.order_by("-number").first()
    is_bridge = assignment.previous_version == LEGACY and assignment.release_id == BRIDGE
    if (not attempt or attempt.finished_at or (not is_bridge and not attempt.started_at)
            or sample < (attempt.offered_at if is_bridge else attempt.started_at)):
        return
    if running == assignment.release_id:
        attempt.finished_at, attempt.outcome = received_at, "verified"
        attempt.save(update_fields=["finished_at", "outcome"])
        transition(assignment, "verified", at=received_at)
    elif running == assignment.previous_version and attempt.started_at and received_at >= attempt.started_at + TRIAL_GRACE:
        attempt.finished_at, attempt.outcome = received_at, "previous_version_restored"
        attempt.save(update_fields=["finished_at", "outcome"])
        transition(assignment, "rolled_back", reason=attempt.outcome)
