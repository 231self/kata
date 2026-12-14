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
    Reviews -->|Pass| Handoff[Package verified patch or draft PR]
    Handoff --> Outcome[Human outcome review]
    Outcome -->|Accept| Accepted[Record acceptance]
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

Each runner supports `SDLC_<RUNNER>_EXECUTABLE` and `SDLC_<RUNNER>_TIMEOUT_SECONDS`. Only the host configures binaries, models, and credentials. The browser selects a configured runner for the run. Pi and OpenCode review an attached diff and are intended for feature changes with a text diff of at most 37 KB.

### Browser workspace registration

Choose one or more parent directories that contain trusted Git checkouts. Set `SDLC_FEATURE_WORKSPACE_ROOTS` to those absolute paths, separated by your platform's path-list separator. Provide an operator-owned policy in `.sdlc/workspace-policy.json`. Every workspace added through the browser uses this policy and hands off a verified patch.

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

Adjust the paths and checks to match your repositories. The image must already be on the host. For the example, run `docker pull python:3.12-alpine`. The check container receives a Git archive of the exact commit and runs unprivileged with no network or host mounts. Choose commands that exercise the project and fail if its required behavior regresses.

```sh
SDLC_FEATURE_WORKSPACE_ROOTS=/absolute/path/to/projects \
SDLC_FEATURE_WORKSPACE_POLICY="$PWD/.sdlc/workspace-policy.json" \
uv run uvicorn sdlc_graph.api:app --host 127.0.0.1 --port 8000
```

In a second terminal run `npm run dev --prefix frontend` and open the URL printed by Vite. Set `SDLC_DATABASE_URL` if you use PostgreSQL or want to specify a different SQLite file.

### Individual project policies and draft PRs

For project-specific checks or draft PR publication, set `SDLC_FEATURE_PROJECTS` to an operator-owned JSON file. Each entry uses the same check-policy fields plus `name` and an absolute `checkout` path. A project with `"github_repo": "owner/project"` also opts into pushing a feature branch and opening a verified draft PR. Authenticate `gh` with the required access. At publication, the GitHub base branch must still match the run's pinned base.

The registered checkout supplies the committed source. The lab leaves local edits and project branches alone. It keeps run worktrees and candidate commits in private run storage. An accepted outcome records the human decision. The repository's release process handles merge and deployment.

## Author and launch

1. In **Workflow**, select **Feature delivery**. Click **Add workspace → Browse project folders** and select the root of your Git checkout, or enter its full path. The browser lists folders only under the configured workspace roots on the API host. Click **Use workspace** to register the checkout for this and future runs.
2. Use **Create flow** to fork the built-in workflow. Set step and repair budgets, choose whether to repair or stop after checks or review, and preview the graph. The JSON editor also exposes node settings, conditional failure routes, and the approval timeout. Save a version and select it when launching. Required verification stages and outcome approval stay on the path to acceptance. Existing runs keep the exact graph revision they started with.
3. Select **Pi**, **OpenCode**, or **Codex**. Draft the change in chat, enter a brief and acceptance criteria directly, or choose **Import OpenSpec change**. **Start feature** submits the selected scope and begins durable execution.
4. Follow the graph and execution evidence. Open **Implementation design and plan** in the artifact inspector to download the OpenSpec change with the proposal, requirements delta, design, and tasks. Extract it at a project root to use the files with OpenSpec. [OpenSpec project](https://github.com/Fission-AI/OpenSpec)
5. When the run reaches **Feature outcome review**, inspect the patch or draft PR, checks, and reviewer findings, then accept or decline the outcome.

### Set a model for a step

Choose **Pi**, **OpenCode**, or **Codex**, then click a planning, implementation, review, or repair node on the graph. The inspector lists the selected runner’s available models and the effort levels or variants it reports. Choose **Runner default** to leave a step unconfigured. The run snapshots the choices at launch and uses them again on retries; an active run can’t be reconfigured. Nodes that don’t call a model, such as project checks or approvals, have no model picker.

### Recover a failed run

A failed feature shows the step that failed and what you can try next. Use **View failed step** for the trace, **Retry from start** to make a fresh run with the same scope and base, or **Edit requirements** to narrow the request without re-importing the spec. A retry can use a longer per-call time limit or a different runner. For a model-backed step, open **Change model and effort** to override that step on the retry. Switching runners uses the new runner’s defaults for the other steps. The original failed run stays in history. A retry always runs the baseline again and does not reuse old approvals. If the base or workspace policy changed, edit the requirements and start a new run on the current baseline.

### Stop a run

The graph outlines the steps currently executing. Click **Stop run** to prevent any more steps from starting and interrupt active runner processes and check containers. The status remains **Stopping…** until active work exits. Once it shows **Stopped**, choose **Keep changes** or **Delete local changes**. Keep leaves any unfinished edits in the run’s private directory (under `.sdlc/features/<run-id>/worktrees/` with the default host setup). Delete removes that run’s private files and any local patch, not the source checkout, run history, or published remote branches and pull requests. Unfinished edits are not verified candidates.

### Deliver part of an existing OpenSpec change

Click **Import OpenSpec change**. Upload or paste the capability’s `spec.md`, then click **Preview requirements**. You can do this before registering a workspace; starting delivery still requires a registered Git checkout. The Markdown input accepts a standalone spec or change delta up to 32 KiB. The dashboard saves one uploaded or pasted draft and its requirement selection in this browser. Return to **Feature delivery** to restore it, or click **Clear saved draft** to delete it.

With a workspace selected, you can also choose **From workspace** and pick an active change from that checkout’s `openspec/changes/` or `docs/openspec/changes/` directory. The picker reads delta requirements under `specs/<capability>/spec.md`, including uncommitted documents. Either way, expand **View requirement** to see its text and scenarios. Check only the requirements you want to deliver, or use **Select all** for a small change.

Each run takes up to 12 requirements and 8,000 characters of assembled scope. The run snapshots the selected requirement blocks, including their scenarios, and records the source change and selection. Unselected requirements and the proposal, design, and task files are not imported. The lab generates a new plan and does not update or archive the source change. The code baseline still comes from the configured committed base branch. If the requirements change before launch, reload and confirm the selection again.

## Review disagreements and checkpoint recovery

The submitted acceptance criteria become a versioned checklist. Each reviewer binds a blocker to its checklist criterion and quotes the exact candidate. Repair loops handle actionable checks and findings within the flow budget. Missing, stale, or invalid evidence ends verification. When reviewers require opposite outcomes under the same criterion and condition, the run asks the operator to choose between the two grounded positions. That choice updates the checklist, then both reviewers verify it against the candidate. The decision itself does not authorize the handoff.

A failed run's graph snapshot remains immutable. To reopen a reviewed integration checkpoint on the revised graph, POST to `/api/runs/{id}/resume-integration` with the exact candidate SHA and the digest of its confirmed acceptance checklist. The API validates the pinned source, project policy and check image, restores the sealed candidate, and reuses its passing checks. Fresh reviews are required. Checkpoint continuations hand off a local patch and preserve the source run.

The HTTP API supports the same workflow. Use `GET /api/feature-runners` to discover runners, `POST /api/feature-workspaces` to register a workspace, and `POST /api/features` to start a run with `project`, `spec`, `runner`, `flow_id`, and `flow_version`. Download evidence from `/api/runs/{id}/openspec` and `/api/runs/{id}/feature-patch`. The API schema is at [localhost:8000/docs](http://127.0.0.1:8000/docs).
