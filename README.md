# Kata

Kata runs software delivery workflows with Laravel for Rust and an Inertia React dashboard. The HTTP server and queue worker use the same binary and database.

## Run locally

Use Rust 1.100.1 and Node 24. From `laravel-rust`, install locked dependencies and build:

```sh
npm ci --ignore-scripts
npm run build
cargo build --locked
export KATA_RUST_BINARY="$(cargo metadata --format-version 1 --no-deps | python3 -c 'import json,sys; print(json.load(sys.stdin)["target_directory"])')/debug/kata-laravel-rust"
```

Configure the [database, operator login, project registry, Pi and scratch directory](laravel-rust/CUTOVER.md#switch-and-rollback).
Set a persistent Laravel `APP_KEY`, `DB_CONNECTION=sqlite` and `DATABASE_URL=sqlite:/absolute/path/to/kata.sqlite` for a private SQLite file. Set `SERVER_HOST=127.0.0.1`, `SERVER_PORT=8080` and `APP_URL=http://127.0.0.1:8080`.

```sh
"$KATA_RUST_BINARY" migrate --force
sh scripts/serve-kata.sh
```

Open [Kata](http://127.0.0.1:8080/) and sign in. Check `/api/health` for database readiness.
See [feature delivery](docs/features.md) and [backup and recovery](laravel-rust/CUTOVER.md).

## Verify

From `laravel-rust`, provision locked dependencies, run `cargo fetch --locked` and set `CARGO_TARGET_DIR` to an absolute build directory. Run `sh scripts/check-offline.sh` for disposable SQLite tests including history migration. For browser tests, install Chromium with `npx playwright install chromium`, point `KATA_RUST_BINARY` at the resulting debug binary and run `node_modules/.bin/playwright test --forbid-only`.

Python 3.12+ supports test fixtures and legacy export. Graph tests use PyYAML. PostgreSQL checks require a [separate disposable database](laravel-rust/CUTOVER.md#verify-the-candidate).
