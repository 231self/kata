#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
: "${KATA_RUST_BINARY:?Set an absolute path to the compiled kata-laravel-rust binary}"
: "${SDLC_FEATURE_PROJECTS:?Set the absolute project registry path}"
: "${KATA_DISCOVERY_CONFIG:?Set the absolute discovery configuration path}"
: "${DATABASE_URL:?Set the migrated database URL}"
: "${DB_CONNECTION:?Choose sqlite or postgres}"
: "${APP_KEY:?Set the Laravel application key}"
if [ -n "${KATA_OPERATOR_AUTH_SHA256-}" ]; then
  test "${#KATA_OPERATOR_AUTH_SHA256}" -eq 64
  case "$KATA_OPERATOR_AUTH_SHA256" in *[!0-9a-f]*) exit 2;; esac
elif [ "${KATA_LOCAL_NO_AUTH-}" != "true" ]; then
  echo "Configure KATA_OPERATOR_AUTH_SHA256 or set KATA_LOCAL_NO_AUTH=true for a loopback-only local server" >&2
  exit 2
fi
: "${KATA_SCRATCH_ROOT:?Set an absolute scratch directory shared with Docker}"
test -d "$KATA_SCRATCH_ROOT"
test -w "$KATA_SCRATCH_ROOT"
test -x "$KATA_RUST_BINARY"
test -f public/build/manifest.json
test -r "$SDLC_FEATURE_PROJECTS"
test -r "$KATA_DISCOVERY_CONFIG"
export QUEUE_CONNECTION=database WORKFLOW_STORE=database INERTIA_SSR=false APP_DEBUG=false
export APP_ENV=production
export SDLC_ALLOWED_HOSTS="${SDLC_ALLOWED_HOSTS-127.0.0.1,localhost,[::1]}"
export OTEL_SDK_DISABLED="${OTEL_SDK_DISABLED:-true}"
"$KATA_RUST_BINARY" queue:work --sleep=1 &
worker=$!
"$KATA_RUST_BINARY" &
server=$!
stop() {
  trap - EXIT HUP INT TERM
  kill "$worker" "$server" 2>/dev/null || :
  wait "$worker" || :
  wait "$server" || :
}
trap stop EXIT HUP INT TERM
while kill -0 "$worker" 2>/dev/null && kill -0 "$server" 2>/dev/null; do
  sleep 1
done
exit 1
