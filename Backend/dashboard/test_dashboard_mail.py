from smtplib import SMTPException, SMTPNotSupportedError
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from .dashboard_mail import send_dashboard_email


@override_settings(
    DASHBOARD_MAIL_TRANSPORT="microsoft-oauth",
    DASHBOARD_SMTP_TENANT_ID="10000000-0000-0000-0000-000000000000",
    DASHBOARD_SMTP_CLIENT_ID="20000000-0000-0000-0000-000000000000",
    DASHBOARD_SMTP_CLIENT_SECRET="fixture-only-secret",
    DEFAULT_FROM_EMAIL="vp-infra@pyleusa.com",
    DASHBOARD_EMAIL_CODE_RECIPIENT="helpdesk@pyleusa.com",
)
class DashboardMailTests(SimpleTestCase):
    @patch("dashboard.dashboard_mail.smtplib.SMTP")
    @patch("dashboard.dashboard_mail._oauth_client")
    def test_oauth_submission_uses_tls_before_sending_to_the_helpdesk(self, client, smtp):
        client.return_value.acquire_token_for_client.return_value = {"access_token": "fixture-token"}
        connection = smtp.return_value.__enter__.return_value
        connection.ehlo.return_value = (250, b"OK")
        connection.esmtp_features = {"auth": "XOAUTH2"}
        connection.send_message.return_value = {}

        self.assertEqual(send_dashboard_email("Test subject", "Test body"), 1)
        client.return_value.acquire_token_for_client.assert_called_once_with(scopes=["https://outlook.office365.com/.default"])
        smtp.assert_called_once_with("smtp.office365.com", 587, timeout=10)
        self.assertEqual([call[0] for call in connection.method_calls], ["starttls", "ehlo", "auth", "send_message"])
        mechanism, response = connection.auth.call_args.args
        self.assertEqual(mechanism, "XOAUTH2")
        self.assertEqual(response(), "user=vp-infra@pyleusa.com\x01auth=Bearer fixture-token\x01\x01")
        self.assertEqual(connection.send_message.call_args.kwargs, {
            "from_addr": "vp-infra@pyleusa.com", "to_addrs": ["helpdesk@pyleusa.com"],
        })

    @patch("dashboard.dashboard_mail.smtplib.SMTP")
    @patch("dashboard.dashboard_mail._oauth_client")
    def test_missing_token_or_tls_prevents_message_submission(self, client, smtp):
        acquire = client.return_value.acquire_token_for_client
        acquire.return_value = {"error": "fixture_failure"}
        with self.assertRaises(SMTPException):
            send_dashboard_email("Test subject", "Test body")
        smtp.assert_not_called()

        acquire.return_value = {"access_token": "fixture-token"}
        connection = smtp.return_value.__enter__.return_value
        connection.starttls.side_effect = SMTPNotSupportedError("fixture failure")
        with self.assertRaises(SMTPNotSupportedError):
            send_dashboard_email("Test subject", "Test body")
        connection.auth.assert_not_called()
        connection.send_message.assert_not_called()
