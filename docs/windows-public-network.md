# Windows agent 2.1.8 public network telemetry

The Windows agent asks its configured VP-INFRA HTTPS origin for the public source IP observed on its connection. The authenticated API returns a single address. The agent queries its configured DNS resolver for a PTR record, keeps the last successful sample for up to 30 minutes, and reports it with the normal network telemetry. The dashboard does not use reverse DNS to infer a city.

## First-party ingress

When the application is behind a reverse proxy, configure AGENT_EGRESS_TRUSTED_PROXY_CIDRS with the narrowest actual immediate proxy addresses as seen by Django. Use /32 or /128 entries for single proxy addresses. The proxy must overwrite X-Agent-Egress-IP on requests to the application with the client address observed by the trusted ingress. Keep the application bound to its existing private listener.

The current Nginx deployment has a TCP stream listener before HTTPS termination. The HTTPS proxy's remote address may therefore be loopback. Preserve the observed client address through the stream layer before using it in X-Agent-Egress-IP. For a PROXY protocol design, configure the emitting stream listener and receiving TLS listeners together, and route the ACME TLS-ALPN backend through a listener that consumes the PROXY header before forwarding the original TLS bytes. Validate the agent IP address, dashboard hostname, and certificate renewal paths in staging. A missing or private observed IP is reported as Unavailable.

## Local location data

Set GEOIP_CITY_DATABASE to the absolute path of a maintained MaxMind GeoIP2 City or GeoLite2 City database mounted read-only inside the app. The application resolves location locally and displays the accuracy radius when the database supplies one. The IP can represent a NAT gateway, proxy, or VPN exit. A database match estimates the location of that network exit.

## Pilot verification

1. Confirm the staging ingress preserves a known external client IP. Send a forged X-Agent-Egress-IP header from an untrusted connection and verify it is ignored.
2. Verify public IP, optional PTR, and the observation timestamp against the pilot PC's test network. Verify that a missing PTR or GeoIP match leaves the IP visible.
3. Verify the existing device and license seat after the signed upgrade, and confirm heartbeats, update checks, and telemetry continue.
4. Verify a stale sample becomes unavailable. Test IPv6 when the first-party origin accepts IPv6 traffic.
