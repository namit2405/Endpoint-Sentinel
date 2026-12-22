# Dashboard email verification

With verification enabled, the dashboard checks the usual account credentials, emails a six-digit code to `helpdesk@pyleusa.com`, and issues a session token after the code is accepted. The code expires in five minutes, can be used once, and allows at most five incorrect submissions. Requests for new codes are limited per account. Existing Windows agent credentials and login sessions remain valid.

## Enable after mail delivery is ready

1. Deploy the application through the normal production release process. Challenges are stored in the existing Django session table and expire automatically. The feature requires no new schema.
2. In the backend deployment environment, configure the approved SMTP relay with `EMAIL_HOST`, `EMAIL_PORT`, and `DEFAULT_FROM_EMAIL`. Supply `EMAIL_HOST_USER` and `EMAIL_HOST_PASSWORD` through the existing secret store when the relay requires password authentication. The defaults use STARTTLS on port 587. For implicit TLS, set `EMAIL_USE_TLS=false` and `EMAIL_USE_SSL=true` and use the relay's port. An OAuth-only service needs a compatible mail connector.
3. Confirm the approved sender can deliver to the helpdesk mailbox. Set `DASHBOARD_EMAIL_CODE_ENABLED=true` once authorized. Its default is `false`. The default recipient is `helpdesk@pyleusa.com`.

Email delivery failures prevent new dashboard sessions while the feature is enabled. The mailbox is shared, so the code provides an additional sign-in check without meeting NIST's requirements for out-of-band MFA. [NIST SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b/authenticators/)
