from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token

from .models import Company


@override_settings(
    DASHBOARD_EMAIL_CODE_ENABLED=True,
    DASHBOARD_EMAIL_CODE_RECIPIENT="helpdesk@pyleusa.com",
    DEFAULT_FROM_EMAIL="dashboard@example.invalid",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class DashboardLoginChallengeTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("fixture-owner", password="fixture-only-password")
        Company.objects.create(name="Fixture", email="owner@example.invalid", admin_user=self.user)

    def login(self, password="fixture-only-password"):
        with patch("dashboard.auth_api.randbelow", return_value=143):
            return self.client.post("/api/auth/login/", {
                "username": self.user.username, "password": password, "account_type": "company",
            }, content_type="application/json")

    def verify(self, challenge_id, code="000143"):
        return self.client.post("/api/auth/verify-login/", {
            "challenge_id": challenge_id, "code": code,
        }, content_type="application/json")

    def set_challenge_expiry(self, expiry):
        session = Session.objects.get()
        state = session.get_decoded()
        state["expires_at"] = expiry.timestamp()
        session.session_data = Session.objects.encode(state)
        session.save(update_fields=["session_data"])

    def test_valid_password_only_issues_a_challenge_and_code_is_one_time(self):
        response = self.login()
        self.assertEqual(response.status_code, 202)
        self.assertNotIn("token", response.json())
        self.assertIn("no-store", response["Cache-Control"])
        self.assertFalse(Token.objects.exists())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["helpdesk@pyleusa.com"])
        self.assertIn("000143", mail.outbox[0].body)
        challenge_id = response.json()["challenge_id"]
        session = Session.objects.get()
        self.assertNotEqual(session.get_decoded()["code_digest"], "000143")
        self.assertNotIn(session.session_key, challenge_id)
        self.assertNotIn("_auth_user_id", session.get_decoded())
        self.assertEqual(self.verify(challenge_id + "tampered").status_code, 401)
        completed = self.verify(challenge_id)
        self.assertEqual(completed.status_code, 200)
        self.assertEqual(completed.json()["token"], Token.objects.get(user=self.user).key)
        self.assertEqual(self.verify(challenge_id).status_code, 401)

    def test_invalid_password_does_not_send_and_attempts_are_limited(self):
        self.assertEqual(self.login("incorrect").status_code, 401)
        self.assertFalse(Session.objects.exists())
        challenge = self.login().json()["challenge_id"]
        self.assertEqual(self.login().status_code, 429)
        self.assertEqual(len(mail.outbox), 1)
        for _ in range(5):
            self.assertEqual(self.verify(challenge, "000142").status_code, 401)
        self.assertEqual(self.verify(challenge).status_code, 401)
        self.assertFalse(Token.objects.exists())

    def test_expired_code_and_code_issued_before_password_change_are_rejected(self):
        challenge = self.login().json()["challenge_id"]
        self.set_challenge_expiry(timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.verify(challenge).status_code, 401)
        self.set_challenge_expiry(timezone.now() + timedelta(minutes=1))
        self.user.set_password("new-fixture-only-password")
        self.user.save(update_fields=["password"])
        self.assertEqual(self.verify(challenge).status_code, 401)
        self.assertFalse(Token.objects.exists())

    def test_mail_failure_does_not_issue_a_dashboard_session(self):
        with patch("dashboard.auth_api.send_dashboard_email", side_effect=OSError):
            self.assertEqual(self.login().status_code, 503)
        self.assertEqual(Session.objects.get().get_decoded()["code_digest"], "")
        self.assertFalse(Token.objects.exists())

    @override_settings(DASHBOARD_EMAIL_CODE_ENABLED=False)
    def test_disabled_feature_preserves_existing_sign_in(self):
        response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertIn("token", response.json())
        self.assertFalse(Session.objects.exists())
