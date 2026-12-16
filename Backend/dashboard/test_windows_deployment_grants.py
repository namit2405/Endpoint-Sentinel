from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils.timezone import now

from .agent_telemetry import token_digest
from .models import Company, EndpointDevice, License, LicenseDeviceRecord, WindowsDeploymentGrant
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
