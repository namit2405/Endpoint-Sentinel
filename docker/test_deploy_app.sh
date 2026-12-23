#!/usr/bin/env bash
set -euo pipefail

source_dir=$(cd -- "$(dirname -- "$0")" && pwd)
scratch=$(mktemp -d)
trap 'rm -f -- "$scratch/docker" "$scratch/flock" "$scratch/curl" "$scratch/runner" "$scratch/.env" "$scratch/compose.yml" "$scratch/calls" "$scratch/live-image" "$scratch/.application-release.lock" "$scratch/.previous-app-image" "$scratch/.previous-app-image.tmp" "$scratch/.ci-app-image.json"; rmdir -- "$scratch"' EXIT

# This copy targets the scratch directory and only invokes the fake Docker CLI.
sed 's|^dir=/data/endpoint-sentinel/deployment$|dir=$MOCK_DEPLOY_DIR|' "$source_dir/deploy-app.sh" > "$scratch/runner"
touch "$scratch/.env" "$scratch/compose.yml"
export MOCK_DEPLOY_DIR="$scratch"
export MOCK_REPO=ghcr.io/namit2405/endpoint-sentinel-production
printf -v digest 'a%.0s' {1..64}
export MOCK_PREVIOUS="$MOCK_REPO@sha256:$digest"
printf -v digest 'b%.0s' {1..64}
export MOCK_TARGET="$MOCK_REPO@sha256:$digest"
export PATH="$scratch:$PATH"

cat > "$scratch/curl" <<'SHIM'
#!/usr/bin/env bash
set -euo pipefail
[[ "$*" == *'--fail'* && "${!#}" == 'https://47.21.197.149/health/ready' ]]
[[ "${MOCK_BAD_HTTPS:-0}" == 0 || "$ENDPOINT_IMAGE" == "$MOCK_PREVIOUS" ]]
SHIM

cat > "$scratch/flock" <<'SHIM'
#!/usr/bin/env bash
test "${MOCK_LOCKED:-0}" = 0
SHIM

cat > "$scratch/docker" <<'SHIM'
#!/usr/bin/env bash
set -euo pipefail
printf '%s %s\n' "${ENDPOINT_IMAGE:-none}" "$*" >> "$MOCK_DEPLOY_DIR/calls"
case "$1 $2" in
  'inspect --format')
    case "$3" in
      *com.docker.compose.project.config_files*) echo "$MOCK_DEPLOY_DIR/compose.yml" ;;
      *com.docker.compose.project*) echo deployment ;;
      *com.docker.compose.service*) echo endpoint-sentinel ;;
      '{{.State.Running}}') echo true ;;
      '{{.Image}}') echo 'sha256:0123456789abcdef' ;;
      '{{json .Mounts}}')
        printf '%s' '[{"Type":"volume","Name":"endpoint_reports","Destination":"/app/Backend/Reports","RW":true},{"Type":"volume","Name":"endpoint_static","Destination":"/app/Backend/staticfiles","RW":true}'
        if [[ "${MOCK_GEOIP:-0}" == 1 ]]; then
            printf ',{"Type":"bind","Source":"/data/endpoint-sentinel/geoip/City.mmdb","Destination":"/etc/endpoint-sentinel/City.mmdb","RW":%s}' "${MOCK_GEOIP_LIVE_RW:-false}"
        fi
        echo ']'
        ;;
      '{{json .Config.Env}}')
        watchdog='mock$example${LOOKUP}$$'
        if [[ "${MOCK_CREDENTIAL_DRIFT:-0}" == 1 ]] ||
           [[ "${MOCK_POST_UP_DRIFT:-0}" == 1 && -f "$MOCK_DEPLOY_DIR/live-image" && $(cat "$MOCK_DEPLOY_DIR/live-image") == "$MOCK_TARGET" ]]; then
          watchdog='changed$example'
        fi
        printf '["DB_HOST=endpoint-postgres","DB_NAME=endpoint_sentinel","DB_PORT=5432","DB_USER=endpoint_app","WG_PASSWORD=%s","AUXILIARY_SETTING=preserve","ENDPOINT_SENTINEL_BACKEND_VERSION=previous","WINDOWS_AGENT_UPDATES_ENABLED=%s"]\n' "$watchdog" "${MOCK_WINDOWS_UPDATES:-false}"
        ;;
      *'{{json .Mounts}}'*) echo 'unchanged database id, mount and network' ;;
      *) exit 91 ;;
    esac
    ;;
  'network inspect'|'tag sha256:0123456789abcdef') ;;
  'image inspect')
    case "${4:-}" in
      '{{.Id}}') echo 'sha256:0123456789abcdef' ;;
      '{{json .Config.Env}}') echo '["ENDPOINT_SENTINEL_BACKEND_VERSION=previous","AUXILIARY_SETTING=preserve"]' ;;
      *) echo "$MOCK_PREVIOUS" ;;
    esac
    ;;
  'compose --project-directory')
    shift 7
    while [[ "${1:-}" == --file ]]; do shift 2; done
    case "$1 $2" in
      'config --services')
        echo endpoint-sentinel
        if [[ "${MOCK_EXTRA_SERVICE:-0}" == 1 ]]; then echo endpoint-postgres; fi
        ;;
      'config --format')
        "${DEPLOY_FIXTURE_PYTHON:-python3}" -c '
import json, os, sys
spec = json.load(sys.stdin)
if os.environ.get("MOCK_GEOIP") == "1":
    app = spec["services"]["endpoint-sentinel"]
    app["environment"]["GEOIP_CITY_DATABASE"] = "/etc/endpoint-sentinel/City.mmdb"
    app["volumes"].append({
        "type": "bind", "source": os.environ.get("MOCK_GEOIP_SOURCE", "/data/endpoint-sentinel/geoip/City.mmdb"),
        "target": "/etc/endpoint-sentinel/City.mmdb",
        "read_only": os.environ.get("MOCK_GEOIP_CONFIG_RW") != "true", "bind": {"create_host_path": False},
    })
json.dump(spec, sys.stdout)
' <<'JSON'
{"services":{"endpoint-sentinel":{"container_name":"endpoint-sentinel","environment":{"DB_HOST":"endpoint-postgres","DB_NAME":"endpoint_sentinel","DB_PORT":"5432","DB_USER":"endpoint_app","WG_PASSWORD":"mock$$example$${LOOKUP}$$$$","AUXILIARY_SETTING":"preserve"},"ports":[{"published":"8001","target":8001,"host_ip":"127.0.0.1"}],"volumes":[{"type":"volume","source":"endpoint_reports","target":"/app/Backend/Reports"},{"type":"volume","source":"endpoint_static","target":"/app/Backend/staticfiles"}],"networks":{"endpoint-network":{}}}},"networks":{"endpoint-network":{"external":true,"name":"deployment_endpoint-network"}},"volumes":{"endpoint_reports":{"name":"endpoint_reports"},"endpoint_static":{"name":"endpoint_static"}}}
JSON
        ;;
      'pull endpoint-sentinel') ;;
      'run --rm')
        if [[ "${!#}" == *'json.dumps(dict(os.environ))'* ]]; then
            [[ "${MOCK_ENV_PROBE_FAIL:-0}" == 0 ]] || exit 94
            auxiliary=preserve
            if [[ "${MOCK_TARGET_ENV_DRIFT:-0}" == 1 && "$ENDPOINT_IMAGE" == "$MOCK_TARGET" ]]; then
                auxiliary=wrong
            fi
            printf '{"DB_HOST":"endpoint-postgres","DB_NAME":"endpoint_sentinel","DB_PORT":"5432","DB_USER":"endpoint_app","WG_PASSWORD":"mock$example${LOOKUP}$$","AUXILIARY_SETTING":"%s","ENDPOINT_SENTINEL_BACKEND_VERSION":"candidate","WINDOWS_AGENT_UPDATES_ENABLED":"%s"}\n' "$auxiliary" "${MOCK_PROBE_WINDOWS_UPDATES:-${MOCK_WINDOWS_UPDATES:-false}}"
        elif [[ "${!#}" == --help && "${MOCK_NO_ROLLBACK_PROBE:-0}" == 0 ]]; then
            echo 'usage: verify_runtime [--http]'
        fi
        ;;
      'up -d')
        [[ "$*" == *'--no-deps --no-build --pull never --wait'* && "${!#}" == endpoint-sentinel ]]
        [[ "${MOCK_FAIL_CANDIDATE:-0}" == 0 || "$ENDPOINT_IMAGE" == "$MOCK_PREVIOUS" ]]
        printf '%s\n' "$ENDPOINT_IMAGE" > "$MOCK_DEPLOY_DIR/live-image"
        ;;
      *) exit 92 ;;
    esac
    ;;
  *) exit 93 ;;
esac
SHIM
chmod +x "$scratch/docker" "$scratch/flock" "$scratch/curl"

python3() { command "${DEPLOY_FIXTURE_PYTHON:-python3}" "$@"; }
export -f python3

bash "$scratch/runner" deploy "$MOCK_TARGET"
[[ "$(cat "$scratch/.previous-app-image")" == "$MOCK_PREVIOUS" ]]
grep -Fq "$MOCK_TARGET compose" "$scratch/calls"

: > "$scratch/calls"
if MOCK_LOCKED=1 bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
[[ ! -s "$scratch/calls" ]]

if MOCK_EXTRA_SERVICE=1 bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
if grep -Eq ' (up|run|pull) ' "$scratch/calls"; then exit 1; fi

: > "$scratch/calls"
if MOCK_CREDENTIAL_DRIFT=1 bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
if grep -Eq ' (up|pull) ' "$scratch/calls"; then exit 1; fi

: > "$scratch/calls"
if MOCK_ENV_PROBE_FAIL=1 bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
if grep -Eq ' (up|pull) ' "$scratch/calls"; then exit 1; fi

: > "$scratch/calls"
if MOCK_TARGET_ENV_DRIFT=1 bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
if grep -Eq ' up ' "$scratch/calls"; then exit 1; fi

: > "$scratch/calls"
if MOCK_NO_ROLLBACK_PROBE=1 bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
if grep -Eq ' (up|pull) ' "$scratch/calls"; then exit 1; fi

: > "$scratch/calls"
if MOCK_FAIL_CANDIDATE=1 bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
grep -Eq "^$MOCK_TARGET compose .* up -d " "$scratch/calls"
grep -Eq "^$MOCK_PREVIOUS compose .* up -d " "$scratch/calls"

: > "$scratch/calls"
if MOCK_BAD_HTTPS=1 bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
grep -Eq "^$MOCK_TARGET compose .* up -d " "$scratch/calls"
grep -Eq "^$MOCK_PREVIOUS compose .* up -d " "$scratch/calls"

: > "$scratch/calls"
if MOCK_POST_UP_DRIFT=1 bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
grep -Eq "^$MOCK_TARGET compose .* up -d " "$scratch/calls"
grep -Eq "^$MOCK_PREVIOUS compose .* up -d " "$scratch/calls"

MOCK_WINDOWS_UPDATES=true bash "$scratch/runner" deploy "$MOCK_TARGET"
: > "$scratch/calls"
if MOCK_WINDOWS_UPDATES=true MOCK_PROBE_WINDOWS_UPDATES=false bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
if grep -Eq ' up ' "$scratch/calls"; then exit 1; fi

bash "$scratch/runner" rollback "$MOCK_PREVIOUS"

MOCK_GEOIP=1 bash "$scratch/runner" deploy "$MOCK_TARGET"
for override in MOCK_GEOIP_SOURCE=/etc/passwd MOCK_GEOIP_CONFIG_RW=true MOCK_GEOIP_LIVE_RW=true; do
    : > "$scratch/calls"
    if env MOCK_GEOIP=1 "$override" bash "$scratch/runner" deploy "$MOCK_TARGET"; then exit 1; fi
    if grep -Eq ' (up|run|pull) ' "$scratch/calls"; then exit 1; fi
done
echo 'Application-only deployment, lock, database exclusion and readiness rollback verified with mocked Docker'
