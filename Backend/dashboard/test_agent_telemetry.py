from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils.timezone import now
from rest_framework.authtoken.models import Token

from .models import Company, EndpointDevice, EndpointMetricsHistory, EndpointReport, EndpointStatus, License, LicenseDeviceRecord
from .health import assess_health, calculate_health_score, current_health, fresh_value, remember_complete_health
from .presence import presence_at

HEALTH = "/api/agent/health-monitoring/"
HEARTBEAT = "/api/heartbeat/"
ENROLL = "/api/agent/windows/enroll/"
MANIFEST = "/api/agent/manifest/"
MAC = "02:01:02:03:04:05"
TEST_KEY = "isolated-agent-test-key"
TEST_ENROLL_KEY = "isolated-enrollment-test-key"
TEST_DEVICE_TOKEN = "t" * 43
IDENTITY = {"hostname": "LAB-PC", "mac_address": MAC}


def post(client, path, data, token=TEST_KEY):
    return client.post(path, data, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}")


@override_settings(HEARTBEAT_API_KEY=TEST_KEY)
class AgentTelemetryTests(TestCase):
    def setUp(self):
        self.device = EndpointDevice.objects.create(mac_address=MAC, hostname="LAB-PC", os="Windows 11")
        self.endpoint = EndpointStatus.objects.create(
            endpoint_device=self.device, last_seen=now() - timedelta(minutes=10),
            os="Windows 11", ip_address="192.0.2.10", **IDENTITY,
        )

    def test_legacy_requests_keep_other_fields_and_inventory_does_not_touch_presence(self):
        self.endpoint.installed_apps = [{"name": "Existing"}]
        self.endpoint.save(update_fields=["installed_apps"])
        first = post(self.client, HEALTH, {
            **IDENTITY, "os_type": "windows", "device_type": "vm", "health_metrics": {
                "cpu_percent": 0, "memory_percent": 42, "disk_percent": None,
                "uptime_seconds": 0, "process_count": 0, "firewall_active": False,
                "running_apps": '[{"name":"App"}]',
            },
        })
        self.assertEqual(first.status_code, 200, first.content)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.installed_apps, [{"name": "Existing"}])
        self.assertEqual(self.endpoint.os, "Windows 11")
        self.assertEqual(self.endpoint.process_count, 0)
        before_seen = self.endpoint.last_seen
        before_metrics = self.endpoint.last_health_check

        result = post(self.client, HEALTH, {
            **IDENTITY, "mac_address": MAC.replace(":", "-"), "installed_apps": '[]',
        })
        self.assertEqual(result.status_code, 200, result.content)
        self.endpoint.refresh_from_db()
        self.device.refresh_from_db()
        self.assertEqual(EndpointDevice.objects.count(), 1)
        self.assertEqual(EndpointMetricsHistory.objects.count(), 1)
        self.assertEqual(self.endpoint.cpu_percent, 0)
        self.assertEqual(self.endpoint.memory_percent, 42)
        self.assertIsNone(self.endpoint.disk_percent)
        self.assertEqual(self.endpoint.uptime_seconds, 0)
        self.assertFalse(self.endpoint.firewall_active)
        self.assertEqual(self.endpoint.last_seen, before_seen)
        self.assertEqual(self.endpoint.last_health_check, before_metrics)
        self.assertIsNotNone(self.endpoint.last_inventory_check)
        self.assertEqual(self.endpoint.installed_apps, [])
        self.assertEqual(self.device.device_type, "vm")
        self.assertEqual(self.endpoint.ip_address, "192.0.2.10")

    def test_rejects_unauthorized_and_malformed_payloads_without_mutation(self):
        self.assertEqual(self.client.post(HEALTH, {**IDENTITY, "cpu_percent": 5},
                                         content_type="application/json").status_code, 401)
        self.assertEqual(post(self.client, HEALTH, {**IDENTITY, "cpu_percent": 5}, "bad").status_code, 401)
        for data in ([], {**IDENTITY, "cpu_percent": 101}, {**IDENTITY, "running_apps": "{error"},
                     {**IDENTITY, "installed_apps": [1]}, {**IDENTITY, "health_metrics": "bad"}):
            with self.subTest(data=data):
                self.assertEqual(post(self.client, HEALTH, data).status_code, 400)
        self.assertFalse(EndpointMetricsHistory.objects.exists())

    def test_stale_repeated_sample_preserves_latest_values(self):
        sample = now() - timedelta(seconds=1)
        for value, stamp in ((29, sample), (99, sample), (99, sample - timedelta(seconds=5))):
            result = post(self.client, HEALTH, {**IDENTITY, "cpu_percent": value, "timestamp": stamp.isoformat()})
            self.assertEqual(result.status_code, 200)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.cpu_percent, 29)
        self.assertEqual(EndpointMetricsHistory.objects.count(), 1)

    def test_all_null_and_late_partial_samples_do_not_refresh_old_values(self):
        anchor = now() - timedelta(seconds=110)
        fields = {"cpu_percent": None, "memory_percent": None, "firewall_active": None}
        post(self.client, HEALTH, {**IDENTITY, **fields})
        self.endpoint.refresh_from_db()
        self.assertIsNone(self.endpoint.last_health_check)
        self.assertEqual(current_health(self.endpoint, now()), (None, "unknown"))
        self.assertFalse(EndpointMetricsHistory.objects.exists())

        post(self.client, HEALTH, {**IDENTITY, "cpu_percent": 0, "timestamp": anchor.isoformat()})
        post(self.client, HEALTH, {**IDENTITY, **fields, "memory_percent": 50})
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.cpu_percent, 0)
        self.assertIsNone(fresh_value(self.endpoint, "cpu_percent", anchor + timedelta(seconds=121)))
        self.assertEqual(fresh_value(self.endpoint, "memory_percent", anchor + timedelta(seconds=121)), 50)
        self.assertEqual(current_health(self.endpoint, now()), (None, "incomplete"))
        self.assertEqual(EndpointMetricsHistory.objects.count(), 2)

    def test_lost_history_write_rolls_back_the_latest_sample(self):
        with self.assertLogs("dashboard.agent_telemetry", "ERROR"):
            with patch("dashboard.agent_telemetry.EndpointMetricsHistory.objects.create", side_effect=RuntimeError):
                response = post(self.client, HEALTH, {**IDENTITY, "cpu_percent": 45})
        self.assertEqual(response.status_code, 500)
        self.endpoint.refresh_from_db()
        self.assertIsNone(self.endpoint.cpu_percent)

    def test_presence_boundary(self):
        at = now()
        for seconds, expected in ((0, "online"), (61, "online"), (121, "online"), (180, "online"), (181, "offline")):
            self.assertEqual(presence_at(at - timedelta(seconds=seconds), at), expected)
        self.assertEqual(presence_at(None, at), "offline")

    def test_health_requires_all_four_aspects_and_flags_disabled_security(self):
        self.assertEqual(calculate_health_score(0, 0, 0, True, True), (100, "healthy"))
        self.assertEqual(calculate_health_score(99.99, 99.99, 99.99, True, True), (100, "healthy"))
        self.assertEqual(calculate_health_score(100, 0, 0, True, True), (70, "warning"))
        self.assertEqual(calculate_health_score(0, 100, 0, True, True), (70, "warning"))
        self.assertEqual(calculate_health_score(0, 0, 100, True, True), (75, "healthy"))
        self.assertEqual(calculate_health_score(0, 0, 0, False, True), (50, "warning"))
        self.assertEqual(calculate_health_score(0, 0, 0, False, False), (0, "critical"))
        self.assertEqual(calculate_health_score(100, 100, 100, True, True), (15, "critical"))
        self.assertEqual(calculate_health_score(100, 100, None, True, True), (None, "incomplete"))

    def test_reads_and_browser_commands_require_endpoint_scope(self):
        user = get_user_model().objects.create_user(username="unauthorized")
        token = Token.objects.create(user=user)
        headers = {"HTTP_AUTHORIZATION": f"Token {token.key}", "HTTP_X_ACCOUNT_TYPE": "company"}
        self.assertEqual(self.client.get("/api/endpoints/LAB-PC/history/").status_code, 401)
        self.assertEqual(self.client.get("/api/endpoints/LAB-PC/history/", **headers).status_code, 404)
        self.assertEqual(self.client.post("/api/endpoints/LAB-PC/power/shutdown/", **headers).status_code, 404)
        self.assertEqual(self.client.post("/api/endpoints/update-scripts/all/", **headers).json()["queued"], 0)


@override_settings(
    HEARTBEAT_API_KEY=TEST_KEY, WINDOWS_ENROLLMENT_KEY=TEST_ENROLL_KEY, B2_ENDPOINT="https://s3.example.invalid",
    B2_REGION="test", B2_BUCKET="mock-audits",
    B2_APPLICATION_KEY_ID="mock-id", B2_APPLICATION_KEY="mock-key",
)
class WindowsEnrollmentTests(TestCase):
    def setUp(self):
        owner = get_user_model().objects.create_user(username="test-owner")
        company = Company.objects.create(name="Authorized fleet", admin_user=owner, email="fleet@example.invalid")
        self.license = License.objects.create(
            company=company, device_limit=1, expires_at=now() + timedelta(days=30),
        )
        self.device = EndpointDevice.objects.create(mac_address=MAC, hostname="LAB-PC", company=company)
        self.endpoint = EndpointStatus.objects.create(
            endpoint_device=self.device, last_seen=now(), os="Windows", **IDENTITY,
        )
        self.activation = LicenseDeviceRecord.objects.create(
            license=self.license, endpoint=self.endpoint, mac_address=MAC,
        )

    def enroll(self):
        return post(self.client, ENROLL, {
            "hostname": "LAB-PC", "existing_install": True,
            "license_key": self.license.license_key, "device_token": TEST_DEVICE_TOKEN,
        }, TEST_ENROLL_KEY)

    def test_last_active_user_survives_logout_and_ignores_out_of_order_session_samples(self):
        self.assertEqual(self.enroll().status_code, 200)
        at = now() - timedelta(seconds=10)
        def send(stamp, user):
            sessions = [{"id": 1, "username": user, "state": "active", "type": "console"}] if user else []
            response = post(self.client, HEALTH, {
                **IDENTITY, "collection_type": "telemetry", "timestamp": stamp.isoformat(),
                "username": user, "user_sessions": sessions,
            }, TEST_DEVICE_TOKEN)
            self.assertEqual(response.status_code, 200)

        send(at, "operator")
        send(at + timedelta(seconds=2), "")
        send(at + timedelta(seconds=1), "outdated")
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.username, "")
        self.assertEqual(self.endpoint.user_sessions, [])
        token = Token.objects.create(user=self.license.company.admin_user)
        response = self.client.get("/api/endpoints/status/", HTTP_AUTHORIZATION=f"Token {token.key}",
                                   HTTP_X_ACCOUNT_TYPE="company")
        self.assertEqual(response.json()["endpoints"][0]["last_active_user"], "operator")

    def test_offline_last_reported_health_is_separate_from_current_health(self):
        token = Token.objects.create(user=self.license.company.admin_user)
        stamp = now() - timedelta(minutes=5)
        metrics = {"cpu_percent": 0, "memory_percent": 40, "disk_percent": 50, "uptime_seconds": 120,
                   "firewall_active": True, "antivirus_active": True}
        EndpointStatus.objects.filter(pk=self.endpoint.pk).update(
            last_seen=stamp, last_health_check=stamp, health_sample_at=stamp,
            telemetry_observed_at={name: stamp.isoformat() for name in metrics}, **metrics,
        )

        def status():
            response = self.client.get("/api/endpoints/status/", HTTP_AUTHORIZATION=f"Token {token.key}",
                                       HTTP_X_ACCOUNT_TYPE="company")
            return response.json()["endpoints"][0]

        offline = status()
        self.assertEqual(offline["status"], "offline")
        self.assertIsNone(offline["cpu_percent"])
        self.assertIsNone(offline["health_score"])
        saved = offline["last_reported_health"]
        self.assertEqual((saved["sample_at"], saved["cpu_percent"], saved["uptime_seconds"], saved["health_score"]),
                         (stamp.isoformat(), 0, 120, 100))
        self.assertEqual(saved["observed_at"]["cpu_percent"], stamp.isoformat())

        EndpointStatus.objects.filter(pk=self.endpoint.pk).update(disk_percent=None)
        incomplete = status()["last_reported_health"]
        self.assertIsNone(incomplete["disk_percent"])
        self.assertIsNone(incomplete["health_score"])
        self.assertEqual(incomplete["health_status"], "incomplete")

        EndpointStatus.objects.filter(pk=self.endpoint.pk).update(disk_percent=50)
        self.endpoint.refresh_from_db()
        remember_complete_health(self.endpoint, stamp)
        EndpointStatus.objects.filter(pk=self.endpoint.pk).update(disk_percent=None)
        self.assertEqual(status()["last_reported_health"]["health_score"], 100)

        observations = self.endpoint.telemetry_observed_at
        old_score = observations["last_complete_health_v2"]
        old_score.update(score=45, security_score=75, status="critical",
                         deductions=[{"reason": "CPU usage", "points": 30}])
        old_score["security_coverage"] = {
            "reporting": 5, "total": 5,
            "checks": {"firewall": True, "antivirus": True, "signatures": True,
                       "security_updates": False, "system_drive_encryption": False},
        }
        EndpointStatus.objects.filter(pk=self.endpoint.pk).update(telemetry_observed_at=observations)
        last_reported = status()["last_reported_health"]
        self.assertEqual((last_reported["health_score"], last_reported["health_status"]), (70, "warning"))
        self.assertEqual(last_reported["breakdown"]["security_coverage"]["total"], 3)
        self.assertEqual(last_reported["breakdown"]["deductions"], old_score["deductions"])

        EndpointStatus.objects.filter(pk=self.endpoint.pk).update(last_seen=now())
        self.assertIsNone(status()["last_reported_health"])

    def test_dashboard_health_breakdown_uses_live_security_and_resources(self):
        stamp = now()
        telemetry = {"cpu_percent": 97, "memory_percent": 50, "disk_percent": 80,
                     "firewall_active": True, "antivirus_active": True}
        for field, value in telemetry.items():
            setattr(self.endpoint, field, value)
        self.endpoint.telemetry_observed_at = {name: stamp.isoformat() for name in telemetry}
        result = assess_health(self.endpoint, stamp, {"cpu": 67, "ram": 50})
        self.assertEqual((result["score"], result["status"], result["security_score"]), (100, "healthy", 100))
        self.assertEqual(result["deductions"], [])

        self.endpoint.os = "Windows"
        self.endpoint.disk_details = [{"drive": "D:", "percent": 99.9}]
        self.endpoint.telemetry_observed_at["disk_details"] = stamp.isoformat()
        result = assess_health(self.endpoint, stamp, {"cpu": 99.9, "ram": 99.9})
        self.assertEqual((result["score"], result["deductions"]), (100, []))

        self.endpoint.disk_details = [{"drive": "D:", "percent": 100}]
        result = assess_health(self.endpoint, stamp, {"cpu": 67, "ram": 50})
        self.assertEqual((result["score"], result["disk_drive"], result["caps"]), (75, "D:", []))
        self.assertEqual(result["deductions"], [{"reason": "Disk usage", "points": 25}])

        self.endpoint.firewall_active = False
        result = assess_health(self.endpoint, stamp, {"cpu": 67, "ram": 50})
        self.assertEqual((result["score"], result["status"], result["security_score"]), (25, "critical", 50))
        self.endpoint.firewall_active = True
        result = assess_health(self.endpoint, stamp, {"cpu": 100, "ram": 100})
        self.assertEqual((result["score"], [item["points"] for item in result["deductions"]]), (15, [30, 30, 25]))

        self.endpoint.telemetry_observed_at["antivirus_active"] = (stamp - timedelta(minutes=3)).isoformat()
        result = assess_health(self.endpoint, stamp)
        self.assertIsNone(result["security_score"])
        self.assertEqual(result["missing"], ["Fresh antivirus status"])
        self.endpoint.connection_started_at = stamp + timedelta(seconds=1)
        self.assertIn("Fresh CPU reading", assess_health(self.endpoint, stamp + timedelta(seconds=2))["missing"])

    def test_dashboard_health_is_scored_with_missing_or_conflicting_audit(self):
        token = Token.objects.create(user=self.license.company.admin_user)
        stamp = now() - timedelta(seconds=5)
        metrics = {"cpu_percent": 25, "memory_percent": 45, "disk_percent": 50,
                   "firewall_active": True, "antivirus_active": True}
        EndpointStatus.objects.filter(pk=self.endpoint.pk).update(
            last_seen=stamp, last_health_check=stamp, health_sample_at=stamp,
            telemetry_observed_at={name: stamp.isoformat() for name in metrics}, **metrics,
        )

        def row():
            response = self.client.get("/api/endpoints/status/", HTTP_AUTHORIZATION=f"Token {token.key}",
                                       HTTP_X_ACCOUNT_TYPE="company")
            return response.json()["endpoints"][0]

        self.assertEqual(row()["health_score"], 100)
        report = EndpointReport.objects.create(
            endpoint_device=self.device, mac_address=MAC, hostname=self.device.hostname, os_type="windows",
            report_date=stamp - timedelta(days=4), risk_score=5, firewall_enabled=False,
        )
        for report_age in (timedelta(days=4), timedelta(minutes=1)):
            with self.subTest(report_age=report_age):
                EndpointReport.objects.filter(pk=report.pk).update(report_date=stamp - report_age)
                result = row()
                self.assertEqual(result["audit"]["risk_score"], 5)
                self.assertEqual((result["health_score"], result["health_breakdown"]["security_score"]), (100, 100))

    def test_windows_security_reports_partial_and_full_coverage_without_an_audit(self):
        self.assertEqual(self.enroll().status_code, 200)
        token = Token.objects.create(user=self.license.company.admin_user)
        stamp = now() - timedelta(seconds=15)

        def send(offset, **sample):
            return post(self.client, HEALTH, {
                **IDENTITY, "os": "Windows Server", "collection_type": "telemetry",
                "timestamp": (stamp + timedelta(seconds=offset)).isoformat(), **sample,
            }, TEST_DEVICE_TOKEN)

        def breakdown():
            response = self.client.get("/api/endpoints/status/", HTTP_AUTHORIZATION=f"Token {token.key}",
                                       HTTP_X_ACCOUNT_TYPE="company")
            return response.json()["endpoints"][0]["health_breakdown"]

        self.assertEqual(send(0, cpu_percent=25, memory_percent=40, disk_percent=50,
                              firewall_active=True, antivirus_active=True).status_code, 200)
        old_agent = breakdown()
        self.assertEqual(old_agent["score"], 100)
        self.assertEqual(old_agent["security_coverage"]["reporting"], 2)
        self.assertEqual(old_agent["security_coverage"]["total"], 3)

        self.assertEqual(send(2, windows_signatures_current=True, windows_patch_age_days=14,
                              windows_system_drive_protected=False).status_code, 200)
        full = breakdown()
        self.assertEqual((full["score"], full["security_coverage"]["reporting"]), (100, 3))
        self.assertEqual(set(full["security_coverage"]["checks"]), {"firewall", "antivirus", "signatures"})
        self.assertEqual(send(1, windows_patch_age_days=0).status_code, 200)
        self.assertEqual(breakdown()["security_score"], 100)

        self.assertEqual(send(3, windows_patch_age_days=True).status_code, 400)
        self.assertEqual(send(4, windows_patch_age_days=0, firewall_active=False,
                              windows_signatures_current=None).status_code, 200)
        partial = breakdown()
        self.assertEqual(partial["security_coverage"]["reporting"], 2)
        self.assertIsNone(partial["security_coverage"]["checks"]["signatures"])
        self.assertEqual(partial["security_score"], 50)
        self.assertEqual(send(5, windows_signatures_current=True).status_code, 200)
        self.assertEqual(breakdown()["security_score"], 60)

        self.endpoint.refresh_from_db()
        observed = self.endpoint.telemetry_observed_at
        observed["windows_signatures_current"] = (stamp - timedelta(minutes=3)).isoformat()
        self.endpoint.save(update_fields=["telemetry_observed_at"])
        expired = breakdown()
        self.assertIsNone(expired["security_coverage"]["checks"]["signatures"])
        self.assertEqual(expired["security_coverage"]["reporting"], 2)
        self.assertFalse(EndpointReport.objects.exists())

    def test_windows_metadata_only_collector_submissions(self):
        self.assertEqual(self.enroll().status_code, 200)
        before = self.endpoint.last_seen
        for fields in ({"os": "Windows Server 2019"}, {"device_type": "vm", "wol_enabled": False}):
            with self.subTest(fields=fields):
                payload = {
                    **IDENTITY, **fields, "agent_version": "2.1.2",
                    "collection_type": "telemetry", "timestamp": now().isoformat(),
                }
                self.assertEqual(post(self.client, HEALTH, payload).status_code, 401)
                response = post(self.client, HEALTH, payload, TEST_DEVICE_TOKEN)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertIs(response.json()["telemetry_accepted"], False)

        self.endpoint.refresh_from_db()
        self.device.refresh_from_db()
        self.assertEqual(self.endpoint.os, "Windows Server 2019")
        self.assertEqual(self.device.device_type, "vm")
        self.assertIs(self.endpoint.wol_enabled, False)
        self.assertEqual(self.endpoint.last_seen, before)
        self.assertIsNone(self.endpoint.last_health_check)
        self.assertFalse(EndpointMetricsHistory.objects.exists())

        for fields, reason in (
            ({}, "No telemetry fields"),
            ({"os": "Windows", "timestamp": None}, "timestamp is required"),
            ({"os": "Windows", "cpu_percent": 101}, "Invalid cpu_percent"),
            ({"os": "Windows", "ip_address": "untrusted-input"}, "ValueError"),
        ):
            with self.subTest(reason=reason), self.assertLogs("dashboard.agent_telemetry", "WARNING") as logs:
                response = post(self.client, HEALTH, {
                    **IDENTITY, "collection_type": "telemetry", "timestamp": now().isoformat(), **fields,
                }, TEST_DEVICE_TOKEN)
                self.assertEqual(response.status_code, 400)
                self.assertIn(reason, logs.output[0])
                self.assertNotIn("untrusted-input", logs.output[0])

    def test_startup_inventory_management_and_presence_without_telemetry(self):
        self.assertEqual(self.enroll().status_code, 200)
        self.endpoint.delete()
        agent = {
            "HTTP_AUTHORIZATION": f"Bearer {TEST_DEVICE_TOKEN}",
            "HTTP_X_ENDPOINT_MAC": MAC, "HTTP_X_AGENT_VERSION": "2.1.1",
        }
        commands = "/api/agent/commands/lab-pc/"
        self.assertEqual(self.client.get(commands, **agent).json(), {"commands": [], "ready": False})
        self.assertEqual(self.client.get(commands, HTTP_X_ENDPOINT_MAC=MAC).status_code, 403)
        inventory = {**IDENTITY, "collection_type": "inventory",
                     "timestamp": now().isoformat(), "installed_apps": [{"name": "Fixture"}]}
        self.assertEqual(post(self.client, HEALTH, inventory, TEST_DEVICE_TOKEN).status_code, 200)
        self.endpoint = EndpointStatus.objects.get(endpoint_device=self.device)
        self.assertEqual(self.endpoint.presence, "offline")
        self.assertEqual(self.client.get(commands, **agent).json()["ready"], False)
        heartbeat = {**IDENTITY, "os": "Windows", "agent_version": "2.1.1", "collection_type": "heartbeat",
                     "timestamp": now().isoformat(), "cpu_percent": None}
        response = post(self.client, HEARTBEAT, heartbeat, TEST_DEVICE_TOKEN)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["telemetry_accepted"])
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.presence, "online")
        self.assertIsNone(self.endpoint.health_sample_at)
        self.assertEqual(self.client.get(commands, **agent).json(), {"commands": []})
        confirm = "/api/agent/windows/confirm/"
        self.assertEqual(self.client.post(confirm, {}, content_type="application/json", **agent).status_code, 409)
        response = post(self.client, HEALTH, {
            **heartbeat, "collection_type": "telemetry", "cpu_percent": 0,
            "timestamp": now().isoformat(),
        }, TEST_DEVICE_TOKEN)
        self.assertTrue(response.json()["telemetry_accepted"])
        self.assertEqual(self.client.post(confirm, {}, content_type="application/json", **agent).status_code, 200)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.installed_apps, [{"name": "Fixture"}])

    def test_fresh_enrollment_honors_limit_and_dedicated_bootstrap_key(self):
        second_mac = "02:01:02:03:04:09"
        request = {
            "hostname": "LAB-SECOND", "mac_address": second_mac,
            "license_key": self.license.license_key, "device_token": "b" * 43,
        }
        self.assertEqual(post(self.client, ENROLL, request).status_code, 401)
        self.assertEqual(post(self.client, ENROLL, request, TEST_ENROLL_KEY).status_code, 409)
        self.assertFalse(EndpointDevice.objects.filter(mac_address=second_mac).exists())
        self.license.device_limit = 2
        self.license.save(update_fields=["device_limit"])
        reply = post(self.client, ENROLL, request, TEST_ENROLL_KEY)
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertEqual(post(self.client, ENROLL, request, TEST_ENROLL_KEY).status_code, 200)
        self.assertEqual(LicenseDeviceRecord.objects.count(), 2)

    def test_authorized_history_returns_real_hourly_observations(self):
        owner = self.license.company.admin_user
        token = Token.objects.create(user=owner)
        EndpointMetricsHistory.objects.create(
            endpoint=self.endpoint, endpoint_device=self.device,
            timestamp=now(), cpu_percent=0, memory_percent=None, disk_percent=52,
        )
        response = self.client.get(
            "/api/endpoints/health-history/?hours=24&interval=3600",
            HTTP_AUTHORIZATION=f"Token {token.key}", HTTP_X_ACCOUNT_TYPE="company",
        )
        self.assertEqual(response.status_code, 200, response.content)
        values = response.json()["endpoints"][0]["history"][0]
        self.assertEqual(values["cpu_percent"], 0)
        self.assertEqual(values["disk_percent"], 52)
        self.assertIsNone(values["memory_percent"])

    def test_upgrade_preserves_registration_until_explicit_confirmation(self):
        for _ in range(2):
            response = self.enroll()
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()["mac_address"], MAC)
        self.assertEqual(LicenseDeviceRecord.objects.count(), 1)
        self.activation.refresh_from_db()
        self.assertEqual(self.activation.endpoint_device_id, self.device.pk)
        legacy = {**IDENTITY, "os": "Windows", "agent_version": "1.4", "username": "old"}
        self.assertEqual(post(self.client, HEARTBEAT, legacy).status_code, 200)
        sample = {
            **IDENTITY, "os": "Windows", "agent_version": "2.0.0", "collection_type": "heartbeat",
            "timestamp": now().isoformat(), "cpu_percent": 0, "user_sessions": [
                {"id": 1, "username": "console", "state": "active", "type": "console"},
                {"id": 2, "username": "remote", "state": "disconnected", "type": "rdp"},
            ],
        }
        self.assertEqual(post(self.client, HEARTBEAT, sample, TEST_DEVICE_TOKEN).status_code, 200)
        self.endpoint.refresh_from_db()
        seen = self.endpoint.last_seen
        self.assertEqual(len(self.endpoint.user_sessions), 2)
        self.assertEqual(post(self.client, HEARTBEAT, sample, TEST_DEVICE_TOKEN).status_code, 200)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.last_seen, seen)
        self.device.refresh_from_db()
        self.assertIsNone(self.device.agent_enforced_at)
        reply = self.client.post(
            "/api/agent/windows/confirm/", HTTP_AUTHORIZATION=f"Bearer {TEST_DEVICE_TOKEN}",
            HTTP_X_ENDPOINT_MAC=MAC,
        )
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertEqual(post(self.client, HEARTBEAT, legacy).status_code, 401)
        self.assertEqual(
            post(self.client, HEARTBEAT, {**sample, "mac_address": "02:01:02:03:04:06"}, TEST_DEVICE_TOKEN).status_code,
            401,
        )
        self.device.refresh_from_db()
        self.assertEqual(self.device.company_id, self.license.company_id)

    def test_manifest_file_hash_and_device_scoped_b2_upload(self):
        self.assertEqual(self.enroll().status_code, 200)
        self.assertEqual(self.client.get(MANIFEST).status_code, 401)
        headers = {"HTTP_AUTHORIZATION": f"Bearer {TEST_DEVICE_TOKEN}", "HTTP_X_ENDPOINT_MAC": MAC}
        result = self.client.get(MANIFEST, HTTP_X_AGENT_VERSION="2.1.0", **headers)
        self.assertEqual(result.status_code, 200, result.content)
        from hashlib import sha256
        for entry in result.json()["windows_package"]["files"].values():
            file = self.client.get(entry["path"], **headers)
            self.assertEqual(sha256(b"".join(file.streaming_content)).hexdigest(), entry["sha256"])
        with patch("dashboard.services.b2.boto3.client") as client:
            client.return_value.generate_presigned_url.return_value = "https://s3.example.invalid/upload"
            result = self.client.post("/api/agent/windows/audit-upload/", {"size": 4096},
                                      content_type="application/json", **headers)
        self.assertEqual(result.status_code, 200, result.content)
        kwargs = client.return_value.generate_presigned_url.call_args.kwargs
        self.assertEqual(kwargs["Params"]["Key"], f"Windows/LAB-PC/LAB-PC-{self.device.pk}.html")
        self.assertEqual(kwargs["Params"]["Metadata"]["endpoint-mac"], MAC)
        self.assertEqual(kwargs["Params"]["ContentLength"], 4096)


@override_settings(HEARTBEAT_API_KEY=TEST_KEY)
@skipUnless(connection.vendor == "postgresql", "Requires isolated PostgreSQL row locking")
class PostgreSQLTelemetryConcurrencyTests(TransactionTestCase):
    def test_health_and_inventory_overlap_without_lost_fields(self):
        device = EndpointDevice.objects.create(mac_address=MAC, hostname="LAB-PC")
        EndpointStatus.objects.create(endpoint_device=device, last_seen=now(), os="Windows", **IDENTITY)
        start = Barrier(2, timeout=10)

        def send(update):
            close_old_connections()
            try:
                start.wait()
                return post(Client(), HEALTH, {**IDENTITY, **update}).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(send, (
                {"cpu_percent": 37.5, "uptime_seconds": 123},
                {"installed_apps": [{"name": "Unicode \u03a9"}]},
            )))
        self.assertEqual(results, [200, 200])
        endpoint = EndpointStatus.objects.get(mac_address=MAC)
        self.assertEqual(endpoint.cpu_percent, 37.5)
        self.assertEqual(endpoint.installed_apps, [{"name": "Unicode \u03a9"}])
        self.assertEqual(EndpointMetricsHistory.objects.count(), 1)
