#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat >&2 <<'EOF'
Usage: scripts/run-isolated-integration-test.sh <gradle-task> [gradle args...]

Runs a Gradle integration test task in a disposable container.

The repository is mounted read-only, copied into an internal /work directory,
and host IDE state such as JetBrains Toolbox settings, license files, build outputs,
and IDE test caches are not mounted into the test run.

Environment:
  INTEGRATION_TEST_IMAGE     Image tag to build/use. Default: scopes-manager-integration-tests:latest
  INTEGRATION_TEST_TIMEOUT   Timeout passed to timeout(1). Default: 30m
  INTEGRATION_TEST_GRADLE_CACHE_FILE
                             Optional path to a Gradle dependency and wrapper archive.
  INTEGRATION_TEST_GRADLE_CACHE_WRITE
                             Set to true to export the archive after a successful run.
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

if [[ $# -eq 0 ]]; then
  usage
  exit 2
fi

repo_root="$(git rev-parse --show-toplevel)"

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is required but was not found on PATH." >&2
  exit 1
fi

image="${INTEGRATION_TEST_IMAGE:-scopes-manager-integration-tests:latest}"
timeout_value="${INTEGRATION_TEST_TIMEOUT:-30m}"
artifacts_dir="${repo_root}/.ci/container-test-results"

docker build \
  -f "${repo_root}/docker/integration-tests.Dockerfile" \
  -t "${image}" \
  "${repo_root}"

mkdir -p "${artifacts_dir}"
chmod 0777 "${artifacts_dir}"

docker_args=(
  --rm
  --init
  -e "INTEGRATION_TEST_TIMEOUT=${timeout_value}"
  -v "${repo_root}:/source:ro"
  -v "${artifacts_dir}:/artifacts"
)

gradle_cache="${INTEGRATION_TEST_GRADLE_CACHE_FILE:-}"
if [[ -f "$gradle_cache" ]]; then
  docker_args+=(--mount "type=bind,source=$(realpath -- "$gradle_cache"),target=/gradle-cache.tar,readonly")
fi

if [[ -z "$gradle_cache" || "${INTEGRATION_TEST_GRADLE_CACHE_WRITE:-false}" != "true" ]]; then
  exec docker run "${docker_args[@]}" "$image" "$@"
fi

docker run "${docker_args[@]}" -e EXPORT_GRADLE_CACHE=true "$image" "$@"
exported_cache="$artifacts_dir/.gradle-cache.tar"
if [[ -f "$exported_cache" ]]; then
  if ! mv -- "$exported_cache" "$gradle_cache"; then
    echo "[isolated-test] Could not collect the Gradle cache archive." >&2
  fi
fi
