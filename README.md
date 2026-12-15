# Kata 型 - Agentic SDLC Loop

[![CI](https://github.com/231self/sdlc-graph-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/231self/sdlc-graph-lab/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Kata is a browser app for taking a feature from a human-written spec to a verified candidate in an existing Git repository. Pi is the default runner, and OpenCode, Codex, or Claude Code can be selected per feature run. DBOS checkpoints each run in SQLite by default, while the React Flow dashboard shows the graph, verification evidence, and human decisions.

[Deliver a feature](#deliver-a-feature) · [Run the deterministic demo](#run-the-deterministic-demo) · [Agent setup prompt](#agent-setup-prompt) · [Architecture](#architecture)

## Deliver a feature

A person authors the OpenSpec change and reviews the outcome. The workflow pins the Git base, checks the baseline, generates a design and task list, implements in an isolated worktree, and runs the project's Docker checks and two independent reviews. If verification finds a problem, the flow can repair the candidate and run the checks again within its configured budget.

```mermaid
flowchart LR
    Spec[Human OpenSpec authoring] --> Base[Snapshot source and check baseline]
    Base --> Plan[Design and tasks]
    Plan --> Code[Implement in a Git worktree]
    Code --> Checks[Project checks]
    Checks -->|Pass| Review[Parallel independent reviews]
    Checks -->|Fail| Repair[Repair candidate]
    Review -->|Findings| Repair
    Repair --> Checks
    Review -->|Pass| Handoff[Package verified candidate]
    Handoff --> Outcome{Human outcome review}
    Outcome -->|Accept| Accepted[Record acceptance and handoff]
    Outcome -->|Decline or expire| Closed[Closed run]
```

### Start the host app

Clone this repository and work from its root. Install Git, Docker, uv, Node 24, and a supported runner with access to a model. Start the API directly on the machine that holds the Git checkouts and runner credentials. Pi uses its configured model unless you set `SDLC_PI_MODEL`. For OpenCode V2, set `SDLC_OPENCODE_MODEL` or supply a provider config. Set `SDLC_ENABLE_CODEX=1` to enable Codex. [Runner setup](docs/features.md#runner-setup)

```sh
uv sync --locked
npm ci --prefix frontend
mkdir -p .sdlc
```

Save a project check policy as `.sdlc/workspace-policy.json`. This example fits a Python project with `src` and `tests` directories. Set `allowed_paths` to the files or directories the runner may change. Use a Docker image that contains the project's test dependencies.

```json
{
  "base_branch": "main",
  "allowed_paths": ["src", "tests"],
  "check_image": "python:3.12-alpine",
  "checks": [
    {
      "name": "Unit tests",
      "argv": ["python", "-m", "unittest", "discover", "-s", "tests"]
    }
  ]
}
```

Point the API to an approved parent directory that contains your Git checkouts. The example uses `$HOME/projects` and the Python check image from the policy above.

```sh
docker pull python:3.12-alpine
SDLC_FEATURE_WORKSPACE_ROOTS="$HOME/projects" \
SDLC_FEATURE_WORKSPACE_POLICY="$PWD/.sdlc/workspace-policy.json" \
uv run uvicorn sdlc_graph.api:app --host 127.0.0.1 --port 8000
```

In a second terminal, run `npm run dev --prefix frontend` and open the URL printed by Vite. The API creates `.sdlc/graphlab.sqlite3` on first launch.

### Use the browser

1. Select **Feature delivery** in **Workflow**, click **Add workspace**, and enter the root directory of your local Git checkout. The app uses the committed base branch and preserves any local edits.
2. Use the built-in flow or click **Create flow** to change failure routes and budgets. Preview the graph and save a revision. Each run keeps the flow version it started with, including its required verification and approval stages.
3. Select **Pi**, **OpenCode**, **Codex**, or **Claude Code**. Describe the feature in chat or enter the requirements directly. Edit the acceptance criteria and click **Start feature**.
4. Follow the run in the graph. Download the OpenSpec proposal, requirements delta, design, and tasks from the **Implementation design and plan** artifact.
5. At **Feature outcome review**, inspect the checks, reviewer findings, and verified patch, then accept or decline the outcome. Accepting asks how the candidate should be handed off: **Download verified patch**, **Apply patch to source workspace** (written into the registered checkout without committing; conflicting local edits block it), **Apply patch and commit to base branch** (one local commit on the base branch; requires a clean checkout on that branch), or **Open draft pull request** for projects with `github_repo` configured. A pending decision pulses in the run status, the Approvals badge, and the review card until someone intervenes. Merge and deployment follow the repository's release process.

**Run history** (top right) opens a filterable timeline of every past run instead of a short dropdown. Group by day, search across run ids, features, projects, reviewers, and errors, and filter by status, project, or workflow. Expand **Details** on a run for its workflow and mode, created and last-updated timestamps with duration, step and artifact counts, project and pinned base commit, OpenSpec change and acceptance count, per-step model overrides, provenance lineage (continued, retried, or checkpointed from another run), the full error, and every approval with actor, reason, handoff choice, and timestamps.

For model configuration, project-specific checks, and optional draft pull requests, see the [feature delivery guide](docs/features.md).

## Run the deterministic demo

Requirements are Docker with Compose and an available local port 8080. The default demo uses an embedded SQLite database and needs no credentials.

```sh
git clone https://github.com/231self/sdlc-graph-lab.git
cd sdlc-graph-lab
docker compose up --build --wait
```

Open the [local dashboard](http://127.0.0.1:8080) and select **Run demo**. Follow each correction in the graph or execution trace. Approve the first candidate to let simulated queue telemetry create a follow-up requirement. The updated candidate goes through its own approval before the run finishes. Each approval links to its candidate evidence.

![Kata dashboard showing the live graph and execution evidence](docs/dashboard.png)

The same scenario can run from a terminal. This script explicitly approves both local demo candidates and checks the observed route and lineage.

```sh
python3 scripts/demo.py
```

`docker compose down` stops the stack and keeps its history in the Compose data volume. Set `SDLC_PORT` in a local `.env` to change the dashboard port.

### What the demo exercises

The fixture builds a Python batch-capacity estimator. Its first candidate rounds a partial batch down, puts the calculator in the entry module, and declares excessive audit detail in its policy. The quality gate checks actual estimator behavior using a bounded arithmetic interpreter. The architecture and security reviewers independently inspect the integrated commit, identify the module-boundary and metadata-policy findings, and send the workflow through different correction paths. The final candidate must pass the quality gate and both reviewers before approval.

A simulated queue-depth observation raises the supported batch ceiling from 20 to 40. The graph returns to requirements and produces a second candidate. Each demo release records the approved commit and file hashes in a local manifest.

![Release approval and candidate artifact lineage in the dashboard](docs/approval.png)

## Agent setup prompt

Copy this prompt to a coding agent running on the machine where you want to use the app.

```text
Set up and run Kata from this checkout. Read README.md and
docs/features.md first. Check which of Docker with Compose, uv, Node,
Pi, OpenCode, Codex, Claude Code, and oMLX are available and whether an instance is
already running. Then ask me the questions relevant to my setup in one
short message. Skip any choice I have already made.

1. Usage: Do I want the credential-free deterministic demo or feature
   delivery for a local Git project?
2. Storage: Use SQLite (recommended for local setup), connect to an
   existing PostgreSQL database, or start the PostgreSQL Compose service?
   If I need existing PostgreSQL history, reuse its database.
3. Demo planner, if running the demo: Keep deterministic planning or use
   MagenticBrain through oMLX? If I choose MagenticBrain, ask for the
   reachable /v1 endpoint and model ID, or verify the ones already set.
4. Feature runner, if delivering features: Pi (default), OpenCode,
   Codex, or Claude Code? Ask which configured provider/model to use when it is unclear.
   For a custom OpenCode provider such as oMLX, use a host-side provider
   config. Ask me to configure any missing credentials locally.
5. Project, if delivering features: Confirm the absolute checkout path,
   parent workspace directory, base branch, allowed edit paths, Docker
   check image, and test commands. If I already have a project policy,
   use it. Otherwise, write the agreed policy under .sdlc/.

After I answer, start the selected setup. For the demo, use Compose
and verify the dashboard. If I ask you to complete the demo, use
scripts/demo.py to exercise its simulated approvals and repair loops.
For feature delivery, start the API on the host and open the browser
dashboard so I can register the workspace, choose or edit the flow,
author an OpenSpec change, and start it. Leave real feature outcome
review to me.

Verify that /api/health is ready and the selected workflow is available.
Give me the browser URL, the active database and runner or planner,
and the commands to start and stop the app. Keep credentials in the
local environment or runner configuration.
```

## Architecture

### Deterministic demo graph

```mermaid
flowchart TD
    Requirements --> Design
    Design --> Plan
    Plan --> Develop{Parallel development}
    Develop --> App[Application worktree]
    Develop --> Config[Configuration worktree]
    App --> Integrate[Integration]
    Config --> Integrate
    Integrate --> Check[Deterministic quality gate]
    Check -->|Fail| Repair[Repair implementation]
    Repair --> Check
    Check -->|Pass| Review{Independent review}
    Review --> Arch[Architecture reviewer]
    Review --> Policy[Security policy reviewer]
    Arch --> Decision{Review results}
    Policy --> Decision
    Decision -->|Design finding| Redesign[Revise design]
    Redesign --> Design
    Decision -->|Policy finding| Revise[Apply security policy]
    Revise --> Check
    Decision -->|Both pass| Package[Package candidate]
    Package --> Approval{Human approval}
    Approval -->|Declined or expired| Stop[Stop]
    Approval -->|Approved| Release
    Release --> Telemetry[Production observations]
    Telemetry -->|Follow-up| Requirements
    Telemetry -->|Objectives met| Done[Complete]
```

### Runtime and dashboard

```mermaid
flowchart LR
    UI[React and React Flow] --> API[FastAPI and Pydantic]
    API --> Runtime[DBOS graph runner]
    DSL[Built-in YAML and saved feature flows] --> Runtime
    Runtime --> DB[(SQLite or PostgreSQL)]
    Runtime --> Actions[Action and reviewer registry]
    Actions --> Harness[Deterministic, Pi, OpenCode, Codex, and Claude Code harnesses]
    Harness --> Git[(Git commits and worktrees)]
    Runtime --> OTLP[OpenTelemetry exporter]
    OTLP -.-> Langfuse[Optional Langfuse project]
```

### Design principles

| Principle | Implementation |
| --- | --- |
| The graph controls the route | Pydantic validates the graph. Ordered, typed conditions select a route. Forks join at explicit barriers, and cycle and retry budgets bound progress. |
| Handlers have replaceable execution mechanisms | Actions receive graph state and emit typed outputs and evidence. The harness handles worktree creation, runner invocation, and immutable Git results. |
| Evidence drives release | Deterministic checks and separate reviewers inspect the same candidate. The approval record binds the lineage visible at the gate. |
| Side effects can be replayed | DBOS persists workflow execution and step results in the configured database. Git operations use stable IDs and refs, and the event stream and artifact records are durable. |
| Observations inform the next requirement | The demo exercises an in-run learning loop. Later runs also snapshot recent observations submitted through the feedback API for the same graph. |

The [feature delivery graph](workflows/feature.yaml) and the [deterministic demo graph](workflows/demo.yaml) ship as executable YAML. The dashboard uses the immutable graph snapshot attached to each run. A graph may declare serial actions, forks and joins, approval nodes, and terminal nodes. A failed quality check returns structured evidence and can route to a repair. An operational exception is eligible for the action's bounded retry budget.

The graph starts at `entry`. Action outputs are available to edge conditions as `output` for the current node, `nodes.<id>` for previous nodes, and `input` for run inputs. Ordinary nodes use the first matching edge in declaration order, with a final unconditional edge. Forks start all outgoing branches from the same state. The join merges their results in declaration order. `max_steps` caps the whole run, `max_visits` caps repeated node visits, and `max_attempts` caps operational retries for each visit.

To extend the lab, register an action in [`actions.py`](backend/sdlc_graph/actions.py) that returns an `ActionResult`, then add a graph to `workflows/` or point `SDLC_GRAPH_DIR` at your graph directory. Keep completed action data JSON-serializable and make external effects replayable under the same run, step, and attempt identifiers.

### Storage

The host app uses a single SQLite file for DBOS checkpoints, workspace registrations, flow revisions, and run history. Keep the `.sdlc` directory for the database and worktree artifacts. Compose stores the same data in its named volume. Run one API process per local SQLite database.

To use PostgreSQL, set `SDLC_DATABASE_URL` or start the optional PostgreSQL Compose service.

```sh
docker compose -f compose.yaml -f compose.postgres.yaml up --build --wait
```

If you already have PostgreSQL run history, keep using its database URL or run the override with your existing Compose project name and volume.

### Local development and verification

Install Git, [uv](https://docs.astral.sh/uv/), Python 3.12, and Node 24.

```sh
uv sync --locked
uv run ruff check backend tests scripts
uv run pytest -ra
npm ci --prefix frontend
npm run build --prefix frontend
```

The test suite uses temporary SQLite files by default. Set `SDLC_TEST_DATABASE_URL` to exercise the integration tests against a disposable PostgreSQL database. To run the browser suite against the Compose stack:

```sh
cd frontend
npx playwright install chromium
SDLC_E2E_URL=http://127.0.0.1:8080 npm run test:e2e
```

### Optional MagenticBrain demo planner

MagenticBrain can plan the same fixture through an oMLX OpenAI-compatible endpoint. Load [MagenticBrain-4bit in oMLX](https://huggingface.co/mlx-community/MagenticBrain-4bit) and use the `/v1` URL for your server. This example uses oMLX on port 1234 with Docker's host address.

```sh
SDLC_OMLX_BASE_URL=http://host.docker.internal:1234/v1 docker compose up --build --wait
```

Select **MagenticBrain** in the dashboard's **Planner** menu, then select **Run demo**. The menu appears when the endpoint is configured and the workflow has a planning step. **Deterministic** is selected by default. For an API process running directly on the oMLX host, use `http://127.0.0.1:1234/v1` instead. If your installation uses a different model ID or requires authentication, set `SDLC_OMLX_MODEL` or `SDLC_OMLX_API_KEY` on the API process. Keep the key in your local environment or `.env`.

The API accepts `{"graph_id":"sdlc-demo","planner":"magenticbrain"}`. For a fresh fixture, the scripted smoke run is `python3 scripts/demo.py --planner magenticbrain --timeout 300`. MagenticBrain proposes two worktree assignments and must submit them within six model requests per planning step. The lab validates the file scope and capacity, then records the accepted assignments and model ID as a plan artifact. The selected coding harness, independent reviews, and human approval gates still control execution and release. If oMLX is unavailable or the model cannot submit a valid plan, the run stops at planning.

### Optional Codex demo runner

Codex is an opt-in local API mode. Run the API on a host with a current Codex CLI and an authenticated CLI session or a supported API key. Set `SDLC_ENABLE_CODEX=1` before launching the API. The shipped graph delegates its fixture coding and repair steps to Codex, while the same deterministic checks and reviewers still decide release eligibility. Harnesses can be extended independently of the graph runner.

```sh
SDLC_ENABLE_CODEX=1 uv run uvicorn sdlc_graph.api:app --host 127.0.0.1 --port 8000
```

The API's [OpenAPI interface](http://127.0.0.1:8000/docs) can start a run with `{"graph_id":"sdlc-demo","mode":"codex"}`. The local Compose image includes the deterministic harness. Git worktrees isolate edits and the native Codex adapter enables workspace-write sandboxing. The API and approval UI assume a trusted local operator. The approval actor field is a recorded label. At feature outcome review, the recorded handoff — patch download, local application, or draft PR — is the only step that can touch the source checkout, and it refuses to overwrite conflicting local edits. A shared deployment needs authentication, release authorization, execution isolation, and a hostname allowlist set through `SDLC_ALLOWED_HOSTS`.

### Telemetry

Set `SDLC_TRACE_CONSOLE=1` to print spans locally. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to an OTLP/HTTP collector, or configure `LANGFUSE_BASE_URL`, `LANGFUSE_PUBLIC_KEY`, and `LANGFUSE_SECRET_KEY` together for the optional Langfuse OTLP exporter. Spans carry workflow identifiers and statuses. Source, prompts, feedback content, and artifact payloads stay outside the exporter.

Submit numeric observations to `POST /api/runs/{id}/feedback`. The demo uses `queue.max_items` as the metric for its batch-ceiling requirement. The requirements artifact records the IDs of observations it accepted. Inspect all API operations in the [local OpenAPI docs](http://127.0.0.1:8080/docs).

```sh
curl -X POST "http://127.0.0.1:8080/api/runs/$RUN_ID/feedback" \
  -H 'Content-Type: application/json' \
  -d '{"metric":"queue.max_items","value":64,"detail":"Peak batch observed after release"}'
```

## References

### Research papers

- Athinagoras Skiadopoulos et al. (2021), [*DBOS: A DBMS-oriented Operating System*](https://doi.org/10.14778/3485450.3485454). Background on DBOS’s database-backed architecture. Kata uses the [DBOS Python SDK](https://docs.dbos.dev/python/programming-guide) for durable workflow steps and checkpoints.
- Qwen Team (2025), [*Qwen3 Technical Report*](https://arxiv.org/abs/2505.09388). Describes Qwen3, the base model family behind the optional demo planner. The [MagenticBrain model card](https://huggingface.co/microsoft/MagenticBrain) describes its separate post-training; the default demo planner is deterministic.

### Design influences and tools

- [StrongDM Attractor specification](https://github.com/strongdm/attractor/blob/main/attractor-spec.md) and [StrongDM Software Factory](https://factory.strongdm.ai/) for executable graphs and scenario-driven verification.
- [Microsoft Amplifier Attractor](https://microsoft.github.io/amplifier-bundle-attractor/attractor-explained.html) for graph execution and bounded convergence.
- [Bottega](https://github.com/vdaubry/bottega) for independent reviews and explicit human checkpoints.
- [Atomic](https://github.com/nxpatterns/atomic--coding-agent-runtime) for auditable orchestration and harness separation.
- [DBOS Python](https://docs.dbos.dev/python/programming-guide), [React Flow](https://reactflow.dev/), and [Langfuse OTLP integration](https://langfuse.com/integrations/native/opentelemetry) for the runtime and dashboard foundations.

Released under the [MIT License](LICENSE).
