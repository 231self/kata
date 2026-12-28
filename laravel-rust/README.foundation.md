# Laravel Rust foundation

The official Laravel Rust 0.4.0 scaffold baseline was verified before Kata changes: offline build and SQLite starter GET `/` succeeded (`kata-starter`). The application in this directory uses Laravel Rust routing, Inertia React, Vite, migrations, queue, scheduler, broadcasting, and workflow facilities.

## Run

Provision the pinned frontend and Cargo dependencies from the approved offline dependency image/cache, then run `npm run build` and `cargo --config /opt/laravel-rust/cargo-config.toml run` from this directory. The dashboard assets and root view are embedded into the binary at compile time. Configure `.env` for the deployment database; `/api/version` is available on the same origin.

## Isolated checks

The rehearsal used `kata-check:laravel-dashboard` (image ID
`sha256:d47de31f4202e6e01fd9a6ef6b1d7adffd0c1ead566ac350466e65b6e288dc1e`).
Its `/opt/starter/Cargo.toml` pins `laravel-rust = "=0.4.0"`. The image
provides Rust and Cargo 1.100.1, Node 26.15.0, npm 12.2.3 and SQLite 3.54.1.
`kata-starter` builds the copied starter with `npm run build` and
`cargo --config /opt/laravel-rust/cargo-config.toml build --bin smoke --offline --locked`,
migrates a temporary SQLite database and checks the nonempty response
from `GET /` on loopback port 18080. The separate PostgreSQL rehearsal
used PostgreSQL 17.12.

`scripts/check-offline.sh` uses locked frontend dependencies from the isolated-check image (`/opt/laravel-rust-deps/node_modules`) or from `npm ci --ignore-scripts` against the committed lockfile in CI. Cargo uses the image vendor configuration (`/opt/laravel-rust/cargo-config.toml` and `/opt/cargo-vendor`) or the registry cache populated by CI's `cargo fetch --locked`. It copies the frontend tree into the worktree, disables Cargo networking, and builds/tests offline. Missing provisioning is an explicit prerequisite failure; it does not resolve dependencies online. The script unsets inherited database URL aliases, sets SQLite, creates a fresh, uniquely named file-backed SQLite database, and removes it on exit. Test application setup independently overrides environment database settings with a unique file-backed SQLite URL. Default checks never fall back to PostgreSQL.

PostgreSQL verification is an explicit separate opt-in: set `KATA_TEST_POSTGRES_URL` to a disposable database separate from development/production and run `scripts/check-postgres.sh`.

## Candidate contract checks

`cargo test --test workflow --locked --offline` checks the persisted
approval and resume path and uses Laravel's broadcast fake to verify one
private event after resume. `schedule:list` on the built binary lists the
hourly `inspire` command. The dashboard receives activity over HTTP event
streams, so it does not need a WebSocket server.

`tests/e2e/contracts/discovery_config_contract.py` is a fixed HTTP contract for the configured discovery slice. Its hash is pinned in Kata's `Laravel Rust discovery config contract` candidate-only check, so baseline checks still pass on the old base but every candidate must satisfy the fixture-backed routes, statuses, workspace bounds, worktree refs, and health behavior.

## Offline browser check

Kata's `Laravel Rust browser` check builds the frontend and the compiled Rust binary offline, then runs `./node_modules/.bin/playwright test tests/browser`. `playwright.config.ts` starts the compiled binary at `http://127.0.0.1:8000` with a fresh disposable SQLite database under `/tmp`, system Chromium (`/usr/bin/chromium`) when present, and test-only application settings. The check image preinstalls Playwright from `package-lock.json` and system Chromium. New browser suites belong in `tests/browser` and must call real same-origin Rust routes; do not intercept or mock API responses in Playwright. The initial smoke test only proves the Inertia page and its local assets render; the dashboard change replaces it with workflow coverage.

The application enables database-backed queue/workflow configuration and the framework queue worker, scheduler, and broadcasting runtime. Run `cargo run -- queue:work` to consume persisted database jobs; run `cargo run -- schedule:run` for due scheduled tasks. Queue rows are stored by the framework migrations, so an interrupted worker can continue consuming pending jobs after restart. `tests/e2e/workflow.rs` starts a minimal workflow through the Laravel Rust workflow runtime, verifies its waiting state and step records persist in the file-backed SQLite database, resumes it through the framework, and verifies completion. Workflow state uses the configured database (`WORKFLOW_STORE=database`); replay/resume is performed by the framework workflow runner against its persisted execution record, not by restarting the HTTP server. The runner is version-pinned with `laravel-rust = 0.4.0`.
