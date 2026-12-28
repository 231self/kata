#!/bin/sh
set -eu
cd "$(dirname "$0")/../../.."
expected="137b40a059d9aafe661395b7b56dc57344faddf1f315d195f9d90a15c0237bf6"
actual="$(sha256sum tests/e2e/contracts/discovery_config_contract.py | cut -d' ' -f1)"
if [ "$actual" != "$expected" ]; then
  echo "The pinned discovery contract script changed." >&2
  exit 1
fi
cp -R /opt/laravel-rust-deps/node_modules .
npm run build
RUSTUP_TOOLCHAIN=1.100.1 CARGO_TARGET_DIR="$HOME/target" \
  cargo --config /opt/laravel-rust/cargo-config.toml build --offline --locked
python3 tests/e2e/contracts/discovery_config_contract.py "$HOME/target/debug/kata"
