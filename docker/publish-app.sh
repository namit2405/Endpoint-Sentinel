#!/usr/bin/env bash
set -euo pipefail

registry=ghcr.io/namit2405/endpoint-sentinel-production
[[ "${BASELINE_IMAGE:-}" =~ ^ghcr\.io/namit2405/[a-z0-9][a-z0-9._-]*@sha256:[0-9a-f]{64}$ ]] ||
    { echo 'Configure the approved signed Windows baseline by GHCR digest.' >&2; exit 2; }
[[ "${BASELINE_CATALOG_SHA256:-}" =~ ^[0-9a-f]{64}$ && "${BASELINE_BOOTSTRAP_SHA256:-}" =~ ^[0-9a-f]{64}$ ]] ||
    { echo 'Configure the approved Windows baseline catalog and bootstrap hashes.' >&2; exit 2; }
[[ "${GITHUB_SHA:-}" =~ ^[0-9a-f]{40}$ && "${GITHUB_RUN_ID:-}" =~ ^[0-9]+$ && "${GITHUB_RUN_ATTEMPT:-}" =~ ^[0-9]+$ ]] ||
    { echo 'GitHub release metadata is missing.' >&2; exit 2; }
[[ "$(git rev-parse HEAD)" == "$GITHUB_SHA" ]] || { echo 'Checkout does not match the tested commit.' >&2; exit 2; }

printf '%s' "$GH_TOKEN" | docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin
trap 'docker logout ghcr.io >/dev/null' EXIT
docker pull --platform linux/amd64 "$BASELINE_IMAGE"

release_tag="$registry:sha-$GITHUB_SHA-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
candidate="endpoint-sentinel:build-$GITHUB_SHA"
docker build --platform linux/amd64 --build-arg VITE_API_BASE_URL= \
    --build-arg "FRONTEND_VERSION=$GITHUB_SHA" --build-arg "BACKEND_VERSION=$GITHUB_SHA" \
    --label "org.opencontainers.image.source=https://github.com/$GITHUB_REPOSITORY" \
    --label "org.opencontainers.image.revision=$GITHUB_SHA" --tag "$candidate" .
docker build --platform linux/amd64 --file docker/Dockerfile.windows-compat \
    --build-arg "BASELINE_IMAGE=$BASELINE_IMAGE" --build-arg "CANDIDATE_IMAGE=$candidate" \
    --build-arg "BASELINE_CATALOG_SHA256=$BASELINE_CATALOG_SHA256" \
    --build-arg "BASELINE_BOOTSTRAP_SHA256=$BASELINE_BOOTSTRAP_SHA256" --tag "$release_tag" .

bash docker/smoke-release-image.sh "$release_tag"
docker push "$release_tag"
image=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$release_tag" |
    awk -v prefix="$registry@sha256:" 'index($0, prefix) == 1 { print; exit }')
[[ "$image" =~ ^ghcr\.io/namit2405/endpoint-sentinel-production@sha256:[0-9a-f]{64}$ ]] ||
    { echo 'Registry digest could not be verified.' >&2; exit 1; }
printf 'image=%s\n' "$image" >> "$GITHUB_OUTPUT"
