#!/usr/bin/env bash
set -euo pipefail

source_dir=$(cd -- "$(dirname -- "$0")" && pwd)
cd "$source_dir/.."
scratch=$(mktemp -d)
trap 'rm -f -- "$scratch/docker" "$scratch/git" "$scratch/calls" "$scratch/output"; rmdir -- "$scratch"' EXIT
export MOCK_DIR="$scratch" PATH="$scratch:$PATH" GITHUB_OUTPUT="$scratch/output"
printf -v GITHUB_SHA 'a%.0s' {1..40}; export GITHUB_SHA
printf -v digest 'b%.0s' {1..64}
export BASELINE_IMAGE="ghcr.io/namit2405/endpoint-sentinel-windows-baseline@sha256:$digest"
export BASELINE_CATALOG_SHA256="$digest" BASELINE_BOOTSTRAP_SHA256="$digest"
export GITHUB_RUN_ID=123 GITHUB_RUN_ATTEMPT=1 GITHUB_ACTOR=fixture GITHUB_REPOSITORY=namit2405/Endpoint-Sentinel
export GH_TOKEN=synthetic-fixture-token
export MOCK_PUSHED="ghcr.io/namit2405/endpoint-sentinel-production@sha256:$digest"

cat > "$scratch/git" <<'SHIM'
#!/usr/bin/env bash
[[ "$*" == 'rev-parse HEAD' ]]
printf '%s\n' "${MOCK_CHECKOUT:-$GITHUB_SHA}"
SHIM
cat > "$scratch/docker" <<'SHIM'
#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> "$MOCK_DIR/calls"
case "$1" in
    login) read -r -d '' token || [[ "$token" == "$GH_TOKEN" ]] ;;
    pull) [[ "${!#}" == "$BASELINE_IMAGE" ]] ;;
    build)
        if [[ "$*" == *docker/Dockerfile.windows-compat* ]]; then
            [[ "${MOCK_BAD_BASELINE:-0}" == 0 && "$*" == *"BASELINE_CATALOG_SHA256=$BASELINE_CATALOG_SHA256"* ]]
        fi
        ;;
    push) [[ "$2" == "ghcr.io/namit2405/endpoint-sentinel-production:sha-$GITHUB_SHA-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" ]] ;;
    network|run|exec|rm) ;;
    image) printf '%s\n' "${MOCK_REGISTRY_DIGEST:-$MOCK_PUSHED}" ;;
    logout) ;;
    *) exit 99 ;;
esac
SHIM
chmod +x "$scratch/docker" "$scratch/git"

bash "$source_dir/publish-app.sh"
grep -Fxq "image=$MOCK_PUSHED" "$GITHUB_OUTPUT"
grep -q '^pull --platform linux/amd64 ' "$scratch/calls"
grep -q '^build .*docker/Dockerfile.windows-compat ' "$scratch/calls"
grep -q '^network create --internal ' "$scratch/calls"
grep -q '^exec .*verify_runtime --http' "$scratch/calls"
grep -q '^push ' "$scratch/calls"

: > "$scratch/calls"
if BASELINE_IMAGE=mutable-tag bash "$source_dir/publish-app.sh"; then exit 1; fi
if MOCK_CHECKOUT=wrong bash "$source_dir/publish-app.sh"; then exit 1; fi
[[ ! -s "$scratch/calls" ]]

if MOCK_BAD_BASELINE=1 bash "$source_dir/publish-app.sh"; then exit 1; fi
if grep -q '^push ' "$scratch/calls"; then exit 1; fi

: > "$GITHUB_OUTPUT"
if MOCK_REGISTRY_DIGEST=unverified bash "$source_dir/publish-app.sh"; then exit 1; fi
[[ ! -s "$GITHUB_OUTPUT" ]]
echo 'Verified tested source, signed baseline build gate, unique publication tag and immutable digest handoff with mocked Docker'
