#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
expected="5576b7cbea3acaa196b1b5c3057ab8a226e6a970399dbfd07a45dcc4bf884a82"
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
