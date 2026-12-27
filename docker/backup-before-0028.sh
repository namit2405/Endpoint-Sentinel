#!/usr/bin/env bash
# Run on SA-WEBSERVER01. Create a fresh backup and validate it without changing production PostgreSQL.
set -euo pipefail
umask 077

[[ "$(hostname -s | tr '[:upper:]' '[:lower:]')" == sa-webserver01 ]] || { echo 'Wrong host.' >&2; exit 2; }
db=endpoint-postgres
app=endpoint-sentinel
exec 9>/data/endpoint-sentinel/deployment/.application-release.lock
flock -n 9 || { echo 'Another application release is in progress.' >&2; exit 1; }
db_identity() {
    docker inspect --format '{{.Id}} {{.State.StartedAt}} {{.State.Running}} {{json .Mounts}} {{json .NetworkSettings.Networks}}' "$db"
}
before=$(db_identity)
app_before=$(docker inspect --format '{{.Id}} {{.Image}}' "$app")
docker inspect --format '{{.State.Running}}' "$db" | grep -qx true
docker inspect --format '{{range .Mounts}}{{println .Source}}{{end}}' "$db" | grep -Fxq /data/endpoint-sentinel/postgres
docker inspect --format '{{json .NetworkSettings.Networks}}' "$db" | grep -Fq '"deployment_endpoint-network"'
if docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$app" |
    grep -Eiq '^WINDOWS_AGENT_UPDATES_ENABLED=(true|1|yes|on)$'; then
    echo 'Windows automatic agent updates are enabled; review the production configuration.' >&2
    exit 1
fi

psql_source=(docker exec "$db" psql -X -qAt -w -v ON_ERROR_STOP=1 -U endpoint_admin -d endpoint_sentinel)
baseline=$("${psql_source[@]}" -c "SELECT name FROM django_migrations WHERE app='dashboard' ORDER BY id DESC LIMIT 1")
release=${BACKUP_RELEASE:-0028}
case "$release" in
    0028) expected_baseline=0027_endpoint_measurement_freshness ;;
    0029) expected_baseline=0028_windows_agent_updates ;;
    0030) expected_baseline=0029_windows_deployment_grants ;;
    0031) expected_baseline=0030_windows_deployment_batches ;;
    *) echo 'Invalid approved backup target.' >&2; exit 2 ;;
esac
[[ "$baseline" == "$expected_baseline" ]] || { echo "Expected dashboard migration $expected_baseline." >&2; exit 2; }
db_bytes=$("${psql_source[@]}" -c 'SELECT pg_database_size(current_database())')
[[ "$db_bytes" =~ ^[0-9]+$ ]] || exit 2

dir=/data/endpoint-sentinel/backups
mkdir -p -- "$dir"
[[ "$(realpath -e -- "$dir")" == "$dir" && "$(stat -c %a -- "$dir")" =~ ^7[05]0$ ]] ||
    { echo 'Backup directory must be a protected directory outside the database mount.' >&2; exit 2; }
free_disk=$(df -PB1 "$dir" | awk 'NR == 2 {print $4}')
free_mem=$(awk '/^MemAvailable:/ {print $2 * 1024}' /proc/meminfo)
awk -v bytes="$db_bytes" -v disk="$free_disk" -v mem="$free_mem" \
    'BEGIN {exit !(disk > bytes * 2 && mem > (bytes * 3 + 268435456))}' ||
    { echo 'Insufficient disk or memory for a dump and isolated tmpfs restore.' >&2; exit 2; }

archive=$(mktemp "$dir/endpoint_sentinel-pre-${release}.XXXXXXXX.dump")
filename=${archive##*/}
restore="endpoint-pre${release}-restore-${filename%.dump}"
owner_purpose="pre${release}-backup-verify"
owner_label="com.endpoint-sentinel.purpose=$owner_purpose"
restore_created=false
cleanup() {
    if [[ "$restore_created" == true ]] &&
        [[ "$(docker inspect --format '{{index .Config.Labels "com.endpoint-sentinel.purpose"}}' "$restore")" == "$owner_purpose" ]]; then
        docker rm -f "$restore" >/dev/null
    fi
}
trap cleanup EXIT

identity_sql="SELECT 'device', id::text, lower(mac_address), coalesce(company_id::text,'') FROM dashboard_endpointdevice
UNION ALL SELECT 'activation', id::text, lower(mac_address), license_id::text || ':' || coalesce(endpoint_device_id::text,'') || ':' || (deactivated_at IS NULL)::text FROM dashboard_licensedevicerecord
ORDER BY 1, 2;"
counts_sql='SELECT (SELECT count(*) FROM dashboard_endpointdevice), (SELECT count(*) FROM dashboard_endpointstatus), (SELECT count(*) FROM dashboard_endpointreport);'
identity_before=$("${psql_source[@]}" -c "$identity_sql" | sha256sum | cut -d ' ' -f1)
counts_before=$("${psql_source[@]}" -c "$counts_sql")
docker exec "$db" pg_dump -w -Fc -U endpoint_admin -d endpoint_sentinel > "$archive"
[[ -s "$archive" ]]
docker exec -i "$db" pg_restore --list < "$archive" > "$archive.toc"
[[ -s "$archive.toc" ]]

db_image=$(docker inspect --format '{{.Image}}' "$db")
docker run --detach --pull never --network none --name "$restore" --label "$owner_label" \
    --tmpfs /var/lib/postgresql/data -e POSTGRES_USER=restore_admin -e POSTGRES_DB=restore_verify \
    -e "POSTGRES_PASSWORD=$(openssl rand -hex 24)" "$db_image" >/dev/null
restore_created=true
[[ "$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$restore")" == none ]]
for attempt in {1..30}; do
    if docker exec "$restore" pg_isready -h 127.0.0.1 -U restore_admin -d restore_verify >/dev/null; then break; fi
    if [[ "$attempt" == 30 ]]; then echo 'Isolated restore database did not start.' >&2; exit 1; fi
    sleep 2
done
if ! docker exec -i "$restore" pg_restore --exit-on-error --no-owner --no-acl -U restore_admin -d restore_verify < "$archive" > "$archive.restore.log" 2>&1; then
    echo 'Isolated restore failed. Review the protected restore log on the server.' >&2
    exit 1
fi
psql_restore=(docker exec "$restore" psql -X -qAt -w -v ON_ERROR_STOP=1 -U restore_admin -d restore_verify)
identity_restore=$("${psql_restore[@]}" -c "$identity_sql" | sha256sum | cut -d ' ' -f1)
identity_after=$("${psql_source[@]}" -c "$identity_sql" | sha256sum | cut -d ' ' -f1)
[[ "$identity_before" == "$identity_restore" && "$identity_before" == "$identity_after" ]] ||
    { echo 'Device or license associations changed or failed to restore. Reconcile and retry.' >&2; exit 1; }
restored_baseline=$("${psql_restore[@]}" -c "SELECT name FROM django_migrations WHERE app='dashboard' ORDER BY id DESC LIMIT 1")
[[ "$restored_baseline" == "$baseline" && "$(db_identity)" == "$before" ]]
[[ "$(docker inspect --format '{{.Id}} {{.Image}}' "$app")" == "$app_before" ]]
counts_restore=$("${psql_restore[@]}" -c "$counts_sql")
counts_after=$("${psql_source[@]}" -c "$counts_sql")
awk -F '|' 'NR==1{for(i=1;i<=3;i++) low[i]=$i} NR==2{for(i=1;i<=3;i++) saved[i]=$i}
    NR==3{for(i=1;i<=3;i++) if(saved[i] < low[i] || saved[i] > $i) exit 1}' \
    <<< "$counts_before"$'\n'"$counts_restore"$'\n'"$counts_after"
sha256sum -- "$archive" > "$archive.sha256"
sha256sum --check --status -- "$archive.sha256"
if [[ "${BACKUP_PUBLIC_LOG:-false}" == true ]]; then
    printf 'Verified the retained backup checksum, full isolated restore, and record identities at migration %s.\n' "$baseline"
else
    printf 'Validated archive at migration %s. Restored device/status/report counts: %s\n' "$baseline" "$counts_restore"
    printf 'Backup retained: %s\n' "$archive"
fi
if test -x /data/endpoint-sentinel/deployment/deploy-app.sh; then
    echo 'Host deployment runner is present. Verify its checksum before enabling automatic release.'
else
    echo 'Host deployment runner must be installed before enabling automatic release.'
fi
app_image=$(docker inspect --format '{{.Image}}' "$app")
if docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$app_image" |
    grep -Eq '^ghcr\.io/namit2405/endpoint-sentinel-production@sha256:[0-9a-f]{64}$'; then
    echo 'Current application has an immutable registry rollback reference.'
else
    echo 'Current application needs an approved immutable registry rollback reference.'
fi
