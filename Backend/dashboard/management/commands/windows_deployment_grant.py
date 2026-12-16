"""Issue or revoke a one-device Windows deployment authorization."""

import json
import os
from datetime import timedelta
from secrets import token_urlsafe

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.timezone import now

from dashboard.agent_telemetry import token_digest
from dashboard.models import License, WindowsDeploymentGrant
from dashboard.services.power import normalize_mac


class Command(BaseCommand):
    help = "Issue a device-bound grant to a private file or revoke an existing grant."

    def add_arguments(self, parser):
        commands = parser.add_subparsers(dest="action", required=True)
        issue = commands.add_parser("issue")
        issue.add_argument("--license-id", type=int, required=True)
        issue.add_argument("--mac", required=True)
        issue.add_argument("--minutes", type=int, default=60, choices=range(5, 241))
        issue.add_argument("--output", required=True)
        revoke = commands.add_parser("revoke")
        revoke.add_argument("grant_id", type=int)

    def handle(self, *args, **options):
        company = settings.WINDOWS_STANDALONE_COMPANY_ID
        if not company:
            raise CommandError("Standalone Windows deployment is disabled.")
        if options["action"] == "revoke":
            updated = WindowsDeploymentGrant.objects.filter(
                pk=options["grant_id"], license__company_id=company, revoked_at__isnull=True,
            ).update(revoked_at=now())
            if not updated:
                raise CommandError("No active deployment grant matched.")
            return

        try:
            mac = normalize_mac(options["mac"])
        except ValueError as exc:
            raise CommandError("Invalid device MAC address.") from exc
        license_obj = License.objects.filter(
            pk=options["license_id"], company_id=company, company__status="active",
        ).first()
        if not license_obj or not license_obj.is_valid():
            raise CommandError("Use an active license for the configured standalone company.")
        token = "esw_" + token_urlsafe(32)
        expires = now() + timedelta(minutes=options["minutes"])
        try:
            fd = os.open(options["output"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError as exc:
            raise CommandError("Cannot create a new private authorization file.") from exc
        try:
            with transaction.atomic(), os.fdopen(fd, "w", encoding="utf-8") as output:
                grant = WindowsDeploymentGrant.objects.create(
                    token_digest=token_digest(token), license=license_obj, mac_address=mac,
                    expires_at=expires,
                )
                json.dump(
                    {"origin": settings.AGENT_PUBLIC_ORIGIN.rstrip("/"), "mac": mac, "grant": token,
                     "expires_at": expires.isoformat(), "id": grant.pk},
                    output,
                )
                output.flush()
                os.fsync(output.fileno())
        except Exception:
            os.unlink(options["output"])
            raise
        self.stdout.write(f"Issued deployment grant {grant.pk} for {mac}.")
