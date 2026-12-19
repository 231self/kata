## ADDED Requirements

### Requirement: Runs persist across restart and are readable through list, detail, and history
Kata SHALL store run records through Laravel Rust models and migrations on the configured connection and expose them through `GET /api/runs`, `GET /api/runs/{run_id}`, and `GET /api/runs/history`.

#### Scenario: Persisted runs are listed and inspected
- **WHEN** a test writes runs through the application database layer, recreates the application using the same disposable SQLite database, and calls the three routes
- **THEN** it sees the same IDs, status, graph, and title, deterministic list/history order, 404 for an unknown run, and 422 for an invalid limit

### Requirement: Run chain, evidence, and outcome are readable from persisted state
Kata SHALL expose lineage, artifacts, approvals, outcome, changed-file diffs, and spec progress through `/chain`, `/artifacts`, `/approvals`, and `/outcome` under `GET /api/runs/{run_id}`.

#### Scenario: A linked run exposes its own evidence and outcome
- **WHEN** a real HTTP test seeds linked runs and candidate-bound evidence in disposable SQLite
- **THEN** the routes return the correct chain, run-scoped evidence, outcome, file diff, and spec progress, and return 404 for an unknown run or unavailable outcome or diff

### Requirement: Workflow event history and live runner output use distinct endpoints
Kata SHALL return ordered persisted workflow events from `/events?after=…` and stream runner output, rather than workflow events, from `/runner-output` under `GET /api/runs/{run_id}`.

#### Scenario: Live output reconnects without replaying delivered records
- **WHEN** an HTTP test records workflow events and runner output, then reconnects with `Last-Event-ID`
- **THEN** event history and runner output remain distinct, the stream sends only later output for a valid cursor, and a terminal stream ends

### Requirement: Workspace registration persists safely
Kata SHALL store validated workspace registrations through the configured database and expose them in project discovery.

#### Scenario: Workspace registration persists safely
- **WHEN** a client sends `POST /api/feature-workspaces` for a valid path under configured roots
- **THEN** the application validates the path, stores the registration in the database, and returns the registered `{id,name,draft_pr}` object
- **AND** real HTTP tests verify discovery after application recreation and a 422 for traversal, symlink, out-of-root, duplicate, or invalid input

### Requirement: Run feedback can be submitted and read back
Kata SHALL persist validated feedback through `POST /api/runs/{run_id}/feedback` and return it through `GET` on the same route.

#### Scenario: Feedback remains scoped to its run
- **WHEN** an HTTP test submits feedback to one of two runs in disposable SQLite
- **THEN** the post returns 201, only that run returns the feedback, and invalid input or an unknown run returns 422 or 404 without storing a row
