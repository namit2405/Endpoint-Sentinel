import json
from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory, TestCase, override_settings
from django.utils.timezone import now

from .agent_enrollment import enroll_macos
from .agent_telemetry import device_authorized, token_digest
from .models import Company, EndpointDevice, EndpointStatus, License, LicenseDeviceRecord, WindowsDeploymentBatch, WindowsDeploymentGrant
from .windows_package import windows_bootstrap_enabled, windows_package_enabled


@override_settings(
    ENDPOINT_SENTINEL_PRODUCTION=True,
    WINDOWS_PILOT_DEVICE_ID="",
    WINDOWS_PILOT_CATALOG_SHA256="a" * 64,
    WINDOWS_PACKAGE_SIGNER_THUMBPRINT="B" * 40,
)
class WindowsDeploymentGrantTests(TestCase):
    mac = "02:13:14:15:16:17"
    grant = "esw_" + "a" * 43
    token = "b" * 43

    def setUp(self):
        self.company = Company.objects.create(name="Sound Around Lab", email="sound-around@example.invalid")
        self.license = License.objects.create(
            company=self.company, device_limit=1, expires_at=now() + timedelta(days=1),
        )
        self.authorization = WindowsDeploymentGrant.objects.create(
            license=self.license, mac_address=self.mac, token_digest=token_digest(self.grant),
            expires_at=now() + timedelta(minutes=30),
        )
        self.config = override_settings(WINDOWS_STANDALONE_COMPANY_ID=self.company.pk)
        self.config.enable()
        self.addCleanup(self.config.disable)
        catalog = patch("dashboard.agent_enrollment.windows_release_catalog")
        catalog.start()
        self.addCleanup(catalog.stop)

    def enroll(self, authorization=None, **overrides):
        return self.client.post(
            "/api/agent/windows/enroll/",
            {"hostname": "CLEAN-WIN-LAB", "mac_address": self.mac, "device_token": self.token, **overrides},
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer " + (authorization or self.grant),
        )

    def approve(self, batch, mac=None):
        call_command(
            "windows_deployment_grant", "approve-device", "--batch-id", str(batch.pk),
            "--mac", mac or self.mac, stdout=StringIO(),
        )
        return batch.windowsdeploymentgrant_set.get(mac_address=mac or self.mac)

    @override_settings(MACOS_STANDALONE_ENROLLMENT_ENABLED=True)
    def test_macos_pilot_redeems_only_mac_grants_and_preserves_one_seat(self):
        grant = "esm_" + "c" * 43
        macos = WindowsDeploymentGrant.objects.create(
            license=self.license, mac_address=self.mac, token_digest=token_digest(grant),
            expires_at=now() + timedelta(minutes=30),
        )
        body = {"hostname": "CLEAN-MAC-LAB", "mac_address": self.mac, "device_token": self.token}
        url = "/api/agent/macos/enroll/"
        with override_settings(MACOS_STANDALONE_ENROLLMENT_ENABLED=False):
            self.assertEqual(enroll_macos(RequestFactory().post(url)).status_code, 503)
        self.assertEqual(self.enroll(grant).status_code, 401)
        self.assertEqual(self.client.post(url, body, content_type="application/json",
                                         HTTP_AUTHORIZATION="Bearer " + self.grant).status_code, 401)
        for _ in range(2):
            self.assertEqual(self.client.post(url, body, content_type="application/json",
                                             HTTP_AUTHORIZATION="Bearer " + grant).status_code, 200)
        device = EndpointDevice.objects.get()
        self.assertEqual(device.os, "macOS")
        self.assertIsNotNone(device.agent_enforced_at)
        self.assertEqual(LicenseDeviceRecord.objects.count(), 1)
        macos.refresh_from_db()
        self.assertEqual(macos.activation.endpoint_device_id, device.pk)

        stamp = now().isoformat()
        self.assertEqual(self.client.post("/api/heartbeat/", {
            **{key: value for key, value in body.items() if key != "device_token"},
            "os": "macOS", "agent_version": "2.1.9", "collection_type": "heartbeat", "timestamp": stamp,
            "network": {"public_egress": {"observed_at": stamp, "ipv4": {"address": "8.8.8.8", "ptr": "dns.google"}}},
        }, content_type="application/json", HTTP_AUTHORIZATION="Bearer " + self.token).status_code, 200)
        self.assertEqual(EndpointStatus.objects.get(endpoint_device=device).network["public_egress"]["ipv4"]["ptr"], "dns.google")

    @override_settings(MACOS_STANDALONE_ENROLLMENT_ENABLED=True)
    def test_macos_zip_enrolls_without_approval_and_enforces_seat_limits(self):
        self.license.device_limit = 2
        self.license.save(update_fields=["device_limit"])
        existing_mac = "02:13:14:15:16:19"
        LicenseDeviceRecord.objects.create(license=self.license, mac_address=existing_mac)
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "macos.zip"
            stdout = StringIO()
            call_command("windows_deployment_grant", "issue-macos-zip", "--license-id", str(self.license.pk),
                         "--devices", "2", "--output", str(output), stdout=stdout)
            with ZipFile(output) as archive:
                script = archive.read("install-pilot.sh").decode()
                token = next(line.removeprefix("batch=").strip("'") for line in script.splitlines()
                             if line.startswith("batch="))
                self.assertNotIn("authorization.json", archive.namelist())
                self.assertNotIn(token, archive.read("agent.sh").decode())
        self.assertNotIn(token, stdout.getvalue())
        batch = WindowsDeploymentBatch.objects.get(token_digest=token_digest(token))
        self.assertEqual(self.enroll(token).status_code, 401)

        def enroll(mac=self.mac, credential=self.token):
            return self.client.post(
                "/api/agent/macos/enroll/",
                {"hostname": "MAC-LAB", "mac_address": mac, "device_token": credential},
                content_type="application/json", HTTP_AUTHORIZATION="Bearer " + token,
            )

        self.assertEqual(enroll(existing_mac).status_code, 409)
        self.assertEqual(enroll().status_code, 200)
        self.assertEqual(enroll().status_code, 200)
        self.assertEqual(enroll(credential="z" * 43).status_code, 409)
        another_mac = "02:13:14:15:16:20"
        self.assertEqual(enroll(another_mac).status_code, 409)
        self.assertEqual(LicenseDeviceRecord.objects.count(), 2)
        self.license.device_limit = 3
        self.license.save(update_fields=["device_limit"])
        self.assertEqual(enroll(another_mac, "z" * 43).status_code, 200)
        self.assertEqual(enroll("02:13:14:15:16:21").status_code, 409)
        batch.revoked_at = now()
        batch.save(update_fields=["revoked_at"])
        self.assertEqual(enroll().status_code, 401)

    def test_allocates_one_seat_and_retries_with_same_device_credential(self):
        self.assertEqual(self.enroll().status_code, 200)
        self.assertEqual(self.enroll().status_code, 200)
        device = EndpointDevice.objects.get()
        self.assertEqual(device.company, self.company)
        self.assertEqual(device.mac_address, self.mac)
        self.assertEqual(device.agent_token_digest, token_digest(self.token))
        self.assertEqual(LicenseDeviceRecord.objects.count(), 1)
        self.assertEqual(self.enroll(device_token="c" * 43).status_code, 409)
        self.assertTrue(windows_bootstrap_enabled(device))
        self.assertFalse(windows_package_enabled(device))
        device.agent_token_digest = None
        device.save(update_fields=["agent_token_digest"])
        self.assertEqual(self.enroll().status_code, 409)

    def test_rejects_wrong_mac_invalid_expired_and_revoked_grants(self):
        self.assertEqual(self.enroll("esw_" + "z" * 43).status_code, 401)
        self.assertEqual(self.enroll(mac_address="02:13:14:15:16:18").status_code, 401)
        self.authorization.expires_at = now() - timedelta(seconds=1)
        self.authorization.save(update_fields=["expires_at"])
        self.assertEqual(self.enroll().status_code, 401)
        self.authorization.expires_at = now() + timedelta(minutes=30)
        self.authorization.revoked_at = now()
        self.authorization.save(update_fields=["expires_at", "revoked_at"])
        self.assertEqual(self.enroll().status_code, 401)
        self.assertFalse(EndpointDevice.objects.exists())
        self.assertFalse(LicenseDeviceRecord.objects.exists())

    def test_exhausted_capacity_neither_enrolls_nor_consumes_grant(self):
        LicenseDeviceRecord.objects.create(license=self.license, mac_address="02:13:14:15:16:18")
        self.assertEqual(self.enroll().status_code, 409)
        self.authorization.refresh_from_db()
        self.assertIsNone(self.authorization.activation)
        self.assertFalse(EndpointDevice.objects.exists())
        self.assertEqual(LicenseDeviceRecord.objects.count(), 1)

    def test_one_batch_enrolls_multiple_devices_and_enforces_its_own_limit(self):
        self.license.device_limit = 3
        self.license.save(update_fields=["device_limit"])
        authorization = "esb_" + "d" * 43
        batch = WindowsDeploymentBatch.objects.create(
            license=self.license, device_limit=2, token_digest=token_digest(authorization),
        )
        self.assertEqual(self.enroll(authorization).status_code, 401)
        self.assertFalse(LicenseDeviceRecord.objects.exists())
        approval = self.approve(batch)
        self.approve(batch, "02:13:14:15:16:18")
        self.approve(batch, "02:13:14:15:16:19")
        self.assertFalse(LicenseDeviceRecord.objects.exists())

        self.assertEqual(self.enroll(authorization).status_code, 200)
        approval.refresh_from_db()
        device = EndpointDevice.objects.get(mac_address=self.mac)
        identity = (device.pk, device.agent_token_digest, approval.activation_id)
        approval.expires_at = now() - timedelta(minutes=1)
        approval.save(update_fields=["expires_at"])
        self.assertEqual(self.enroll(authorization).status_code, 200)
        self.assertEqual(self.enroll(authorization, device_token="c" * 43).status_code, 409)
        device.refresh_from_db()
        approval.refresh_from_db()
        self.assertEqual((device.pk, device.agent_token_digest, approval.activation_id), identity)
        self.assertEqual(self.enroll(
            authorization, hostname="SECOND-LAB-PC", mac_address="02:13:14:15:16:18", device_token="e" * 43,
        ).status_code, 200)
        self.assertEqual(self.enroll(
            authorization, hostname="THIRD-LAB-PC", mac_address="02:13:14:15:16:19", device_token="f" * 43,
        ).status_code, 409)
        self.assertEqual(batch.windowsdeploymentgrant_set.filter(activation__isnull=False).count(), 2)
        self.assertEqual(LicenseDeviceRecord.objects.count(), 2)
        self.assertTrue(windows_bootstrap_enabled(EndpointDevice.objects.get(mac_address=self.mac)))

    def test_batch_approval_exception_preserves_batch_and_license_limits_and_replay(self):
        authorization = "esb_" + "d" * 43
        batch = WindowsDeploymentBatch.objects.create(
            license=self.license, device_limit=2, token_digest=token_digest(authorization),
        )
        other_authorization = "esb_" + "e" * 43
        WindowsDeploymentBatch.objects.create(
            license=self.license, device_limit=2, token_digest=token_digest(other_authorization),
        )
        second_mac = "02:13:14:15:16:18"
        with override_settings(WINDOWS_BATCH_APPROVAL_EXEMPT_DIGEST=batch.token_digest):
            self.assertEqual(self.enroll(other_authorization).status_code, 401)
            self.assertEqual(self.enroll(authorization).status_code, 200)
            self.assertEqual(self.enroll(authorization).status_code, 200)
            self.assertEqual(self.enroll(authorization, device_token="c" * 43).status_code, 409)
            self.assertEqual(self.enroll(authorization, mac_address=second_mac).status_code, 409)
            self.assertEqual(LicenseDeviceRecord.objects.count(), 1)
            self.license.device_limit = 3
            self.license.save(update_fields=["device_limit"])
            self.assertEqual(self.enroll(authorization, mac_address=second_mac).status_code, 200)
            third_mac = "02:13:14:15:16:19"
            self.assertEqual(self.enroll(authorization, mac_address=third_mac).status_code, 409)
            batch.revoked_at = now()
            batch.save(update_fields=["revoked_at"])
            self.assertEqual(self.enroll(authorization).status_code, 401)
            batch.revoked_at = None
            batch.device_limit = 3
            batch.save(update_fields=["revoked_at", "device_limit"])

        self.assertEqual(self.enroll(authorization).status_code, 200)
        self.assertEqual(self.enroll(authorization, mac_address=third_mac).status_code, 401)
        self.assertEqual(batch.windowsdeploymentgrant_set.filter(activation__isnull=False).count(), 2)
        self.assertEqual(LicenseDeviceRecord.objects.count(), 2)

    def test_expired_and_revoked_approvals_do_not_consume_seats(self):
        authorization = "esb_" + "d" * 43
        batch = WindowsDeploymentBatch.objects.create(
            license=self.license, device_limit=1, token_digest=token_digest(authorization),
        )
        approval = self.approve(batch)
        approval.expires_at = now() - timedelta(minutes=1)
        approval.save(update_fields=["expires_at"])
        self.assertEqual(self.enroll(authorization).status_code, 401)
        self.approve(batch)
        call_command("windows_deployment_grant", "revoke", str(approval.pk))
        self.assertEqual(self.enroll(authorization).status_code, 401)
        self.assertFalse(LicenseDeviceRecord.objects.exists())
        self.approve(batch)
        self.assertEqual(self.enroll(authorization).status_code, 200)
        with self.assertRaisesMessage(CommandError, "already used the batch"):
            self.approve(batch)
        call_command("windows_deployment_grant", "revoke-batch", str(batch.pk))
        device = EndpointDevice.objects.get(mac_address=self.mac)
        request = RequestFactory().post("/api/agent/health-monitoring/", HTTP_AUTHORIZATION=f"Bearer {self.token}")
        self.assertTrue(device_authorized(request, device, device_only=True))
        self.assertEqual(LicenseDeviceRecord.objects.count(), 1)

    def test_an_expired_or_revoked_batch_cannot_enroll(self):
        authorization = "esb_" + "d" * 43
        batch = WindowsDeploymentBatch.objects.create(
            license=self.license, device_limit=100, token_digest=token_digest(authorization),
            expires_at=now() - timedelta(minutes=1),
        )
        self.assertEqual(self.enroll(authorization).status_code, 401)
        batch.expires_at = None
        batch.revoked_at = now()
        batch.save(update_fields=["expires_at", "revoked_at"])
        self.assertEqual(self.enroll(authorization).status_code, 401)
        self.assertFalse(EndpointDevice.objects.exists())

    def test_issuer_creates_revocable_nonexpiring_batch_without_printing_token(self):
        stdout = StringIO()
        with TemporaryDirectory() as directory:
            authorization = Path(directory) / "batch.json"
            call_command(
                "windows_deployment_grant", "issue-batch", "--license-id", str(self.license.pk),
                "--devices", "200", "--no-expiry", "--output", str(authorization), stdout=stdout,
            )
            payload = json.loads(authorization.read_text(encoding="utf-8"))
        batch = WindowsDeploymentBatch.objects.get(pk=payload["id"])
        self.assertEqual(batch.device_limit, 200)
        self.assertIsNone(batch.expires_at)
        self.assertEqual(batch.token_digest, token_digest(payload["grant"]))
        self.assertNotIn(payload["grant"], stdout.getvalue())
        call_command("windows_deployment_grant", "revoke-batch", str(batch.pk))
        self.assertEqual(self.enroll(payload["grant"]).status_code, 401)

    def test_issuer_rejects_more_than_200_without_creating_a_grant_or_file(self):
        with TemporaryDirectory() as directory:
            authorization = Path(directory) / "batch.json"
            with self.assertRaisesMessage(CommandError, "Use 1-200 devices"):
                call_command(
                    "windows_deployment_grant", "issue-batch", "--license-id", str(self.license.pk),
                    "--devices", "201", "--no-expiry", "--output", str(authorization),
                )
            self.assertFalse(authorization.exists())
        self.assertFalse(WindowsDeploymentBatch.objects.exists())
