#!/bin/sh
set -eu
cd "$(dirname "$0")/../../.."
export RUSTUP_TOOLCHAIN=1.100.1 CARGO_TARGET_DIR="$HOME/target" CARGO_INCREMENTAL=0
export KATA_RUST_BINARY="$CARGO_TARGET_DIR/debug/kata"
unset KATA_TEST_POSTGRES_URL
cp -R /opt/laravel-rust-deps/node_modules .
npm run build
cargo --config /opt/laravel-rust/cargo-config.toml build --offline --locked
python3 tests/e2e/contracts/delivery.py "$KATA_RUST_BINARY"
python3 tests/e2e/contracts/decision.py "$KATA_RUST_BINARY" ../workflows/feature.yaml
python3 tests/e2e/contracts/demo.py "$KATA_RUST_BINARY" ../workflows/demo.yaml
python3 tests/e2e/contracts/bugfix.py "$KATA_RUST_BINARY" ../workflows/bugfix.yaml
python3 tests/e2e/contracts/history.py "$KATA_RUST_BINARY"
report="$(mktemp)"
trap 'rm -f "$report"' EXIT
node_modules/.bin/playwright test tests/browser/smoke.spec.ts --forbid-only --reporter=json >"$report"
python3 - "$report" <<'PY'
import json
import sys

with open(sys.argv[1]) as source:
    stats = json.load(source)["stats"]
if stats["expected"] < 1 or any(stats[key] for key in ("skipped", "unexpected", "flaky")):
    raise SystemExit(f"Browser verification incomplete: {stats}")
print("Dashboard browser checks passed:", stats["expected"])
PY
