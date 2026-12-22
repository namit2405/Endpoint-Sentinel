# Dashboard email verification

With verification enabled, the dashboard checks the usual account credentials, emails a six-digit code to `helpdesk@pyleusa.com`, and issues a session token after the code is accepted. The code expires in five minutes, can be used once, and allows at most five incorrect submissions. Requests for new codes are limited per account. Existing Windows agent credentials and login sessions remain valid.

## Enable after mail delivery is ready

1. Deploy the application through the normal production release process. Challenges are stored in the existing Django session table and expire automatically. The feature requires no new schema.
2. Configure either the approved SMTP relay or Microsoft 365 OAuth as described below.
3. Confirm the approved sender can deliver to the helpdesk mailbox. Set `DASHBOARD_EMAIL_CODE_ENABLED=true` once authorized. Its default is `false`. The default recipient is `helpdesk@pyleusa.com`.

Email delivery failures prevent new dashboard sessions while the feature is enabled. The mailbox is shared, so the code provides an additional sign-in check without meeting NIST's requirements for out-of-band MFA. [NIST SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b/authenticators/)

## SMTP relay

Set `EMAIL_HOST`, `EMAIL_PORT`, and `DEFAULT_FROM_EMAIL`. Supply `EMAIL_HOST_USER` and `EMAIL_HOST_PASSWORD` through the existing secret store when the relay requires password authentication. The defaults use STARTTLS on port 587. For implicit TLS, set `EMAIL_USE_TLS=false` and `EMAIL_USE_SSL=true` and use the relay's port.

## Microsoft 365 OAuth

1. Provision an approved, licensed Microsoft 365 sending mailbox. Set `DEFAULT_FROM_EMAIL` to its primary SMTP address. Keep SMTP authentication scoped to the sending mailbox, subject to the tenant's policies. [Microsoft 365 SMTP submission](https://learn.microsoft.com/exchange/mail-flow-best-practices/how-to-set-up-a-multifunction-device-or-application-to-send-email-using-microsoft-365-or-office-365)
2. Register a dedicated single-tenant Entra application. Grant the **Office 365 Exchange Online** application permission **SMTP.SendAsApp** and admin consent. Register its enterprise application's service principal in Exchange Online and grant mailbox access and Send As only for the approved sender. Exchange uses the **Enterprise applications** object ID for service-principal registration. [Microsoft SMTP OAuth setup](https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/how-to-authenticate-an-imap-pop-smtp-application-by-using-oauth)
3. Set `DASHBOARD_MAIL_TRANSPORT=microsoft-oauth`, `DASHBOARD_SMTP_TENANT_ID`, `DASHBOARD_SMTP_CLIENT_ID`, and `DASHBOARD_SMTP_CLIENT_SECRET`. Store the secret in the approved deployment secret store. The dashboard uses `smtp.office365.com:587` with verified STARTTLS and XOAUTH2.
4. With `DASHBOARD_EMAIL_CODE_ENABLED=false`, run `python manage.py test_dashboard_mail` from the configured application container. Confirm the reported Message-ID arrived in the helpdesk mailbox before enabling email verification.
