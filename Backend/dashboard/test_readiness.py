from datetime import timedelta
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from unittest import skipUnless
from unittest.mock import MagicMock, patch

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils.timezone import now
from rest_framework.authtoken.models import Token

from .package_catalog import PackageIntegrityError, verified_catalog
from .agent_telemetry import token_digest
from .models import Company, EndpointDevice, EndpointMetricsHistory, EndpointReport, EndpointStatus, License, LicenseDeviceRecord


MAC = "02:33:44:55:66:01"
DEVICE_TOKEN = "d" * 43
LEGACY_TOKEN = "compatibility-fixture"
ENROLLMENT_TOKEN = "bootstrap-fixture"


@override_settings(
    HEARTBEAT_API_KEY=LEGACY_TOKEN,
    WINDOWS_ENROLLMENT_KEY=ENROLLMENT_TOKEN,
    B2_BUCKET="lab-audits",
    B2_ENDPOINT="https://b2.lab.invalid",
    B2_REGION="lab",
    B2_APPLICATION_KEY_ID="fixture-id",
    B2_APPLICATION_KEY="fixture-secret",
)
class ReadinessWorkflowTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        owner = users.create_user(username="lab-owner")
        other = users.create_user(username="lab-other")
        self.company = Company.objects.create(name="Lab fleet", email="fleet@example.invalid", admin_user=owner)
        Company.objects.create(name="Other fleet", email="other@example.invalid", admin_user=other)
        self.owner = {"HTTP_AUTHORIZATION": f"Token {Token.objects.create(user=owner).key}", "HTTP_X_ACCOUNT_TYPE": "company"}
        self.outsider = {"HTTP_AUTHORIZATION": f"Token {Token.objects.create(user=other).key}", "HTTP_X_ACCOUNT_TYPE": "company"}
        self.device = EndpointDevice.objects.create(hostname="LAB-01", mac_address=MAC, company=self.company)
        self.status = EndpointStatus.objects.create(endpoint_device=self.device, hostname="LAB-01", mac_address=MAC,
                                                    os="Windows", agent_version="1.4", last_seen=now())
        self.license = License.objects.create(company=self.company, expires_at=now() + timedelta(days=7), device_limit=4)
        self.activation = LicenseDeviceRecord.objects.create(
            license=self.license, endpoint=self.status, endpoint_device=self.device, mac_address=MAC,
        )
        self.agent = {"HTTP_AUTHORIZATION": f"Bearer {DEVICE_TOKEN}", "HTTP_X_ENDPOINT_MAC": MAC,
                      "HTTP_X_AGENT_VERSION": "2.1.0"}

    def post(self, route, body, headers):
        return self.client.post(route, body, content_type="application/json", **headers)

    def enroll(self, token=DEVICE_TOKEN):
        return self.post("/api/agent/windows/enroll/", {
            "hostname": "LAB-01", "mac_address": MAC, "existing_install": True,
            "license_key": self.license.license_key, "device_token": token,
        }, {"HTTP_AUTHORIZATION": f"Bearer {ENROLLMENT_TOKEN}"})

    @override_settings(REPORT_STORAGE="local", B2_IMPORT_ENABLED=False, B2_APPLICATION_KEY_ID="", B2_APPLICATION_KEY="")
    def test_manual_refresh_in_local_mode_does_not_attempt_b2(self):
        with patch("dashboard.api_views.call_command") as importer:
            response = self.post("/api/dashboard/fetch-latest/", {}, self.owner)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "skipped")
        importer.assert_not_called()

    @override_settings(REPORT_STORAGE="local", B2_IMPORT_ENABLED=False)
    def test_manual_refresh_still_imports_when_b2_credentials_are_configured(self):
        with patch("dashboard.api_views.call_command") as importer:
            response = self.post("/api/dashboard/fetch-latest/", {}, self.owner)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertEqual(importer.call_args.args, ("fetch_b2_reports",))

    def test_backend_only_production_holds_enrollment_and_packages_even_with_existing_pin(self):
        self.assertEqual(self.enroll().status_code, 200)
        for pin in ("", "A" * 40):
            with self.subTest(signing_pin_configured=bool(pin)), override_settings(
                ENDPOINT_SENTINEL_PRODUCTION=True, WINDOWS_PACKAGE_SIGNER_THUMBPRINT=pin,
            ):
                manifest = self.client.get("/api/agent/manifest/", **self.agent)
                self.assertEqual(manifest.status_code, 200)
                self.assertIsNone(manifest.json()["windows_package"])
                self.assertIn("linux", manifest.json()["scripts"])
                self.assertEqual(self.client.get(
                    "/api/agent/windows/package/windows-agent.ps1", **self.agent,
                ).status_code, 503)
                self.assertEqual(self.enroll().status_code, 503)
                self.assertEqual(self.post("/api/agent/windows/confirm/", {}, self.agent).status_code, 503)
                self.assertEqual(self.heartbeat(modern=True).status_code, 200)
                self.assertEqual(self.heartbeat().status_code, 200)
        self.assertEqual(LicenseDeviceRecord.objects.get().pk, self.activation.pk)

    def test_windows_pilot_is_restricted_to_existing_device_and_activation(self):
        other_mac = "02:33:44:55:66:09"
        other = EndpointDevice.objects.create(
            hostname="LAB-09", mac_address=other_mac, company=self.company,
            agent_token_digest=token_digest(DEVICE_TOKEN),
        )
        LicenseDeviceRecord.objects.create(license=self.license, endpoint_device=other, mac_address=other_mac)
        path = "/api/agent/windows/package/windows-agent.ps1"
        manifest = "/api/agent/manifest/"
        confirm = "/api/agent/windows/confirm/"
        original_digest = "1" * 64
        requested = {
            "hostname": other.hostname, "mac_address": other.mac_address, "existing_install": True,
            "license_key": self.license.license_key, "device_token": "e" * 43,
        }
        bootstrap = {"HTTP_AUTHORIZATION": f"Bearer {ENROLLMENT_TOKEN}"}
        with override_settings(
            ENDPOINT_SENTINEL_PRODUCTION=True, WINDOWS_PILOT_DEVICE_ID=str(self.device.pk),
            WINDOWS_PILOT_ACTIVATION_ID=self.activation.pk, WINDOWS_PILOT_CATALOG_SHA256=original_digest,
            WINDOWS_PACKAGE_SIGNER_THUMBPRINT="A" * 40,
        ), patch("dashboard.windows_package.verified_catalog", return_value={
            "version": "2.1.2", "sha256": {"windows-agent.ps1": "a" * 64},
        }) as catalog:
            self.assertEqual(self.post("/api/agent/windows/enroll/", requested, bootstrap).status_code, 403)
            self.assertEqual(self.post("/api/agent/windows/enroll/", {
                **requested, "hostname": self.device.hostname, "mac_address": MAC, "existing_install": False,
            }, bootstrap).status_code, 403)
            self.assertEqual(self.enroll().status_code, 200)
            catalog.assert_called_with(expected_sha256=original_digest)
            self.assertEqual(self.client.get(manifest, **self.agent).json()["windows_package"]["version"], "2.1.2")
            other_headers = {**self.agent, "HTTP_X_ENDPOINT_MAC": other_mac}
            self.assertIsNone(self.client.get(manifest, **other_headers).json()["windows_package"])
            self.assertEqual(self.client.get(path, **other_headers).status_code, 503)
            self.assertEqual(self.post(confirm, {}, other_headers).status_code, 503)
            self.assertEqual(self.heartbeat(modern=True).status_code, 200)
            self.assertEqual(self.post(confirm, {}, self.agent).status_code, 409)
            self.assertEqual(self.post("/api/heartbeat/", {
                "hostname": self.device.hostname, "mac_address": MAC, "os": "Windows",
                "agent_version": "2.1.2", "collection_type": "heartbeat",
                "timestamp": now().isoformat(), "cpu_percent": 0,
            }, self.agent).status_code, 200)
            self.assertEqual(self.post(confirm, {}, self.agent).status_code, 200)
            self.assertEqual(self.heartbeat().status_code, 401)
            self.assertEqual(LicenseDeviceRecord.objects.count(), 2)
            self.activation.refresh_from_db()
            self.assertEqual(self.activation.endpoint_device_id, self.device.pk)
            self.activation.deactivated_at = now()
            self.activation.save(update_fields=["deactivated_at"])
            self.assertEqual(self.client.get(path, **self.agent).status_code, 401)

    def test_windows_pilot_rejects_unapproved_catalog_before_enrollment(self):
        with override_settings(
            ENDPOINT_SENTINEL_PRODUCTION=True, WINDOWS_PILOT_DEVICE_ID=str(self.device.pk),
            WINDOWS_PILOT_ACTIVATION_ID=self.activation.pk, WINDOWS_PILOT_CATALOG_SHA256="1" * 64,
            WINDOWS_PACKAGE_SIGNER_THUMBPRINT="A" * 40,
        ), patch("dashboard.windows_package.verified_catalog", return_value={"version": "2.1.1"}):
            self.assertEqual(self.enroll().status_code, 503)
            self.device.refresh_from_db()
            self.assertIsNone(self.device.agent_token_digest)
        with TemporaryDirectory() as directory:
            catalog = Path(directory) / "release-lock.json"
            catalog.write_bytes(b"{}")
            wrong_digest = sha256(b"unapproved catalog bytes").hexdigest()
            with patch("dashboard.package_catalog.CATALOG", catalog):
                with self.assertRaisesRegex(PackageIntegrityError, "approved digest"):
                    verified_catalog(expected_sha256=wrong_digest)

    def heartbeat(self, modern=False):
        body = {"hostname": "LAB-01", "mac_address": MAC, "os": "Windows", "agent_version": "1.4"}
        if modern:
            body.update(agent_version="2.1.0", collection_type="heartbeat", timestamp=now().isoformat(), cpu_percent=0)
        return self.post("/api/heartbeat/", body, self.agent if modern else {"HTTP_AUTHORIZATION": f"Bearer {LEGACY_TOKEN}"})

    def test_lost_enrollment_and_confirmation_responses_are_retryable(self):
        self.assertEqual(self.enroll().status_code, 200)
        self.assertEqual(self.enroll().status_code, 200)
        self.assertEqual(self.heartbeat(modern=True).status_code, 200)
        self.assertEqual(self.heartbeat().status_code, 200)
        self.assertEqual(self.heartbeat(modern=True).status_code, 200)
        for _ in range(2):
            self.assertEqual(self.post("/api/agent/windows/confirm/", {}, self.agent).status_code, 200)
        self.assertEqual(self.heartbeat().status_code, 401)
        self.assertEqual(LicenseDeviceRecord.objects.get().pk, self.activation.pk)

    def test_recovery_is_account_scoped_and_preserves_records(self):
        self.assertEqual(self.enroll().status_code, 200)
        self.assertEqual(self.heartbeat(modern=True).status_code, 200)
        self.assertEqual(self.post("/api/agent/windows/confirm/", {}, self.agent).status_code, 200)
        path = f"/api/devices/{self.device.pk}/windows-auth/recover/"
        self.assertEqual(self.post(path, {"action": "rotate", "confirm_mac": MAC}, self.outsider).status_code, 404)
        self.assertEqual(self.post(path, {"action": "rotate", "confirm_mac": "invalid"}, self.owner).status_code, 400)
        self.assertEqual(self.post(path, {"action": "rotate", "confirm_mac": MAC}, self.owner).status_code, 200)
        self.assertEqual(self.heartbeat().status_code, 401)
        self.assertEqual(self.heartbeat(modern=True).status_code, 401)
        self.assertEqual(self.enroll("e" * 43).status_code, 200)
        self.assertEqual(self.post(path, {"action": "restore_legacy", "confirm_mac": MAC}, self.owner).status_code, 200)
        self.assertEqual(self.heartbeat().status_code, 200)
        self.assertEqual(LogEntry.objects.filter(object_id=str(self.device.pk)).count(), 2)
        self.assertEqual(LicenseDeviceRecord.objects.get().pk, self.activation.pk)

    def test_legacy_payloads_still_report_for_three_platforms(self):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {LEGACY_TOKEN}"}
        for index, family in enumerate(("Windows", "Linux", "macOS"), start=2):
            mac = f"02:33:44:55:66:{index:02x}"
            body = {"hostname": f"LAB-{index}", "mac_address": mac, "os": family, "agent_version": "1.4"}
            alias = ["/api/heartbeat/", "/api/agent/heartbeat", "/api/agent/heartbeat/"][index - 2]
            self.assertEqual(self.post(alias, body, headers).status_code, 200)
            self.assertEqual(self.post("/api/agent/health-monitoring/", {
                **body, "cpu_percent": 0, "installed_apps": [{"name": "Fixture"}],
            }, headers).status_code, 200)
            endpoint = EndpointStatus.objects.get(mac_address=mac.upper())
            self.assertEqual(endpoint.cpu_percent, 0)
            self.assertEqual(endpoint.installed_apps, [{"name": "Fixture"}])

    def test_package_download_rejects_legacy_and_unknown_names(self):
        path = "/api/agent/windows/package/windows-agent.ps1"
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.get(path, HTTP_AUTHORIZATION=f"Bearer {LEGACY_TOKEN}").status_code, 401)
        self.assertEqual(self.enroll().status_code, 200)
        result = self.client.get(path, **self.agent)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result["Cache-Control"], "no-store")
        self.assertIn(b"CmdletBinding", b"".join(result.streaming_content))
        self.assertEqual(self.client.get("/api/agent/windows/package/unlisted.ps1", **self.agent).status_code, 404)
        with patch("dashboard.windows_package.verified_catalog", side_effect=PackageIntegrityError):
            self.assertEqual(self.client.get(path, **self.agent).status_code, 503)

    def test_enrolled_mac_hardware_audit_is_saved_and_downloadable(self):
        self.assertEqual(self.enroll().status_code, 200)
        path = "/api/agent/macos/audit/"
        payload = {
            "mac_address": MAC, "hostname": "untrusted-name", "os_version": "26.6",
            "cpu_cores": 8, "cpu_model": "<Apple M fixture>", "memory_bytes": 16 * 2**30,
            "architecture": "arm64", "ip_address": "192.0.2.10",
            "firewall_enabled": True, "encryption_enabled": False,
        }
        self.assertEqual(self.post(path, payload, self.agent).status_code, 401)
        EndpointDevice.objects.filter(pk=self.device.pk).update(os="macOS")
        with TemporaryDirectory() as directory, override_settings(REPORTS_BASE_DIR=Path(directory)):
            self.assertEqual(self.post(path, payload, self.outsider).status_code, 401)
            self.assertEqual(self.post(path, {**payload, "memory_bytes": 0}, self.agent).status_code, 400)
            for _ in range(2):
                self.assertEqual(self.post(path, payload, self.agent).status_code, 200)

            report = EndpointReport.objects.get()
            self.assertEqual(report.hostname, self.device.hostname)
            self.assertEqual((report.os_type, report.architecture), ("macos", "arm64"))
            self.assertEqual((report.cpu, report.ram), ("8 cores", "16 GB"))
            self.assertTrue(report.firewall_enabled)
            self.assertFalse(report.encryption_enabled)
            saved = Path(report.report_file).read_bytes()
            self.assertIn(b"&lt;Apple M fixture&gt;", saved)
            inventory = self.client.get("/api/dashboard/inventory/", **self.owner).json()
            self.assertIn(report.pk, {machine["id"] for machine in inventory["machines"]})
            download = f"/api/dashboard/machine/{report.pk}/download/"
            self.assertEqual(self.client.get(download, **self.outsider).status_code, 404)
            response = self.client.get(download, **self.owner)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(b"".join(response.streaming_content), saved)

    @override_settings(WINDOWS_LOCAL_AUDIT_MACS=[MAC], AGENT_PUBLIC_ORIGIN="https://47.21.197.149")
    def test_local_audit_upload_keeps_existing_agent_contract_and_report_scope(self):
        self.assertEqual(self.enroll().status_code, 200)
        content = b"""<html><h2>System Information</h2><table>
            <tr><th>Parameter</th><th>Value</th></tr>
            <tr><td>Hostname</td><td>UNTRUSTED-REPORT-HOSTNAME</td></tr>
            <tr><td>CPU</td><td>Fixture CPU (8 cores)</td></tr>
            <tr><td>RAM</td><td>16 GB</td></tr>
            <tr><td>OS</td><td>Windows 11</td></tr>
        </table></html>"""
        with TemporaryDirectory() as directory, override_settings(REPORTS_BASE_DIR=Path(directory)):
            issued = self.post("/api/agent/windows/audit-upload/",
                               {"size": len(content), "audit_id": "f" * 32}, self.agent)
            self.assertEqual(issued.status_code, 200, issued.content)
            payload = issued.json()
            self.assertEqual(urlsplit(payload["url"]).netloc, "47.21.197.149")
            path = urlsplit(payload["url"]).path
            header = {"HTTP_X_ENDPOINT_AUDIT_UPLOAD": payload["headers"]["X-Endpoint-Audit-Upload"]}
            self.assertEqual(self.client.put(path, content, content_type="text/html").status_code, 401)
            self.assertEqual(self.client.put(path, b"short", content_type="text/html", **header).status_code, 400)
            for _ in range(2):
                self.assertEqual(self.client.put(path, content, content_type="text/html", **header).status_code, 200)

            report = EndpointReport.objects.get()
            self.assertEqual(report.endpoint_device_id, self.device.pk)
            self.assertEqual(report.hostname, self.device.hostname)
            self.assertEqual((report.cpu, report.ram), ("8 cores", "16 GB"))
            self.assertEqual(Path(report.report_file).read_bytes(), content)
            download = f"/api/dashboard/machine/{report.pk}/download/"
            self.assertEqual(self.client.get(download, **self.outsider).status_code, 404)
            response = self.client.get(download, **self.owner)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(b"".join(response.streaming_content), content)
            EndpointDevice.objects.filter(pk=self.device.pk).update(agent_token_digest=token_digest("e" * 43))
            self.assertEqual(self.client.put(path, content, content_type="text/html", **header).status_code, 401)

    @override_settings(WINDOWS_LOCAL_AUDIT_PILOT_ENABLED=True, WINDOWS_LOCAL_AUDIT_MACS=[])
    def test_local_audit_pilot_only_selects_one_active_windows_device_in_tenant(self):
        from .local_windows_audit import enabled

        self.device.hostname = "SAPC-089"
        self.device.os = "Windows 11"
        self.device.save(update_fields=["hostname", "os"])
        with override_settings(WINDOWS_STANDALONE_COMPANY_ID=self.device.company_id):
            other = EndpointDevice.objects.create(
                hostname=self.device.hostname, mac_address="02:33:44:55:66:99", os=self.device.os,
            )
            self.assertTrue(enabled(self.device))
            self.assertFalse(enabled(other))
            other.company_id = self.device.company_id
            other.save(update_fields=["company"])
            self.assertFalse(enabled(self.device))
            self.assertFalse(enabled(other))

    @override_settings(B2_IMPORT_ENABLED=True, METRICS_RETENTION_DAYS=0)
    def test_mock_audit_release_flow_is_idempotent_and_account_scoped(self):
        self.assertEqual(self.enroll().status_code, 200)
        audit_id = "a" * 32
        content = b"<html><title>Windows Security Audit Report</title><body>Windows 11</body></html>"
        destination = f"Windows/LAB-01/LAB-01-{self.device.pk}-{audit_id}.html"
        metadata = {"endpoint-mac": MAC, "audit-id": audit_id}
        with override_settings(ENDPOINT_SENTINEL_PRODUCTION=True), patch("dashboard.services.b2.boto3.client") as make_client:
            service = make_client.return_value
            service.generate_presigned_url.return_value = "https://b2.lab.invalid/upload"
            service.get_paginator.return_value.paginate.return_value = [{"Versions": [
                {"Key": destination, "VersionId": "stored-version", "IsLatest": True,
                 "LastModified": now(), "Size": len(content)},
            ]}]
            service.get_object.side_effect = lambda **kw: {
                "Metadata": metadata, "Body": MagicMock(wraps=BytesIO(content)),
                "ContentType": "text/html",
            }
            signed = self.post("/api/agent/windows/audit-upload/", {"size": len(content), "audit_id": audit_id}, self.agent)
            self.assertEqual(signed.status_code, 200, signed.content)
            self.assertEqual(service.generate_presigned_url.call_args.kwargs["Params"]["Key"], destination)
            self.assertEqual(service.generate_presigned_url.call_args.kwargs["Params"]["Bucket"], "lab-audits")
            for _ in range(2):
                call_command("start_scheduler", once=True, stdout=StringIO())
            report = EndpointReport.objects.get()
            self.assertEqual(report.endpoint_device_id, self.device.pk)
            self.assertEqual(report.s3_object_key, destination)
            path = f"/api/dashboard/machine/{report.pk}/download/"
            self.assertEqual(self.client.get(path, **self.outsider).status_code, 404)
            service.get_object.side_effect = None
            service.get_object.return_value = {
                "Body": MagicMock(iter_chunks=lambda **kw: iter([content])), "ContentType": "text/html",
            }
            downloaded = self.client.get(path, **self.owner)
            self.assertEqual(downloaded.status_code, 200)
            self.assertEqual(b"".join(downloaded.streaming_content), content)
            for call in make_client.call_args_list:
                self.assertEqual(call.kwargs["endpoint_url"], "https://b2.lab.invalid")
                self.assertEqual(call.kwargs["region_name"], "lab")

    @override_settings(METRICS_RETENTION_DAYS=7, METRICS_CLEANUP_BATCH_SIZE=1)
    def test_retention_only_removes_one_metrics_batch_and_preview_is_read_only(self):
        stamp = now()
        EndpointMetricsHistory.objects.bulk_create([
            EndpointMetricsHistory(endpoint=self.status, timestamp=stamp - timedelta(days=8)),
            EndpointMetricsHistory(endpoint=self.status, timestamp=stamp - timedelta(days=9)),
            EndpointMetricsHistory(endpoint=self.status, timestamp=stamp),
        ])
        report = EndpointReport.objects.create(endpoint_device=self.device, hostname="LAB-01", report_date=stamp)
        call_command("cleanup_metrics_history", stdout=StringIO())
        self.assertEqual(EndpointMetricsHistory.objects.count(), 3)
        call_command("cleanup_metrics_history", apply=True, stdout=StringIO())
        self.assertEqual(EndpointMetricsHistory.objects.count(), 2)
        self.assertTrue(EndpointMetricsHistory.objects.filter(timestamp=stamp).exists())
        self.assertTrue(EndpointReport.objects.filter(pk=report.pk).exists())
        self.assertTrue(LicenseDeviceRecord.objects.filter(pk=self.activation.pk).exists())

    def test_endpoint_location_is_optional_and_scoped_to_owner(self):
        path = "/api/endpoints/status/"
        self.assertIsNone(self.client.get(path, **self.owner).json()["endpoints"][0]["location"])
        self.device.location = "Main Office"
        self.device.save(update_fields=["location"])
        self.assertEqual(self.client.get(path, **self.owner).json()["endpoints"][0]["location"], "Main Office")
        self.assertEqual(self.client.get(path, **self.outsider).json()["endpoints"], [])

    def test_endpoint_status_distinguishes_missing_or_revoked_token_from_empty_scope(self):
        path = "/api/endpoints/status/"
        missing = self.client.get(path, HTTP_X_ACCOUNT_TYPE="company")
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(missing["WWW-Authenticate"], "Token")
        owner = self.client.get(path, **self.owner)
        self.assertEqual(owner.status_code, 200)
        self.assertEqual([row["endpoint_device_id"] for row in owner.json()["endpoints"]], [str(self.device.pk)])
        self.assertEqual(self.client.get(path, **self.outsider).json()["endpoints"], [])

        self.assertEqual(self.client.post("/api/auth/logout/", **self.owner).status_code, 200)
        self.assertEqual(self.client.get(path, **self.owner).status_code, 401)
        self.assertTrue(EndpointStatus.objects.filter(pk=self.status.pk).exists())

    def test_history_and_report_poll_queries_do_not_increase_per_endpoint(self):
        def counts():
            result = []
            for path in ("/api/endpoints/status/", "/api/endpoints/health-history/?limit=1",
                         "/api/endpoints/health-history/?interval=3600"):
                with CaptureQueriesContext(connection) as captured:
                    response = self.client.get(path, **self.owner)
                    self.assertEqual(response.status_code, 200, response.content)
                result.append(len(captured))
            return result
        def create_samples(endpoint):
            EndpointMetricsHistory.objects.create(endpoint=endpoint, timestamp=now(), cpu_percent=0)
            EndpointReport.objects.create(endpoint_device=endpoint.endpoint_device, hostname=endpoint.hostname,
                                          mac_address=endpoint.mac_address, report_date=now())
        create_samples(self.status)
        baseline = counts()
        for number in range(2, 6):
            mac = f"02:33:44:55:66:{number:02X}"
            device = EndpointDevice.objects.create(hostname=f"LAB-{number}", mac_address=mac, company=self.company)
            endpoint = EndpointStatus.objects.create(endpoint_device=device, hostname=device.hostname, mac_address=mac,
                                                     last_seen=now(), os="Windows")
            create_samples(endpoint)
        self.assertEqual(counts(), baseline)

    def test_verify_runtime_reports_missing_schema_without_writing(self):
        with patch("dashboard.management.commands.verify_runtime.MigrationRecorder.has_table", return_value=False):
            with self.assertRaisesMessage(CommandError, "migration history is missing"):
                call_command("verify_runtime", stdout=StringIO())
        call_command("verify_runtime", stdout=StringIO())
        self.assertEqual(self.client.get("/health/ready").status_code, 200)

    @override_settings(AGENT_PUBLIC_ORIGIN="https://sentinel.lab.invalid:8443")
    def test_container_readiness_hits_loopback_with_configured_host(self):
        with patch("dashboard.management.commands.verify_runtime.build_opener") as build:
            opener = build.return_value
            response = opener.open.return_value.__enter__.return_value
            response.status = 200
            call_command("verify_runtime", http=True, stdout=StringIO())
            request = opener.open.call_args.args[0]
            self.assertEqual(request.full_url, "http://127.0.0.1:8001/health/ready")
            self.assertEqual(request.get_header("Host"), "sentinel.lab.invalid:8443")
            self.assertEqual(build.call_args.args[0].proxies, {})
            response.status = 503
            with self.assertRaisesMessage(CommandError, "did not return HTTP 200"):
                call_command("verify_runtime", http=True, stdout=StringIO())

    @skipUnless(connection.vendor == "postgresql", "PostgreSQL-only release procedure")
    def test_release_migrator_rejects_wrong_database_and_accepts_current_schema(self):
        with self.assertRaisesMessage(CommandError, "Database identity differs"):
            call_command("migrate_release", expected_database="never-this-test-database", apply=True)
        message = StringIO()
        call_command("migrate_release", expected_database=connection.settings_dict["NAME"], stdout=message)
        self.assertIn("already applied", message.getvalue())


@skipUnless(connection.vendor == "postgresql", "PostgreSQL-only release procedure")
class TelemetryMigrationTests(TransactionTestCase):
    def test_upgrade_preserves_existing_records(self):
        previous = ("dashboard", "0025_add_installed_apps")
        target = ("dashboard", "0026_endpoint_telemetry")
        freshness = ("dashboard", "0027_endpoint_measurement_freshness")
        updates = ("dashboard", "0028_windows_agent_updates")
        grants = ("dashboard", "0029_windows_deployment_grants")
        batches = ("dashboard", "0030_windows_deployment_batches")
        executor = MigrationExecutor(connection)
        location = ("dashboard", "0031_endpointdevice_location")
        self.addCleanup(lambda: MigrationExecutor(connection).migrate([location]))
        executor.migrate([previous])
        old_apps = executor.loader.project_state([previous]).apps

        def old_model(name):
            return old_apps.get_model("dashboard", name)

        company = old_model("Company").objects.create(name="Migration fixture", email="migration@example.invalid")
        device = old_model("EndpointDevice").objects.create(company_id=company.pk, hostname="LAB-MIGRATION", mac_address=MAC)
        endpoint = old_model("EndpointStatus").objects.create(
            endpoint_device_id=device.pk, hostname=device.hostname, mac_address=MAC,
            os="Windows", last_seen=now(), installed_apps=[{"name": "Fixture"}],
        )
        license = old_model("License").objects.create(
            company_id=company.pk, device_limit=1, license_key="migration-fixture",
            expires_at=now() + timedelta(days=5),
        )
        activation = old_model("LicenseDeviceRecord").objects.create(
            license_id=license.pk, endpoint_id=endpoint.pk, endpoint_device_id=device.pk, mac_address=MAC,
        )
        report = old_model("EndpointReport").objects.create(
            endpoint_device_id=device.pk, hostname=device.hostname, mac_address=MAC,
            os_type="windows", report_date=now(), raw_data={"synthetic": True},
        )
        metric = old_model("EndpointMetricsHistory").objects.create(
            endpoint_id=endpoint.pk, endpoint_device_id=device.pk, timestamp=now(), cpu_percent=0,
        )
        records = (company, device, endpoint, license, activation, report, metric)
        snapshots = {
            (type(record).__name__, record.pk): type(record).objects.filter(pk=record.pk).values().get()
            for record in records
        }

        database = connection.settings_dict["NAME"]
        call_command("migrate_release", expected_database=database, stdout=StringIO())
        self.assertNotIn(target, MigrationExecutor(connection).loader.applied_migrations)
        call_command("migrate_release", expected_database=database, apply=True, stdout=StringIO())
        executor = MigrationExecutor(connection)
        self.assertIn(target, executor.loader.applied_migrations)
        self.assertNotIn(freshness, executor.loader.applied_migrations)
        call_command("migrate_release", expected_database=database, release="0027", stdout=StringIO())
        self.assertNotIn(freshness, MigrationExecutor(connection).loader.applied_migrations)
        call_command("migrate_release", expected_database=database, release="0027", apply=True, stdout=StringIO())
        executor = MigrationExecutor(connection)
        self.assertIn(freshness, executor.loader.applied_migrations)
        self.assertNotIn(updates, executor.loader.applied_migrations)
        call_command("migrate_release", expected_database=database, release="0028", stdout=StringIO())
        self.assertNotIn(updates, MigrationExecutor(connection).loader.applied_migrations)
        call_command("migrate_release", expected_database=database, release="0028", apply=True, stdout=StringIO())
        executor = MigrationExecutor(connection)
        self.assertIn(updates, executor.loader.applied_migrations)
        self.assertNotIn(grants, executor.loader.applied_migrations)
        call_command("migrate_release", expected_database=database, release="0029", apply=True, stdout=StringIO())
        call_command("migrate_release", expected_database=database, release="0030", stdout=StringIO())
        self.assertNotIn(batches, MigrationExecutor(connection).loader.applied_migrations)
        call_command("migrate_release", expected_database=database, release="0030", apply=True, stdout=StringIO())
        executor = MigrationExecutor(connection)
        self.assertIn(batches, executor.loader.applied_migrations)
        call_command("migrate_release", expected_database=database, release="0031", stdout=StringIO())
        self.assertNotIn(location, MigrationExecutor(connection).loader.applied_migrations)
        call_command("migrate_release", expected_database=database, release="0031", apply=True, stdout=StringIO())
        executor = MigrationExecutor(connection)
        self.assertIn(location, executor.loader.applied_migrations)
        migrated_apps = executor.loader.project_state().apps
        self.assertIsNone(migrated_apps.get_model("dashboard", "EndpointDevice").objects.get(pk=device.pk).location)
        for (name, pk), before in snapshots.items():
            migrated = migrated_apps.get_model("dashboard", name)
            after = migrated.objects.filter(pk=pk).values(*before).get()
            self.assertEqual(after, before, name)
        call_command("verify_runtime", stdout=StringIO())
