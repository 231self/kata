# Kata Rust deployment and recovery

Keep the current API and frontend serving until the final switch is approved.
Use a separate database, private backup directory, and isolated network for rehearsal.
Do not connect a rehearsal worker to the live queue.

## Verify the candidate

From `laravel-rust`, with locked dependencies available, run `sh scripts/check-offline.sh`.
This uses SQLite even if the shell has a PostgreSQL test URL. Run the Playwright
suite with `KATA_RUST_BINARY` pointing to the absolute path of the built executable.
The offline image also supports `sh tests/e2e/contracts/run_delivery.sh` in a fresh checkout.
It independently builds the application and checks that Chromium completed the
workflow without skipped tests. Test providers and the draft publisher are fixtures.

For PostgreSQL, create an empty **disposable** `kata_test_*` database with a user
able to create numbered testing databases. Set `KATA_TEST_POSTGRES_URL` to its URL,
for example `postgres://postgres@127.0.0.1/kata_test_rehearsal`, only for
`sh scripts/check-postgres.sh`. Laravel tests verify PostgreSQL's version and
the numbered database name. The HTTP harness runs migrations and a real worker
on the explicitly selected test database and leaves its test data there.

Require the configured project checks, separate acceptance and maintainability
reviews of the exact candidate, and operator approval. Verify the deployed Pi
and Docker setup with a disposable project. A passing fixture suite cannot
substitute for these checks.

For a host integration test set `KATA_SCRATCH_ROOT` to a private directory
shared with Docker. Run `python3 tests/e2e/contracts/jj_delivery.py "$KATA_RUST_BINARY"`
with `jj`, `timeout` and the local `kata-check:laravel-dashboard` image available.
This uses fresh repositories and a test runner for both local handoffs. It
rejects a dirty workspace, verifies the resulting files, and checks mapped
task progress. With `KATA_TEST_PI_MODEL` set to an available Pi model, the
test instead sends a disposable message change to the live provider and stops
at pending approval. Set `KATA_TEST_PI_EXECUTION=docker` to exercise commands.
These tests use SQLite and do not approve any existing project run.

For local `jj:@-` handoff, use an empty, undescribed working copy without a
bookmark. Kata stages files in a temporary jj workspace and compares the tree
with the approved change plus mapped progress. Apply leaves changes in `@`.
Commit creates an empty working copy above the delivered revision.

Use one shared private `KATA_SCRATCH_ROOT` for the server and worker. A
directory lock serializes handoffs. If a handoff loses its worker, opening
the run records the interruption. Check the local tree, revision and any
draft publication before starting a new run. Kata blocks automatic retries
when the destination may already have changed. Interrupted runner actions
also require inspection and an explicit retry. After checking the previous
attempt, choose **Retry interrupted step** to repeat just that action in a
fresh isolated checkout. This keeps the same run ID and completed steps.
The server rejects a stale or repeated step ID. A retry can incur another
provider charge. Internal workflow steps can
resume from the last saved step. Approval deadlines are checked when reading
a run or submitting a decision. History lists show expiry without writing.
Workers sharing this directory run one offline check at a time. A stop
request during a feature action shows `stopping` until the worker finishes
the isolated action and discards its result. Only then can changes be discarded.
Baseline and candidate failures record the configured check, revision, stage,
exit code and timeout flag. The runner looks for known test and build errors in
the last 32 KiB of each stream. It emits up to four fixed labels, including
recognized TypeScript codes and locations matched to changed files. These are
untrusted hints. Raw lines, test names and compiler messages stay out of the
run and model prompts. Infrastructure failures do not authorize code edits.

For an inconclusive candidate check, Super God Mode can request `replay_check`
once during supervised repair. Kata reserves the attempt before contacting
the supervisor, verifies the policy and candidate again, and runs only the failed
configured check in a fresh offline container. Inspect `super_god_mode.check_replayed`
for the result. A pass, infrastructure error or inconclusive replay stops repair.
Even when the replay identifies a code issue, the changed candidate still needs
all checks, both reviews and operator approval. An interrupted repair consumes
the reservation. Reproduce remaining opaque failures privately.

For review findings and diagnosed code failures, the supervisor must plan a
focused repair when possible. A malformed, empty or truncated model reply gets
one bounded correction with a static reason, never extra permissions or raw
output echo. This applies to plan, implement, repair, review and supervisor
roles. Reviews stay independent and read-only, and worker retries never skip
fresh checks or reviews.

Native Pi and Claude Code runners default to 20 minutes for each implementation
call and 10 minutes for each other role. To change only the implementation
default, set `"implementation_timeout_seconds": 1800` on `adapters.pi` or
`adapters.claude` in the discovery JSON before starting a run.

The recovery screen's **Time limit per runner call** overrides all runner roles
on the new run. The API accepts `timeout_seconds` at launch, retry, Proceed or
Bugfix creation. Omitting it inherits an existing override on recovery; null
(**Host default**) clears it. Both settings accept integer seconds from 1 to
3600. Each invocation, including a fallback session, gets its own limit.
This does not extend the queue job deadline or change project checks,
approval deadlines or publication timeouts.

Feature planning, implementation, and repair share one continuing native runner session in the run's private isolated checkout. If the runner cannot resume that session, Kata starts a fresh session in the same checkout and supplies the saved plan, patch, check results, and failure evidence. Acceptance and maintainability reviews always use fresh read-only sessions and never receive the implementer conversation or the other reviewer's findings.

For a failed acceptance or maintainability step, open its trace. Each rejected
reply creates `review.invalid_evidence`. A process failure creates
`review.runner_failed`. The final attempt also appears in the failed step,
artifact and `node.failed` event under `diagnostic`. Look for `reviewer`,
`candidate`, `attempt`, `category`, `code` and `reason`. `retry` means another
attempt in this step; `recheck` marks eligibility for automatic recovery.
The diagnostic excludes the prompt, rejected response and process output.

For example, `passing_position` means the reviewer supplied a position on a
passing verdict. `incomplete_json` means parsing reached the end before the
reply was complete. `timeout` means the timeout wrapper returned status 124.
God Mode may recheck after a timeout or unsuccessful exit. It stops when the
same candidate, reviewer, runner, model selection and error code repeat in
consecutive runs, or when the recovery limit is reached. The `god_mode.stopped`
event includes the failed rule or execution error.

When safe progress genuinely needs an operator preference or missing context,
the supervisor returns `needs_human` with one question. The run pauses as
`needs_human_input`, keeps its candidate and evidence, and resumes the same run
after `POST /api/runs/{id}/input` supplies an actor and answer. A Super God Mode
run also pauses this way when a configured baseline or candidate check reports
infrastructure unavailable, then reruns that check on the same candidate after
the operator restores the check environment. Human input is recorded in
`human_inputs` and limited to five requests. A `stop` still needs a
`blocker` (`safety`, `scope`, `human_decision`, `infrastructure` or
`no_safe_path`) and a diagnosis. Repeated invalid supervisor replies fail
closed. The continuing repair session adds missing behavioral tests and tests disputed
assumptions. Each changed candidate returns to verification in the same run,
within the graph and repeated-failure limits. Approval stays manual.

A project contract may include an optional `check_image` recipe with `name`,
`dockerfile` under `.kata/`, and `integrity` SHA-256 entries for the Dockerfile
and locked build inputs. Kata validates those digests against the pinned base.
During intake, if the configured Docker image is missing, Kata builds it once
from a verified base checkout before baseline checks. The build is host
preparation; check execution remains offline, networkless, read-only and
unprivileged. Projects without a recipe still require a pre-provisioned image.
Bugfix requires a project contract `bugfix` command with `name`, `argv`
containing a `{test}` placeholder, optional `timeout`, and optional protected
`integrity` inputs. The command must exit unsuccessfully on the parent candidate
and zero after the fix; Kata does not assume Python or pytest.

The offline delivery lifecycle suite (`tests/e2e/contracts/delivery.py`, also run by
`scripts/check-offline.sh` and the protected candidate check) covers the Super
God Mode recovery contract. It exercises same-run repair through approval;
empty, truncated or malformed planner, implementer, repairer, reviewer and
supervisor replies; ANSI-colored Vitest failures without leaking raw output;
Ruff failures routed directly to supervised repair and rechecked before approval;
one bounded human-input pause and resume in the same run, including check
infrastructure recovery; one-time check image building from a verified recipe;
candidate-bound
diagnostic replay; stale or injected supervisor commands; safety,
infrastructure and persistent-failure stops; repeated blockers; step and repair
budgets; and fresh checks, reviews and approval before any handoff.

## Backup and rehearsal

1. Drain outstanding approvals and active work. Freeze writes before the final
   export. For a legacy SQLite installation, use Python 3.11+ once:
   `python3 scripts/legacy_snapshot.py "$BACKUP" --database "$LEGACY_DB" --work "$WORK_ROOT"`.
   Keep the legacy API available for reads on loopback port 8000 (override
   with `--legacy-port`). The exporter checks each run against SQLite and saves
   its displayed outcome, task progress, file list and individual diffs. A
   changed run or unavailable diff stops export. Use a new directory outside
   the work root. The snapshot contains private
   repository and session data. Keep it outside version control. Back up the
   registry, deployment secrets and service configuration separately.
2. Read `report.json`. Resolve missing references before production import.
   For an absent parent the exporter checks the old workflow name, completion,
   creation order and backed-up work directory. It marks the link unavailable
   and retains the original ID. The export still reports the gap and exits 1.
   Only after the operator reviews and accepts each such gap, pass
   `--acknowledge-gaps <sha256>` using that export's projection digest from
   `report.json`. The importer checks the chains and exact list of gaps.
   This option cannot waive missing artifacts, approvals or unknown parents.
   Do not recreate deleted work or infer an approval from a workflow status.
   A nonzero exit for broken references still leaves the snapshot for inspection.
3. Verify restoration into a **new** directory with
   `python3 scripts/legacy_snapshot.py "$BACKUP" --restore "$RESTORED"`.
   This checks file contents, link targets, and SQLite integrity.
4. Configure Laravel `APP_KEY`, `DB_CONNECTION` and `DATABASE_URL` for a separate
   empty target. Run `"$KATA_RUST_BINARY" migrate --force` and
   `"$KATA_RUST_BINARY" kata:import-history "$BACKUP"`. For diagnosis only,
   `APP_ENV=testing` and `--rehearsal` permit inspecting unresolved references.
   The importer checks the projection digest and counts in a single transaction.
   Compare IDs, history, approvals, evidence, task progress and chains over HTTP.
   For a separate disposable verification database, run
   `python3 tests/e2e/contracts/history.py "$KATA_RUST_BINARY" "$BACKUP"` before import.
   This test automatically acknowledges reported gaps only on its test database.
   It defaults to temporary SQLite. For PostgreSQL set `KATA_TEST_POSTGRES_URL`
   to a fresh disposable `kata_test_*` database. Use a separate target for each run.
   Imported history carries no executable approval authority. Retry a failed
   or stopped legacy run only against its original base and flow version.
   Retry uses the current project policy, files-only execution and fresh
   checks and reviews. A changed base requires a new run. Direct continuation
   from an unverified legacy patch is disabled.

## Switch and rollback

Use absolute paths for `KATA_RUST_BINARY`, `SDLC_FEATURE_PROJECTS`,
`KATA_DISCOVERY_CONFIG` and approved `SDLC_FEATURE_WORKSPACE_ROOTS`. Default
`KATA_SCRATCH_ROOT` to a dedicated private directory outside all checkouts,
shared with the Docker VM. macOS temporary directories may appear empty there.
Bind the service to loopback. Use TLS for any remote access. The dashboard
and API require HTTP Basic authentication outside Laravel's testing environment.
Only GET requests for `/api/version`, `/api/health` and `/up` are public.
Choose a unique random password with at least 32 bytes of entropy in a password
manager. Set `KATA_OPERATOR_AUTH_SHA256` to the output of:

```sh
python3 -c 'import base64,getpass,hashlib; print(hashlib.sha256(base64.b64encode(("kata:"+getpass.getpass()).encode())).hexdigest())'
```

Sign in as `kata`. The reviewer name is an audit label within this single
operator account. Rotate the password by updating the digest and restarting.
For a loopback-only local server, leave `KATA_OPERATOR_AUTH_SHA256` unset and
set `KATA_LOCAL_NO_AUTH=true`; any configured digest still takes precedence.
Keep the registry and discovery files outside checkouts.
The registry supplies `checkout`, `base_branch`, `name`, `github_repo`,
`allowed_paths`, `check_image` and `checks`. For browser-registered workspaces,
set `workspace_policy` in the discovery file with only `base_branch`,
`allowed_paths`, `check_image`, and `checks`. An absolute JSON policy file in
`SDLC_FEATURE_WORKSPACE_POLICY` takes precedence. These workspaces cannot
publish pull requests. Changing the host policy invalidates pending approvals.
The service account must own each workspace root, each directory down to the
checkout, and its `.jj` or `.git` directory. Group or public write access
prevents registration and execution. Git linked worktrees with a `.git` file
require an explicit trusted registry entry.
Configure the discovery file's
`adapters.pi` with `driver: "pi"`, absolute `executable`, `agent_directory`,
`guard` (scripts/pi_guard.ts), and `models` keyed by workflow role. Docker
coding additionally requires `docker_guard` (scripts/pi_docker.ts),
`command_image`, a non-root worker and a runner advertised with `docker: true`.
Only configure `adapters.publish` with a trusted draft publication executable.

Configure a native Claude Code runner in `adapters.claude`:

```json
{
  "driver": "claude",
  "executable": "/absolute/path/to/claude",
  "guard": "/absolute/path/to/kata/scripts/claude_guard.py",
  "models": {
    "plan": "opus",
    "implement": "sonnet",
    "repair": "opus",
    "supervisor": "opus",
    "suggest": "opus",
    "reproduce": "opus",
    "acceptance": "opus",
    "maintainability": "opus"
  }
}
```

Add a matching `runners` entry with `"id": "claude"` and `"available": true`,
and list selectable model IDs in `models.claude`. Model strings are passed to
`claude --model`; the dashboard lets users select a different model and effort
for each step. The values above are defaults only.

Use trusted, executable paths outside the candidate checkout. The worker needs
`timeout` and Python 3.9+ on its restricted PATH, a logged-in Claude Code service
account (`HOME`, `USER`, `LOGNAME`), and a CLI supporting `--restricted` and
`--json-schema`. Configure this before starting a run: discovery changes invalidate
old policy fingerprints. Claude workers run in local file mode, not Docker.

All feature roles use the native driver. Planning, supervision, suggestions and
reviews expose only the guarded Read tool. Implementation, repair and bugfix
reproduction expose only guarded Read, Edit and Write tools. The hook rejects
symlinks, hardlinks, paths outside the scratch checkout, and `.git`, `.jj`,
`.kata`, `.claude`, `.ssh` or `.env*` paths. Planning, implementation, repair and
bugfix reproduction share one continuing session in the run's private isolated
scratch checkout; Kata resumes it by session ID and falls back to a fresh session
from the saved plan, patch, check results, and failure evidence when needed.
Supervision, suggestions, and both reviews always start fresh with no session
persistence. No role gets a shell, MCP servers, or unguarded tools. Edit roles
run in the isolated checkout and Kata captures the resulting patch for
verification. Malformed outputs get the same bounded correction as Pi. Claude reviews still
require structured output; the schema pins the exact candidate and role, and
Kata validates `structured_output`, never the text fallback. A malformed verdict
produces a `review.invalid_evidence` event with a fixed reason, not the CLI
response. The same reviewer gets one correction, plus one more in God Mode,
within the same step. The base, policy, and candidate must still match, and all
required checks must have passed on that candidate. Exhaustion stops the run
without creating a recheck child. Genuine negative reviews still go to the
ordinary review join and repair/decision gates. No evidence is reused across
runs or after a repair.

Legacy review-only configurations with `review_cli` and `review_guard` remain
supported. `executable`/`guard` are used as fallbacks when those fields are
absent.

Kata is installed and updated from source. Build the frontend with
`npm run build` first, then build `cargo build --release --locked`; the `kata`
binary embeds the dashboard assets, root view, and migrations. At runtime only
the binary, configuration files, database, and any runner guard scripts needed
by your adapters are required. To update, pull the source, rebuild, replace the
binary, run `kata migrate --force`, and restart the server and worker. Keep the
database, registry, discovery file, and backups in place.

After authorization and final verification, run `sh scripts/serve-kata.sh`
under the service supervisor. It starts the same binary as a database worker
and an HTTP server serving compiled Inertia assets. Check `/api/health`, `/`,
history, a representative chain and a disposable end-to-end patch before
directing traffic to Rust. Keep writes frozen until these checks pass.

If checks fail, stop the new supervisor and restore the old service configuration
and traffic. Use the untouched old database and work root, or the verified
restoration's `legacy.sqlite` and `work` when necessary. Never overwrite a live
SQLite file or reuse stale WAL files. If new writes have been accepted, freeze
and reconcile those records before any rollback. Retire old startup paths only
after the authorized switch succeeds.
