# SDLC Graph Lab

[![CI](https://github.com/231self/sdlc-graph-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/231self/sdlc-graph-lab/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

SDLC Graph Lab is a runnable reference architecture for graph-based software development. A typed YAML graph coordinates planning, isolated coding, integration, independent verification, human approval, and production feedback. DBOS and PostgreSQL keep the execution recoverable while the React Flow dashboard explains which route the run took and what evidence it produced.

## Run the demo

Requirements are Docker with Compose and an available local port 8080. The default demo uses no credentials.

```sh
git clone https://github.com/231self/sdlc-graph-lab.git
cd sdlc-graph-lab
docker compose up --build --wait
```

Open the [local dashboard](http://127.0.0.1:8080) and select **Run demo**. Follow each correction in the graph or execution trace. Approve the first candidate to let simulated queue telemetry create a follow-up requirement. The updated candidate goes through its own approval before the run finishes. Each approval links to its candidate evidence.

![SDLC Graph Lab dashboard showing the live graph and execution evidence](docs/dashboard.png)

The same scenario can run from a terminal. This script explicitly approves both local demo candidates and checks the observed route and lineage.

```sh
python3 scripts/demo.py
```

`docker compose down` stops the stack and keeps its history. Set `SDLC_PORT` in a local `.env` to change the dashboard port.

## What the demo does

The fixture builds a Python batch-capacity estimator. Its first candidate rounds a partial batch down, puts the calculator in the entry module, and declares excessive audit detail in its policy. The quality gate checks actual estimator behavior using a bounded arithmetic interpreter. The architecture and security reviewers independently inspect the integrated commit, identify the module-boundary and metadata-policy findings, and send the workflow through different correction paths. The final candidate must pass the quality gate and both reviewers before approval.

A simulated queue-depth observation raises the supported batch ceiling from 20 to 40. The graph returns to requirements and produces a second candidate. Each release writes a local manifest with the approved commit and file hashes. The demo does not deploy a network service.

![Release approval and candidate artifact lineage in the dashboard](docs/approval.png)

## Architecture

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

```mermaid
flowchart LR
    UI[React and React Flow] --> API[FastAPI and Pydantic]
    API --> Runtime[DBOS graph runner]
    DSL[Versioned YAML graph] --> Runtime
    Runtime --> DB[(PostgreSQL)]
    Runtime --> Actions[Action and reviewer registry]
    Actions --> Harness[Deterministic and Codex harnesses]
    Harness --> Git[(Git commits and worktrees)]
    Runtime --> OTLP[OpenTelemetry exporter]
    OTLP -.-> Langfuse[Optional Langfuse project]
```

### Design principles

| Principle | Implementation |
| --- | --- |
| The graph controls the route | Pydantic validates the graph. Ordered, typed conditions select a route. Forks join at explicit barriers, and cycle and retry budgets bound progress. |
| Handlers have replaceable execution mechanisms | Actions receive graph state and emit typed outputs and evidence. The harness handles worktree creation, Codex invocation, and immutable Git results. |
| Evidence drives release | Deterministic checks and separate reviewers inspect the same candidate. The approval record binds the lineage visible at the gate. |
| Side effects can be replayed | DBOS persists workflow execution and step results in PostgreSQL. Git operations use stable IDs and refs, and the event stream and artifact records are durable. |
| Observations inform the next requirement | The demo exercises an in-run learning loop. Later runs also snapshot recent observations submitted through the feedback API for the same graph. |

The [executable demo graph](workflows/demo.yaml) is the canonical topology. The dashboard uses the immutable graph snapshot attached to each run. A graph may declare serial actions, forks and joins, approval nodes, and terminal nodes. A failed quality check returns structured evidence and can route to a repair. An operational exception is eligible for the action's bounded retry budget.

The graph starts at `entry`. Action outputs are available to edge conditions as `output` for the current node, `nodes.<id>` for previous nodes, and `input` for run inputs. Ordinary nodes use the first matching edge in declaration order, with a final unconditional edge. Forks start all outgoing branches from the same state. The join merges their results in declaration order. `max_steps` caps the whole run, `max_visits` caps repeated node visits, and `max_attempts` caps operational retries for each visit.

To extend the lab, register an action in [`actions.py`](backend/sdlc_graph/actions.py) that returns an `ActionResult`, then add a graph to `workflows/` or point `SDLC_GRAPH_DIR` at your graph directory. Keep completed action data JSON-serializable and make external effects replayable under the same run, step, and attempt identifiers.

### Local development and verification

Install Git, [uv](https://docs.astral.sh/uv/), Python 3.12, and Node 24.

```sh
uv sync --locked
uv run ruff check backend tests scripts
uv run pytest -ra
npm ci --prefix frontend
npm run build --prefix frontend
```

PostgreSQL integration tests use `SDLC_TEST_DATABASE_URL`. Use a disposable database for them. To run the browser suite against the Compose stack:

```sh
cd frontend
npx playwright install chromium
SDLC_E2E_URL=http://127.0.0.1:8080 npm run test:e2e
```

### Optional MagenticBrain planner

MagenticBrain can plan the same fixture through an oMLX OpenAI-compatible endpoint. Load [MagenticBrain-4bit in oMLX](https://huggingface.co/mlx-community/MagenticBrain-4bit) and use the `/v1` URL for your server. This example uses oMLX on port 1234 with Docker's host address.

```sh
SDLC_OMLX_BASE_URL=http://host.docker.internal:1234/v1 docker compose up --build --wait
```

Select **MagenticBrain** in the dashboard's **Planner** menu, then select **Run demo**. The menu appears when the endpoint is configured and the workflow has a planning step. **Deterministic** is selected by default. For an API process running directly on the oMLX host, use `http://127.0.0.1:1234/v1` instead. If your installation uses a different model ID or requires authentication, set `SDLC_OMLX_MODEL` or `SDLC_OMLX_API_KEY` on the API process. Keep the key in your local environment or `.env`.

The API accepts `{"graph_id":"sdlc-demo","planner":"magenticbrain"}`. For a fresh fixture, the scripted smoke run is `python3 scripts/demo.py --planner magenticbrain --timeout 300`. MagenticBrain proposes two worktree assignments and must submit them within six model requests per planning step. The lab validates the file scope and capacity, then records the accepted assignments and model ID as a plan artifact. The selected coding harness, independent reviews, and human approval gates still control execution and release. If oMLX is unavailable or the model cannot submit a valid plan, the run stops at planning.

### Codex harness

Codex is an opt-in local API mode. Run the API on a host with a current Codex CLI and an authenticated CLI session or a supported API key. Set `SDLC_ENABLE_CODEX=1` and `SDLC_DATABASE_URL` before launching the API. The shipped graph delegates its fixture coding and repair steps to Codex, while the same deterministic checks and reviewers still decide release eligibility. Harnesses can be extended independently of the graph runner.

```sh
SDLC_ENABLE_CODEX=1 uv run uvicorn sdlc_graph.api:app --host 127.0.0.1 --port 8000
```

The API's [OpenAPI interface](http://127.0.0.1:8000/docs) can start a run with `{"graph_id":"sdlc-demo","mode":"codex"}`. The local Compose image includes the deterministic harness. Git worktrees isolate edits and the native Codex adapter enables workspace-write sandboxing. The API and approval UI assume a trusted local operator. The approval actor field is a recorded label. A shared deployment needs authentication, release authorization, execution isolation, and a hostname allowlist set through `SDLC_ALLOWED_HOSTS`.

### Telemetry

Set `SDLC_TRACE_CONSOLE=1` to print spans locally. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to an OTLP/HTTP collector, or configure `LANGFUSE_BASE_URL`, `LANGFUSE_PUBLIC_KEY`, and `LANGFUSE_SECRET_KEY` together for the optional Langfuse OTLP exporter. Spans carry workflow identifiers and statuses. Source, prompts, feedback content, and artifact payloads stay outside the exporter.

Submit numeric observations to `POST /api/runs/{id}/feedback`. The demo uses `queue.max_items` as the metric for its batch-ceiling requirement. The requirements artifact records the IDs of observations it accepted. Inspect all API operations in the [local OpenAPI docs](http://127.0.0.1:8080/docs).

```sh
curl -X POST "http://127.0.0.1:8080/api/runs/$RUN_ID/feedback" \
  -H 'Content-Type: application/json' \
  -d '{"metric":"queue.max_items","value":64,"detail":"Peak batch observed after release"}'
```

## References

- [StrongDM Attractor specification](https://github.com/strongdm/attractor/blob/main/attractor-spec.md) and [StrongDM Software Factory](https://factory.strongdm.ai/) for executable graphs and scenario-driven verification.
- [Microsoft Amplifier Attractor](https://microsoft.github.io/amplifier-bundle-attractor/attractor-explained.html) for graph execution and bounded convergence.
- [Bottega](https://github.com/vdaubry/bottega) for independent reviews and explicit human checkpoints.
- [Atomic](https://github.com/nxpatterns/atomic--coding-agent-runtime) for auditable orchestration and harness separation.
- [DBOS Python](https://docs.dbos.dev/python/programming-guide), [React Flow](https://reactflow.dev/), and [Langfuse OTLP integration](https://langfuse.com/integrations/native/opentelemetry) for the runtime and dashboard foundations.

Released under the [MIT License](LICENSE).
