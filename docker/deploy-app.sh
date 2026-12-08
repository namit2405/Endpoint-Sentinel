#!/usr/bin/env bash
# Run only after approval on the production Docker host.
set -euo pipefail
umask 077

dir=/data/endpoint-sentinel/deployment
app=endpoint-sentinel
database=endpoint-postgres
operation=${1:-}
target=${2:-}
registry=ghcr.io/namit2405/endpoint-sentinel
[[ "$operation" == deploy || "$operation" == rollback ]] || { echo 'Specify deploy or rollback.' >&2; exit 2; }
[[ "$target" =~ ^ghcr\.io/namit2405/endpoint-sentinel@sha256:[0-9a-f]{64}$ ]] ||
    { echo 'An approved application image digest is required.' >&2; exit 2; }

cd "$dir"
test -f .env
test -f compose.yml
unset COMPOSE_FILE COMPOSE_ENV_FILES
exec 9>.application-release.lock
flock -n 9 || { echo 'Another application release is in progress.' >&2; exit 1; }

project=$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$app")
service=$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' "$app")
[[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ && "$service" == "$app" ]] ||
    { echo 'Existing application is not owned by the expected Compose service.' >&2; exit 1; }
compose=(docker compose --project-directory "$dir" --project-name "$project" --file "$dir/compose.yml")
db_identity() {
    docker inspect --format '{{.Id}} {{.State.StartedAt}} {{.State.Running}} {{json .Mounts}} {{json .NetworkSettings.Networks}}' "$database"
}
database_before=$(db_identity)
docker inspect --format '{{.State.Running}}' "$database" | grep -qx true
docker network inspect deployment_endpoint-network >/dev/null

current_id=$(docker inspect --format '{{.Image}}' "$app")
previous=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$current_id" |
    awk -v repo="$registry" 'index($0,repo"@sha256:")==1 { print; exit }')
[[ "$previous" =~ ^ghcr\.io/namit2405/endpoint-sentinel@sha256:[0-9a-f]{64}$ ]] ||
    { echo 'Record and retain the current immutable image before replacing it.' >&2; exit 1; }
if [[ "$operation" == rollback ]]; then
    [[ -r .previous-app-image && "$(cat .previous-app-image)" == "$target" ]] ||
        { echo 'Rollback digest does not match the retained previous release.' >&2; exit 1; }
fi
docker tag "$current_id" "$registry:retained-local-${current_id:7:12}"

# The explicit file must define one application service, with no dependency or DB mount.
export ENDPOINT_IMAGE="$target"
[[ "$("${compose[@]}" config --services)" == "$app" ]] ||
    { echo 'Unexpected Compose service set.' >&2; exit 1; }
"${compose[@]}" config --format json |
    python3 -c '
import json, subprocess, sys
spec = json.load(sys.stdin)
app = spec["services"]["endpoint-sentinel"]
ports = {(str(x["published"]), x["target"], x.get("host_ip")) for x in app["ports"]}
volumes = {(x["type"], x["source"], x["target"]) for x in app["volumes"]}
network = spec["networks"]["endpoint-network"]
environment = app.get("environment", {})
valid = (
    app["container_name"] == "endpoint-sentinel"
    and not app.get("depends_on")
    and not app.get("privileged")
    and environment.get("DB_HOST") == "endpoint-postgres"
    and environment.get("DB_NAME") == "endpoint_sentinel"
    and str(environment.get("DB_PORT")) == "5432"
    and set(app["networks"]) == {"endpoint-network"}
    and network.get("external") is True
    and network["name"] == "deployment_endpoint-network"
    and ports == {("8001", 8001, "127.0.0.1")}
    and volumes == {
        ("volume", "endpoint_reports", "/app/Backend/Reports"),
        ("volume", "endpoint_static", "/app/Backend/staticfiles"),
    }
)
if not valid:
    sys.exit("Unexpected Compose network, service, port or volume configuration.")

running_env = json.loads(subprocess.check_output([
    "docker", "inspect", "--format", "{{json .Config.Env}}", "endpoint-sentinel"
], text=True))
running = dict(item.split("=", 1) for item in running_env)
protected_prefixes = ("DB_", "B2_", "FILEBASE_", "WG_", "WINDOWS_", "AWS_")
protected_keys = {
    "SECRET_KEY", "HEARTBEAT_API_KEY", "AGENT_PUBLIC_ORIGIN", "REPORT_STORAGE",
    "ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS", "DEBUG", "ENDPOINT_SENTINEL_PRODUCTION",
}
if any(running.get(key) != environment.get(key) for key in running.keys() | environment.keys()
       if key in protected_keys or key.startswith(protected_prefixes)):
    sys.exit("Protected application settings differ from the running container. Review the host Compose configuration.")
'

# A production rollback must satisfy the same Compose health check. Validate
# the retained image without launching its entrypoint or changing the schema.
if ! ENDPOINT_IMAGE="$previous" "${compose[@]}" run --rm --no-deps --pull never \
    --entrypoint python "$app" manage.py verify_runtime --help | grep -- '--http' >/dev/null; then
    echo 'The retained image does not support the release readiness check. Prepare a compatible rollback before deploying.' >&2
    exit 1
fi
ENDPOINT_IMAGE="$previous" "${compose[@]}" run --rm --no-deps --pull never \
    --entrypoint python "$app" manage.py verify_runtime

if [[ "$operation" == deploy ]] || ! docker image inspect "$target" >/dev/null 2>&1; then
    "${compose[@]}" pull "$app"
fi
# Verify the new application can use the existing database without changing it.
"${compose[@]}" run --rm --no-deps --entrypoint python "$app" manage.py verify_runtime
printf '%s\n' "$previous" > .previous-app-image.tmp
mv -f .previous-app-image.tmp .previous-app-image

production_https_ready() {
    curl --noproxy '*' --fail --silent --show-error --connect-timeout 5 --max-time 10 \
        --retry 2 --retry-delay 2 --output /dev/null 'https://47.21.197.149/health/ready'
}

if ! "${compose[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 180 "$app" || ! production_https_ready; then
    echo 'Application failed readiness. Restoring the retained image through the same Compose service.' >&2
    export ENDPOINT_IMAGE="$previous"
    if ! "${compose[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 180 "$app" || ! production_https_ready; then
        echo 'The retained image also failed readiness. Inspect the application before retrying.' >&2
    fi
    [[ "$(db_identity)" == "$database_before" ]] || echo 'PostgreSQL identity changed externally during the release.' >&2
    exit 1
fi
[[ "$(db_identity)" == "$database_before" ]] ||
    { echo 'PostgreSQL identity changed externally during the release.' >&2; exit 1; }
echo 'Application release passed readiness. PostgreSQL container identity and mounts were preserved.'

