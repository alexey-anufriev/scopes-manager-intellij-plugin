#!/usr/bin/env bash
set -euo pipefail

if [[ $# -eq 0 ]]; then
  echo "Usage: run-gradle-isolated <gradle-task> [gradle args...]" >&2
  exit 2
fi

if [[ ! -d /source ]]; then
  echo "Expected repository mounted read-only at /source." >&2
  exit 2
fi

export HOME=/home/tester
export XDG_CONFIG_HOME="${HOME}/.config"
export XDG_CACHE_HOME="${HOME}/.cache"
export XDG_DATA_HOME="${HOME}/.local/share"
export XDG_STATE_HOME="${HOME}/.local/state"
export GRADLE_USER_HOME="${HOME}/.gradle"
export GDK_BACKEND=x11
export XDG_SESSION_TYPE=x11
export WAYLAND_DISPLAY=

mkdir -p "${XDG_CONFIG_HOME}" "${XDG_CACHE_HOME}" "${XDG_DATA_HOME}" "${XDG_STATE_HOME}" "${GRADLE_USER_HOME}" /work

rsync -a --delete \
  --exclude='/.gradle/' \
  --exclude='/.idea/' \
  --exclude='/.intellijPlatform/' \
  --exclude='/.kotlin/' \
  --exclude='/allure-results/' \
  --exclude='/build/' \
  --exclude='/out/' \
  /source/ /work/

cd /work

timeout_value="${INTEGRATION_TEST_TIMEOUT:-30m}"
artifacts_dir="/artifacts"

clean_test_artifacts() {
  if [[ ! -d "${artifacts_dir}" ]]; then
    return
  fi

  echo "[isolated-test] Cleaning test artifacts in ${artifacts_dir}"
  find "${artifacts_dir}" -mindepth 1 -exec chmod u+rwX {} + 2>/dev/null || true
  find "${artifacts_dir}" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
}

copy_test_artifacts() {
  if [[ ! -d "${artifacts_dir}" ]]; then
    return
  fi

  echo "[isolated-test] Copying test artifacts to ${artifacts_dir}"
  mkdir -p "${artifacts_dir}"

  for path in build/test-results build/reports/tests out/ide-tests/tests; do
    if [[ -e "${path}" ]]; then
      target="${artifacts_dir}/${path}"
      rm -rf "${target}"
      mkdir -p "$(dirname "${target}")"
      cp -a "${path}" "${target}"
      chmod -R a+rwX "${target}"
      echo "[isolated-test] Copied ${path}"
    else
      echo "[isolated-test] No ${path} found"
    fi
  done
}

clean_test_artifacts

if [[ -f /gradle-cache.tar ]]; then
  restored_home="$(mktemp -d "$HOME/gradle-cache.XXXXXX")"
  if tar -xf /gradle-cache.tar -C "$restored_home" caches/modules-2 wrapper/dists; then
    export GRADLE_USER_HOME="$restored_home"
    echo "[isolated-test] Restored Gradle dependencies and wrapper distribution."
  else
    echo "[isolated-test] Could not restore the Gradle cache. Using a fresh Gradle home." >&2
  fi
fi

set +e
timeout --foreground "${timeout_value}" xvfb-run -a ./gradlew "$@" --stacktrace --info --no-daemon --rerun-tasks
status=$?
set -e

copy_test_artifacts

if [[ "$status" -eq 0 && "${EXPORT_GRADLE_CACHE:-false}" == "true" ]]; then
  # Cache Maven modules and the Wrapper installation, leaving IDE installers behind.
  if ! tar -cf "$artifacts_dir/.gradle-cache.tar" -C "$GRADLE_USER_HOME" \
    --exclude='*.lock' --exclude='*.lck' --exclude='*.part' --exclude=gc.properties \
    --exclude='caches/modules-2/files-2.1/*.tar.gz' --exclude='caches/modules-2/files-2.1/*.zip' \
    caches/modules-2 wrapper/dists; then
    rm -f "$artifacts_dir/.gradle-cache.tar"
    echo "[isolated-test] Could not export the Gradle cache." >&2
  fi
fi

exit "${status}"
