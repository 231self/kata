# Kata 型 - Agentic SDLC Loop

[![CI](https://github.com/231self/kata/actions/workflows/ci.yml/badge.svg)](https://github.com/231self/kata/actions/workflows/ci.yml)
[![MITNC-1.0 license](https://img.shields.io/badge/license-MITNC--1.0-red.svg)](LICENSE)

Kata is a browser app for taking a feature from a human-written OpenSpec requirement to a verified candidate in an existing Git or jj repository. The application is built with Laravel for Rust 0.4.0 and an Inertia React dashboard. Pi is the built-in default runner. Claude Code has a native runner for every feature role with guarded file access and per-role model selection. OpenCode and Codex can be added through host adapter configuration. Database-backed workflows persist runs, evidence, reviews, approvals, and queue work across restarts.

[Deliver a feature](#deliver-a-feature) · [Run locally](#run-locally) · [Spec Supervisor](#spec-supervisor) · [Super God Mode](#super-god-mode) · [Run the deterministic demo](#run-the-deterministic-demo) · [Architecture](#architecture) · [Verify](#verify)

## Deliver a feature

A person authors the OpenSpec change and selects either individual feature review or a delegated whole-spec handoff. Kata pins the repository base, runs the baseline checks, and gives one continuing agent session the design, implementation, and repair work. The agent works in an isolated scratch checkout; if its session cannot be resumed, Kata starts a fresh session from the saved plan, patch, and check results. Kata runs the project's offline Docker checks and then two fresh, independent acceptance and maintainability review sessions. Each reviewer receives the spec, candidate diff, and check results, without the implementer conversation or the other reviewer's findings. Actionable check failures and review findings return to the same bounded repair loop, and both reviews rerun whenever the candidate changes. Ordinary features wait for human approval before handoff. Only a new, explicitly authorized [Spec Supervisor](#spec-supervisor) can approve its own verified children.

```mermaid
flowchart LR
    Spec[Human OpenSpec authoring] --> Base[Snapshot base and run baseline checks]
    Base --> Plan[Design and tasks]
    Plan --> Code[Implement in isolated scratch]
    Code --> Checks[Configured offline checks]
    Checks -->|Pass| Review[Parallel independent reviews]
    Checks -->|Fail| Repair[Repair candidate]
    Review -->|Findings| Repair
    Repair --> Checks
    Review -->|Conflict| Decision[Human review decision]
    Decision --> Checks
    Review -->|Pass| Package[Package verified candidate]
    Package --> Draft[Prepare handoff]
    Draft --> Outcome{Human outcome review}
    Outcome -->|Accept| Accepted[Record acceptance and handoff]
    Outcome -->|Decline or expire| Closed[Closed run]
```

### Start the host app

Kata is built locally from source. For a copyable prompt that an AI coding agent
can follow to install and start Kata, see [INSTALL.md](INSTALL.md).

Work from the repository root. Install Git, Rust 1.100.1, Node 24, Python 3.9+, `timeout`, and a supported runner with access to a configured model. Docker and jj are optional.

Build the frontend before Rust, because `public/build` and `resources/views` are embedded into the `kata` binary:

```sh
cd laravel-rust
npm ci --ignore-scripts
npm run build
cargo build --release --locked
export KATA_RUST_BINARY="$PWD/target/release/kata"
```

Configure the database, operator login, project registry, discovery file, runner(s), and scratch directory as described in the [deployment guide](laravel-rust/CUTOVER.md#switch-and-rollback). A typical local setup uses SQLite:

```sh
export APP_KEY="base64:..."
export DB_CONNECTION=sqlite
export DATABASE_URL="sqlite:/absolute/path/kata.sqlite"
export SERVER_HOST=127.0.0.1
export SERVER_PORT=8080
export APP_URL=http://127.0.0.1:8080
export KATA_DISCOVERY_CONFIG="/absolute/path/discovery.json"
export SDLC_FEATURE_PROJECTS="/absolute/path/projects.json"
export SDLC_FEATURE_WORKSPACE_ROOTS="/absolute/path/to/workspaces"
export KATA_SCRATCH_ROOT="/absolute/path/to/private/scratch"
```

For a loopback-only local server without Basic authentication, omit `KATA_OPERATOR_AUTH_SHA256` and set `KATA_LOCAL_NO_AUTH=true`. Otherwise configure the operator hash as documented in the deployment guide and sign in as `kata`.

Run migrations and start the HTTP server and database queue worker together:

```sh
"$KATA_RUST_BINARY" migrate --force
sh scripts/serve-kata.sh
```

Open [Kata](http://127.0.0.1:8080/) and check `/api/health` for database readiness. The worker and server use the same binary and database.

### Kata command-line usage

The binary is `kata`. Run `kata --help` for the concise Kata help menu and
`kata list` for every framework command.

```sh
kata --version                         # print the Kata version
kata migrate --force                   # run pending migrations
kata                                   # start the HTTP server
kata queue:work --sleep=1              # start a database queue worker
kata schedule:run                      # run due scheduled tasks
sh scripts/serve-kata.sh               # start server and worker together
kata help kata:import-history          # import legacy offline history
```

Run commands with the environment shown above (`APP_KEY`, database settings,
discovery/registry paths, workspace roots, and scratch directory). Use
`kata --version` to verify a local build.

Update a source installation by pulling the repository, running `npm ci
--ignore-scripts`, `npm run build`, and `cargo build --release --locked`,
replacing the installed binary, running `kata migrate --force`, and restarting.
Kata does not download or publish prebuilt binaries.

### Use the browser

1. Select **Feature delivery** in **Workflow**, then select a registered project or add an existing checkout under an approved workspace root. Browser-registered workspaces cannot publish pull requests.
2. Review the project contract. Commit `.kata/project.json` to the configured base before launching. The host registry defines baseline checks and the offline check image; the contract defines architecture guidance, file limits, stop rules, protected checks, and an optional check-image build recipe.
3. Choose an OpenSpec change and one requirement. Repository changes can contain up to 250 requirements. Pasted Markdown previews support up to 12 requirements. Review the selected text, pinned base revision, flow version, and optional per-step models.
4. Start the run. Pi defaults to file access only. Enable Docker command execution only when the project provides a prepared command image. Follow the graph and activity log. Use **Outcome** for evidence and changed files, **Chain** for related continuation runs, and **Run history** to filter and inspect past work.
5. If a runner is interrupted, inspect its prior work before explicitly retrying the saved step. A review disagreement requires a human choice and fresh verification. A specification change requires a new run.
6. At **Feature outcome review**, inspect the exact revision, configured checks, both independent reviews, and the verified patch. Accept or decline the outcome separately. Accepting asks how to hand off the candidate: **Download verified patch**, **Apply patch to source workspace**, **Apply patch and commit to base branch**, or **Open draft pull request** for projects with `github_repo` configured. Merge and deployment follow the repository's release process.

For local `jj:@-` apply or commit, start with a clean, undescribed working copy without bookmarks. After handoff, verify the changed files and mapped OpenSpec tasks.

### Token usage and live output

The **Tokens** banner shows reported input, output, cache reads, cache writes,
total tokens and calls for the selected run and all retained runs. Totals come
from saved steps, including failed steps and repairs, not the recent-runs page
or the live event buffer. Usage appears when a step finishes. Deleted runs are
excluded, and older runs without counters cannot be reconstructed.

Running features open **Live output** on the latest task. New events appear
at the top of the activity list and the result panel. The panel follows new
tasks automatically and shows check progress, exit codes, reported test
counts, tool result sizes, changed paths and review outcomes as available.
Select a task to pin it or pause the feed with **Following live**. **Follow live**
returns to the newest task. Raw tool output, prompts, reasoning and file contents
are not streamed.

## Spec Supervisor

Choose **Workflow → Supervisor · entire OpenSpec**. Select a registered project and a complete repository change or previewed Markdown document. Check the base, all requirements in order and the model choices. **Start Supervisor** asks once for authority to approve and commit verified changes locally. Use a clean, dedicated local Git branch or a clean `jj:@-` workspace. There is no push, PR, merge to another branch, or deployment.

The parent queues one standard feature per requirement. Checks, independent reviewers, bounded fixes and rechecks run on the actual candidate. The next feature starts on the previous verified commit and receives earlier requirements as regression constraints. The Supervisor records each decision as `kata-supervisor:<parent-id>`, never as a human. Open a requirement to see the child trace and evidence. Stopping blocks further dispatch and requests cancellation of the current child; it does not roll back completed commits.

A changed spec, policy, base or destination, an unresolved disagreement, missing authority, or exhausted repair budget blocks the remaining plan. Inspect the linked child and verify the destination before a new handoff. There is no blanket approval of existing runs. See [scope and API details](docs/features.md#delegate-an-entire-openspec).

## Super God Mode

Super God Mode adds a bounded supervisor to the repair loop. It remains read-only in a fresh session while inspecting the candidate and failure evidence; the continuing implementer session applies repairs inside the isolated candidate. Required checks and independent acceptance and maintainability reviews rerun on every changed candidate. Super God Mode alone never grants handoff authority.

- **Actionable recovery:** the supervisor can route failed checks or review findings to a focused repair plan, including missing behavioral tests and verification of disputed reviewer assumptions.
- **Check diagnostics:** failures are classified into safe allowlisted signals with up to five bounded failing-test names and safe relative test paths. When a trusted reproduction recipe is configured, Super God Mode reruns the reported test file against the exact candidate in the offline sandbox and records allowlisted error classes, source locations, and redacted assertion shapes. Raw logs, unbounded assertion messages, stack content, environment values, compiler messages, and credentials never enter run state. Recognized TypeScript errors and colored test-runner failures remain actionable.
- **Targeted reproduction:** a failing check with a configured `reproduce` recipe gets up to two focused reruns per run. A rerun that identifies a new concrete failure can continue the same run within the repair budget; persistent or inconclusive reruns keep the stop rule. Full checks, both independent reviews and the candidate-bound approval gate remain mandatory.
- **Malformed replies:** empty, truncated, or invalid planner, implementer, repair, review, and supervisor replies get one bounded correction with a static reason. They never grant extra tools, commands, network access, or permissions.
- **Diagnostic replay:** one candidate-bound `replay_check` is allowed for an inconclusive candidate check. A replay never authorizes delivery; all checks, reviews, and approval still run on the candidate.
- **Human input:** when safe progress needs an operator choice or context, or when a configured check reports infrastructure unavailable, the run pauses as `needs_human_input` with a specific question. Submitting an actor and answer through the dashboard or `POST /api/runs/{id}/input` resumes the same run without discarding its candidate, checks, or reviews.
- **Explicit stops:** exhausted budgets, repeated identical blockers, safety or scope conflicts, specification changes, and persistent failures stop with recorded reasons. Only an explicit whole-spec Supervisor handoff authorizes automatic local commits.

Super God Mode is enabled per run alongside God Mode. Project-specific limits and stop rules remain in `.kata/project.json`.

## Project contracts and check images

Each project contract lives in `.kata/project.json` at the pinned base revision. It defines the stack root, architecture paths, definition of done, slicing and repair limits, and protected candidate checks. Protected file digests prevent a candidate from changing configured checks or test inputs.

A project may also declare a reproducible check-image recipe. Kata verifies the recipe and its input hashes against the pinned base, and during intake builds the image once from a fresh base checkout when the local Docker image is missing:

```json
{
  "check_image": {
    "name": "kata-check:example-project",
    "dockerfile": ".kata/check-image.Dockerfile",
    "integrity": [
      {
        "path": ".kata/check-image.Dockerfile",
        "sha256": "..."
      },
      {
        "path": "package-lock.json",
        "sha256": "..."
      }
    ]
  }
}
```

The build is host preparation and uses locked inputs. Check execution itself is always isolated: the container runs offline with a read-only root filesystem, no network, no extra capabilities, and an unprivileged user. Projects without a `check_image` recipe still require their configured image to be prepared externally.

Bugfix runs a project-defined regression command from the contract. Define `bugfix.argv` with a `{test}` placeholder and optional protected `integrity` hashes; the same command must fail on the parent candidate and pass after the fix. No language-specific test runner is assumed.

A candidate check may also define an optional targeted reproduction recipe. Kata selects a reported failing test file from the candidate, validates that it is under one of the configured roots, and runs the trusted recipe in the same offline sandbox with the `{test}` placeholder replaced by that path. The recipe should emit structured JSON test-runner output (for example Vitest `--reporter=json`); arbitrary output is discarded as inconclusive.

```json
{
  "name": "frontend checks",
  "argv": ["sh", "-ec", "cd frontend && bun run test && bun run build"],
  "reproduce": {
    "argv": ["sh", "-ec", "cd frontend && bunx vitest run --reporter=json \"$@\"", "kata-reproduce", "{test}"],
    "timeout": 120,
    "roots": ["frontend/tests"]
  }
}
```

Every successful or failed check stores the same structured evidence shape: `name`, `check`, `index`, `stage`, `candidate`, `passed`, `status`, `category`, `detail`, `exit_code`, `timed_out`, `signal`, test counts (`total`, `passed`, `failed`, `unhandled`), bounded `failures`, allowlisted `signals`, and `output` classifications for stderr and stdout. Unknown counts remain `null`. Failure categories distinguish `code`, `unclassified` output, `no_output`, `timeout`, `interrupted`, and `infrastructure`; raw logs are never stored. General runner failures also receive a structured diagnostic instead of `null`.

See [feature delivery](docs/features.md), [deployment and recovery](laravel-rust/CUTOVER.md), and the [Laravel Rust foundation notes](laravel-rust/README.foundation.md) for registry, discovery, runner, jj handoff, and recovery details.

## Kata version

The dashboard footer shows Kata’s version from `laravel-rust/Cargo.toml`, and
`kata --version` prints the same version. Bump that version and update
`laravel-rust/Cargo.lock` for each release.

## Build and install

Kata is distributed as source. Clone the repository, build the frontend with
`npm run build`, then build the binary with `cargo build --release --locked`.
The `kata` binary embeds the dashboard assets, root view, and migrations, so no
`public/` or `resources/` directory is needed next to the executable. Configure
the database, registry, discovery file, and runner guards as described in
[CUTOVER.md](laravel-rust/CUTOVER.md), run `kata migrate --force`, then start the
server and queue worker. [INSTALL.md](INSTALL.md) contains a copyable prompt for
an agent that builds, configures, and verifies a local installation.

There is no GitHub release build workflow or prebuilt archive. To update, pull
the source, rebuild locally, replace the binary, migrate, and restart. Keep the
database and configuration files in place.

## Run the deterministic demo

The deterministic demo exercises the built-in `sdlc-demo` graph with a fixture workflow. Include its graph and `modes: ["demo"]`, `planners: ["deterministic"]` in `discovery.json`, then start it from the dashboard or API:

```sh
curl -X POST http://127.0.0.1:8080/api/runs \
  -H 'Content-Type: application/json' \
  -d '{"graph_id":"sdlc-demo","mode":"demo","planner":"deterministic"}'
```

If operator authentication is enabled, add `-u kata` and enter the configured password. Open the run in the dashboard and follow each correction in the graph or execution trace. Approve the first candidate to let simulated queue telemetry create a follow-up requirement. The updated candidate goes through its own approval before the run finishes. Each approval links to its candidate evidence.

![Kata dashboard showing the live graph and execution evidence](docs/dashboard.png)

The demo verifies a Python batch-capacity estimator fixture. Its first candidate contains deliberate implementation and policy gaps. The quality gate checks actual estimator behavior with a bounded arithmetic interpreter, and independent architecture and security reviewers send the workflow through repair paths until both approve. A simulated queue-depth observation raises the supported batch ceiling and creates a second candidate. Each demo release records the approved commit and file hashes in a local manifest.

![Release approval and candidate artifact lineage in the dashboard](docs/approval.png)

## Architecture

### Runtime and dashboard

```mermaid
flowchart LR
    UI[Inertia React and React Flow] --> HTTP[Laravel Rust HTTP server]
    HTTP --> Engine[Database-backed workflow engine]
    DSL[Discovery flows and saved feature flows] --> Engine
    Engine --> DB[(SQLite or PostgreSQL)]
    Engine --> Queue[Database queue worker]
    Queue --> Scratch[Isolated Git/jj scratch checkout]
    Queue --> Adapters[Pi, OpenCode, Codex, Claude Code adapters]
    Queue --> Checks[Offline Docker checks]
    DB --> Events[SSE activity and run history]
    Events --> UI
```

### Design principles

| Principle | Implementation |
| --- | --- |
| The graph controls the route | Stored workflow graphs use ordered conditions, forks and joins, approval nodes, bounded visits, repair budgets, and explicit terminal outcomes. |
| Handlers have replaceable execution mechanisms | Actions run against isolated checkouts and emit typed outputs and durable artifacts. Runner adapters remain separate from workflow routing. |
| Evidence drives release | Configured baseline and candidate checks plus separate acceptance and maintainability reviews inspect the exact candidate. The approval record binds the lineage visible at the gate. |
| Side effects can be replayed | Workflow runs, step outcomes, queue jobs, artifacts, approvals, and events persist in the configured database. Check execution and local handoffs use explicit locks and resumable checkpoints. |
| Observations inform the next requirement | Demo telemetry and feedback APIs create follow-up requirements within the graph, while every run retains its complete history. |

The built-in **Feature delivery** flow pins the base, runs baseline checks, plans, implements in one continuing agent session, verifies checks, runs both fresh independent reviews, routes findings to bounded repair or a human decision when reviewers conflict, packages the candidate, and stops at **Feature outcome review** for approval. Split planning is opt-in through a saved custom flow with the optional `split_plan` node; the default flow does not require slices. The **Bugfix** flow requires a failing regression test first and preserves it through repair. Saved custom flows retain their own limits and revision history.

Workflow state and queue work are stored in the configured database (`WORKFLOW_STORE=database`, `QUEUE_CONNECTION=database`). The server and queue worker are separate processes over the same database. The isolated check lock ensures workers sharing `KATA_SCRATCH_ROOT` run one offline check at a time.

### Storage

The host app uses SQLite by default for workflow state, queue jobs, run history, artifacts, approvals, and feedback. Keep the database and private scratch directory outside project checkouts. For PostgreSQL, configure `DB_CONNECTION=postgres` and a disposable or dedicated `DATABASE_URL`; verification uses a separate disposable `kata_test_*` database. See the [deployment guide](laravel-rust/CUTOVER.md) for migration, backup, history import, and rollback procedures.

## Verify

All tests live under `laravel-rust/tests/`: `unit/` for components, `e2e/` for HTTP and worker scenarios, and `browser/` for Playwright. The old `contracts` path is a compatibility link for existing CI commands, not a second suite.

Install locked frontend dependencies and build the binary, then run the offline suite:

```sh
cd laravel-rust
npm ci --ignore-scripts
npm run types:check
npm run build
cargo fetch --locked
sh scripts/check-offline.sh
export KATA_RUST_BINARY="${CARGO_TARGET_DIR:-$PWD/target}/debug/kata"
python3 tests/e2e/contracts/discovery_config_contract.py "$KATA_RUST_BINARY"
python3 tests/e2e/contracts/openspec_discovery_contract.py "$KATA_RUST_BINARY"
node_modules/.bin/playwright test --forbid-only
python3 tests/e2e/contracts/decision.py "$KATA_RUST_BINARY" ../workflows/feature.yaml
python3 tests/e2e/contracts/bugfix.py "$KATA_RUST_BINARY" ../workflows/bugfix.yaml
python3 tests/e2e/contracts/demo.py "$KATA_RUST_BINARY" ../workflows/demo.yaml
```

`scripts/check-offline.sh` builds the frontend and Rust binary, runs Rust tests, the delivery lifecycle suite, and history tests against disposable SQLite databases. The lifecycle suite covers Super God Mode malformed replies, safe diagnostics, diagnostic replay, human-input pause/resume, check-image preparation, budget exhaustion, independent reviews, and approval gates.

PostgreSQL verification uses a separate disposable database:

```sh
KATA_TEST_POSTGRES_URL=postgres://postgres@127.0.0.1/kata_test_rehearsal \
  sh scripts/check-postgres.sh
```

For local `jj` handoff integration testing, provide a Docker-capable scratch directory and run `python3 tests/e2e/contracts/jj_delivery.py "$KATA_RUST_BINARY"` from `laravel-rust` with the local `kata-check:laravel-dashboard` image and `jj` available.

The CI workflow runs the same offline, discovery, OpenSpec, browser, decision, Bugfix, demo, and PostgreSQL checks on every push and pull request.

## References

- [Laravel for Rust documentation](https://laravel.com/rust/docs)
- [StrongDM Attractor specification](https://github.com/strongdm/attractor/blob/main/attractor-spec.md) and [StrongDM Software Factory](https://factory.strongdm.ai/) for executable graphs and scenario-driven verification
- [Microsoft Amplifier Attractor](https://microsoft.github.io/amplifier-bundle-attractor/attractor-explained.html) for graph execution and bounded convergence
- [Bottega](https://github.com/vdaubry/bottega) for independent reviews and explicit human checkpoints
- [Atomic](https://github.com/nxpatterns/atomic--coding-agent-runtime) for auditable orchestration and harness separation
- [React Flow](https://reactflow.dev/) for the interactive workflow canvas

Kata is source-available under the [MIT + No Claude License (MITNC-1.0)](LICENSE). Install from source with the [agent prompt](INSTALL.md).
Third-party notices and rights already granted under earlier licenses are unchanged.
