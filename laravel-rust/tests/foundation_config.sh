#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
grep -q '^name = "kata-laravel-rust"' Cargo.toml
grep -q 'dtolnay/rust-toolchain@1.100.1' .github/workflows/ci.yml
grep -q 'DB_CONNECTION: sqlite' .github/workflows/ci.yml
! grep -qi 'postgres' .github/workflows/ci.yml
grep -q 'npm ci --ignore-scripts' .github/workflows/ci.yml
grep -q 'cargo fetch --locked' .github/workflows/ci.yml
grep -q 'actions/cache@v4' .github/workflows/ci.yml
grep -q 'mktemp' scripts/check-offline.sh
grep -q 'DATABASE_URL="sqlite:${DB_FILE}"' scripts/check-offline.sh
grep -q 'CARGO_NET_OFFLINE=true' scripts/check-offline.sh
grep -q 'cp -R /opt/laravel-rust-deps/node_modules node_modules' scripts/check-offline.sh
grep -q 'UNIX_EPOCH' src/testing.rs
! grep -q 'TEST_DATABASE_SEQUENCE' src/testing.rs
grep -q 'fresh, uniquely named file-backed SQLite database' README.foundation.md
test -f tests/workflow.rs
test -f database/migrations/0001_01_01_000004_create_workflow_tables.rs
