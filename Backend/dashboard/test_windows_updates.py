import base64
import hashlib
import json
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils.timezone import now
from rest_framework.authtoken.models import Token

from .agent_telemetry import token_digest
from .models import (
    Company, EndpointDevice, EndpointStatus, License, LicenseDeviceRecord, WindowsAgentRelease,
    WindowsUpdateAssignment, WindowsUpdateEvent, WindowsUpdatePolicy,
)
from .package_catalog import WINDOWS_FILES
from .windows_updates import TRIAL_GRACE, verify_release


DASHBOARD = "/api/dashboard/agent-updates/"
UPDATE = "/api/agent/windows/updates/"
MANIFEST = "/api/agent/manifest/"
TARGET = "02:11:22:33:44:55"


@override_settings(WINDOWS_AGENT_UPDATES_ENABLED=True, ENDPOINT_SENTINEL_PRODUCTION=False)
class WindowsUpdateProtocolTests(TestCase):
    def setUp(self):
        user = get_user_model()
        owner = user.objects.create_user("owner")
        unrelated = user.objects.create_user("unrelated")
        self.company = Company.objects.create(name="Fixture", admin_user=owner, email="owner@example.invalid")
        other = Company.objects.create(name="Unrelated", admin_user=unrelated, email="other@example.invalid")
        self.owner = self.headers(owner)
        self.other = self.headers(unrelated)
        self.device, self.seat = self.endpoint(self.company, TARGET, "FIXTURE")
        self.remote, _ = self.endpoint(other, "02:11:22:33:44:66", "OTHER")
        self.policy = WindowsUpdatePolicy.objects.create(company=self.company, paused=False)

    @staticmethod
    def headers(user):
        return {"HTTP_AUTHORIZATION": f"Token {Token.objects.create(user=user).key}", "HTTP_X_ACCOUNT_TYPE": "company"}

    @staticmethod
    def endpoint(company, mac, hostname):
        device = EndpointDevice.objects.create(company=company, hostname=hostname, mac_address=mac,
                                              os="Windows Server", agent_token_digest=token_digest("auth-" + mac),
                                              agent_enforced_at=now())
        status = EndpointStatus.objects.create(endpoint_device=device, hostname=hostname, mac_address=mac,
                                               os=device.os, agent_version="2.1.2", last_seen=now())
        license = License.objects.create(company=company, expires_at=now() + timedelta(days=30), device_limit=1)
        seat = LicenseDeviceRecord.objects.create(license=license, endpoint=status, endpoint_device=device,
                                                  mac_address=mac)
        return device, seat

    def agent(self, version, mac=TARGET):
        return {"HTTP_AUTHORIZATION": f"Bearer auth-{mac}", "HTTP_X_ENDPOINT_MAC": mac,
                "HTTP_X_AGENT_VERSION": version}

    def post(self, path, data, headers):
        return self.client.post(path, data, content_type="application/json", **headers)

    def release(self, version):
        raw = {name: (version if name.endswith(".txt") else "fixture script for " + version).encode()
               for name in WINDOWS_FILES}
        manifest = {"signer_thumbprint": "A" * 40, "version": version, "sha256": {
            name: hashlib.sha256(data).hexdigest() for name, data in raw.items()
        }}
        return WindowsAgentRelease.objects.create(
            version=version, manifest_sha256="0" * 64, notes="Fixture",
            envelope={"manifest": base64.b64encode(json.dumps(manifest).encode()).decode()},
            artifacts={name: base64.b64encode(data).decode() for name, data in raw.items()},
        )

    def sample(self, version, *, measurements=True):
        return self.post("/api/agent/health-monitoring/", {
            "hostname": self.device.hostname, "mac_address": TARGET, "agent_version": version,
            "timestamp": now().isoformat(), "collection_type": "telemetry",
            **({"cpu_percent": 8} if measurements else {"os": "Windows Server"}),
        }, self.agent(version))

    @override_settings(WINDOWS_AGENT_UPDATES_ENABLED=False)
    def test_disabled_dashboard_explains_state_without_enabling_management(self):
        self.assertEqual(self.client.get(DASHBOARD).status_code, 401)
        self.assertEqual(self.client.get(DASHBOARD, HTTP_AUTHORIZATION=self.owner["HTTP_AUTHORIZATION"]).status_code, 403)
        response = self.client.get(DASHBOARD, **self.owner)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"enabled": False})
        self.assertEqual(self.post(DASHBOARD, {"action": "policy", "automatic": True}, self.owner).status_code, 404)
        self.assertEqual(self.post(UPDATE, {"action": "check"}, self.agent("2.1.3")).status_code, 404)
        self.policy.refresh_from_db()
        self.assertFalse(self.policy.automatic)

    @override_settings(AGENT_EGRESS_TRUSTED_PROXY_CIDRS=["172.20.0.1/32"])
    def test_first_party_egress_reports_only_verified_public_peer(self):
        url = "/api/agent/windows/egress/"
        self.assertEqual(self.client.get(url).status_code, 401)
        headers = self.agent("2.1.8")
        for peer, nginx_peer, forwarded, expected in (
            ("1.1.1.1", "172.20.0.1", "8.8.8.8", "1.1.1.1"),
            ("172.20.0.1", "", "2606:4700:4700::1111", "2606:4700:4700::1111"),
            ("172.20.0.1", "", "192.168.1.116", None),
            ("172.20.0.1", "", "8.8.8.8, 1.1.1.1", None),
            ("172.20.0.2", "172.20.0.1", "8.8.8.8", None),
            ("127.0.0.1", "172.20.0.1", "8.8.8.8", "8.8.8.8"),
            ("127.0.0.1", "172.20.0.1", "192.168.1.116", None),
            ("127.0.0.1", "172.20.0.2", "8.8.8.8", None),
            ("127.0.0.1", "8.8.8.8", "1.1.1.1", None),
            ("127.0.0.1", "172.20.0.1, 8.8.8.8", "8.8.8.8", None),
            ("127.0.0.1", "", "8.8.8.8", None),
        ):
            with self.subTest(peer=peer, nginx_peer=nginx_peer, forwarded=forwarded):
                response = self.client.get(
                    url, REMOTE_ADDR=peer, HTTP_X_REAL_IP=nginx_peer, HTTP_X_AGENT_EGRESS_IP=forwarded, **headers,
                )
                self.assertEqual(response.json(), {"address": expected})

    def test_geoip_enrichment_uses_local_database_and_reports_accuracy_radius(self):
        from .public_egress import public_egress_for_dashboard

        sample = {"public_egress": {
            "observed_at": now().isoformat(), "ipv4": {"address": "8.8.8.8", "ptr": "dns.google"},
        }}
        with TemporaryDirectory() as directory:
            database = Path(directory) / "city.mmdb"
            database.touch()
            with override_settings(GEOIP_CITY_DATABASE=str(database)), patch(
                "dashboard.public_egress.maxminddb.open_database",
            ) as open_database:
                reader = open_database.return_value.__enter__.return_value
                reader.get.return_value = {
                    "city": {"names": {"en": "Fixture City"}},
                    "country": {"names": {"en": "Fixture Country"}},
                    "location": {"accuracy_radius": 90},
                }
                result = public_egress_for_dashboard(sample, now())
                self.assertEqual(result["ipv4"]["location"], {
                    "city": "Fixture City", "region": None, "country": "Fixture Country", "accuracy_radius_km": 90,
                })
                reader.get.assert_called_once_with("8.8.8.8")

    def test_network_egress_survives_authenticated_ingest_and_stale_readings_expire(self):
        stamp = now()
        result = self.post("/api/agent/health-monitoring/", {
            "hostname": self.device.hostname, "mac_address": TARGET, "agent_version": "2.1.8",
            "timestamp": stamp.isoformat(), "collection_type": "telemetry", "cpu_percent": 10,
            "network": {"address": "192.168.1.5", "public_egress": {
                "observed_at": stamp.isoformat(),
                "ipv4": {"address": "8.8.8.8", "ptr": "DNS.GOOGLE.", "location": {"city": "Untrusted"}},
                "ipv6": {"address": "fe80::1", "ptr": "local.invalid"},
            }},
        }, self.agent("2.1.8"))
        self.assertEqual(result.status_code, 200, result.content)
        self.device.status.refresh_from_db()
        network = self.device.status.network
        self.assertEqual(network["address"], "192.168.1.5")
        result = self.client.get(DASHBOARD, **self.owner).json()["devices"][0]["public_egress"]
        self.assertEqual(result["ipv4"], {"address": "8.8.8.8", "ptr": "dns.google"})
        self.assertNotIn("ipv6", result)
        network["public_egress"]["observed_at"] = (stamp - timedelta(minutes=31)).isoformat()
        EndpointStatus.objects.filter(pk=self.device.status.pk).update(network=network)
        self.assertIsNone(self.client.get(DASHBOARD, **self.owner).json()["devices"][0]["public_egress"])

    def test_production_fleet_updates_extend_beyond_the_original_allowlist(self):
        with override_settings(
            ENDPOINT_SENTINEL_PRODUCTION=True, WINDOWS_PACKAGE_SIGNER_THUMBPRINT="A" * 40,
            WINDOWS_STANDALONE_COMPANY_ID=self.company.pk, WINDOWS_ROLLOUT_COMPANY_ID=self.company.pk,
            WINDOWS_ROLLOUT_ACTIVATIONS={}, WINDOWS_PILOT_DEVICE_ID="",
        ):
            modern = [
                self.endpoint(self.company, f"02:11:22:33:44:{index:02X}", f"WINDOWS-{index}")
                for index in range(1, 7)
            ]
            modern_ids = [device.pk for device, _ in modern]
            EndpointStatus.objects.filter(endpoint_device_id__in=modern_ids).update(agent_version="2.1.6")
            linux, _ = self.endpoint(self.company, "02:11:22:33:44:70", "LINUX")
            linux.os = "Linux"
            linux.save(update_fields=["os"])
            old_status = EndpointStatus.objects.create(
                hostname="UNLINKED", mac_address="02:11:22:33:44:71",
                os="Windows", agent_version="2.1.1", last_seen=now(),
            )
            LicenseDeviceRecord.objects.create(
                license=self.seat.license, endpoint=old_status, mac_address=old_status.mac_address,
            )
            self.policy.stable_release = self.release("2.1.7")
            self.policy.save()

            rows = {row["hostname"]: row for row in self.client.get(DASHBOARD, **self.owner).json()["devices"]}
            self.assertEqual(len(rows), 9)
            self.assertNotIn(self.remote.hostname, rows)
            self.assertEqual(rows["UNLINKED"]["installed"], "2.1.1")
            self.assertFalse(rows["UNLINKED"]["updatable"])
            self.assertFalse(rows["LINUX"]["updatable"])
            self.assertFalse(rows["FIXTURE"]["updatable"])
            self.assertEqual(sum(row["updatable"] for row in rows.values()), 6)

            for selected in (modern_ids[:1], modern_ids[1:3]):
                result = self.post(DASHBOARD, {
                    "action": "deploy", "channel": "stable", "devices": list(map(str, selected)),
                }, self.owner)
                self.assertEqual(result.status_code, 200, result.content)
            first, first_seat = modern[0]
            response = self.post(UPDATE, {"action": "check"}, self.agent("2.1.6", first.mac_address))
            self.assertEqual(response.json()["offer"]["package"]["version"], "2.1.7")

            self.policy.automatic = True
            self.policy.save(update_fields=["automatic"])
            auto, _ = modern[3]
            response = self.post(UPDATE, {"action": "check"}, self.agent("2.1.6", auto.mac_address))
            self.assertEqual(response.json()["offer"]["package"]["version"], "2.1.7")
            excluded, excluded_seat = modern[4]
            excluded_seat.deactivated_at = now()
            excluded_seat.save(update_fields=["deactivated_at"])
            self.assertEqual(self.post(UPDATE, {"action": "check"},
                                       self.agent("2.1.6", excluded.mac_address)).status_code, 401)
            result = self.post(DASHBOARD, {"action": "deploy", "channel": "stable", "all": True}, self.owner)
            self.assertEqual(result.status_code, 200, result.content)
            self.assertEqual(set(WindowsUpdateAssignment.objects.values_list("device_id", flat=True)),
                             set(modern_ids) - {excluded.pk})
            self.assertEqual(LicenseDeviceRecord.objects.get(pk=first_seat.pk).endpoint_device_id, first.pk)

    def test_bridge_offline_assignment_and_versioned_automatic_followup(self):
        self.policy.pilot_release = self.release("2.1.3")
        self.policy.stable_release = self.release("2.1.4")
        self.policy.save()
        endpoint = self.device.status
        EndpointStatus.objects.filter(pk=endpoint.pk).update(last_seen=now() - timedelta(days=1))
        identity = (self.device.pk, self.device.agent_token_digest, self.seat.pk, self.seat.license_id)
        assignment_response = self.post(DASHBOARD, {"action": "deploy", "channel": "pilot",
                                        "devices": [str(self.device.pk)]}, self.owner)
        self.assertEqual(assignment_response.status_code, 200, assignment_response.content)
        assignment = WindowsUpdateAssignment.objects.get()
        self.assertEqual(assignment.state, "pending")
        # The 2.1.2 client reconnects and pulls its existing command wire format.
        headers = self.agent("2.1.2")
        command = self.client.get("/api/agent/commands/FIXTURE/", **headers).json()["commands"][0]
        self.assertEqual(command["command"], "update_scripts")
        package = self.client.get(MANIFEST, **headers).json()["windows_package"]
        self.assertEqual(package["version"], "2.1.3")
        path = package["files"]["windows-version.txt"]["path"]
        self.assertEqual(path, "/api/agent/windows/package/windows-version.txt")
        self.assertEqual(self.client.get(path, **headers).content, b"2.1.3")
        unrelated_package = self.client.get(MANIFEST, **self.agent("2.1.2", self.remote.mac_address))
        self.assertNotEqual(unrelated_package.json()["windows_package"]["files"], package["files"])
        self.assertEqual(self.post(f"/api/agent/commands/{command['id']}/result/",
                                   {"status": "success"}, headers).status_code, 200)
        assignment.refresh_from_db()
        self.assertEqual(assignment.state, "installing")
        self.assertEqual(self.sample("2.1.3", measurements=False).status_code, 200)
        assignment.refresh_from_db()
        self.assertEqual(assignment.state, "installing")
        self.assertTrue(self.sample("2.1.3").json()["telemetry_accepted"])
        assignment.refresh_from_db()
        self.assertEqual(assignment.state, "verified")

        self.policy.automatic = True
        self.policy.save()
        offer = self.post(UPDATE, {"action": "check"}, self.agent("2.1.3")).json()["offer"]
        self.assertEqual(offer["package"]["version"], "2.1.4")
        scoped = offer["package"]["files"]["windows-version.txt"]["path"]
        self.assertEqual(self.client.get(scoped, **self.agent("2.1.3")).content, b"2.1.4")
        self.assertEqual(self.client.get(scoped, **self.agent("2.1.3", self.remote.mac_address)).status_code, 404)
        attempt = {"assignment": offer["assignment"], "attempt": offer["attempt"]}
        self.assertEqual(self.post(UPDATE, {"action": "begin", **attempt}, self.agent("2.1.3")).status_code, 200)
        self.assertTrue(self.sample("2.1.4").json()["telemetry_accepted"])
        followup = WindowsUpdateAssignment.objects.get(pk=offer["assignment"])
        self.assertEqual(followup.state, "verified")
        self.seat.refresh_from_db()
        self.device.refresh_from_db()
        self.assertEqual((self.device.pk, self.device.agent_token_digest, self.seat.pk, self.seat.license_id), identity)
        self.assertEqual(LicenseDeviceRecord.objects.filter(license_id=self.seat.license_id).count(), 1)
        self.assertEqual(self.client.get(DASHBOARD, **self.other).json()["devices"][0]["id"], str(self.remote.pk))

    def test_policy_pause_cross_tenant_and_expired_trial(self):
        self.policy.stable_release = self.release("2.1.4")
        self.policy.save()
        EndpointStatus.objects.filter(pk=self.device.status.pk).update(agent_version="2.1.3")
        deployment = {"action": "deploy", "devices": [str(self.device.pk)]}
        self.assertEqual(self.post(DASHBOARD, deployment, self.other).status_code, 400)
        self.assertFalse(WindowsUpdateAssignment.objects.exists())
        self.assertEqual(self.post(DASHBOARD, deployment, self.owner).status_code, 200)
        offer = self.post(UPDATE, {"action": "check"}, self.agent("2.1.3")).json()["offer"]
        assignment = WindowsUpdateAssignment.objects.get(pk=offer["assignment"])
        attempt = {"assignment": assignment.pk, "attempt": offer["attempt"]}
        self.policy.paused = True
        self.policy.save()
        self.assertEqual(self.post(UPDATE, {"action": "begin", **attempt}, self.agent("2.1.3")).status_code, 409)
        self.policy.paused = False
        self.policy.save()
        self.assertEqual(self.post(UPDATE, {"action": "begin", **attempt}, self.agent("2.1.3")).status_code, 200)
        assignment.attempts.update(started_at=now() - TRIAL_GRACE - timedelta(seconds=1))
        self.assertEqual(self.sample("2.1.3").status_code, 200)
        assignment.refresh_from_db()
        self.assertEqual(assignment.state, "rolled_back")
        self.assertTrue(WindowsUpdateEvent.objects.filter(assignment=assignment, kind="rolled_back").exists())
        self.assertEqual(self.post(DASHBOARD, {"action": "retry", "devices": [str(self.device.pk)]}, self.owner)
                         .status_code, 200)
        self.assertEqual(WindowsUpdateAssignment.objects.filter(state="pending").count(), 1)

    @skipUnless(shutil.which("openssl"), "OpenSSL required for the signed manifest fixture")
    def test_real_manifest_proof_corruption_and_immutability(self):
        def encoded(raw):
            return base64.b64encode(raw).decode()

        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            key, cert = root / "test.key", root / "test.pem"
            der, manifest, signature = root / "test.der", root / "manifest", root / "signature"
            def run(*args):
                subprocess.run(["openssl", *map(str, args)], check=True, capture_output=True, timeout=10)
            run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=Isolated test fixture",
                "-days", "1", "-keyout", key, "-out", cert)
            run("x509", "-in", cert, "-outform", "DER", "-out", der)
            thumbprint = hashlib.sha1(der.read_bytes()).hexdigest().upper()
            data = {name: ("2.1.3" if name.endswith(".txt") else "synthetic").encode() for name in WINDOWS_FILES}
            manifest.write_bytes(json.dumps({"kind": "EndpointSentinel.WindowsRelease.v1", "version": "2.1.3",
                "signer_thumbprint": thumbprint, "notes": "Fixture",
                "sha256": {name: hashlib.sha256(raw).hexdigest() for name, raw in data.items()}}).encode())
            run("dgst", "-sha256", "-sign", key, "-out", signature, manifest)
            envelope = {"certificate": encoded(der.read_bytes()), "manifest": encoded(manifest.read_bytes()),
                        "signature": encoded(signature.read_bytes())}
            artifacts = {name: encoded(raw) for name, raw in data.items()}
            publisher = self.headers(get_user_model().objects.create_superuser("publisher", email="p@example.invalid"))
            publish = {"action": "publish", "envelope": envelope, "artifacts": artifacts}
            with override_settings(WINDOWS_PACKAGE_SIGNER_THUMBPRINT=thumbprint):
                self.assertEqual(self.post(DASHBOARD, publish, self.owner).status_code, 403)
                self.assertEqual(self.post(DASHBOARD, publish, publisher).status_code, 200)
                self.assertEqual(self.post(DASHBOARD, publish, publisher).status_code, 409)
                with self.assertRaisesMessage(ValueError, "verification failed"):
                    verify_release({**envelope, "signature": encoded(b"tampered-signature")}, artifacts)
                with self.assertRaisesMessage(ValueError, "checksum mismatch"):
                    verify_release(envelope, {**artifacts, "windows-agent.ps1": encoded(b"changed")})
        release = WindowsAgentRelease.objects.get()
        with self.assertRaisesMessage(ValueError, "immutable"):
            release.save()
