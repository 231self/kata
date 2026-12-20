#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
expected="b92d6d27a54c2bbe6595708727c211f1b4ca3c9d6a481be14e6bdccf2639be3b"
actual="$(sha256sum contracts/openspec_discovery_contract.py | cut -d' ' -f1)"
if [ "$actual" != "$expected" ]; then
  echo "The pinned OpenSpec contract script changed." >&2
  exit 1
fi
cp -R /opt/laravel-rust-deps/node_modules .
npm run build
RUSTUP_TOOLCHAIN=1.100.1 CARGO_TARGET_DIR="$HOME/target" \
  cargo --config /opt/laravel-rust/cargo-config.toml build --offline --locked
python3 contracts/openspec_discovery_contract.py "$HOME/target/debug/kata-laravel-rust"
