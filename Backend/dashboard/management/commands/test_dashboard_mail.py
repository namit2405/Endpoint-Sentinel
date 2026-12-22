"""Send a single test using the configured dashboard mail transport."""

from email.utils import make_msgid
from smtplib import SMTPException

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from dashboard.dashboard_mail import send_dashboard_email


class Command(BaseCommand):
    help = "Send one test message to the configured dashboard helpdesk mailbox."

    def handle(self, *args, **options):
        message_id = make_msgid()
        try:
            sent = send_dashboard_email(
                "VP-INFRA dashboard email delivery test",
                "This is a delivery test for VP-INFRA dashboard sign-in codes.",
                headers={"Message-ID": message_id},
            )
        except (OSError, SMTPException, ValidationError, ValueError) as error:
            status = getattr(error, "smtp_code", None)
            detail = f", SMTP {status}" if isinstance(status, int) else ""
            raise CommandError(f"Mail submission failed ({type(error).__name__}{detail}).") from None

        if sent != 1:
            raise CommandError("Mail submission did not accept the test message.")
        self.stdout.write(f"Accepted for delivery. Message-ID: {message_id}")
