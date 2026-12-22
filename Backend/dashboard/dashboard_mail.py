"""Send dashboard messages through the configured relay or Exchange Online OAuth."""

import smtplib
import ssl
from functools import lru_cache
from uuid import UUID

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.validators import validate_email


@lru_cache(maxsize=1)
def _oauth_client(tenant_id, client_id, client_secret):
    from msal import ConfidentialClientApplication

    return ConfidentialClientApplication(
        client_id,
        authority=f"https://login.microsoftonline.com/{tenant_id}",
        client_credential=client_secret,
        timeout=settings.EMAIL_TIMEOUT,
    )


def send_dashboard_email(subject, body, *, headers=None):
    sender = settings.DEFAULT_FROM_EMAIL
    recipient = settings.DASHBOARD_EMAIL_CODE_RECIPIENT
    # Only these configured addresses may be used for dashboard messages.
    for address in (sender, recipient):
        validate_email(address)

    message = EmailMessage(subject, body, sender, [recipient], headers=headers)
    if settings.DASHBOARD_MAIL_TRANSPORT == "smtp":
        return message.send()
    if settings.DASHBOARD_MAIL_TRANSPORT != "microsoft-oauth":
        raise ValueError("Invalid dashboard mail transport")

    tenant_id = str(UUID(settings.DASHBOARD_SMTP_TENANT_ID))
    client_id = str(UUID(settings.DASHBOARD_SMTP_CLIENT_ID))
    secret = settings.DASHBOARD_SMTP_CLIENT_SECRET
    if not secret:
        raise ValueError("Microsoft SMTP OAuth credential is missing")

    result = _oauth_client(tenant_id, client_id, secret).acquire_token_for_client(
        scopes=["https://outlook.office365.com/.default"],
    )
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        raise smtplib.SMTPException("Microsoft SMTP OAuth token was unavailable")

    with smtplib.SMTP("smtp.office365.com", 587, timeout=settings.EMAIL_TIMEOUT) as connection:
        connection.starttls(context=ssl.create_default_context())
        if connection.ehlo()[0] != 250 or "XOAUTH2" not in connection.esmtp_features.get("auth", "").upper().split():
            raise smtplib.SMTPException("Exchange Online did not offer SMTP OAuth after STARTTLS")

        def oauth_response(challenge=None):
            if challenge is not None:
                return ""
            return f"user={sender}\x01auth=Bearer {token}\x01\x01"

        connection.auth("XOAUTH2", oauth_response)
        refused = connection.send_message(message.message(), from_addr=sender, to_addrs=[recipient])
        return 0 if refused else 1
