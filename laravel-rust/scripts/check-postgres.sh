#!/bin/sh
set -eu
: "${KATA_TEST_POSTGRES_URL:?Set KATA_TEST_POSTGRES_URL to a separate disposable PostgreSQL database}"
case "$KATA_TEST_POSTGRES_URL" in postgres://*|postgresql://*) ;; *) echo 'KATA_TEST_POSTGRES_URL must be a PostgreSQL URL' >&2; exit 2;; esac
export DB_CONNECTION=postgres DATABASE_URL="$KATA_TEST_POSTGRES_URL" APP_ENV=testing
CONFIG=.cargo/config.toml
if [ -f /opt/laravel-rust/cargo-config.toml ]; then CONFIG=/opt/laravel-rust/cargo-config.toml; fi
RUSTUP_TOOLCHAIN=1.100.1 cargo --config "$CONFIG" test --locked --offline
