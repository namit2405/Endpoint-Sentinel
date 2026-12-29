"""Manage Windows deployment grants and approvals for reusable installers."""

import json
import os
from datetime import timedelta
from secrets import token_urlsafe
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.timezone import now

from dashboard.agent_telemetry import token_digest
from dashboard.models import License, WindowsDeploymentBatch, WindowsDeploymentGrant
from dashboard.services.power import normalize_mac


MAX_BATCH_DEVICES = 200


class Command(BaseCommand):
    help = "Issue or revoke a device-bound grant or a limited enrollment batch."

    def add_arguments(self, parser):
        commands = parser.add_subparsers(dest="action", required=True)
        issue = commands.add_parser("issue")
        issue.add_argument("--license-id", type=int, required=True)
        issue.add_argument("--mac", required=True)
        issue.add_argument("--platform", choices=("windows", "macos"), default="windows")
        issue.add_argument("--minutes", type=int, default=60, choices=range(5, 241))
        issue.add_argument("--output", required=True)
        revoke = commands.add_parser("revoke")
        revoke.add_argument("grant_id", type=int)
        batch = commands.add_parser("issue-batch")
        batch.add_argument("--license-id", type=int, required=True)
        batch.add_argument("--devices", type=int, required=True)
        duration = batch.add_mutually_exclusive_group()
        duration.add_argument("--hours", type=int, default=24)
        duration.add_argument("--no-expiry", action="store_true")
        batch.add_argument("--output", required=True)
        revoke_batch = commands.add_parser("revoke-batch")
        revoke_batch.add_argument("grant_id", type=int)
        mac_zip = commands.add_parser("issue-macos-zip", help="Build an install ZIP with a revocable macOS batch.")
        mac_zip.add_argument("--license-id", type=int, required=True)
        mac_zip.add_argument("--devices", type=int, required=True)
        mac_duration = mac_zip.add_mutually_exclusive_group()
        mac_duration.add_argument("--hours", type=int, default=24)
        mac_duration.add_argument("--no-expiry", action="store_true")
        mac_zip.add_argument("--output", required=True)
        approve = commands.add_parser("approve-device", help="Allow one new device to use an existing batch.")
        approve.add_argument("--batch-id", type=int, required=True)
        approve.add_argument("--mac", required=True)
        approve.add_argument("--minutes", type=int, default=30, choices=range(5, 61))

    def approve_device(self, company, options):
        try:
            mac = normalize_mac(options["mac"])
        except ValueError as exc:
            raise CommandError("Invalid device MAC address.") from exc

        with transaction.atomic():
            batch = WindowsDeploymentBatch.objects.select_for_update(of=("self",)).select_related("license").filter(
                pk=options["batch_id"], license__company_id=company, license__company__status="active",
                revoked_at__isnull=True,
            ).first()
            at = now()
            if not batch or (batch.expires_at and batch.expires_at <= at) or not batch.license.is_valid():
                raise CommandError("Use an active batch for the configured company.")

            approval = WindowsDeploymentGrant.objects.select_for_update().filter(batch=batch, mac_address=mac).first()
            if approval and approval.activation_id:
                raise CommandError("This device already used the batch. Its enrollment was left intact.")

            expires = at + timedelta(minutes=options["minutes"])
            if batch.expires_at:
                expires = min(expires, batch.expires_at)
            if approval is None:
                # Batch requests look up this record by MAC. It has no standalone bearer token.
                approval = WindowsDeploymentGrant.objects.create(
                    batch=batch, license=batch.license, mac_address=mac,
                    expires_at=expires, token_digest=token_digest(token_urlsafe(32)),
                )
            else:
                approval.expires_at = expires
                approval.revoked_at = None
                approval.save(update_fields=["expires_at", "revoked_at"])

        self.stdout.write(f"Approved {mac} on batch {batch.pk} through {expires.isoformat()} (approval {approval.pk}).")

    def handle(self, *args, **options):
        company = settings.WINDOWS_STANDALONE_COMPANY_ID
        if not company:
            raise CommandError("Standalone Windows deployment is disabled.")
        action = options["action"]
        if action == "approve-device":
            self.approve_device(company, options)
            return
        mac_zip = action == "issue-macos-zip"
        is_batch = mac_zip or action in ("issue-batch", "revoke-batch")
        macos = mac_zip or options.get("platform") == "macos"
        if macos and not settings.MACOS_STANDALONE_ENROLLMENT_ENABLED:
            raise CommandError("Standalone macOS enrollment is disabled.")
        model = WindowsDeploymentBatch if is_batch else WindowsDeploymentGrant
        if action in ("revoke", "revoke-batch"):
            updated = model.objects.filter(
                pk=options["grant_id"], license__company_id=company, revoked_at__isnull=True,
            ).update(revoked_at=now())
            if not updated:
                raise CommandError("No active deployment grant matched.")
            return

        if is_batch:
            if not 1 <= options["devices"] <= MAX_BATCH_DEVICES or not 1 <= options["hours"] <= 168:
                raise CommandError(f"Use 1-{MAX_BATCH_DEVICES} devices and 1-168 hours, or explicitly request no expiry.")
            scope = {"device_limit": options["devices"]}
            expires = None if options.get("no_expiry") else now() + timedelta(hours=options["hours"])
        else:
            try:
                mac = normalize_mac(options["mac"])
            except ValueError as exc:
                raise CommandError("Invalid device MAC address.") from exc
            scope = {"mac_address": mac}
            expires = now() + timedelta(minutes=options["minutes"])
        license_obj = License.objects.filter(
            pk=options["license_id"], company_id=company, company__status="active",
        ).first()
        if not license_obj or not license_obj.is_valid():
            raise CommandError("Use an active license for the configured standalone company.")
        if is_batch and not license_obj.can_add_device():
            raise CommandError("The selected license has no available seats.")
        prefix = "esn_" if mac_zip else "esb_" if is_batch else "esm_" if macos else "esw_"
        token = prefix + token_urlsafe(32)
        try:
            fd = os.open(options["output"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError as exc:
            raise CommandError("Cannot create a new private authorization file.") from exc
        try:
            with transaction.atomic(), os.fdopen(fd, "wb") as output:
                grant = model.objects.create(
                    token_digest=token_digest(token), license=license_obj, expires_at=expires, **scope,
                )
                if mac_zip:
                    self.write_macos_zip(output, token)
                else:
                    authorization = {"origin": settings.AGENT_PUBLIC_ORIGIN.rstrip("/"), "grant": token,
                                     "expires_at": expires.isoformat() if expires else None, "id": grant.pk,
                                     **({"device_limit": grant.device_limit} if is_batch else {"mac": mac})}
                    output.write(json.dumps(authorization).encode("utf-8"))
                output.flush()
                os.fsync(output.fileno())
        except Exception:
            os.unlink(options["output"])
            raise
        if is_batch:
            self.stdout.write(f"Issued deployment batch {grant.pk} for up to {grant.device_limit} devices.")
        else:
            self.stdout.write(f"Issued deployment grant {grant.pk} for {mac}.")

    def write_macos_zip(self, output, token):
        source = settings.BASE_DIR / "Installer" / "MAC" / "Pilot"
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            archive.writestr("README.txt", "From this extracted folder, run:\n\nsudo /bin/bash ./install-pilot.sh\n")
            for name in ("install-pilot.sh", "agent.sh", "com.pyle.vp-infra.pilot.plist"):
                contents = (source / name).read_text(encoding="utf-8")
                if name == "install-pilot.sh":
                    marker = "VP_INFRA_MACOS_BATCH_TOKEN"
                    if contents.count(marker) != 1:
                        raise CommandError("Invalid macOS installer template.")
                    contents = contents.replace(marker, token)
                archive.writestr(name, contents)
