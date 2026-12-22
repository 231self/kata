# Install Kata from source

Kata does not publish prebuilt binaries. Build it on the machine where it will
run. The `kata` executable embeds the dashboard assets, root view, and
migrations, so the built binary does not need `public/`, `resources/views/`, or
Node at runtime.

## Manual build

Install Git, Rust 1.100.1, Node 24, Python 3.9+, and `timeout` (GNU coreutils on
macOS). Docker, Pi, Claude Code, and `jj` are optional depending on the runners
and projects you use.

```sh
git clone https://github.com/231self/kata.git
cd kata/laravel-rust
npm ci --ignore-scripts
npm run build
cargo build --release --locked
./target/release/kata --version
```

Build the frontend **before** Rust: `public/build/` is compiled into the binary.

Copy `target/release/kata` to your install directory, configure the database
and the JSON files described in [CUTOVER.md](laravel-rust/CUTOVER.md), run
`kata migrate --force`, then start `kata` and `kata queue:work --sleep=1` (or
`sh scripts/serve-kata.sh` from a checkout) with the same environment.

## Copyable prompt for a coding agent

Copy the block below into a coding agent and replace the values in angle
brackets. The prompt directs the agent to build locally; it must not wait for or
download GitHub Actions release artifacts.

```text
Install Kata from source on this machine. Do not wait for or download
GitHub-built release artifacts. Build and verify the application locally.

Install directory: <ABSOLUTE_INSTALL_DIR, e.g. $HOME/.local/share/kata>
Source checkout: <ABSOLUTE_SOURCE_DIR>
Workspace root for registered projects: <ABSOLUTE_WORKSPACE_ROOT>
Repository: https://github.com/231self/kata.git
Branch: <BRANCH, default main>
Runner choice: <pi, claude, or both>
Listen address: <127.0.0.1:8080>
Operator access: <loopback no-auth or Basic auth with a password you provide>

Steps:
1. Inspect the operating system and architecture. Confirm Git, Rust 1.100.1,
   Node 24, Python 3.9+, and `timeout` are available. Tell me exactly which
   prerequisites you will install before installing any missing packages.
   Docker is required only for Pi Docker command execution. Pi, Claude Code,
   and jj are optional depending on the chosen runner and projects.
2. Clone the repository to the source checkout if it is not already there, or
   verify an existing checkout is clean and on the requested branch. Never
   discard local changes.
3. From `<ABSOLUTE_SOURCE_DIR>/laravel-rust`, run:
     npm ci --ignore-scripts
     npm run types:check
     npm run build
     cargo build --release --locked
   Build the frontend before Rust because `public/build/` is embedded into the
   `kata` binary. Verify `./target/release/kata --version` works and report the
   binary architecture.
4. Create the install directory with mode 700. Copy the built binary to
   `<ABSOLUTE_INSTALL_DIR>/kata`. Copy the runner guard scripts and
   `scripts/serve-kata.sh` from the checkout into `<ABSOLUTE_INSTALL_DIR>/scripts`
   so configured runners have stable paths. Do not copy databases, secrets, or
   existing checkout files into the release directory.
5. Create `<ABSOLUTE_INSTALL_DIR>/discovery.json` and
   `<ABSOLUTE_INSTALL_DIR>/projects.json`. Configure only runners that are
   installed and authenticated:
   - Pi: `adapters.pi` with `driver: "pi"`, an absolute `executable`, an
     `agent_directory`, `guard`, and `models` for the workflow roles. Add Docker
     settings only if Docker is installed and the workspace has a prepared
     check image.
   - Claude Code: `adapters.claude` with `driver: "claude"`, the absolute
     `claude` executable, `guard` pointing to the copied
     `scripts/claude_guard.py`, and per-role default model strings such as
     `opus` for planning/review/supervision and `sonnet` for implementation.
     List selectable IDs in `models.claude` and add a runner entry with
     `"id": "claude"`, `"available": true`. Leave Pi available if both were
     requested; keep `default_runner` as requested.
   Point `projects.json` at the workspace checkout(s) under
   `<ABSOLUTE_WORKSPACE_ROOT>` with their `base_branch`, `allowed_paths`,
   `check_image`, and checks. Ask me for any missing path or runner choice;
   never invent a checkout or credential. Keep configuration files outside
   source checkouts and use mode 600 where they contain secrets.
6. Create a private scratch directory under the install directory, a file-backed
   SQLite database, and an APP_KEY with `kata key:generate --show` if the
   command exists; otherwise generate a valid base64 32-byte key. Use loopback
   no-auth only when explicitly requested; otherwise configure Basic auth and
   tell me how to sign in. Export the same environment for migration, server,
   and worker:
     APP_ENV=production APP_DEBUG=false APP_KEY=... APP_URL=http://127.0.0.1:8080
     DB_CONNECTION=sqlite DATABASE_URL=sqlite:<ABSOLUTE_INSTALL_DIR>/database/kata.sqlite
     QUEUE_CONNECTION=database WORKFLOW_STORE=database INERTIA_SSR=false
     SERVER_HOST=127.0.0.1 SERVER_PORT=8080
     KATA_DISCOVERY_CONFIG=<ABSOLUTE_INSTALL_DIR>/discovery.json
     SDLC_FEATURE_PROJECTS=<ABSOLUTE_INSTALL_DIR>/projects.json
     SDLC_FEATURE_WORKSPACE_ROOTS=<ABSOLUTE_WORKSPACE_ROOT>
     KATA_SCRATCH_ROOT=<ABSOLUTE_INSTALL_DIR>/scratch
     KATA_LOCAL_NO_AUTH=true   # only when loopback no-auth was requested
7. Touch the SQLite file, run `<ABSOLUTE_INSTALL_DIR>/kata migrate --force`,
   and start the server and worker from `<ABSOLUTE_INSTALL_DIR>` with the
   environment above. Use a detached process or the user's service manager;
   keep logs in `<ABSOLUTE_INSTALL_DIR>/service.log`.
8. Verify before reporting success:
     curl -fsS http://127.0.0.1:8080/api/health   # status ready
     curl -fsS http://127.0.0.1:8080/api/version  # includes kata version
     curl -fsS http://127.0.0.1:8080/api/feature-runners
   Also verify the dashboard `/` and its JavaScript/CSS load when the working
   directory contains no `public/` or `resources/views/` directory, proving the
   embedded assets are used. Report the installed paths, runner choices, test
   results, and the running process IDs or service command. Do not create a git
   tag, release, or GitHub workflow artifact.
```

## Updating a source install

Rebuild from the checkout and restart the service:

```sh
git pull --ff-only
cd laravel-rust
npm ci --ignore-scripts
npm run build
cargo build --release --locked
```

Copy the new `target/release/kata` over `<install-dir>/kata`, run
`kata migrate --force`, and restart the server and worker. Keep the database,
`projects.json`, `discovery.json`, and backups in place.
