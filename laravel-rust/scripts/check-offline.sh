#!/bin/sh
set -eu
unset DB_URL DB_DATABASE DATABASE_URL KATA_TEST_POSTGRES_URL
export CARGO_NET_OFFLINE=true DB_CONNECTION=sqlite APP_ENV=testing
# A file-backed database is isolated per run and supports durable queue/workflow state.
DB_FILE="$(mktemp "${TMPDIR:-/tmp}/kata-check-XXXXXXXX")"
trap 'rm -f "$DB_FILE"' EXIT HUP INT TERM
export DATABASE_URL="sqlite:${DB_FILE}"
unset DB_URL DB_DATABASE
# Use the locked frontend tree provided by the isolated-check image, or dependencies
# installed from the committed lockfile by the CI setup step.
if [ -d /opt/laravel-rust-deps/node_modules ]; then
  rm -rf node_modules
  cp -R /opt/laravel-rust-deps/node_modules node_modules
fi
if [ ! -x node_modules/.bin/vp ]; then
  echo "Missing locked frontend dependencies: provision node_modules from the offline dependency image/cache before running this check" >&2
  exit 2
fi
# The image provides the vendored Cargo source; hosted CI populates the standard Cargo
# cache with `cargo fetch --locked` before this check runs offline.
if [ -f /opt/laravel-rust/cargo-config.toml ]; then
  CARGO_CONFIG=/opt/laravel-rust/cargo-config.toml
else
  CARGO_CONFIG=.cargo/config.toml
fi
npm run build
cargo --config "$CARGO_CONFIG" build --locked --offline
cargo --config "$CARGO_CONFIG" test --locked --offline
python3 contracts/delivery.py "${CARGO_TARGET_DIR:-target}/debug/kata"
python3 contracts/history.py "${CARGO_TARGET_DIR:-target}/debug/kata"
python3 contracts/supervisor.py "${CARGO_TARGET_DIR:-target}/debug/kata"
