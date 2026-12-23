#!/usr/bin/env bash
set -euo pipefail
umask 077

[[ $(hostname -s) == sa-webserver01 ]]
mode=${1:---check}
[[ $# -le 1 && ( $mode == --check || $mode == --apply ) ]]
cd /data/endpoint-sentinel/deployment
dir=$PWD
unset COMPOSE_FILE COMPOSE_ENV_FILES COMPOSE_PROJECT_NAME
exec 9>.application-release.lock
flock -n 9

app=endpoint-sentinel
db=endpoint-postgres
source_file=/data/endpoint-sentinel/geoip/City.mmdb
target_file=/etc/endpoint-sentinel/City.mmdb
proxy_cidr=172.18.0.1/32
overlay_dir="$dir/.backend-releases/public-egress"
overlay="$overlay_dir/geoip.json"
[[ -f "$source_file" && $(realpath -e "$source_file") == "$source_file" ]]
[[ $(docker inspect --format '{{.State.Health.Status}}' "$app") == healthy ]]
[[ $(docker inspect --format '{{(index .NetworkSettings.Networks "deployment_endpoint-network").Gateway}}' "$app") == "${proxy_cidr%/*}" ]]
[[ $(docker port "$app" 8001/tcp) == 127.0.0.1:8001 ]]
[[ -L /etc/nginx/sites-enabled/vp-infra-egress ]]

project=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$app")
service=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$app")
[[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ && "$service" == "$app" ]]
files=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$app")
IFS=, read -r -a active <<< "$files"
compose=(docker compose --project-directory "$dir" --project-name "$project" --env-file /dev/null)
for file in "${active[@]}"; do
    case "$file" in
        "$dir/compose.yml"|"$dir/.ci-app-image.json"|"$dir"/.backend-releases/*/*.json) ;;
        *) echo 'Unrecognized active Compose file.' >&2; exit 1 ;;
    esac
    [[ "$file" != "$overlay" && $(realpath -e "$file") == "$dir/"* ]]
    compose+=(--file "$file")
done
[[ $("${compose[@]}" config --services) == "$app" ]]
image=$(docker inspect --format '{{.Image}}' "$app")
compose_image=$("${compose[@]}" config --images)
[[ $(docker image inspect --format '{{.Id}}' "$compose_image") == "$image" ]]

fingerprint() {
    docker inspect --format '{{json .Config.Env}}' "$app" | python3 -c '
import hashlib, json, sys
env = dict(item.split("=", 1) for item in json.load(sys.stdin))
for key in ("GEOIP_CITY_DATABASE", "AGENT_EGRESS_TRUSTED_PROXY_CIDRS"):
    env.pop(key, None)
print(hashlib.sha256(json.dumps(env, sort_keys=True).encode()).hexdigest())'
}
db_identity() {
    docker inspect --format '{{.Id}} {{.State.StartedAt}} {{json .Mounts}}' "$db"
}
ready() {
    [[ $(docker inspect --format '{{.State.Health.Status}}' "$app") == healthy ]] &&
    [[ $(docker inspect --format '{{.Image}}' "$app") == "$image" ]] &&
    [[ $(db_identity) == "$original_db" && $(fingerprint) == "$original_env" ]] &&
    curl --noproxy '*' -fsS --max-time 10 --connect-to 47.21.197.149:443:127.0.0.1:443 \
        https://47.21.197.149/health/ready >/dev/null &&
    curl --noproxy '*' -fsS --max-time 10 --resolve vp-infra.pntr.dev:443:127.0.0.1 \
        https://vp-infra.pntr.dev/health/ready >/dev/null
}

original_db=$(db_identity)
original_env=$(fingerprint)
ready
[[ ! -e "$overlay_dir" && ! -L "$overlay_dir" ]]
[[ $(realpath -e "$dir/.backend-releases") == "$dir/.backend-releases" ]]
configuration=$(python3 - "$app" "$source_file" "$target_file" "$proxy_cidr" <<'PY'
import json
import sys

app, source, target, proxy = sys.argv[1:]
print(json.dumps({"services": {app: {
    "environment": {"GEOIP_CITY_DATABASE": target, "AGENT_EGRESS_TRUSTED_PROXY_CIDRS": proxy},
    "volumes": [{"type": "bind", "source": source, "target": target,
                 "read_only": True, "bind": {"create_host_path": False}}],
}}}))
PY
)

probe='from django.conf import settings
import maxminddb
from dashboard.public_egress import location_for_address
assert settings.AGENT_EGRESS_TRUSTED_PROXY_CIDRS == ["172.18.0.1/32"]
assert settings.GEOIP_CITY_DATABASE == "/etc/endpoint-sentinel/City.mmdb"
with maxminddb.open_database(settings.GEOIP_CITY_DATABASE) as reader:
    assert reader.metadata().database_type in {"GeoLite2-City", "GeoIP2-City"}
assert location_for_address(settings.GEOIP_CITY_DATABASE, 0, "8.8.8.8")
print("City database and trusted ingress settings verified.")'
printf '%s\n' "$configuration" | "${compose[@]}" --file - run --rm -T --no-deps --pull never \
    --entrypoint python "$app" manage.py shell -c "$probe"
[[ "$mode" == --apply ]] || exit 0

grep -Fq 'safe_geoip_bind =' "$dir/deploy-app.sh" || {
    echo 'Install the reviewed GeoIP-aware application deploy runner first.' >&2
    exit 1
}
mkdir -m 700 -- "$overlay_dir"
rollback() {
    result=$?
    trap - EXIT
    if (( result )); then
        echo 'GeoIP activation failed. Restoring the previous application settings.' >&2
        if "${compose[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 180 "$app" && ready; then
            rm -f -- "$overlay"
            rmdir -- "$overlay_dir"
        else
            echo "Restore requires attention. The attempted overlay is at $overlay." >&2
        fi
    fi
    exit "$result"
}
trap rollback EXIT
printf '%s\n' "$configuration" > "$overlay"
"${compose[@]}" --file "$overlay" up -d --no-deps --no-build --pull never --wait --wait-timeout 180 "$app"
ready
docker exec "$app" python manage.py shell -c "$probe"
docker inspect --format '{{json .Mounts}}' "$app" | python3 -c '
import json, sys
source, target = sys.argv[1:]
assert any(m["Source"] == source and m["Destination"] == target and not m["RW"] for m in json.load(sys.stdin))' \
    "$source_file" "$target_file"
trap - EXIT
echo 'GeoIP configuration is active and both HTTPS readiness checks passed.'
