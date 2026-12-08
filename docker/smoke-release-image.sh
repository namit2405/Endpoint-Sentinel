#!/usr/bin/env bash
# Start the exact publishable image against disposable PostgreSQL with no external access.
set -euo pipefail

image=${1:?Provide a local release image}
suffix=$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
network="sentinel-release-test-$suffix"
database="$network-db"
app="$network-app"
docker network create --internal "$network" >/dev/null
cleanup() {
    docker rm -f "$app" "$database" >/dev/null 2>&1 || true
    docker network rm "$network" >/dev/null
}
trap cleanup EXIT

docker run -d --name "$database" --network "$network" --network-alias postgres \
    --tmpfs /var/lib/postgresql/data -e POSTGRES_DB=release_smoke -e POSTGRES_USER=release_smoke \
    -e POSTGRES_PASSWORD=synthetic-smoke-db-only postgres:17 >/dev/null
for attempt in {1..30}; do
    if docker exec "$database" pg_isready -h 127.0.0.1 -U release_smoke -d release_smoke >/dev/null; then break; fi
    if [[ "$attempt" == 30 ]]; then echo 'Temporary PostgreSQL did not start.' >&2; exit 1; fi
    sleep 2
done

container_env=(--network "$network" -e DB_ENGINE=django.db.backends.postgresql -e DB_HOST=postgres \
    -e DB_PORT=5432 -e DB_NAME=release_smoke -e DB_USER=release_smoke -e DB_PASSWORD=synthetic-smoke-db-only \
    -e SECRET_KEY=synthetic-smoke-secret-only -e HEARTBEAT_API_KEY=synthetic-smoke-heartbeat-only \
    -e AGENT_PUBLIC_ORIGIN=https://sentinel.invalid -e CSRF_TRUSTED_ORIGINS=https://sentinel.invalid \
    -e ALLOWED_HOSTS=sentinel.invalid -e DEBUG=False -e ENDPOINT_SENTINEL_PRODUCTION=false \
    -e WINDOWS_AGENT_UPDATES_ENABLED=false -e AWS_EC2_METADATA_DISABLED=true)
docker run --rm "${container_env[@]}" --entrypoint python "$image" manage.py migrate --noinput >/dev/null
docker run -d --name "$app" "${container_env[@]}" "$image" >/dev/null
for attempt in {1..30}; do
    if docker exec "$app" python manage.py verify_runtime --http >/dev/null 2>&1; then
        echo 'The exact release image passed PostgreSQL and HTTP readiness.'
        exit 0
    fi
    if [[ "$attempt" == 30 ]]; then echo 'The exact release image did not pass readiness.' >&2; exit 1; fi
    sleep 2
done
