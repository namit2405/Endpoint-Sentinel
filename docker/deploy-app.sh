#!/usr/bin/env bash
# Run only after approval on the production Docker host.
set -euo pipefail
umask 077

dir=/data/endpoint-sentinel/deployment
app=endpoint-sentinel
database=endpoint-postgres
operation=${1:-}
target=${2:-}
registry=ghcr.io/namit2405/endpoint-sentinel-production
digest_pattern='^ghcr\.io/namit2405/endpoint-sentinel-production@sha256:[0-9a-f]{64}$'
migration_release=
case "$operation" in
    deploy|rollback) ;;
    migrate-0028)
        migration_release=0028
        migration_from=0027_endpoint_measurement_freshness
        migration_to=0028_windows_agent_updates
        ;;
    migrate-0029)
        migration_release=0029
        migration_from=0028_windows_agent_updates
        migration_to=0029_windows_deployment_grants
        ;;
    migrate-0030)
        migration_release=0030
        migration_from=0029_windows_deployment_grants
        migration_to=0030_windows_deployment_batches
        ;;
    migrate-0031)
        migration_release=0031
        migration_from=0030_windows_deployment_batches
        migration_to=0031_endpointdevice_location
        ;;
    *) echo 'Unexpected release operation.' >&2; exit 2 ;;
esac
[[ "$target" =~ $digest_pattern ]] ||
    { echo 'An approved application image digest is required.' >&2; exit 2; }

cd "$dir"
test -f .env
test -f compose.yml
unset COMPOSE_FILE COMPOSE_ENV_FILES COMPOSE_PROJECT_NAME
exec 9>.application-release.lock
flock -n 9 || { echo 'Another application release is in progress.' >&2; exit 1; }

project=$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$app")
service=$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' "$app")
[[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ && "$service" == "$app" ]] ||
    { echo 'Existing application is not owned by the expected Compose service.' >&2; exit 1; }
image_override="$dir/.ci-app-image.json"
configured_files=$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project.config_files" }}' "$app")
IFS=, read -r -a files <<< "$configured_files"
compose=(docker compose --project-directory "$dir" --project-name "$project" --env-file /dev/null)
for file in "${files[@]}"; do
    [[ "$file" == "$image_override" ]] && continue
    case "$file" in
        "$dir/compose.yml"|"$dir"/.backend-releases/*/*.json) ;;
        *) echo 'Unexpected active Compose source file.' >&2; exit 1 ;;
    esac
    resolved=$(realpath -e -- "$file")
    [[ -f "$resolved" && "$resolved" == "$dir/"* ]] || exit 1
    compose+=(--file "$file")
done
[[ "${compose[*]}" == *' --file '* && ! -L "$image_override" ]] || exit 1
compose+=(--file "$image_override")
select_image() {
    export ENDPOINT_IMAGE="$1"
    local tmp
    tmp=$(mktemp "$image_override.XXXXXXXX")
    printf '{"services":{"endpoint-sentinel":{"image":"%s"}}}\n' "$1" > "$tmp"
    mv -f -- "$tmp" "$image_override"
}
db_identity() {
    docker inspect --format '{{.Id}} {{.State.StartedAt}} {{.State.Running}} {{json .Mounts}} {{json .NetworkSettings.Networks}}' "$database"
}
database_before=$(db_identity)
docker inspect --format '{{.State.Running}}' "$database" | grep -qx true
docker network inspect deployment_endpoint-network >/dev/null

current_id=$(docker inspect --format '{{.Image}}' "$app")
if [[ -n "$migration_release" ]]; then
    rollback=${3:-}
    [[ "$rollback" =~ $digest_pattern ]] || { echo 'Approved rollback digest is required.' >&2; exit 2; }
    docker pull "$rollback"
    [[ "$(docker image inspect --format '{{.Id}}' "$rollback")" == "$current_id" ]] ||
        { echo 'Approved rollback does not match the running application bytes.' >&2; exit 1; }
fi
previous=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$current_id" |
    awk -v repo="$registry" 'index($0,repo"@sha256:")==1 { print; exit }')
[[ "$previous" =~ $digest_pattern ]] ||
    { echo 'Record and retain the current immutable image before replacing it.' >&2; exit 1; }
if [[ "$operation" == rollback ]]; then
    [[ -r .previous-app-image && "$(cat .previous-app-image)" == "$target" ]] ||
        { echo 'Rollback digest does not match the retained previous release.' >&2; exit 1; }
fi
docker tag "$current_id" "$registry:retained-local-${current_id:7:12}"

# The explicit file must define one application service, with no dependency or DB mount.
select_image "$previous"
trap 'select_image "$previous"' EXIT
[[ "$("${compose[@]}" config --services)" == "$app" ]] ||
    { echo 'Unexpected Compose service set.' >&2; exit 1; }
"${compose[@]}" config --format json |
    python3 -c '
import json, subprocess, sys
spec = json.load(sys.stdin)
app = spec["services"]["endpoint-sentinel"]
ports = {(str(x["published"]), x["target"], x.get("host_ip")) for x in app["ports"]}
geoip_source = "/data/endpoint-sentinel/geoip/City.mmdb"
geoip_target = "/etc/endpoint-sentinel/City.mmdb"
volumes = {(x["type"], spec["volumes"][x["source"]]["name"], x["target"])
           for x in app["volumes"] if x["type"] == "volume"}
binds = [x for x in app["volumes"] if x["type"] == "bind"]
safe_geoip_bind = len(binds) == 1 and (
    binds[0].get("source") == geoip_source
    and binds[0].get("target") == geoip_target
    and binds[0].get("read_only") is True
    and binds[0].get("bind", {}).get("create_host_path") is False
)
network = spec["networks"]["endpoint-network"]
environment = app.get("environment", {})
valid = (
    app["container_name"] == "endpoint-sentinel"
    and not app.get("depends_on")
    and not app.get("privileged")
    and environment.get("DB_HOST") == "endpoint-postgres"
    and environment.get("DB_NAME") == "endpoint_sentinel"
    and environment.get("DB_USER") == "endpoint_app"
    and str(environment.get("DB_PORT")) == "5432"
    and not any(environment.get(key) for key in ("PGHOSTADDR", "PGSERVICE", "ENDPOINT_SENTINEL_ENV_FILE"))
    and set(app["networks"]) == {"endpoint-network"}
    and network.get("external") is True
    and network["name"] == "deployment_endpoint-network"
    and ports == {("8001", 8001, "127.0.0.1")}
    and len(volumes) == 2
    and {mount[2] for mount in volumes} == {"/app/Backend/Reports", "/app/Backend/staticfiles"}
    and len(app["volumes"]) == len(volumes) + len(binds)
    and (safe_geoip_bind if environment.get("GEOIP_CITY_DATABASE") == geoip_target
         else not binds and not environment.get("GEOIP_CITY_DATABASE"))
)
if not valid:
    sys.exit("Unexpected Compose network, service, port or volume configuration.")

live_mounts = json.loads(subprocess.check_output([
    "docker", "inspect", "--format", "{{json .Mounts}}", "endpoint-sentinel"
], text=True))
expected_mounts = {(kind, name, target, True) for kind, name, target in volumes}
if safe_geoip_bind:
    expected_mounts.add(("bind", geoip_source, geoip_target, False))
actual_mounts = {(entry["Type"], entry.get("Name") if entry["Type"] == "volume" else entry.get("Source"),
                  entry["Destination"], entry["RW"]) for entry in live_mounts}
if expected_mounts != actual_mounts:
    sys.exit("Application mounts differ from the running container.")
'

# Read values from Docker rather than parsing the dollar escapes in Compose
# config. Store only the key list and a digest of the original effective values.
release_environment() {
    python3 -c '
import hashlib, json, subprocess, sys

mode, original, previous_id, migration, *compose = sys.argv[1:]
protected_prefixes = ("DB_", "B2_", "FILEBASE_", "WG_", "WINDOWS_", "AWS_")
protected_keys = {
    "SECRET_KEY", "HEARTBEAT_API_KEY", "AGENT_PUBLIC_ORIGIN", "REPORT_STORAGE",
    "ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS", "DEBUG", "ENDPOINT_SENTINEL_PRODUCTION",
}

def read_json(command):
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        sys.exit("Could not verify effective production settings. Probe output withheld.")
    try:
        return json.loads(result.stdout)
    except ValueError:
        sys.exit("Unexpected effective production settings output. Probe output withheld.")

def docker_environment(object_type, name):
    values = read_json(["docker", *object_type, "--format", "{{json .Config.Env}}", name])
    return dict(item.split("=", 1) for item in values or [])

def fingerprint(environment, keys):
    scoped_keys = keys | {key for key in environment if key.startswith(protected_prefixes)}
    values = {key: environment[key] for key in scoped_keys if key in environment}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()

if mode == "probe":
    environment = read_json([
        *compose, "run", "--rm", "-T", "--no-deps", "--pull", "never",
        "--entrypoint", "python", "endpoint-sentinel", "-c",
        "import json, os; print(json.dumps(dict(os.environ)))",
    ])
else:
    environment = docker_environment(["inspect"], "endpoint-sentinel")

if migration and str(environment.get("WINDOWS_AGENT_UPDATES_ENABLED", "false")).lower() not in {"false", "0", "no", "off"}:
    sys.exit("Windows updates must remain disabled during schema migrations.")

if mode == "snapshot":
    # Compose provides the keys only. Values are taken from the running
    # container, including any original deployment-provided overrides.
    services = read_json([*compose, "config", "--format", "json"])["services"]
    configured = set(services["endpoint-sentinel"].get("environment", {}))
    defaults = docker_environment(["image", "inspect"], previous_id)
    overrides = {key for key in environment if environment[key] != defaults.get(key)}
    keys = configured | overrides | protected_keys
    print(json.dumps([sorted(keys), fingerprint(environment, keys)]))
else:
    keys, expected = json.loads(original)
    if fingerprint(environment, set(keys)) != expected:
        sys.exit("Effective production settings differ from the original running container.")
' "$1" "${2:-}" "$current_id" "$migration_release" "${compose[@]}"
}
expected_environment=$(release_environment snapshot)
release_environment probe "$expected_environment"

# A production rollback must satisfy the same Compose health check. Validate
# the retained image without launching its entrypoint or changing the schema.
if ! ENDPOINT_IMAGE="$previous" "${compose[@]}" run --rm --no-deps --pull never \
    --entrypoint python "$app" manage.py verify_runtime --help | grep -- '--http' >/dev/null; then
    echo 'The retained image does not support the release readiness check. Prepare a compatible rollback before deploying.' >&2
    exit 1
fi
"${compose[@]}" run --rm --no-deps --pull never \
    --entrypoint python "$app" manage.py verify_runtime

select_image "$target"
if [[ "$operation" == deploy ]] || ! docker image inspect "$target" >/dev/null 2>&1; then
    "${compose[@]}" pull "$app"
fi
release_environment probe "$expected_environment"
if [[ -n "$migration_release" ]]; then
    validate_backup=$(find "$dir/../backups/" -maxdepth 1 -type f -name "endpoint_sentinel-pre-${migration_release}.*.dump.sha256" \
        -mmin -240 -printf '%T@ %p\n' | sort -nr | sed -n '1s/^[^ ]* //p')
    [[ -n "$validate_backup" ]] && sha256sum --check --status -- "$validate_backup" ||
        { echo 'No validated production backup from the last four hours.' >&2; exit 1; }
    psql_source=(docker exec "$database" psql -X -qAt -w -v ON_ERROR_STOP=1 -U endpoint_admin -d endpoint_sentinel)
    migration_sql="SELECT name FROM django_migrations WHERE app='dashboard' ORDER BY id DESC LIMIT 1;"
    [[ "$("${psql_source[@]}" -c "$migration_sql")" == "$migration_from" ]] ||
        { echo "Expected live production migration $migration_from." >&2; exit 1; }
    identity_sql="SELECT 'device', id::text, lower(mac_address), coalesce(company_id::text,'') FROM dashboard_endpointdevice
UNION ALL SELECT 'activation', id::text, lower(mac_address), license_id::text || ':' || coalesce(endpoint_device_id::text,'') || ':' || (deactivated_at IS NULL)::text FROM dashboard_licensedevicerecord
ORDER BY 1, 2;"
    rows_sql='SELECT (SELECT count(*) FROM dashboard_endpointstatus), (SELECT count(*) FROM dashboard_endpointmetricshistory), (SELECT count(*) FROM dashboard_endpointreport);'
    identities_before=$("${psql_source[@]}" -c "$identity_sql" | sha256sum)
    records_before=$("${psql_source[@]}" -c "$rows_sql")
    app_before=$(docker inspect --format '{{.Id}} {{.Image}}' "$app")
    args=(manage.py migrate_release --expected-database endpoint_sentinel --release "$migration_release")
    "${compose[@]}" run --rm -T --no-deps --pull never --entrypoint python "$app" "${args[@]}"
    "${compose[@]}" run --rm -T --no-deps --pull never --entrypoint python "$app" "${args[@]}" --apply
    [[ "$("${psql_source[@]}" -c "$migration_sql")" == "$migration_to" ]]
    [[ "$("${psql_source[@]}" -c "$identity_sql" | sha256sum)" == "$identities_before" ]]
    records_after=$("${psql_source[@]}" -c "$rows_sql")
    awk -F '|' 'NR == 1 {for (i=1;i<=3;i++) prior[i]=$i} NR == 2 {for (i=1;i<=3;i++) if ($i<prior[i]) exit 1}' \
        <<< "$records_before"$'\n'"$records_after"
    [[ "$(db_identity)" == "$database_before" && "$(docker inspect --format '{{.Id}} {{.Image}}' "$app")" == "$app_before" ]]
    "${compose[@]}" run --rm -T --no-deps --pull never --entrypoint python "$app" manage.py verify_runtime
    select_image "$previous"
    "${compose[@]}" run --rm -T --no-deps --pull never --entrypoint python "$app" manage.py verify_runtime
    echo "Migration $migration_release applied. Verified unchanged device and license identities, retained telemetry and reports, and both images compatible."
    exit 0
fi
# Verify the new application can use the existing database without changing it.
"${compose[@]}" run --rm --no-deps --entrypoint python "$app" manage.py verify_runtime
printf '%s\n' "$previous" > .previous-app-image.tmp
mv -f .previous-app-image.tmp .previous-app-image

production_https_ready() {
    curl --noproxy '*' --fail --silent --show-error --connect-timeout 5 --max-time 10 \
        --retry 2 --retry-delay 2 --connect-to '47.21.197.149:443:192.168.1.116:443' \
        --output /dev/null 'https://47.21.197.149/health/ready'
}

ready_image() {
    [[ "$(docker inspect --format '{{.Image}}' "$app")" == "$(docker image inspect --format '{{.Id}}' "$ENDPOINT_IMAGE")" ]] &&
        release_environment live "$expected_environment" &&
        production_https_ready
}

if ! "${compose[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 180 "$app" || ! ready_image; then
    echo 'Application failed readiness. Restoring the retained image through the same Compose service.' >&2
    select_image "$previous"
    if ! "${compose[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 180 "$app" || ! ready_image; then
        echo 'The retained image also failed readiness. Inspect the application before retrying.' >&2
    fi
    [[ "$(db_identity)" == "$database_before" ]] || echo 'PostgreSQL identity changed externally during the release.' >&2
    exit 1
fi
[[ "$(db_identity)" == "$database_before" ]] ||
    { echo 'PostgreSQL identity changed externally during the release.' >&2; exit 1; }
echo 'Application release passed readiness. Effective production settings and PostgreSQL identity and mounts were preserved.'
trap - EXIT

