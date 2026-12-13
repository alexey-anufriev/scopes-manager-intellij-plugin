#!/usr/bin/env bash
set -euo pipefail

log_file="$1"
shift
mkdir -p "$(dirname "$log_file")"

set +e
"$@" 2>&1 | tee "$log_file"
result=("${PIPESTATUS[@]}")
set -e

if (( result[1] != 0 )); then
  exit "${result[1]}"
fi
if (( result[0] == 0 )); then
  exit 0
fi
if [[ "${DEFER_MAVEN_CENTRAL_429:-false}" == "true" ]] &&
   python3 "$(dirname "$0")/nightly_maven_central.py" classify "$log_file"; then
  echo 'maven_central_429=true' >> "$GITHUB_OUTPUT"
  exit 0
fi
exit "${result[0]}"
