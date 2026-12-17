#!/usr/bin/env bash
set -euo pipefail
umask 077

[[ "$(hostname -s | tr '[:upper:]' '[:lower:]')" == sa-webserver01 ]]
[[ "$#" == 1 && "$1" =~ ^/tmp/es-sound-around-[A-Za-z0-9]{8,24}$ && -d "$1" ]]
payload=$1
cd /data/endpoint-sentinel/deployment
dir=$PWD
exec 9>.application-release.lock
flock -n 9
app=endpoint-sentinel
database=endpoint-postgres
[[ "$(docker inspect --format '{{.State.Health.Status}}' "$app")" == healthy ]]
[[ "$(docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$app")" == eb73f234eab40e2c65cab7fd11ec2aaecd3c5c9b ]]
db_identity=$(docker inspect --format '{{.Id}} {{json .Mounts}}' "$database")
app_image=$(docker inspect --format '{{.Image}}' "$app")
app_mounts=$(docker inspect --format '{{json .Mounts}}' "$app")
app_network=$(docker inspect --format '{{json .NetworkSettings.Networks}}' "$app" | python3 -c 'import json,sys;print(sorted(json.load(sys.stdin)))')
project=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$app")
service=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$app")
[[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ && "$service" == "$app" ]]
files=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$app")
IFS=, read -r -a active <<< "$files"
compose=(docker compose --project-directory "$dir" --project-name "$project" --env-file /dev/null)
for file in "${active[@]}"; do
    case "$file" in
        "$dir/compose.yml"|"$dir/.ci-app-image.json"|"$dir"/.backend-releases/*/*.json) ;;
        *) echo 'Unrecognized active compose file.' >&2; exit 1 ;;
    esac
    [[ "$(realpath -e -- "$file")" == "$dir/"* ]]
    compose+=(--file "$file")
done
[[ "$("${compose[@]}" config --services)" == "$app" ]]

settings_fingerprint() {
    docker inspect --format '{{json .Config.Env}}' "$app" | python3 -c '
import hashlib,json,sys
values=dict(line.split("=",1) for line in json.load(sys.stdin))
values.pop("WINDOWS_AGENT_UPDATES_ENABLED", None)
print(hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest())'
}
before_settings=$(settings_fingerprint)
stage=$payload
container_stage="/tmp/es-sound-around-${payload##*-}"
prepare() {
    docker exec "$app" mkdir -m 700 "$container_stage"
    for version in 2.1.3 2.1.6; do
        docker cp "$stage/$version.json" "$app:$container_stage/$version.json"
    done
}
run_state() {
    docker exec -i -e "SOUND_AROUND_ROLLOUT_MODE=$1" -e "SOUND_AROUND_RELEASE_DIR=$container_stage" \
        "$app" python -u manage.py shell < "$stage/rollout.py"
}
clean_app_stage() {
    docker exec "$app" rm -f -- "$container_stage/2.1.3.json" "$container_stage/2.1.6.json" || true
    docker exec "$app" rmdir -- "$container_stage" || true
}
prepare
trap clean_app_stage EXIT
run_state preflight
clean_app_stage
trap - EXIT

ready() {
    [[ "$(docker inspect --format '{{.State.Health.Status}}' "$app")" == healthy ]] || return 1
    [[ "$(docker inspect --format '{{.Image}}' "$app")" == "$app_image" ]] || return 1
    [[ "$(docker inspect --format '{{json .Mounts}}' "$app")" == "$app_mounts" ]] || return 1
    [[ "$(docker inspect --format '{{json .NetworkSettings.Networks}}' "$app" | python3 -c 'import json,sys;print(sorted(json.load(sys.stdin)))')" == "$app_network" ]] || return 1
    [[ "$(settings_fingerprint)" == "$before_settings" ]] || return 1
    [[ "$(docker inspect --format '{{.Id}} {{json .Mounts}}' "$database")" == "$db_identity" ]] || return 1
    curl --noproxy '*' --fail --silent --show-error --connect-timeout 5 --max-time 10 \
        --connect-to '47.21.197.149:443:192.168.1.116:443' --output /dev/null 'https://47.21.197.149/health/ready'
}
override_dir="$dir/.backend-releases/sound-around-2.1.6"
override="$override_dir/windows-updates.json"
[[ ! -e "$override_dir" ]]
mkdir -m 700 "$override_dir"
printf '{"services":{"endpoint-sentinel":{"environment":{"WINDOWS_AGENT_UPDATES_ENABLED":"true"}}}}\n' > "$override"
rollback() {
    echo 'Restoring the previous app configuration after an incomplete rollout.' >&2
    clean_app_stage 2>/dev/null || true
    "${compose[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 180 "$app" && ready || true
    rm -f -- "$override"
    rmdir -- "$override_dir" || true
}
trap rollback EXIT
"${compose[@]}" --file "$override" up -d --no-deps --no-build --pull never --wait --wait-timeout 180 "$app"
ready
prepare
run_state assign
trap clean_app_stage EXIT
echo 'Production Windows update flag enabled and app/database identity checks passed.'
for check in {1..17}; do
    outcome=$(run_state followup)
    printf '%s\n' "$outcome"
    if grep -qx 'SUMMARY OPEN=0 FAILED=0' <<< "$outcome"; then
        echo 'All central rollout assignments verified.'
        exit 0
    fi
    if grep -Eq 'SUMMARY OPEN=[0-9]+ FAILED=[1-9][0-9]*' <<< "$outcome"; then
        echo 'A deployment reported failure or rollback. Review assignment evidence.' >&2
        exit 1
    fi
    if [[ "$check" -lt 17 ]]; then sleep 40; fi
done
echo 'Central assignments remain pending. No later versions were assigned.'
