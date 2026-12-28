#!/bin/sh
set -eu
cd "$(dirname "$0")/../../.."
expected="81be2637916897c8e26db09827365ab64102bc61648ff520be01afd0fc80b21b"
actual="$(sha256sum tests/e2e/contracts/openspec_discovery_contract.py | cut -d' ' -f1)"
if [ "$actual" != "$expected" ]; then
  echo "The pinned OpenSpec contract script changed." >&2
  exit 1
fi
cp -R /opt/laravel-rust-deps/node_modules .
npm run build
RUSTUP_TOOLCHAIN=1.100.1 CARGO_TARGET_DIR="$HOME/target" \
  cargo --config /opt/laravel-rust/cargo-config.toml build --offline --locked
python3 tests/e2e/contracts/openspec_discovery_contract.py "$HOME/target/debug/kata"
