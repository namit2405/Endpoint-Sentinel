#!/usr/bin/env bash
# Run through the protected production environment on SA-WEBSERVER01.
set -euo pipefail
umask 077

app=endpoint-sentinel
mode=${GRANT_MODE:-device}
case "$mode" in
    device) revoke_action=revoke ;;
    batch) revoke_action=revoke-batch ;;
    *) echo 'Unrecognized enrollment authorization type.' >&2; exit 2 ;;
esac
mac=00:0C:29:DB:93:E9
[[ "$(hostname -s | tr '[:upper:]' '[:lower:]')" == sa-webserver01 ]] || exit 2
[[ "${RELEASE_COMMIT:-}" =~ ^[0-9a-f]{40}$ && "${GRANT_RECIPIENT:-}" =~ ^[A-Za-z0-9+/]{450,900}={0,2}$ ]] || exit 2
exec 9>/data/endpoint-sentinel/deployment/.application-release.lock
flock -n 9 || { echo 'Another application operation is in progress.' >&2; exit 1; }
[[ "$(docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$app")" == "$RELEASE_COMMIT" ]]
[[ "$(docker inspect --format '{{.State.Health.Status}}' "$app")" == healthy ]]

stage=$(mktemp -d)
token_file="/tmp/sa4new-$(openssl rand -hex 16).json"
grant_id=
sealed=false
cleanup() {
    docker exec "$app" rm -f -- "$token_file" >/dev/null 2>&1 || true
    rm -f -- "$stage/recipient.pem"
    rmdir -- "$stage"
    if [[ -n "$grant_id" && "$sealed" != true ]]; then
        docker exec "$app" python manage.py windows_deployment_grant "$revoke_action" "$grant_id" ||
            echo "Grant $grant_id needs review after an interrupted delivery." >&2
    fi
}
trap cleanup EXIT
printf '%s' "$GRANT_RECIPIENT" | base64 -d > "$stage/recipient.pem"
openssl rsa -pubin -in "$stage/recipient.pem" -noout -text |
    sed -n '1p' | grep -Ex 'Public-Key: \((3072|4096) bit\)' >/dev/null

license_id=$(docker exec -i -e "GRANT_MODE=$mode" "$app" python manage.py shell <<'PY'
import os

from django.conf import settings
from django.db.models import Q
from django.utils.timezone import now
from dashboard.agent_telemetry import matching_mac
from dashboard.models import Company, EndpointDevice, EndpointStatus, License, LicenseDeviceRecord, WindowsDeploymentBatch, WindowsDeploymentGrant
from dashboard.windows_package import windows_release_catalog

mac = "00:0C:29:DB:93:E9"
if (not settings.ENDPOINT_SENTINEL_PRODUCTION
        or settings.DATABASES["default"]["NAME"] != "endpoint_sentinel"
        or settings.AGENT_PUBLIC_ORIGIN.rstrip("/") != "https://47.21.197.149"
        or settings.WINDOWS_STANDALONE_COMPANY_ID != 4
        or settings.WINDOWS_AGENT_UPDATES_ENABLED):
    raise SystemExit("Unexpected production enrollment configuration.")
company = Company.objects.get(pk=4, name__iexact="Sound Around", status="active")
if os.environ["GRANT_MODE"] == "batch":
    if WindowsDeploymentBatch.objects.filter(license__company=company, revoked_at__isnull=True).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now())
    ).exists():
        raise SystemExit("An active Sound Around enrollment batch already exists.")
else:
    if (EndpointDevice.objects.filter(matching_mac(mac) | Q(hostname__iexact="SA-4NEW")).exists()
            or EndpointStatus.objects.filter(matching_mac(mac) | Q(hostname__iexact="SA-4NEW")).exists()
            or LicenseDeviceRecord.objects.filter(matching_mac(mac), deactivated_at__isnull=True).exists()):
        raise SystemExit("The pilot identity is already present. Review the existing device before issuing a grant.")
    if WindowsDeploymentGrant.objects.filter(mac_address=mac, revoked_at__isnull=True, expires_at__gt=now()).exists():
        raise SystemExit("An unexpired grant already exists for SA-4NEW.")
windows_release_catalog()
license = License.objects.filter(pk=6, company=company).first()
if not license or not license.is_valid() or not license.can_add_device():
    raise SystemExit("The designated Sound Around license has no available seat.")
print(license.pk)
PY
)
[[ "$license_id" == 6 ]]
if [[ "$mode" == batch ]]; then
    result=$(docker exec "$app" python manage.py windows_deployment_grant issue-batch \
        --license-id "$license_id" --devices 100 --no-expiry --output "$token_file")
    if [[ "$result" =~ ^Issued\ deployment\ batch\ ([0-9]+)\ for\ up\ to\ 100\ devices\.$ ]]; then
        grant_id=${BASH_REMATCH[1]}
    else
        echo 'Unexpected result from batch authorization issuer.' >&2
        exit 1
    fi
else
    result=$(docker exec "$app" python manage.py windows_deployment_grant issue     --license-id "$license_id" --mac "$mac" --minutes 90 --output "$token_file")
    if [[ "$result" =~ ^Issued\ deployment\ grant\ ([0-9]+)\ for\ 00:0C:29:DB:93:E9\.$ ]]; then
        grant_id=${BASH_REMATCH[1]}
    else
        echo 'Unexpected result from scoped grant issuer.' >&2
        exit 1
    fi
fi
envelope=$(docker exec "$app" cat "$token_file" |
    openssl pkeyutl -encrypt -pubin -inkey "$stage/recipient.pem"         -pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256 -pkeyopt rsa_mgf1_md:sha256 |
    base64 -w0)
[[ "$envelope" =~ ^[A-Za-z0-9+/]{510,685}={0,2}$ ]]
if [[ "$mode" == batch ]]; then
    printf 'Sound Around rollout authorization %s issued.\nSEALED_SOUND_AROUND_BATCH=%s\n' "$grant_id" "$envelope"
else
    printf 'SA-4NEW grant %s issued for 90 minutes.\nSEALED_SA4NEW_GRANT=%s\n' "$grant_id" "$envelope"
fi
sealed=true
