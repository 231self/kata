#!/bin/sh
set -eu
: "${KATA_TEST_POSTGRES_URL:?Set KATA_TEST_POSTGRES_URL to a separate disposable PostgreSQL database}"
python3 - <<'PY'
import os, re
if not re.fullmatch(r"postgres(?:ql)?://[^/?#\s]+/kata_test_[a-zA-Z0-9_]+", os.environ["KATA_TEST_POSTGRES_URL"]):
    raise SystemExit("Use an explicit disposable kata_test_* PostgreSQL URL without query parameters")
PY
case "$KATA_TEST_POSTGRES_URL" in postgres://*|postgresql://*) ;; *) echo 'KATA_TEST_POSTGRES_URL must be a PostgreSQL URL' >&2; exit 2;; esac
case "${KATA_TEST_POSTGRES_URL##*/}" in *[!a-zA-Z0-9_]*|kata_test_) exit 2;; kata_test_*) ;; *) echo 'Use a disposable kata_test_* database' >&2; exit 2;; esac
export DB_CONNECTION=postgres DATABASE_URL="$KATA_TEST_POSTGRES_URL" APP_ENV=testing
CONFIG=.cargo/config.toml
if [ -f /opt/laravel-rust/cargo-config.toml ]; then CONFIG=/opt/laravel-rust/cargo-config.toml; fi
RUSTUP_TOOLCHAIN=1.100.1 cargo --config "$CONFIG" test --locked --offline
RUSTUP_TOOLCHAIN=1.100.1 cargo --config "$CONFIG" build --locked --offline
python3 contracts/delivery.py "${CARGO_TARGET_DIR:-target}/debug/kata-laravel-rust"
