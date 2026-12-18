#!/bin/sh
set -eu
: "${KATA_TEST_POSTGRES_URL:?Set KATA_TEST_POSTGRES_URL to a separate disposable PostgreSQL database}"
case "$KATA_TEST_POSTGRES_URL" in postgres://*|postgresql://*) ;; *) echo 'KATA_TEST_POSTGRES_URL must be a PostgreSQL URL' >&2; exit 2;; esac
export DB_CONNECTION=postgres DATABASE_URL="$KATA_TEST_POSTGRES_URL" APP_ENV=testing
cargo --config .cargo/config.toml test --locked
