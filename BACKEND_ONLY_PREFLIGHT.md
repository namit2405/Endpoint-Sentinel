# SA-WEBSERVER01 backend-only production preflight

These commands are for an authorized operator on **SA-WEBSERVER01** after
production access is approved. They were prepared locally. The review did
not connect to the host. These checks do not initialize or migrate the
database, import audit data, rewrite the environment file, or replace a
running service. The final readiness probes launch short-lived application
command containers only.

## Identify the existing application and database

```bash
set -euo pipefail
test "$(hostname -s | tr '[:upper:]' '[:lower:]')" = sa-webserver01
cd /data/endpoint-sentinel/deployment
test -f .env
test -f compose.yml

app=endpoint-sentinel
db=endpoint-postgres
network=deployment_endpoint-network
test "$(docker inspect --format '{{.State.Running}}' "$app")" = true
test "$(docker inspect --format '{{.State.Running}}' "$db")" = true
project=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$app")
test -n "$project"
test "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$app")" = "$app"
docker compose version
docker network inspect --format '{{.Id}} {{.Name}}' "$network"
docker inspect --format '{{.Id}} {{.State.StartedAt}} {{json .Mounts}} {{json .NetworkSettings.Networks}}' "$db"
docker inspect --format '{{.Id}} {{.Image}} {{json .Mounts}} {{json .NetworkSettings.Networks}}' "$app"
stat -c '%a %U:%G %n' .env
```

Compare the PostgreSQL identity, start time, existing data mount and network
with the recorded production baseline. Compare the existing application
mounts as well. Do not create replacement volumes. Keep the identity output
for comparison after any separately authorized application rollout.

## Verify database identity and migration history without writing

```bash
docker exec -i "$db" sh -ec '
  export PGOPTIONS="-c default_transaction_read_only=on"
  exec psql -X -w -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-postgres}" -d endpoint_sentinel
' <<'SQL'
SELECT current_database(), current_setting('server_version');
SELECT app, name, applied
FROM django_migrations
WHERE app = 'dashboard'
  AND name IN ('0025_add_installed_apps',
               '0026_endpoint_telemetry',
               '0027_endpoint_measurement_freshness')
ORDER BY name;
SQL
```

Use the approved existing local database access method if this command is
denied. Keep the connection read-only and on the existing production
database. If both 0026 and 0027 are recorded, no migration is needed. If
either is missing, stop for separate review and approval. The preflight
does not contain an apply command.

## Verify the approved image, existing environment, B2, and rollback

Provide `APPROVED_IMAGE` and `RETAINED_IMAGE` as the reviewed immutable
application digests. Both images must already be available on the host.
These checks print parameter names on mismatch and never print environment
values.

```bash
: "${APPROVED_IMAGE:?Set the separately approved backend image digest}"
: "${RETAINED_IMAGE:?Set the reviewed retained rollback image digest}"
for image in "$APPROVED_IMAGE" "$RETAINED_IMAGE"; do
    [[ "$image" =~ ^ghcr\.io/namit2405/endpoint-sentinel@sha256:[0-9a-f]{64}$ ]]
    docker image inspect "$image" >/dev/null
done
test "$(docker image inspect --format '{{.Id}}' "$RETAINED_IMAGE")" = \
     "$(docker inspect --format '{{.Image}}' "$app")"
export ENDPOINT_IMAGE="$APPROVED_IMAGE"
compose=(docker compose --project-directory "$PWD" -p "$project" -f "$PWD/compose.yml")
test "$("${compose[@]}" config --services)" = "$app"

"${compose[@]}" config --format json | python3 -c '
import json, subprocess, sys
config = json.load(sys.stdin)
service = config["services"]["endpoint-sentinel"]
planned = service.get("environment", {})
current = dict(item.split("=", 1) for item in json.loads(
    subprocess.check_output(["docker", "inspect", "--format", "{{json .Config.Env}}", "endpoint-sentinel"], text=True)
) if "=" in item)
keys = {
    key for key in set(current) | set(planned)
    if key.startswith(("B2_", "FILEBASE_", "DB_")) or key in {
        "REPORT_STORAGE", "AWS_REPORTS_BUCKET", "SECRET_KEY", "HEARTBEAT_API_KEY",
        "WINDOWS_ENROLLMENT_KEY", "WINDOWS_PACKAGE_SIGNER_THUMBPRINT",
    }
}
changes = sorted(key for key in keys if current.get(key) != planned.get(key))
if changes:
    sys.exit("Existing configuration differs for: " + ", ".join(changes))
if planned.get("DB_HOST") != "endpoint-postgres" or planned.get("DB_NAME") != "endpoint_sentinel":
    sys.exit("Unexpected database target")
if not planned.get("B2_APPLICATION_KEY_ID") or not planned.get("B2_APPLICATION_KEY"):
    sys.exit("Expected existing B2 configuration is missing")
if str(planned.get("ENDPOINT_SENTINEL_PRODUCTION")).lower() != "true":
    sys.exit("Production mode is required for the Windows distribution hold")
print("Existing B2, database, and authentication settings match without displaying values.")
'

ENDPOINT_IMAGE="$RETAINED_IMAGE" "${compose[@]}" run --rm --no-deps --pull never \
    --entrypoint python "$app" manage.py verify_runtime --help | grep -- '--http'
ENDPOINT_IMAGE="$RETAINED_IMAGE" "${compose[@]}" run --rm --no-deps --pull never \
    --entrypoint python "$app" manage.py verify_runtime
"${compose[@]}" run --rm --no-deps --pull never \
    --entrypoint python "$app" manage.py verify_runtime

# Check the existing production TLS route through the local reverse proxy.
curl -fsS --connect-to 47.21.197.149:443:127.0.0.1:443 https://47.21.197.149/health/ready
```

If any check fails, stop and reconcile it under change control. After a
separately approved app-only deployment, verify a representative Windows,
Linux, and macOS device, existing license associations, and a scoped B2
audit round trip. Do not test upload or import during the read-only
preflight. Windows enrollment and automatic updates remain held for this
backend release. Signed 2.1.2 publication requires separate approval.
