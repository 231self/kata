# Deliver a feature from the browser

The author defines the feature and the reviewer decides whether to accept the result. The workflow handles design, implementation, checks, independent review, repairs, and preparation of the verified handoff.

```mermaid
flowchart LR
    Spec[Author OpenSpec change] --> Base[Snapshot Git and check baseline]
    Base --> Plan[Generate design and tasks]
    Plan --> Code[Edit isolated worktree]
    Code --> Checks[Run project checks]
    Checks -->|Pass| Reviews[Run two independent reviews in parallel]
    Checks -->|Fail| Repair[Repair candidate]
    Reviews -->|Findings| Repair
    Repair --> Checks
    Reviews -->|Pass| Handoff[Package verified candidate]
    Handoff --> Outcome[Human outcome review]
    Outcome -->|Accept| Accepted[Record acceptance and chosen handoff]
    Outcome -->|Decline or expire| Failed[End run]
```

## Configure the host once

Run the feature API on the machine with Git, Docker, and the coding CLIs. Use a trusted local operator account and bind the API to loopback. The deterministic demo still runs entirely in Compose without any coding CLI or model credentials.

Install the lab dependencies. The API creates its SQLite database under `.sdlc` on first launch.

```sh
uv sync --locked
npm ci --prefix frontend
mkdir -p .sdlc
```

### Runner setup

| Runner | Host setup |
| --- | --- |
| **Pi** | Default. Install Pi and configure provider access. Set `SDLC_PI_MODEL` to override its configured model. The adapter uses headless mode with built-in file tools and no discovered project extensions. [Pi CLI flags](https://docs.pi.dev/latest/cli) |
| **OpenCode** | Install OpenCode V2 and configure provider access. Set `SDLC_OPENCODE_MODEL` to a `provider/model` string. For a custom provider such as oMLX, point `SDLC_OPENCODE_CONFIG` at a separate JSON file containing its `providers` and optional `model` settings. The runner applies its own file-tool permissions in a standalone session. [OpenCode configuration](https://opencode.ai/docs/config) |
| **Codex** | Optional. Install and authenticate the CLI, then set `SDLC_ENABLE_CODEX=1` to offer it in the runner selector. |
| **Claude Code** | Install a current `claude` CLI that supports `--restricted` and `--safe-mode`. Run `claude auth login` as the account running Kata, or provide `ANTHROPIC_API_KEY` to the API process. Set `SDLC_CLAUDE_MODEL` to override the CLI default. Kata uses restricted file tools, disables project customizations and MCP, and does not persist Claude sessions. |

Each runner supports `SDLC_<RUNNER>_EXECUTABLE` and `SDLC_<RUNNER>_TIMEOUT_SECONDS`. Only the host configures binaries, models, and credentials. The browser selects a configured runner for the run. Pi, OpenCode, and Claude Code review large candidate diffs as bounded file-oriented chunks; each reviewer sees every chunk and can inspect the complete candidate tree for context. Pi session files and OpenCode session databases are isolated under `.sdlc/features/<run-id>/runner-sessions/`, one session per node attempt; their turn history is retained with the run. Tool/event streams are not copied wholesale into memory: implementation stdout is discarded while the runner’s session store preserves the conversation, and bounded structured responses are captured for planning and review.

### Browser workspace registration

Choose one or more parent directories that contain trusted Git checkouts. Set `SDLC_FEATURE_WORKSPACE_ROOTS` to those absolute paths, separated by your platform's path-list separator. Provide an operator-owned policy in `.sdlc/workspace-policy.json`. Every workspace added through the browser uses this policy and hands off a verified patch you can download, apply to the checkout, or apply and commit to the base branch.

```json
{
  "base_branch": "main",
  "allowed_paths": ["src", "tests"],
  "check_image": "python:3.12-alpine",
  "checks": [
    {
      "name": "Unit suite",
      "argv": ["python", "-m", "unittest", "discover", "-s", "tests"],
      "timeout": 90
    }
  ]
}
```

Use `"allowed_paths": ["*"]` to authorize changes anywhere in the tracked repository; otherwise list only the files and directories needed for the feature. For jj-backed Git checkouts with no named Git branch, set `base_branch` to an explicit jj revision selector such as `jj:@-` (the parent of the current working-copy commit) or `jj:main@origin`. Kata resolves and pins that commit ID; the selector is re-resolved before review so a moved baseline invalidates stale evidence. Git branch names continue to work unchanged.

Adjust the paths and checks to match your repositories. The image must already be on the host. For the example, run `docker pull python:3.12-alpine`. The check container receives a Git archive of the exact commit and runs unprivileged with no network or host mounts. Choose commands that exercise the project and fail if its required behavior regresses.

```sh
SDLC_FEATURE_WORKSPACE_ROOTS=/absolute/path/to/projects \
SDLC_FEATURE_WORKSPACE_POLICY="$PWD/.sdlc/workspace-policy.json" \
uv run uvicorn sdlc_graph.api:app --host 127.0.0.1 --port 8000
```

In a second terminal run `npm run dev --prefix frontend` and open the URL printed by Vite. Set `SDLC_DATABASE_URL` if you use PostgreSQL or want to specify a different SQLite file.

### Individual project policies and draft PRs

For project-specific checks or draft PR publication, set `SDLC_FEATURE_PROJECTS` to an operator-owned JSON file. Each entry uses the same check-policy fields plus `name` and an absolute `checkout` path. A project with `"github_repo": "owner/project"` offers a draft pull request as an outcome-review handoff: when the reviewer selects **Open draft pull request**, the lab pushes the verified branch and opens the draft PR. Authenticate `gh` with the required access. At publication, the GitHub base branch must still match the run's pinned base.

The registered checkout supplies the committed source. The lab leaves local edits and project branches alone. It keeps run worktrees and candidate commits in private run storage. An accepted outcome records the human decision and the chosen handoff: a patch download, an application of the patch to the registered checkout (clean, uncommitted), an application and one local commit on the base branch (requires a clean checkout on that branch; refuses a mismatched branch or dirty tracked files), or the draft pull request. The repository's release process handles merge and deployment.

### Reuse an existing Git or jj workspace

Select your project, then open **Run in**. Kata automatically lists linked Git worktrees and jj workspaces registered to that project, along with **Kata-managed worktree**. You don’t need to enter each workspace in JSON. The source and primary checkout aren’t offered as scratch directories. The selected directory and the project's base ref and pinned commit are shown separately; choosing a different execution directory doesn’t change the base. Retry and Proceed keep the original choice.

If you create a new worktree with `git worktree add` or `jj workspace add`, click **Refresh run options** to pick it up. For a directory belonging to a different repository, register that repository as a separate project first.

To explicitly set a project’s default, use `workspace_dir` (and, for jj, `jj_workspace`) in its `SDLC_FEATURE_PROJECTS` entry. For example, add these fields to the Data Platform project entry alongside its existing `checkout` and check settings. This is the default choice for the project, but the operator can choose a Kata-managed worktree for a specific run:

```json
{
  "workspace_dir": "/absolute/path/to/data-platform-kata",
  "jj_workspace": "data-platform-kata"
}
```

To offer multiple approved directories, add a `run_workspaces` object keyed by workspace ID. Each entry accepts `workspace_dir`, optional `jj_workspace`, and an optional display `name`. The browser sends an ID, not an arbitrary path. If only `run_workspaces` is set, new runs default to a Kata-managed worktree.

Use Pi, OpenCode, or Claude Code. The workspace must be separate from the source checkout and non-sparse. Reusable workspaces do not support submodules, tracked edits, or non-ignored untracked files. Git-ignored files such as virtualenvs and caches are allowed in a user-provided workspace. Kata temporarily moves them into a private `.kata-ignored-*` folder next to the workspace and restores them after each runner call. If the host is terminated abruptly, inspect that folder and restore any parked files before retrying.

Do not edit the directory or run Git/jj in it while Kata is using it. Kata serializes runner access, temporarily loads the pinned base or candidate, and restores the original files without switching the workspace’s Git branch or jj revision. It creates no additional checkout or jj workspace. Candidate commits and checks still use private run storage, and outcome approval still controls handoff to the source checkout. Unfinished edits in a reusable workspace are not retained on stop. Kata-generated worktrees still start without local files.

## Author and launch

1. In **Workflow**, select **Feature delivery**. Click **Add workspace → Browse project folders** and select the root of your Git checkout, or enter its full path. The browser lists folders only under the configured workspace roots on the API host. Click **Use workspace** to register the checkout for this and future runs.
2. Use **Create flow** to fork the built-in workflow. Set step and repair budgets, choose whether to repair or stop after checks or review, and preview the graph. The built-in flow allows six repair visits and 80 total steps; both limits apply only to new runs and continuations. The JSON editor also exposes node settings, conditional failure routes, and the approval timeout. Save a version and select it when launching. Required verification stages and outcome approval stay on the path to acceptance. Existing runs keep the exact graph revision they started with.
3. Select **Pi**, **OpenCode**, **Codex**, or **Claude Code**. Draft the change in chat, enter a brief and acceptance criteria directly, or choose **Import OpenSpec change**. **Start feature** submits the selected scope and begins durable execution.
4. Follow the graph and execution evidence. Open **Implementation design and plan** in the artifact inspector to download the OpenSpec change with the proposal, requirements delta, design, and tasks. Extract it at a project root to use the files with OpenSpec. [OpenSpec project](https://github.com/Fission-AI/OpenSpec)
5. When the run reaches **Feature outcome review**, inspect the patch, checks, and reviewer findings, then choose how an accepted candidate is handed off — download the patch, apply it to the source workspace, apply and commit it to the base branch, or open a draft pull request — and accept or decline. For colocated jj workspaces whose base is `jj:@-`, **Apply and commit** creates one verified jj change on the working-copy parent and leaves a new empty working copy; the jj working copy must be clean. Other jj revision selectors require a Git branch for commit handoff. After an accepted **apply** or **commit** handoff, a **Record spec progress** step updates the linked OpenSpec change’s `tasks.md` with a managed progress block naming the verified requirements, run, candidate, and handoff. It checks a task off only when the task explicitly carries a matching `[requirement:23]` marker, leaves requirement text unchanged, and leaves patch or pull-request handoffs untouched. The Outcome tab shows whether spec progress was updated, skipped, or failed, including checked tasks and the reason. When you accept with **Download verified patch**, the browser starts the download after Kata records the approval. The download link remains in **Approvals** and **Artifacts**. The pending decision pulses in the status pill, the Approvals badge, and the review card until someone intervenes.

### Browse run history

The **Run history** button beside the overview opens a drawer with every recorded run, grouped by day and filtered by search text, status, project, or workflow. Each row shows the status, feature title or graph name, project, runner, start time, duration, durable steps, artifact count, approval outcomes, handoff, and provenance. **Details** expands the full run id, workflow version and mode, timestamps, pinned base commit, OpenSpec change, acceptance criteria count, per-step model overrides, lineage to a source run, the full failure error when present, and each approval with its actor, reason, handoff selection, and decision time. Selecting a run opens it in the dashboard.

### Set a model for a step

Choose **Pi**, **OpenCode**, **Codex**, or **Claude Code**, then assign models for planning, implementation, both independent reviewers, and repair in the intake panel before starting. The panel suggests using a distinct model for each reviewer; choose **Runner default** for any role you don’t want to override. You can also click a model-backed node on the graph to configure it. The run snapshots choices at launch and uses them again on retries; an active run can’t be reconfigured. Nodes that don’t call a model, such as project checks or approvals, have no model picker.

### Recover a failed run

A failed feature shows the step that failed and what you can try next. Use **View failed step** for the trace, **Proceed from this step** to continue in a new run from that stage, **Retry from start** to make a fresh run with the same scope and base, or **Edit requirements** to narrow the request without re-importing the spec. Proceed re-verifies the base commit and baseline checks, then reuses the failed run's completed design, implementation, checks and reviews; it is offered only when that evidence exists, and stages the continuation skips disappear from its graph. A retry or a proceed can use a longer per-call time limit or a different runner. When continuing from repair, add **Repair instructions** to give the runner an order and focused test cases without replacing the pinned requirements or checklist. For a model-backed step, open **Change model and effort** to override that step on the new run. Switching runners uses the new runner’s defaults for the other steps. The original failed run stays in history. A retry always runs the baseline again and does not reuse old approvals. If the base or workspace policy changed, edit the requirements and start a new run on the current baseline.

### Fix one blocker with Bugfix

From a failed feature with a sealed candidate, choose **Start a focused Bugfix** and provide the expected behavior and a new `tests/**/test_*.py` file. The project's check image must include pytest. Bugfix starts from the parent's last candidate, not the project base. It seals a test-only commit and requires that `test_bugfix_regression` fail by assertion on that candidate. The repair must leave the same test untouched and make it pass, then pass the project's checks and both scoped reviews. A non-reproduction, failed review, or missing evidence cannot produce a verified patch.

Bugfix has a separate, patch-only approval. It does not approve the parent or apply changes to the project, and reviewers only judge the narrow fix. After accepting the bugfix, **Resume parent with this fix** imports its exact candidate and reruns the parent checks and reviews under the original requirements. It does not reuse the bugfix's approval or close unrelated parent blockers. API callers may start a managed-worktree Bugfix with `POST /api/runs/{parent}/bugfix` and adopt an accepted fix with `bugfix_run` on the parent's `/proceed` request.

#### Opt in to automatic Bugfix

In **Create flow** or **Edit flow**, enable **Automatically start a Bugfix for an eligible offline regression** and save the flow. It is off by default and applies only to new runs of that flow. Kata waits for the feature to fail through a configured verification route or exhaust its repair visits. It then starts at most one automatic Bugfix for the failed run, using a Kata-managed worktree and the sealed candidate.

Eligibility requires one assertion failure from a directly configured `pytest` or `python -m pytest` check, or agreement from both independent reviewers on one offline Python regression. Timeouts, runner or check infrastructure failures, conflicting reviews, and missing external evidence do not trigger a Bugfix. If eligibility cannot be established, use the manual recovery options. The child cannot spawn another automatic child. The same reproduction, project checks, independent reviews, and patch-only approval apply; accepting the child does not resume the parent automatically.

## Watch live runner output

Open **Live output** in the execution inspector while a task runs. Choose a task to follow its runner calls, or choose **All tasks** to watch parallel reviews together. The panel consumes native headless events from Pi, OpenCode, Codex, and Claude Code. It shows lifecycle and tool activity, not raw prompts, arguments, results, reasoning, or provider diagnostics. It cannot send commands to the runner. The API keeps the latest 256 events per recent run in memory for reconnects; this buffer is not persisted across an API restart. Structured runner responses still go through the same schema and review validation.

## Stop a run

The graph outlines the steps currently executing. Click **Stop run** to prevent any more steps from starting and interrupt active runner processes and check containers. The status remains **Stopping…** until active work exits. Once it shows **Stopped**, choose **Keep changes** or **Delete local changes**. Keep leaves any unfinished edits in the run’s private directory (under `.sdlc/features/<run-id>/worktrees/` with the default host setup). Delete removes that run’s private files and any local patch, not the source checkout, run history, or published remote branches and pull requests. Unfinished edits are not verified candidates.

### Deliver part of an existing OpenSpec change

Click **Import OpenSpec change**. Upload or paste the capability’s `spec.md`, then click **Preview requirements**. You can do this before registering a workspace; starting delivery still requires a registered Git checkout. The Markdown input accepts a standalone spec or change delta up to 32 KiB. The dashboard saves one uploaded or pasted draft and its requirement selection in this browser. Return to **Feature delivery** to restore it, or click **Clear saved draft** to delete it.

With a workspace selected, you can also choose **From workspace** and pick an active change from that checkout’s `openspec/changes/` or `docs/openspec/changes/` directory. The picker reads delta requirements under `specs/<capability>/spec.md`, including uncommitted documents. Either way, expand **View requirement** to see its text and scenarios. Check only the requirements you want to deliver, or use **Select all** for a small change.

Each run takes up to 12 requirements and 8,000 characters of assembled scope. The run snapshots the selected requirement blocks, including their scenarios, and records the source change and selection. Unselected requirements and the proposal, design, and task files are not imported. The lab generates a new plan and does not update or archive the source change. The code baseline still comes from the configured committed base branch. If the requirements change before launch, reload and confirm the selection again.

## Review disagreements and checkpoint recovery

The submitted acceptance criteria become a versioned checklist. The execution inspector shows **Open review blockers** from the latest complete review. Exact duplicates and findings linked to the same blocker are grouped, and the list shows when an issue recurs on later candidates. Repair and **Proceed** retain the list even when an intermediate candidate fails project checks. Valid reviews can clear issues that are no longer reported; incomplete evidence cannot. The list guides repair and does not replace exact-candidate checks, independent reviews, or approval. Each reviewer binds a blocker to its checklist criterion and quotes the exact candidate. Repair loops handle actionable checks and findings within the flow budget. Missing, stale, or invalid evidence ends verification, except that one valid blocking review may authorize a bounded repair while the other reviewer's evidence is incomplete. That partial evidence never reaches the repair prompt as a finding, never clears a prior blocker, and never marks a requirement verified or a candidate approved. When reviewers require opposite outcomes under the same criterion and condition, the run asks the operator to choose between the two grounded positions. That choice updates the checklist, then both reviewers verify it against the candidate. The decision itself does not authorize the handoff.

Each repair records a progress artifact with the validated corrections, the actual changed files, and the fresh checks and reviews still required on the new commit. When the same validated blocker recurs on a later candidate, the repair prompt switches to a root-cause investigation across the real entry point and connected layers instead of another isolated edit. If the same blocker survives at least two repairs, it escalates again to stuck recovery: the prompt includes the previous repair attempts and requires concrete production behavior, storage transactions, and migrations bound into the real entry point, not more interfaces, optional methods, stubs, or mock-only tests. It asks for a focused automated check through that entry point; project checks must execute the new behavior. God mode stops an automatic chain when the same mature blockers survive another attempt instead of repeating the same recovery indefinitely. The **Chain** tab follows automatic continuations and shows each repair attempt, its changed files, whether each correction is still failing or resolved after full review, and any reviewers whose evidence is still incomplete. In God mode, the same failure signature on the same sealed candidate stops recovery early instead of spending the remaining attempts on a duplicate retry.

A failed run's graph snapshot remains immutable. To reopen a reviewed integration checkpoint on the revised graph, POST to `/api/runs/{id}/resume-integration` with the exact candidate SHA and the digest of its confirmed acceptance checklist. The API validates the pinned source, project policy and check image, restores the sealed candidate, and reuses its passing checks. Fresh reviews are required. Checkpoint continuations hand off a local patch and preserve the source run.

The HTTP API supports the same workflow. Use `GET /api/runs/history` to list recent runs with their project, spec, lineage, approvals, handoff, and artifact count for history views (compact summaries without full inputs or graphs). Use `GET /api/feature-runners` to discover runners, `POST /api/feature-workspaces` to register a workspace, and `POST /api/features` to start a run with `project`, `spec`, `runner`, `flow_id`, and `flow_version`. `POST /api/runs/{id}/proceed` continues a failed run from the stage that stopped it with a fresh `request_id`; it returns 409 when the stage has no reusable evidence or the base changed. `POST /api/runs/{id}/approvals/{approval_id}` records a decision with `approved`, `actor`, and `reason`; at the feature outcome review it also accepts a `handoff` of `patch`, `apply`, `commit`, or `pr`, and returns 409 when the project cannot honor that choice. Download evidence from `/api/runs/{id}/openspec` and `/api/runs/{id}/feature-patch`. `GET /api/runs/{id}/chain` follows linked continuations and includes each run's repair progress and latest blocker state. The API schema is at [localhost:8000/docs](http://127.0.0.1:8000/docs).
